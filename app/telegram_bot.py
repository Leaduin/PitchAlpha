"""Bot de Telegram de PitchAlpha.

Recomienda partidos y combinadas, explica el porque, lee pantallazos de BetPlay
(cupones y cuotas) y lleva el registro de tus apuestas con aviso al terminar cada partido.
NO se conecta a tu cuenta de BetPlay ni apuesta: tu entras a BetPlay y apuestas a mano.

Arranca solo con la app si TELEGRAM_BOT_TOKEN esta en .env, o aparte con:
    .venv\\Scripts\\python -m app.telegram_bot
"""
from __future__ import annotations

import html
import json
import os
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import requests

import contextvars

from app import betting, config, db, results, service, vision

_current = contextvars.ContextVar("tg_user", default=None)  # None = dueño; "tg:<chat>" = persona aceptada


def _uid() -> str | None:
    return _current.get()

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()  # opcional: fija el dueño del bot
COL = timezone(timedelta(hours=-5))  # Colombia no tiene horario de verano
API = "https://api.telegram.org"
COMBO_CAP = 0.01  # una combinada nunca pasa del 1% del presupuesto
MAX_HOURS = 36

_pool = ThreadPoolExecutor(4)
_ctx: dict[str, dict] = {}  # datos de botones (callback_data solo admite 64 bytes)
_started = False


# ------------------------------------------------------------------ utilidades

def enabled() -> bool:
    return bool(TOKEN)


def money(x: float | None) -> str:
    return "$" + f"{round(x or 0):,.0f}".replace(",", ".")


def c100(p: float) -> int:
    return round(p * 100)


def esc(s) -> str:
    return html.escape(str(s or ""))


def _bank_key() -> str:
    return "tg_bankroll" if _uid() is None else f"tg_bankroll:{_uid()}"


def bankroll() -> float:
    return float(db.get_setting(_bank_key()) or config.BANKROLL)


def _put(data: dict) -> str:
    key = uuid.uuid4().hex[:10]
    _ctx[key] = data
    if len(_ctx) > 300:
        for k in list(_ctx)[:100]:
            _ctx.pop(k, None)
    try:
        db.set_setting(f"btn:{key}", data)
    except Exception:  # noqa: BLE001 - si no se puede guardar, queda en memoria
        pass
    return key


def _get(key: str) -> dict | None:
    if key in _ctx:
        return _ctx[key]
    try:
        return db.get_setting(f"btn:{key}")
    except Exception:  # noqa: BLE001
        return None


def local_time(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        d = pd.to_datetime(iso, utc=True).to_pydatetime().astimezone(COL)
    except (ValueError, TypeError):
        return ""
    today = datetime.now(COL).date()
    day = "hoy" if d.date() == today else ("mañana" if d.date() == today + timedelta(days=1)
                                           else d.strftime("%d/%m"))
    return f"{day} {d.strftime('%I:%M %p').lstrip('0').lower()}"


# ---------------------------------------------------------- Telegram (HTTP)

def _api(method: str, **params):
    try:
        r = requests.post(f"{API}/bot{TOKEN}/{method}", json=params, timeout=params.get("timeout", 10) + 15)
        return r.json()
    except (requests.RequestException, ValueError) as e:
        print(f"[telegram] {method} falló:", type(e).__name__)
        return {"ok": False}


def send(chat_id, text: str, buttons: list[list[dict]] | None = None, keyboard: list[list[str]] | None = None,
         preview_url: str | None = None) -> None:
    """buttons: botones bajo el mensaje. keyboard: teclado fijo de abajo. preview_url: imagen arriba (escudo)."""
    for n, part in enumerate(chunks := split_message(text)):
        params = {"chat_id": chat_id, "text": part, "parse_mode": "HTML"}
        if preview_url and n == 0:
            params["link_preview_options"] = {"url": preview_url, "prefer_small_media": True, "show_above_text": True}
        else:
            params["link_preview_options"] = {"is_disabled": True}
        if n == len(chunks) - 1:
            if buttons:
                params["reply_markup"] = {"inline_keyboard": buttons}
            elif keyboard:
                params["reply_markup"] = {"keyboard": [[{"text": t} for t in row] for row in keyboard],
                                          "resize_keyboard": True, "is_persistent": True}
        _api("sendMessage", **params)


def send_photo(chat_id, png: bytes, caption: str | None = None) -> bool:
    try:
        r = requests.post(f"{API}/bot{TOKEN}/sendPhoto", timeout=40,
                          data={"chat_id": chat_id, "caption": caption or "", "parse_mode": "HTML"},
                          files={"photo": ("partido.png", png, "image/png")})
        return bool(r.json().get("ok"))
    except (requests.RequestException, ValueError):
        return False


def app_link() -> str:
    """Dirección de la app (web y celular). En la nube es la de Render."""
    return (os.getenv("APP_PUBLIC_URL") or public_url() or "https://cuota-justa-dfav.onrender.com").rstrip("/")


def app_button() -> list[dict]:
    return [{"text": "🌐 Abrir PitchAlpha (web y celular)", "url": app_link()}]


def edit(chat_id, message_id, text: str, buttons: list[list[dict]] | None = None) -> None:
    """Cambia un mensaje del bot en el sitio (para navegar menús sin llenar el chat)."""
    r = _api("editMessageText", chat_id=chat_id, message_id=message_id, text=text[:4000], parse_mode="HTML",
             link_preview_options={"is_disabled": True}, reply_markup={"inline_keyboard": buttons or []})
    if not r.get("ok") and "not modified" not in str(r.get("description", "")):
        send(chat_id, text, buttons)


def split_message(text: str, limit: int = 3800) -> list[str]:
    """Telegram admite 4096 caracteres: corta por parrafos para no romper etiquetas HTML."""
    out, cur = [], ""
    sep = "\n\n"
    for block in text.split(sep):
        if cur and len(cur) + len(block) + 2 > limit:
            out.append(cur)
            cur = ""
        cur = cur + sep + block if cur else block
    if cur:
        out.append(cur)
    return out or [""]


def _typing(chat_id) -> None:
    _api("sendChatAction", chat_id=chat_id, action="typing")


def _download_photo(file_id: str) -> bytes | None:
    info = _api("getFile", file_id=file_id)
    path = (info.get("result") or {}).get("file_path")
    if not path:
        return None
    try:
        return requests.get(f"{API}/file/bot{TOKEN}/{path}", timeout=30).content
    except requests.RequestException:
        return None


# --------------------------------------------------------------- análisis

def _probs(an: dict) -> dict:
    """Estimacion final (modelo + mercado) para 1/X/2 y dobles oportunidades."""
    p = an["prediction"]["markets"]
    fin = {e["market"]: e["p_final"] for e in an["evaluation"]}
    out = {k: fin.get(k, p.get(k)) for k in ("1", "X", "2") if p.get(k) is not None}
    if len(out) == 3:
        out.setdefault("1X", fin.get("1X", out["1"] + out["X"]))
        out.setdefault("X2", fin.get("X2", out["X"] + out["2"]))
    return out


def _fresh_bp(lg: str, h: str, a: str) -> dict:
    try:
        rows = db.get_bp_odds(lg, h, a)
    except Exception:  # noqa: BLE001
        return {}
    return rows[0]["odds"] if rows and rows[0]["age_min"] <= 360 else {}


def _main_pick(pr: dict) -> tuple[str, float]:
    """Seleccion mas razonable para combinar: ganador claro o doble oportunidad."""
    best = max(("1", "2"), key=lambda k: pr[k])
    if pr[best] >= 0.55:
        return best, pr[best]
    dc = "1X" if pr["1X"] >= pr["X2"] else "X2"
    return dc, pr[dc]


def analyze_fixture(lg: str, f: dict, bank: float, save: bool = False) -> dict | None:
    h, a = f["home"], f["away"]
    bp = _fresh_bp(lg, h, a)
    try:
        an = service.analyze(lg, h, a, bp, bank, user_id=_uid(), consensus=f.get("consensus") or None,
                             kickoff=f.get("date"), save=save)
    except Exception as e:  # noqa: BLE001
        print("[telegram] análisis falló:", lg, h, a, e)
        return None
    pr = _probs(an)
    if len(pr) < 5:
        return None
    code, p = _main_pick(pr)
    names = an["display"]
    return {"league": lg, "league_name": config.LEAGUE_BY_KEY[lg]["name"], "home": h, "away": a,
            "hn": names[h], "an": names[a], "date": f.get("date"), "probs": pr, "bp": bp,
            "pick": code, "pick_p": p, "pick_name": service.market_name(code, names[h], names[a]),
            "verdict": an["verdict"], "analysis": an}


def upcoming(hours: int = MAX_HOURS, league: str | None = None) -> list[dict]:
    now = datetime.now(timezone.utc)
    limit = now + timedelta(hours=hours)
    keys = [league] if league else [lg["key"] for lg in config.LEAGUES]
    out = []
    with ThreadPoolExecutor(6) as ex:
        weeks = list(ex.map(service._week_cached, keys))
    for lg, wk in zip(keys, weeks):
        for f in wk:
            if f.get("live") or f.get("postponed") or not f.get("date"):
                continue
            try:
                d = pd.to_datetime(f["date"], utc=True).to_pydatetime()
            except (ValueError, TypeError):
                continue
            if now <= d <= limit:
                out.append((lg, f))
    return out


def candidates(hours: int = MAX_HOURS, league: str | None = None) -> list[dict]:
    bank = bankroll()
    fx = upcoming(hours, league)
    with ThreadPoolExecutor(6) as ex:
        res = list(ex.map(lambda t: analyze_fixture(t[0], t[1], bank), fx))
    return sorted([r for r in res if r], key=lambda r: r["date"] or "")


def min_odds(p: float, sharp: bool = False) -> float:
    thr = config.SHARP_MIN_EDGE if sharp else config.MIN_EDGE
    return round((1 + thr) / p, 2) if p > 0 else 0


NO_REF = ("ℹ️ Solo pronóstico: para esta liga no tenemos la cuota de Pinnacle para comparar, "
          "y nuestro modelo solo no basta para recomendarte apostar.")


def _why_bet(v: dict) -> str:
    """El porqué de una recomendación, con la referencia de Pinnacle."""
    ref = f" (cuota justa {v['fair_odds']})" if v.get("fair_odds") else ""
    return (f"Pinnacle, la casa más precisa del mundo, le da {c100(v['p_ours'])} de cada 100{ref}; "
            f"la cuota de BetPlay supone {c100(v['p_book'])}: BetPlay paga de más.")


def odd(x: float | None) -> str:
    return f"{x:.2f}" if x else "?"


def build_combo(cands: list[dict], n: int = 3, bank: float | None = None) -> dict | None:
    """Arma la combinada con las selecciones mas probables (una por partido).
    La probabilidad conjunta asume partidos independientes."""
    bank = bank or bankroll()
    legs = sorted((c for c in cands if c["pick_p"] >= 0.55), key=lambda c: -c["pick_p"])[:n]
    if len(legs) < 2:
        return None
    p = 1.0
    for c in legs:
        p *= c["pick_p"]
    odds = [c["bp"].get(c["pick"]) for c in legs]
    total = None
    if all(o and o > 1 for o in odds):
        total = 1.0
        for o in odds:
            total *= o
        total = round(total, 2)
    stake = betting.kelly_stake(p, total, bank, cap=COMBO_CAP) if total else 0
    if stake and bank >= 100_000:
        stake = max(1000.0, (stake // 1000) * 1000)
    return {"legs": legs, "p": p, "fair": round(1 / p, 2), "min_total": min_odds(p),
            "total": total, "edge": round(p * total - 1, 4) if total else None, "stake": stake}


# --------------------------------------------------------------- formatos

def fmt_candidate(c: dict) -> str:
    pr = c["probs"]
    line = (f"⚽ <b>{esc(c['hn'])} vs {esc(c['an'])}</b> · {local_time(c['date'])}\n"
            f"   {c100(pr['1'])} / {c100(pr['X'])} / {c100(pr['2'])} de cada 100 (local / empate / visita)\n")
    v = c["verdict"]
    if v.get("status") == "apostar":
        line += (f"   ✅ <b>Apuesta a {esc(v['name'])}</b> a {v['odds']} → {money(v['stake'])}\n"
                 f"   (Pinnacle le da {c100(v['p_ours'])} de 100; la cuota de BetPlay supone {c100(v['p_book'])})\n")
    elif v.get("status") == "no_apostar" and v.get("reason") == "sin_referencia":
        line += f"   ℹ️ Solo pronóstico. Lo más probable: {esc(c['pick_name'])}\n"
    elif v.get("status") == "no_apostar":
        line += f"   ⛔ Con las cuotas de BetPlay no hay ventaja. Lo más probable: {esc(c['pick_name'])}\n"
    else:
        line += (f"   👉 Lo más probable: <b>{esc(c['pick_name'])}</b> ({c100(c['pick_p'])} de 100). "
                 f"Vale la pena si BetPlay paga <b>{odd(min_odds(c['pick_p']))}</b> o más\n")
    return line


def fmt_today(cands: list[dict], hours: int) -> str:
    if not cands:
        return f"No encontré partidos en las próximas {hours} horas en las ligas que analizamos."
    by_lg: dict[str, list] = {}
    for c in cands:
        by_lg.setdefault(c["league_name"], []).append(c)
    parts = [f"<b>Partidos de las próximas {hours} horas</b>\n"]
    for lg, cs in by_lg.items():
        parts.append(f"\n🏆 <b>{esc(lg)}</b>\n" + "\n".join(fmt_candidate(c) for c in cs[:8]))
    vals = sum(c["verdict"].get("status") == "apostar" for c in cands)
    parts.append(f"\n{'✅ ' + str(vals) + ' con ventaja según las cuotas de BetPlay que trajo la extensión.' if vals else ''}"
                 "\n<i>Sin cuotas de BetPlay solo puedo decirte la cuota mínima. Abre BetPlay con la extensión "
                 "o mándame un pantallazo de las cuotas y te digo si vale la pena.</i>")
    return "\n".join(parts)


def fmt_combo(cb: dict | None, n: int) -> str:
    if not cb:
        return ("Hoy no hay suficientes partidos claros (55 de cada 100 o más) para armar una combinada. "
                "Mejor apuesta sencilla o espera.")
    lines = [f"<b>Combinada de {len(cb['legs'])} más probable</b>\n"]
    for i, c in enumerate(cb["legs"], 1):
        o = c["bp"].get(c["pick"])
        lines.append(f"{i}. {esc(c['hn'])} vs {esc(c['an'])} ({local_time(c['date'])})\n"
                     f"   → <b>{esc(c['pick_name'])}</b>: {c100(c['pick_p'])} de 100"
                     + (f" · BetPlay paga {o}" if o else f" · mínima {odd(min_odds(c['pick_p']))}"))
    lines.append(f"\n🎯 Las {len(cb['legs'])} juntas salen <b>{c100(cb['p'])} de cada 100</b> veces.")
    if cb["total"]:
        lines.append(f"BetPlay paga en total <b>{odd(cb['total'])}</b> (lo justo sería {odd(cb['fair'])}).")
        if cb["stake"]:
            lines.append(f"✅ Tiene ventaja. Apuesta máximo <b>{money(cb['stake'])}</b> "
                         f"(combinadas: tope 1% de tu presupuesto).")
        else:
            lines.append("⛔ A esa cuota no tiene ventaja: la casa cobra su margen en cada selección.")
    else:
        lines.append(f"Vale la pena solo si BetPlay paga <b>{odd(cb['min_total'])}</b> o más en total "
                     f"(lo justo: {odd(cb['fair'])}). Si paga menos, no conviene.")
    lines.append("\n<i>Cada selección suma el margen de la casa: una combinada pierde más seguido que "
                 "una sencilla. Apuesta solo lo que puedas perder.</i>")
    return "\n".join(lines)


def fmt_analysis(c: dict) -> str:
    an, pr, v = c["analysis"], c["probs"], c["verdict"]
    h, a = c["home"], c["away"]
    out = [f"<b>{esc(c['hn'])} vs {esc(c['an'])}</b>",
           f"{esc(c['league_name'])} · {local_time(c['date'])}" if c["date"] else esc(c["league_name"]), ""]
    if v.get("status") == "apostar":
        out += [f"✅ <b>Apuesta a {esc(v['name'])}</b> a {v['odds']} → <b>{money(v['stake'])}</b>",
                _why_bet(v)]
    elif v.get("status") == "no_apostar" and v.get("reason") == "sin_referencia":
        out += [f"👉 Lo más probable: <b>{esc(c['pick_name'])}</b> ({c100(c['pick_p'])} de 100).", NO_REF]
    elif v.get("status") == "no_apostar":
        cl = v["closest"]
        out += ["⛔ <b>Mejor no apostar</b>",
                f"Lo más cercano: {esc(cl['name'])} a {cl['odds']}. Pinnacle le da {c100(cl['p_ours'])} de 100 "
                f"y la cuota de BetPlay supone {c100(cl['p_book'])}: BetPlay paga poco. "
                f"Valdría la pena desde {odd(min_odds(cl['p_ours'], True))}."]
    else:
        out += [f"👉 Lo más probable: <b>{esc(c['pick_name'])}</b> ({c100(c['pick_p'])} de 100).",
                f"Vale la pena si BetPlay paga <b>{odd(min_odds(c['pick_p']))}</b> o más.",
                "Toca <b>✍️ Poner cuotas</b> y escríbelas, o mándame un pantallazo de BetPlay."]
    out += ["", "<b>Cómo lo vemos (de cada 100)</b>",
            f"Gana {esc(c['hn'])}: {c100(pr['1'])} · Empate: {c100(pr['X'])} · Gana {esc(c['an'])}: {c100(pr['2'])}"]
    mk = an["prediction"]["markets"]
    extra = []
    if mk.get("OVER_2.5") is not None:
        extra.append(f"Más de 2.5 goles: {c100(mk['OVER_2.5'])}")
    if mk.get("BTTS_SI") is not None:
        extra.append(f"Ambos marcan: {c100(mk['BTTS_SI'])}")
    if extra:
        out.append(" · ".join(extra))
    form = an.get("form", {})
    for team, name in ((h, c["hn"]), (a, c["an"])):
        fm = form.get(team) or {}
        seq = "".join({"G": "🟩", "E": "⬜", "P": "🟥"}.get(x, "") for x in fm.get("racha", ""))
        if seq:
            out.append(f"{esc(name)} últimos: {seq} ({fm.get('goles_favor', 0)} goles a favor, "
                       f"{fm.get('goles_contra', 0)} en contra)")
    if an.get("h2h"):
        out.append("Últimos entre ellos: " + ", ".join(
            f"{esc(an['display'].get(g.get('home'), g.get('home')))} {g.get('hg')}-{g.get('ag')}"
            for g in an["h2h"][:3]))
    out.append("\n<i>Ningún pronóstico es seguro. Revisa alineaciones y bajas antes de apostar.</i>")
    return "\n".join(out)


# ------------------------------------------------------------- registro

def _cupones() -> dict:
    return db.get_setting("tg_cupones" + ("" if _uid() is None else f":{_uid()}")) or {}


def _set_result(bet_id: int, status: str, profit: float | None = None) -> None:
    if profit is None:
        db.settle(bet_id, status, auto=True, any_user=True)
        return
    with db.conn() as c:
        c.execute("UPDATE bets SET status=?, profit=?, auto=1 WHERE id=?", (status, round(profit, 2), bet_id))


def _final_status(cp: dict) -> tuple[str | None, float | None]:
    est = (cp.get("estado") or "").lower()
    stake, pago = vision.num(cp.get("apuesta")), vision.num(cp.get("pago"))
    if est == "cobrada" and stake and pago is not None:
        return ("ganada" if pago >= stake else "perdida"), pago - stake
    if est == "ganada" and stake and pago:
        return "ganada", pago - stake
    if est in ("ganada", "perdida", "nula"):
        return est, None
    return None, None


def register_coupon(cp: dict) -> dict:
    """Guarda un cupon leido del pantallazo. Devuelve {"id", "nuevo", "estado", "texto"}."""
    sels = cp.get("selecciones") or []
    stake = vision.num(cp.get("apuesta"))
    odds = vision.num(cp.get("cuota_total"))
    if not odds and sels:
        o = 1.0
        for s in sels:
            o *= vision.num(s.get("cuota")) or 1
        odds = round(o, 2) if o > 1 else None
    if not stake or not odds or not sels:
        return {"error": "No pude leer la apuesta, la cuota o las selecciones de ese cupón."}
    legs = []
    for s in sels:
        leg = {"local": s.get("local"), "visitante": s.get("visitante"), "seleccion": s.get("seleccion"),
               "mercado": s.get("mercado"), "cuota": vision.num(s.get("cuota")),
               "estado": (s.get("estado") or "pendiente").lower()}
        try:
            fm = service._find_cached(leg["local"] or "", leg["visitante"] or "")
        except Exception:  # noqa: BLE001
            fm = None
        if fm:
            leg.update(league=fm["league"], home=fm["home"], away=fm["away"])
        legs.append(leg)
    clase = cp.get("clase") or ("Sencilla" if len(legs) == 1 else f"Combinada de {len(legs)}")
    match = f"{clase}: " + " · ".join(f"{l['local']} - {l['visitante']}" for l in legs)
    market = " · ".join(str(l.get("seleccion") or l.get("mercado") or "?") for l in legs)
    cid = str(cp.get("id") or "").strip() or None
    known = _cupones()
    bet_id = known.get(cid) if cid else None
    nuevo = False
    if bet_id and not any(b["id"] == bet_id for b in db.list_bets(_uid())):
        bet_id = None
    if not bet_id:
        bet_id = db.add_bet(match[:300], market[:300], odds, stake, None, None, market_code="CUPON",
                            user_id=_uid())
        nuevo = True
        if cid:
            known[cid] = bet_id
            db.set_setting("tg_cupones" + ("" if _uid() is None else f":{_uid()}"), known)
    db.set_setting(f"cupon:{bet_id}", {"legs": legs, "created": datetime.now(COL).isoformat()})
    status, profit = _final_status(cp)
    bet = next(b for b in db.list_bets(_uid()) if b["id"] == bet_id)
    if status and bet["status"] == "pendiente":
        _set_result(bet_id, status, profit)
    else:
        _watch(bet_id)
    return {"id": bet_id, "nuevo": nuevo, "estado": status or "pendiente", "clase": clase,
            "odds": odds, "stake": stake, "legs": legs}


def _watch(bet_id: int) -> None:
    w = set(db.get_setting("tg_watch") or [])
    w.add(bet_id)
    db.set_setting("tg_watch", sorted(w))


def _leg_score(leg: dict, created: datetime) -> tuple[int, int] | None:
    """Marcador oficial (ESPN) de una seleccion, o None si aun no hay."""
    lg = config.LEAGUE_BY_KEY.get(leg.get("league") or "")
    if not lg or not lg.get("espn"):
        return None
    from app.data import espn
    start = created.date() - timedelta(days=1)
    end = min(date.today(), created.date() + timedelta(days=10))
    rows = espn._range(lg["espn"], start, end, workers=4)
    back = {m["name"]: t for t, m in service.crests(leg["league"]).items()}
    for r in rows:
        if not r.get("completed") or r.get("hg") in (None, "") or r.get("ag") in (None, ""):
            continue
        if any(w in (r.get("detail") or "").lower() for w in ("penal", "extra")):
            return None  # se define a mano (el mercado suele ser a 90 minutos)
        if back.get(r["home"], r["home"]) == leg["home"] and back.get(r["away"], r["away"]) == leg["away"]:
            return int(r["hg"]), int(r["ag"])
    return None


def settle_coupons() -> int:
    """Liquida los cupones pendientes cuyas selecciones ya terminaron."""
    n = 0
    for b in db.all_bets():
        if b["status"] != "pendiente" or b.get("market_code") != "CUPON":
            continue
        info = db.get_setting(f"cupon:{b['id']}") or {}
        legs = info.get("legs") or []
        created = pd.to_datetime(info.get("created") or b["created_at"]).to_pydatetime()
        changed, states = False, []
        for leg in legs:
            if leg.get("estado") in ("pendiente", "en_vivo", None) and leg.get("mercado") and leg.get("home"):
                try:
                    sc = _leg_score(leg, created)
                except Exception:  # noqa: BLE001
                    sc = None
                if sc:
                    won = results.outcome_won(leg["mercado"], *sc)
                    if won is not None:
                        leg["estado"] = "ganada" if won else "perdida"
                        leg["marcador"] = f"{sc[0]}-{sc[1]}"
                        changed = True
            states.append(leg.get("estado"))
        if changed:
            db.set_setting(f"cupon:{b['id']}", {**info, "legs": legs})
        if "perdida" in states:
            _set_result(b["id"], "perdida")
            n += 1
        elif states and all(s == "ganada" for s in states):
            _set_result(b["id"], "ganada")
            n += 1
    return n


# ------------------------------------------------------------- avisos

def _owner():
    return CHAT_ID or db.get_setting("tg_owner")


def _why_line(b: dict) -> str:
    """Por qué se ganó o se perdió (revisión con las estadísticas reales del partido)."""
    if not b.get("prediction_id"):
        return ""
    try:
        from app import review
        r = review.get(int(b["prediction_id"]), b.get("user_id"))
    except Exception:  # noqa: BLE001 - la revisión es opcional
        return ""
    why = (r.get("reasons") or [""])[0]
    return f"\n   💡 <b>{esc(r['title'])}</b>" + (f"\n   {esc(why)}" if why else "")


def _chat_for(user_id: str | None):
    """Chat de Telegram dueño de una apuesta (None = dueño del bot; web = sin chat)."""
    if user_id is None:
        return _owner()
    if str(user_id).startswith("tg:"):
        return str(user_id)[3:]
    return None


def notify_settled() -> None:
    watch = set(db.get_setting("tg_watch") or [])
    by_chat: dict[str, tuple[str | None, list[str]]] = {}
    for b in db.all_bets():
        chat = _chat_for(b.get("user_id"))
        if not chat:
            continue
        msgs = by_chat.setdefault(str(chat), (b.get("user_id"), []))[1]
        if b["status"] == "pendiente":
            watch.add(b["id"])
        elif b["id"] in watch:
            watch.discard(b["id"])
            icon = {"ganada": "🟢 Ganaste", "perdida": "🔴 Perdiste", "nula": "↩️ Anulada"}.get(b["status"], b["status"])
            legs = (db.get_setting(f"cupon:{b['id']}") or {}).get("legs") or []
            det = "".join(f"\n   {'✅' if l.get('estado') == 'ganada' else '❌' if l.get('estado') == 'perdida' else '•'} "
                          f"{esc(l.get('local'))} - {esc(l.get('visitante'))} {esc(l.get('marcador', ''))}" for l in legs)
            msgs.append(f"{icon}: {esc(b['match'])}\n   {esc(b['market'])} @ {b['odds']} · "
                        f"apostaste {money(b['stake'])} → {'+' if b['profit'] >= 0 else ''}{money(b['profit'])}{det}"
                        + _why_line(b))
    db.set_setting("tg_watch", sorted(watch))
    for chat, (uid, msgs) in by_chat.items():
        if msgs:
            st = db.stats(uid)
            send(chat, "<b>Resultados de tus apuestas</b>\n\n" + "\n\n".join(msgs) +
                 f"\n\nEste mes: {'+' if st['month_profit'] >= 0 else ''}{money(st['month_profit'])}")


def background_loop(run_results: bool) -> None:
    while True:
        try:
            if run_results:
                results.settle_pending()
            settle_coupons()
            notify_settled()
        except Exception as e:  # noqa: BLE001
            print("[telegram] revisión de resultados falló:", e)
        time.sleep(600)


# ------------------------------------------------------------- comandos

HELP = """<b>PitchAlpha · bot</b>
Te digo a quién apostar y cuánto, con el porqué. Tú apuestas en BetPlay a mano.

Usa los botones de abajo: 📅 Hoy · 📆 Mañana · 🗓 Semana → eliges la liga → eliges el partido.

/hoy, /manana, /semana — partidos por día
/partido Nacional vs Millonarios — análisis de un partido
   (agrega las cuotas 1 X 2: <code>/partido Pasto vs Junior 2.90 3.00 2.45</code>)
/combinada 3 — la doble o triple más probable y si vale la pena
/pendientes — tus apuestas abiertas (marcar ganada/perdida)
/resumen — cuánto has ganado o perdido
/presupuesto 500000 — tu presupuesto para calcular montos

📸 Mándame un <b>pantallazo de BetPlay</b>:
 • de "Mis apuestas" o tu cupón → lo registro y te aviso al terminar
 • de una lista de partidos con cuotas → te digo cuáles valen la pena

🌐 App web y celular: se abre con el botón "App" junto al chat o en {url}
   (en el celular: menú del navegador → "Instalar aplicación").

<i>Ningún sistema gana siempre. Apuesta solo lo que puedas perder. +18.</i>"""


def parse_match(text: str) -> tuple[str, str, list[float]] | None:
    text = text.strip()
    nums = re.findall(r"(?<![\w.])(\d+[.,]\d+)(?![\w.])", text)
    odds = [float(n.replace(",", ".")) for n in nums[-3:]] if len(nums) >= 3 else []
    if odds:
        text = re.sub(r"(?<![\w.])(\d+[.,]\d+)(?![\w.])", "", text)
    parts = re.split(r"\s+(?:vs\.?|v|contra|-|–|x)\s+", text, maxsplit=1, flags=re.I)
    if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
        return None
    return parts[0].strip(), parts[1].strip(), odds


def cmd_partido(chat, arg: str) -> None:
    pm = parse_match(arg)
    if not pm:
        send(chat, "Escríbelo así: <code>/partido Nacional vs Millonarios</code>")
        return
    home, away, typed = pm
    _typing(chat)
    try:
        fm = service.find_match(home, away)
    except ValueError:
        send(chat, f"No encontré <b>{esc(home)} vs {esc(away)}</b> en las ligas que analizamos "
                   "(Colombia, 8 ligas europeas, Argentina, Brasil, México y MLS).")
        return
    lg, h, a = fm["league"], fm["home"], fm["away"]
    if typed:
        db.save_bp_odds(lg, h, a, dict(zip(("1", "X", "2"), typed)))
    show_match(chat, lg, h, a)


def show_match(chat, lg: str, h: str, a: str, back: str | None = None) -> None:
    """Análisis de un partido con escudo y botones (explicar, ya aposté, poner cuotas, volver)."""
    _typing(chat)
    f = next((x for x in service._week_cached(lg) if x["home"] == h and x["away"] == a), None) or {"home": h, "away": a}
    c = analyze_fixture(lg, {**f, "date": f.get("date") if not f.get("postponed") else None}, bankroll(), save=True)
    if not c:
        send(chat, "No pude analizar ese partido ahora. Intenta en un momento.")
        return
    ref = {"lg": lg, "f": {k: f.get(k) for k in ("home", "away", "date", "consensus")}}
    buttons = [[{"text": "🧠 Explicar con IA", "callback_data": "ia:" + _put(ref)},
                {"text": "✍️ Poner cuotas", "callback_data": "odds:" + _put(ref)}]]
    v = c["verdict"]
    if v.get("status") == "apostar":
        buttons.append([{"text": f"✅ Ya aposté {money(v['stake'])}", "callback_data": "bet:" + _put({
            "match": f"{c['hn']} vs {c['an']}", "market": v["name"], "odds": v["odds"], "stake": v["stake"],
            "p": v["p_ours"], "edge": v.get("edge"), "code": v["market"],
            "pid": c["analysis"].get("prediction_id")})}])
    if back:
        buttons.append([{"text": "⬅️ Volver a los partidos", "callback_data": back}])
    try:
        send_card(chat, lg, c)
    except Exception as e:  # noqa: BLE001 - la tarjeta es opcional
        print("[telegram] tarjeta falló:", e)
    send(chat, fmt_analysis(c), buttons)


def _logo_bytes(meta: dict) -> bytes | None:
    from app.data import espn
    path = (meta or {}).get("logo") or (meta or {}).get("logo_dark")
    if not path:
        return None
    kind, variant, img = path.removeprefix("/img/").removesuffix(".png").split("/")
    return espn.image(kind, variant, img)


def send_card(chat, lg: str, c: dict) -> None:
    """Foto del partido: escudo de cada equipo, fecha y probabilidades."""
    from app import card
    cr = service.crests(lg)
    mh, ma = cr.get(c["home"]) or {}, cr.get(c["away"]) or {}
    v = c["verdict"]
    if v.get("status") == "apostar":
        line = f"Apuesta a {v['name']} a {v['odds']} · {money(v['stake'])}"
    else:
        line = f"Lo más probable: {c['pick_name']} ({c100(c['pick_p'])} de 100)"
    when = local_time(c.get("date")) or "Fecha por confirmar"
    png = card.render(mh.get("short") or c["hn"], ma.get("short") or c["an"], _logo_bytes(mh), _logo_bytes(ma),
                      c["league_name"], when.capitalize(), c["probs"], mh.get("color"), ma.get("color"), line)
    send_photo(chat, png)


def cmd_hoy(chat, arg: str = "") -> None:
    menu_day(chat, "hoy")


def cmd_manana(chat, arg: str = "") -> None:
    menu_day(chat, "man")


def cmd_semana(chat, arg: str = "") -> None:
    menu_day(chat, "sem")


def cmd_combinada(chat, arg: str) -> None:
    n = int(arg) if arg.strip().isdigit() else 3
    n = max(2, min(n, 4))
    send(chat, "🔎 Armando la combinada…")
    cb = build_combo(candidates(MAX_HOURS), n)
    buttons = None
    if cb and cb["stake"]:
        buttons = [[{"text": f"✅ Ya aposté {money(cb['stake'])}", "callback_data": "combo:" + _put({"cb": {
            "total": cb["total"], "stake": cb["stake"],
            "legs": [{k: c[k] for k in ("hn", "an", "pick", "pick_name", "bp")} for c in cb["legs"]]}})}]]
    send(chat, fmt_combo(cb, n), buttons)


def cmd_pendientes(chat, _arg: str = "") -> None:
    pend = [b for b in db.list_bets(_uid()) if b["status"] == "pendiente"]
    if not pend:
        send(chat, "No tienes apuestas abiertas.")
        return
    send(chat, f"<b>Tienes {len(pend)} apuesta(s) abierta(s)</b>. Se liquidan solas al terminar el partido "
               "cuando el partido es de una liga que analizamos; si no, márcalas tú.")
    for b in pend[:15]:
        send(chat, f"• {esc(b['match'])}\n  {esc(b['market'])} @ {b['odds']} · {money(b['stake'])}",
             [[{"text": "🟢 Gané", "callback_data": f"set:{b['id']}:ganada"},
               {"text": "🔴 Perdí", "callback_data": f"set:{b['id']}:perdida"},
               {"text": "↩️ Nula", "callback_data": f"set:{b['id']}:nula"},
               {"text": "🗑", "callback_data": f"del:{b['id']}"}]])


def cmd_resumen(chat, _arg: str = "") -> None:
    s = db.stats(_uid())
    if not s["total"]:
        send(chat, "Todavía no tienes apuestas registradas. Mándame un pantallazo de tu cupón para empezar.")
        return
    sign = lambda x: ("+" if x >= 0 else "") + money(x)  # noqa: E731
    send(chat, f"<b>Tu resumen</b>\n"
               f"Apuestas: {s['total']} ({s['pending']} abiertas)\n"
               f"Terminadas: {s['settled']} · ganadas {s['won']}\n"
               f"Apostado: {money(s['staked'])}\n"
               f"Resultado: <b>{sign(s['profit'])}</b> (ROI {s['roi'] * 100:.1f}%)\n"
               f"Este mes: {sign(s['month_profit'])} en {s['month_settled']} apuestas\n"
               f"Presupuesto: {money(bankroll())}\n\n"
               "<i>Un buen mes no prueba nada; mira el resultado de muchas apuestas.</i>")


def cmd_presupuesto(chat, arg: str) -> None:
    v = vision.num(arg)
    if not v or v < 10000:
        send(chat, f"Tu presupuesto es {money(bankroll())}. Para cambiarlo: <code>/presupuesto 500000</code>")
        return
    db.set_setting(_bank_key(), v)
    send(chat, f"Listo: presupuesto {money(v)}. Una apuesta sencilla nunca pasará de {money(v * config.MAX_STAKE_PCT)} "
               f"y una combinada de {money(v * COMBO_CAP)}.")


def handle_photo(chat, msg: dict) -> None:
    _typing(chat)
    photo = max(msg["photo"], key=lambda p: p.get("file_size", 0))
    img = _download_photo(photo["file_id"])
    if not img:
        send(chat, "No pude descargar la imagen. Intenta de nuevo.")
        return
    ok, key, why = _ai_key("vision")
    if not ok:
        send(chat, why)
        return
    data = vision.read_screenshot(img, api_key=key)
    if data.get("error"):
        send(chat, esc(data["error"]))
        return
    if data.get("tipo") == "cupon":
        out = []
        for cp in data.get("cupones") or []:
            r = register_coupon(cp)
            if r.get("error"):
                out.append("⚠️ " + esc(r["error"]))
                continue
            legs = "\n".join(f"   • {esc(l['local'])} - {esc(l['visitante'])}: {esc(l.get('seleccion'))}"
                             + (f" @ {l['cuota']}" if l.get("cuota") else "")
                             + ("" if l.get("home") else " <i>(liga sin seguimiento: márcala tú)</i>")
                             for l in r["legs"])
            est = {"pendiente": "abierta, te aviso al terminar", "ganada": "🟢 ganada",
                   "perdida": "🔴 perdida", "nula": "anulada"}.get(r["estado"], r["estado"])
            out.append(f"{'📝 Registré' if r['nuevo'] else '🔄 Actualicé'} tu <b>{esc(r['clase'])}</b> "
                       f"de {money(r['stake'])} a cuota {r['odds']} ({est}):\n{legs}")
        send(chat, "\n\n".join(out) or "No encontré cupones en la imagen.")
        if any("Registré" in o or "Actualicé" in o for o in out):
            cmd_resumen(chat)
    elif data.get("tipo") == "cuotas":
        lines = []
        bank = bankroll()
        for p in (data.get("partidos") or [])[:12]:
            odds = {k: vision.num(v) for k, v in (p.get("cuotas") or {}).items()}
            odds = {k: v for k, v in odds.items() if v and v > 1}
            try:
                q = service.quick(p.get("local") or "", p.get("visitante") or "", odds, save=False, bankroll=bank)
            except Exception:  # noqa: BLE001
                q = {"ok": False}
            name = f"<b>{esc(p.get('local'))} vs {esc(p.get('visitante'))}</b>"
            if not q.get("ok"):
                lines.append(f"• {name}: no analizamos esa liga todavía.")
                continue
            v, pr = q["verdict"], q["probs"]
            probs = f"{c100(pr['1'])}/{c100(pr['X'])}/{c100(pr['2'])} de 100"
            if v["status"] == "apostar":
                lines.append(f"✅ {name}: apuesta a <b>{esc(v['name'])}</b> a {v['odds']} → {money(v['stake'])} "
                             f"(Pinnacle le da {c100(v['p_ours'])}, la cuota supone {c100(v['p_book'])}) · {probs}")
            elif v["status"] == "no_apostar" and v.get("reason") == "sin_referencia":
                lines.append(f"ℹ️ {name}: solo pronóstico. {esc(q['pick']['title'])} · {probs}")
            elif v["status"] == "no_apostar":
                lines.append(f"⛔ {name}: no hay ventaja. {esc(q['pick']['title'])} · {probs}")
            else:
                lines.append(f"• {name}: {esc(q['pick']['title'])} · {probs}")
        send(chat, "<b>Lo que leí de tu pantallazo</b>\n\n" + ("\n\n".join(lines) or "No encontré partidos.") +
             "\n\n<i>Revisa que las cuotas coincidan con BetPlay antes de apostar.</i>")
    else:
        send(chat, "No reconocí esa imagen. Mándame un pantallazo de BetPlay: tu cupón, \"Mis apuestas\" "
                   "o una lista de partidos con cuotas.")


def handle_callback(cq: dict) -> None:
    chat = cq["message"]["chat"]["id"]
    data = cq.get("data") or ""
    _api("answerCallbackQuery", callback_query_id=cq["id"])
    kind, _, rest = data.partition(":")
    msg_id = cq["message"].get("message_id")
    if kind == "d":
        return menu_day(chat, rest, msg_id)
    if kind == "l":
        day, idx = rest.split(":")
        return menu_league(chat, day, int(idx), msg_id)
    if kind == "m":
        day, idx, n = rest.split(":")
        return open_match(chat, day, int(idx), int(n))
    if kind == "cb":
        return cmd_combinada(chat, rest)
    if kind == "acc":
        return handle_access(chat, rest)
    if kind == "rev":
        return revoke_user(chat, rest)
    if kind in ("set", "del") and not any(b["id"] == int(rest.split(":")[0]) for b in db.list_bets(_uid())):
        send(chat, "Esa apuesta no es tuya o ya no existe.")
        return
    if kind == "set":
        bid, status = rest.split(":")
        try:
            _set_result(int(bid), status)
            send(chat, f"Listo, marcada como {status}.")
            notify_settled()
        except KeyError:
            send(chat, "Esa apuesta ya no existe.")
        return
    if kind == "del":
        db.delete(int(rest), _uid())
        send(chat, "Apuesta borrada.")
        return
    ctx = _get(rest)
    if not ctx:
        send(chat, "Ese botón ya expiró. Vuelve a pedir el análisis.")
        return
    if kind == "odds":
        return ask_odds(chat, ctx)
    if kind == "ia":
        _typing(chat)
        c = analyze_fixture(ctx["lg"], ctx["f"], bankroll())
        if not c:
            send(chat, "No pude analizar ese partido ahora. Intenta en un momento.")
            return
        ok, key, why = _ai_key("explain")
        if not ok:
            send(chat, why)
            return
        ex = service.explain(c["analysis"], api_key=key)
        if ex.get("error"):
            send(chat, esc(ex["error"]))
            return
        txt = [f"<b>{esc(ex.get('titular', ''))}</b>", esc(ex.get("resumen", ""))]
        if ex.get("claves"):
            txt.append("\n<b>Claves</b>\n" + "\n".join(f"• {esc(k)}" for k in ex["claves"]))
        if ex.get("revisar"):
            txt.append("\n<b>Revisa antes de apostar</b>\n" + "\n".join(f"• {esc(k)}" for k in ex["revisar"]))
        if ex.get("confianza"):
            txt.append(f"\nConfianza: {esc(ex['confianza'])}")
        send(chat, "\n".join(txt))
    elif kind == "bet":
        bid = db.add_bet(ctx["match"], ctx["market"], ctx["odds"], ctx["stake"], ctx["p"], ctx["edge"],
                         ctx["code"], ctx["pid"], user_id=_uid())
        _watch(bid)
        send(chat, f"📝 Registrada: {esc(ctx['market'])} @ {ctx['odds']} por {money(ctx['stake'])}. "
                   "Te aviso cuando termine.")
    elif kind == "combo":
        cb = ctx["cb"]
        cp = {"clase": f"Combinada de {len(cb['legs'])}", "cuota_total": cb["total"], "apuesta": cb["stake"],
              "selecciones": [{"local": c["hn"], "visitante": c["an"], "seleccion": c["pick_name"],
                               "mercado": c["pick"], "cuota": c["bp"].get(c["pick"])} for c in cb["legs"]]}
        r = register_coupon(cp)
        send(chat, "📝 Combinada registrada. Te aviso cuando terminen los partidos." if not r.get("error")
             else esc(r["error"]))


# ------------------------------------------------------- menú interactivo

FLAGS = {"es:col.1": "🇨🇴", "fd:E0": "🏴󠁧󠁢󠁥󠁮󠁧󠁿", "fd:E1": "🏴󠁧󠁢󠁥󠁮󠁧󠁿", "fd:SP1": "🇪🇸", "fd:I1": "🇮🇹",
         "fd:D1": "🇩🇪", "fd:F1": "🇫🇷", "fd:N1": "🇳🇱", "fd:P1": "🇵🇹", "fx:ARG": "🇦🇷", "fx:BRA": "🇧🇷",
         "fx:MEX": "🇲🇽", "fx:USA": "🇺🇸"}
DAYS = {"hoy": "📅 Hoy", "man": "📆 Mañana", "sem": "🗓 Esta semana"}
KEYBOARD = [["📅 Hoy", "📆 Mañana", "🗓 Semana"],
            ["🧮 Combinada", "📝 Pendientes", "📊 Resumen"],
            ["💰 Presupuesto", "❓ Ayuda"]]


def _window(day: str) -> tuple[datetime, datetime]:
    now = datetime.now(COL)
    start_today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if day == "man":
        return start_today + timedelta(days=1), start_today + timedelta(days=2)
    if day == "sem":
        return now - timedelta(hours=3), now + timedelta(days=7)
    return now - timedelta(hours=3), start_today + timedelta(days=1)  # hoy (incluye en vivo)


def fixtures_for(day: str) -> dict[int, list[dict]]:
    """Partidos por liga (índice en config.LEAGUES) en la ventana del día elegido."""
    lo, hi = _window(day)
    keys = [lg["key"] for lg in config.LEAGUES]
    with ThreadPoolExecutor(6) as ex:
        weeks = list(ex.map(service._week_cached, keys))
    out: dict[int, list[dict]] = {}
    for i, wk in enumerate(weeks):
        rows = []
        for f in wk:
            if f.get("postponed") or not f.get("date"):
                continue
            try:
                d = pd.to_datetime(f["date"], utc=True).to_pydatetime().astimezone(COL)
            except (ValueError, TypeError):
                continue
            if f.get("live") or lo <= d < hi:
                rows.append({**f, "_d": d})
        if rows:
            out[i] = sorted(rows, key=lambda r: (not r.get("live"), r["_d"]))
    return out


def _day_nav(current: str) -> list[dict]:
    return [{"text": label, "callback_data": f"d:{k}"} for k, label in DAYS.items() if k != current]


def _short(lg: str, team: str) -> str:
    try:
        meta = service.crests(lg).get(team) or {}
        return meta.get("short") or meta.get("name") or team
    except Exception:  # noqa: BLE001
        return team


def menu_day(chat, day: str = "hoy", msg_id=None) -> None:
    """Paso 1: ligas con partidos ese día."""
    if msg_id is None and not service._week_cache:
        send(chat, "🔎 Buscando los partidos… (si el servidor estaba dormido, tarda unos segundos)")
    fx = fixtures_for(day)
    title = {"hoy": "hoy", "man": "mañana", "sem": "esta semana"}[day]
    if not fx:
        text = (f"No hay partidos <b>{title}</b> en las ligas que analizamos. 😴\n"
                "Mira otro día:")
        buttons = [_day_nav(day), app_button()]
    else:
        n = sum(len(v) for v in fx.values())
        live = sum(1 for v in fx.values() for f in v if f.get("live"))
        text = (f"{DAYS[day]} · <b>{n} partido{'s' if n != 1 else ''}</b>"
                + (f" · 🔴 {live} en vivo" if live else "") + "\n¿En qué liga quieres apostar?")
        buttons = [[{"text": f"{FLAGS.get(config.LEAGUES[i]['key'], '⚽')} {config.LEAGUES[i]['name'].split(' · ')[-1]} · {len(v)}",
                     "callback_data": f"l:{day}:{i}"}] for i, v in fx.items()]
        buttons.append(_day_nav(day))
        buttons.append([{"text": "🧮 Combinada del día", "callback_data": "cb:3"}])
    buttons.append(app_button())
    edit(chat, msg_id, text, buttons) if msg_id else send(chat, text, buttons)


def menu_league(chat, day: str, idx: int, msg_id=None) -> None:
    """Paso 2: partidos de esa liga ese día."""
    lg = config.LEAGUES[idx]
    rows = fixtures_for(day).get(idx, [])
    if not rows:
        return menu_day(chat, day, msg_id)
    buttons = []
    for n, f in enumerate(rows[:20]):
        h, a = _short(lg["key"], f["home"]), _short(lg["key"], f["away"])
        if f.get("live"):
            label = f"🔴 {f.get('clock') or 'En vivo'} · {h} {f.get('hg', 0)}-{f.get('ag', 0)} {a}"
        else:
            when = f["_d"].strftime("%I:%M %p").lstrip("0").lower()
            if day == "sem":
                when = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"][f["_d"].weekday()] + " " + when
            label = f"🕒 {when} · {h} vs {a}"
        buttons.append([{"text": label[:60], "callback_data": f"m:{day}:{idx}:{n}"}])
    buttons.append([{"text": "⬅️ Ligas", "callback_data": f"d:{day}"}] + _day_nav(day)[:1])
    text = (f"{FLAGS.get(lg['key'], '⚽')} <b>{esc(lg['name'])}</b> · {DAYS[day].split(' ', 1)[1].lower()}\n"
            "Elige el partido y te digo a quién apostar y cuánto:")
    edit(chat, msg_id, text, buttons) if msg_id else send(chat, text, buttons)


def open_match(chat, day: str, idx: int, n: int) -> None:
    rows = fixtures_for(day).get(idx, [])
    if n >= len(rows):
        send(chat, "Ese partido ya no está en la lista. Vuelve a elegir.")
        return menu_day(chat, day)
    f = rows[n]
    show_match(chat, config.LEAGUES[idx]["key"], f["home"], f["away"], back=f"l:{day}:{idx}")


def welcome(chat) -> None:
    send(chat, "⚽ <b>PitchAlpha</b>\nTe digo a quién apostar y cuánto, con el porqué. Tú apuestas en BetPlay "
               "a mano.\n\n📸 También puedes mandarme un <b>pantallazo</b> de BetPlay (tu cupón o las cuotas).\n"
               f"🌐 La app en la web y el celular: {app_link()}\n"
               "<i>+18 · Apuesta solo lo que puedas perder.</i>", keyboard=KEYBOARD)
    menu_day(chat, "hoy")


def ask_odds(chat, ref: dict) -> None:
    db.set_setting(f"tg_wait:{chat}", ref)
    f = ref["f"]
    send(chat, f"✍️ Escríbeme las cuotas de BetPlay para <b>{esc(_short(ref['lg'], f['home']))} vs "
               f"{esc(_short(ref['lg'], f['away']))}</b> en este orden: local, empate, visitante.\n"
               "Ejemplo: <code>2.10 3.20 3.40</code>")


def take_odds(chat, text: str) -> bool:
    """Si el bot estaba esperando cuotas y el texto trae 3 números, las usa. Devuelve True si las tomó."""
    ref = db.get_setting(f"tg_wait:{chat}")
    if not ref:
        return False
    nums = [vision.num(x) for x in re.findall(r"\d+[.,]\d+", text)]
    nums = [x for x in nums if x and x > 1]
    if len(nums) < 3:
        return False
    db.set_setting(f"tg_wait:{chat}", None)
    f = ref["f"]
    db.save_bp_odds(ref["lg"], f["home"], f["away"], dict(zip(("1", "X", "2"), nums[:3])))
    show_match(chat, ref["lg"], f["home"], f["away"])
    return True


KEY_ACTIONS = {"📅 hoy": ("day", "hoy"), "📆 mañana": ("day", "man"), "🗓 semana": ("day", "sem"),
               "🧮 combinada": ("cmd", "combinada"), "📝 pendientes": ("cmd", "pendientes"),
               "📊 resumen": ("cmd", "resumen"), "💰 presupuesto": ("cmd", "presupuesto"),
               "❓ ayuda": ("help", None), "hoy": ("day", "hoy"), "mañana": ("day", "man"),
               "manana": ("day", "man"), "semana": ("day", "sem")}


COMMANDS = {"hoy": cmd_hoy, "manana": cmd_manana, "semana": cmd_semana, "partido": cmd_partido, "combinada": cmd_combinada, "pendientes": cmd_pendientes,
            "resumen": cmd_resumen, "presupuesto": cmd_presupuesto}


def _users() -> dict:
    return db.get_setting("tg_users") or {}


def _save_users(u: dict) -> None:
    db.set_setting("tg_users", u)


def _ai_key(kind: str) -> tuple[bool, str | None, str]:
    """El dueño usa la clave del servidor sin límite; las personas aceptadas tienen cupo diario."""
    if _uid() is None:
        return True, None, ""
    from fastapi import HTTPException

    from app import quota
    from app.auth import User
    try:
        return True, quota.key_for(User(id=_uid()), kind), ""
    except HTTPException as e:
        d = e.detail if isinstance(e.detail, dict) else {"message": str(e.detail)}
        return False, None, "⏳ " + esc(d.get("message", "Llegaste al límite de hoy.")) + \
            f"\nPuedes pegar tu propia clave gratis en la app: {app_link()} (menú de tu cuenta → Tu IA)."


def _authorized(chat_id, text: str, who: dict | None = None) -> bool:
    """Dueño o persona aceptada. Si es alguien nuevo, le pide acceso al dueño."""
    owner = _owner()
    if not owner:
        if text.startswith("/start"):  # el primero que escribe /start queda como dueño
            db.set_setting("tg_owner", str(chat_id))
            return True
        return False
    if str(chat_id) == str(owner):
        _current.set(None)
        return True
    u = _users().get(str(chat_id))
    if u and u.get("status") == "ok":
        _current.set(f"tg:{chat_id}")
        return True
    request_access(chat_id, who or {}, u)
    return False


def request_access(chat_id, who: dict, prev: dict | None) -> None:
    name = " ".join(x for x in (who.get("first_name"), who.get("last_name")) if x) or "Alguien"
    user = who.get("username")
    if prev and prev.get("status") == "no":
        send(chat_id, "El dueño de este bot no aprobó tu acceso. 🙏")
        return
    if prev and prev.get("status") == "pendiente":
        send(chat_id, "⏳ Tu solicitud ya está con el dueño. Te aviso apenas la apruebe.")
        return
    u = _users()
    u[str(chat_id)] = {"name": name, "username": user, "status": "pendiente",
                       "since": datetime.now(COL).isoformat(timespec="minutes")}
    _save_users(u)
    send(chat_id, f"👋 Hola {esc(name)}. Este bot es privado: le pedí acceso al dueño y te aviso apenas lo apruebe.\n"
                  "<i>Es solo para mayores de 18. Apuesta solo lo que puedas perder.</i>")
    send(_owner(), f"🔔 <b>{esc(name)}</b>" + (f" (@{esc(user)})" if user else "") +
         " quiere usar tu bot.\nTendrá su propio presupuesto y apuestas, y un cupo diario de IA.",
         [[{"text": "✅ Aceptar", "callback_data": f"acc:{chat_id}:ok"},
           {"text": "❌ Rechazar", "callback_data": f"acc:{chat_id}:no"}]])


def handle_access(owner_chat, rest: str) -> None:
    if _uid() is not None:
        return
    target, decision = rest.split(":")
    u = _users()
    info = u.get(target)
    if not info:
        send(owner_chat, "Esa solicitud ya no existe.")
        return
    info["status"] = "ok" if decision == "ok" else "no"
    _save_users(u)
    if decision == "ok":
        send(owner_chat, f"✅ Listo, {esc(info['name'])} ya puede usar el bot. Lo quitas cuando quieras con /usuarios.")
        token = _current.set(f"tg:{target}")
        try:
            send(target, "🎉 ¡El dueño aprobó tu acceso!", keyboard=KEYBOARD)
            welcome(target)
        finally:
            _current.reset(token)
    else:
        send(owner_chat, f"Rechazaste a {esc(info['name'])}.")
        send(target, "El dueño de este bot no aprobó tu acceso. 🙏")


def cmd_usuarios(chat, _arg: str = "") -> None:
    if _uid() is not None:
        send(chat, "Solo el dueño del bot puede ver esto.")
        return
    u = {k: v for k, v in _users().items() if v.get("status") in ("ok", "pendiente")}
    if not u:
        send(chat, "Nadie más usa tu bot todavía. Comparte el enlace del bot: cuando alguien le escriba, "
                   "te llega la solicitud para aceptarlo.")
        return
    for cid, info in u.items():
        label = "✅ con acceso" if info["status"] == "ok" else "⏳ pendiente"
        btns = [[{"text": "🚫 Quitar acceso", "callback_data": f"rev:{cid}"}]] if info["status"] == "ok" else \
            [[{"text": "✅ Aceptar", "callback_data": f"acc:{cid}:ok"}, {"text": "❌ Rechazar", "callback_data": f"acc:{cid}:no"}]]
        send(chat, f"👤 <b>{esc(info['name'])}</b>" + (f" (@{esc(info['username'])})" if info.get("username") else "")
             + f" · {label}", btns)


COMMANDS["usuarios"] = cmd_usuarios


def revoke_user(owner_chat, target: str) -> None:
    if _uid() is not None:
        return
    u = _users()
    if target in u:
        u[target]["status"] = "no"
        _save_users(u)
        send(owner_chat, f"🚫 Quitaste el acceso a {esc(u[target]['name'])}.")
        send(target, "El dueño de este bot quitó tu acceso.")


def handle_update(upd: dict) -> None:
    try:
        if "callback_query" in upd:
            cq = upd["callback_query"]
            if _authorized(cq["message"]["chat"]["id"], "", cq.get("from")):
                handle_callback(cq)
            else:
                _api("answerCallbackQuery", callback_query_id=cq["id"])
            return
        msg = upd.get("message") or {}
        chat = (msg.get("chat") or {}).get("id")
        if not chat:
            return
        text = (msg.get("text") or msg.get("caption") or "").strip()
        if not _authorized(chat, text, msg.get("from")):
            return
        if msg.get("photo"):
            handle_photo(chat, msg)
            return
        if text.startswith("/"):
            cmd, _, arg = text[1:].partition(" ")
            cmd = cmd.split("@")[0].lower()
            if cmd == "start":
                welcome(chat)
            elif cmd in ("ayuda", "help"):
                send(chat, HELP.replace('{url}', app_link()), keyboard=KEYBOARD)
            elif cmd in COMMANDS:
                COMMANDS[cmd](chat, arg)
            else:
                send(chat, "No conozco ese comando. Escribe /ayuda")
        elif text.lower() in KEY_ACTIONS:
            kind, val = KEY_ACTIONS[text.lower()]
            if kind == "day":
                menu_day(chat, val)
            elif kind == "help":
                send(chat, HELP.replace('{url}', app_link()), keyboard=KEYBOARD)
            else:
                COMMANDS[val](chat, "")
        elif take_odds(chat, text):
            pass
        elif parse_match(text):
            cmd_partido(chat, text)
        else:
            menu_day(chat, "hoy")  # cualquier otra cosa: lo de hoy
    except Exception as e:  # noqa: BLE001
        print("[telegram] error atendiendo mensaje:", repr(e))
        try:
            chat = (upd.get("message") or upd.get("callback_query", {}).get("message") or {}).get("chat", {}).get("id")
            if chat:
                send(chat, "Algo falló procesando eso. Intenta de nuevo en un momento.")
        except Exception:  # noqa: BLE001
            pass


BOT_COMMANDS = [
    {"command": "hoy", "description": "Partidos de hoy"},
    {"command": "manana", "description": "Partidos de mañana"},
    {"command": "semana", "description": "Partidos de esta semana"},
    {"command": "partido", "description": "Analizar un partido: Nacional vs Millonarios"},
    {"command": "combinada", "description": "Combinada más probable (2 a 4)"},
    {"command": "pendientes", "description": "Apuestas abiertas"},
    {"command": "resumen", "description": "Cuánto llevas ganado o perdido"},
    {"command": "presupuesto", "description": "Cambiar tu presupuesto"},
    {"command": "usuarios", "description": "Quién usa tu bot (solo el dueño)"},
    {"command": "ayuda", "description": "Cómo usar el bot"},
]
ALLOWED_UPDATES = ["message", "callback_query"]


def public_url() -> str:
    """Direccion publica del servidor (en la nube). Vacia = modo local con sondeo."""
    url = os.getenv("TELEGRAM_WEBHOOK_URL") or os.getenv("RENDER_EXTERNAL_URL") or (
        f"https://{os.environ['SPACE_HOST']}" if os.getenv("SPACE_HOST") else "")
    return url.rstrip("/")


def webhook_secret() -> str:
    """Secreto que Telegram manda en cada llamada; sale del token, sin otra variable."""
    import hashlib
    return hashlib.sha256(f"cuota-justa:{TOKEN}".encode()).hexdigest()[:48]


def cron_tick() -> dict:
    """Lo llama el cron de la nube: liquida cupones y manda los avisos pendientes."""
    if not enabled():
        return {"telegram": False}
    n = settle_coupons()
    notify_settled()
    return {"telegram": True, "cupones_liquidados": n}


def poll_forever() -> None:
    info = _api("getWebhookInfo").get("result") or {}
    if info.get("url"):
        print("[telegram] el bot está publicado en la nube (", info["url"].split("/api/")[0],
              "); en este PC no se activa para no quitarle los mensajes")
        return
    _api("setMyCommands", commands=BOT_COMMANDS)
    offset = None
    while True:
        r = _api("getUpdates", timeout=50, offset=offset, allowed_updates=ALLOWED_UPDATES)
        if not r.get("ok"):
            if r.get("error_code") == 409:
                print("[telegram] otro proceso ya está usando este bot; reintento en 60 s")
                time.sleep(60)
            elif r.get("error_code") == 401:
                print("[telegram] TELEGRAM_BOT_TOKEN inválido; el bot se detiene")
                return
            else:
                time.sleep(5)
            continue
        for upd in r.get("result", []):
            offset = upd["update_id"] + 1
            _pool.submit(handle_update, upd)


def setup_menu_button() -> None:
    _api("setChatMenuButton", menu_button={"type": "web_app", "text": "App", "web_app": {"url": app_link()}})
    # Nombre y descripción que ve quien abre el bot (el @usuario no cambia)
    _api("setMyName", name="PitchAlpha")
    _api("setMyShortDescription", short_description="⚽ A quién apostar y cuánto, con el porqué. Tú apuestas en BetPlay. +18")
    _api("setMyDescription", description=(
        "PitchAlpha analiza estadísticas, rendimiento e historial de cada partido y te dice si una cuota de "
        "BetPlay vale la pena y cuánto apostar. No se conecta a tu cuenta: tú apuestas a mano. "
        "Escribe /start para pedir acceso. Solo mayores de 18. Apuesta solo lo que puedas perder."))


def setup_webhook(base: str) -> bool:
    r = _api("setWebhook", url=f"{base}/api/telegram/webhook", secret_token=webhook_secret(),
             allowed_updates=ALLOWED_UPDATES, drop_pending_updates=False, max_connections=10)
    _api("setMyCommands", commands=BOT_COMMANDS)
    setup_menu_button()
    print("[telegram] webhook", "listo" if r.get("ok") else f"falló: {r.get('description')}")
    return bool(r.get("ok"))


def start(run_results: bool = False, background: bool = True) -> bool:
    """Arranca el bot una sola vez por proceso. En la nube usa webhook (Telegram despierta
    al servidor); en el PC sondea a Telegram y revisa resultados cada 10 minutos."""
    global _started
    if not enabled() or _started:
        return False
    _started = True
    base = public_url()
    if base:
        threading.Thread(target=setup_webhook, args=(base,), daemon=True, name="telegram-webhook").start()
        print("[telegram] bot activo (webhook)")
        return True
    threading.Thread(target=poll_forever, daemon=True, name="telegram-poll").start()
    if background:
        threading.Thread(target=background_loop, args=(run_results,), daemon=True, name="telegram-avisos").start()
    print("[telegram] bot activo")
    return True


def submit(upd: dict) -> None:
    _pool.submit(handle_update, upd)


if __name__ == "__main__":
    if not enabled():
        raise SystemExit("Falta TELEGRAM_BOT_TOKEN en el archivo .env (créalo con @BotFather).")
    with db.conn():
        pass
    start(run_results=True)
    while True:
        time.sleep(3600)
