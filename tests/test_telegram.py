"""Bot de Telegram sin red: comandos, registro de cupones, liquidación y avisos."""
import pytest

from app import db, telegram_bot as t, vision


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(t, "send", lambda chat, text, buttons=None: out.append((chat, text, buttons)))
    monkeypatch.setattr(t, "_typing", lambda chat: None)
    monkeypatch.setattr(t, "_api", lambda method, **kw: {"ok": True})
    monkeypatch.setattr(t, "CHAT_ID", "")
    monkeypatch.setattr(t.service, "_find_cached", lambda h, a: None)
    return out


def test_num_formatos_colombianos():
    assert vision.num("$1,018,981") == 1018981
    assert vision.num("$ 1.018.981") == 1018981
    assert vision.num("200.000,12") == 200000.12
    assert vision.num("3.12") == 3.12 and vision.num("1,65") == 1.65
    assert vision.num(400000) == 400000 and vision.num(None) is None and vision.num("abc") is None


def test_parse_match():
    assert t.parse_match("Pasto vs Junior 2.90 3.00 2.45") == ("Pasto", "Junior", [2.9, 3.0, 2.45])
    assert t.parse_match("Atlético Nacional - Millonarios") == ("Atlético Nacional", "Millonarios", [])
    assert t.parse_match("hola") is None


def test_split_message_no_corta_parrafos():
    text = "\n\n".join(f"<b>bloque {i}</b> " + "x" * 300 for i in range(40))
    parts = t.split_message(text)
    assert len(parts) > 1 and all(len(p) <= 3800 for p in parts)
    assert all(p.count("<b>") == p.count("</b>") for p in parts)


def _cand(p, code="1", odds=None):
    return {"pick_p": p, "pick": code, "bp": {code: odds} if odds else {}, "hn": "A", "an": "B",
            "date": None, "pick_name": "Gana A"}


def test_combinada_probabilidad_y_cuota_minima():
    cb = t.build_combo([_cand(0.8), _cand(0.7), _cand(0.5)], 3, bank=500000)
    assert len(cb["legs"]) == 2  # 0.5 no entra (menos de 55 de cada 100)
    assert cb["p"] == pytest.approx(0.56)
    assert cb["total"] is None and cb["stake"] == 0
    assert cb["min_total"] == round(1.05 / 0.56, 2)


def test_combinada_con_cuotas_respeta_tope():
    cb = t.build_combo([_cand(0.8, odds=1.6), _cand(0.75, odds=1.7)], 2, bank=500000)
    assert cb["total"] == pytest.approx(2.72) and cb["edge"] > 0
    assert 0 < cb["stake"] <= 500000 * t.COMBO_CAP
    assert t.build_combo([_cand(0.8)], 2) is None


def test_solo_el_dueno_usa_el_bot(sent):
    t.handle_update({"message": {"chat": {"id": 7}, "text": "/start"}})
    assert db.get_setting("tg_owner") == "7"
    t.handle_update({"message": {"chat": {"id": 8}, "text": "/resumen"}})
    assert sent[-1][0] == 8 and "privado" in sent[-1][1]


COUPON = {"id": "133", "clase": "Triple", "estado": "pendiente", "cuota_total": "3.12",
          "apuesta": "$400,000", "pago": "$1,018,981",
          "selecciones": [{"local": "Dinamo Zagreb", "visitante": "Bayer Leverkusen", "mercado": "2",
                           "seleccion": "Resultado Final: Bayer Leverkusen", "cuota": 1.65, "estado": "ganada"},
                          {"local": "Besiktas", "visitante": "Hapoel", "mercado": "1", "cuota": 1.37},
                          {"local": "Marsella", "visitante": "Levski", "mercado": "1", "cuota": 1.38}]}


def test_registra_cupon_sin_duplicar(sent):
    r = t.register_coupon(dict(COUPON))
    assert r["nuevo"] and r["odds"] == 3.12 and r["stake"] == 400000
    r2 = t.register_coupon(dict(COUPON))
    assert not r2["nuevo"] and r2["id"] == r["id"] and len(db.list_bets()) == 1


def test_cupon_cobrado_usa_el_pago(sent):
    r = t.register_coupon({**COUPON, "id": "999", "estado": "cobrada"})
    b = next(b for b in db.list_bets() if b["id"] == r["id"])
    assert b["status"] == "ganada" and b["profit"] == 618981


def test_liquida_cupon_y_avisa(sent, monkeypatch):
    db.set_setting("tg_owner", "7")
    r = t.register_coupon(dict(COUPON))
    info = db.get_setting(f"cupon:{r['id']}")
    for leg in info["legs"]:
        leg.update(league="fd:E0", home=leg["local"], away=leg["visitante"])
    db.set_setting(f"cupon:{r['id']}", info)
    monkeypatch.setattr(t, "_leg_score", lambda leg, created: (2, 0))
    assert t.settle_coupons() == 1
    b = db.list_bets()[0]
    assert b["status"] == "ganada" and b["profit"] == pytest.approx(400000 * 2.12)
    t.notify_settled()
    assert "Ganaste" in sent[-1][1]
    t.notify_settled()  # no repite el aviso
    assert sum("Ganaste" in s[1] for s in sent) == 1


def test_una_seleccion_perdida_pierde_el_cupon(sent, monkeypatch):
    r = t.register_coupon(dict(COUPON))
    info = db.get_setting(f"cupon:{r['id']}")
    info["legs"][1].update(league="fd:E0", home="x", away="y")
    db.set_setting(f"cupon:{r['id']}", info)
    monkeypatch.setattr(t, "_leg_score", lambda leg, created: (0, 1))
    t.settle_coupons()
    assert db.list_bets()[0]["status"] == "perdida"


def test_botones_marcar_y_presupuesto(sent):
    db.set_setting("tg_owner", "7")
    bid = db.add_bet("A vs B", "Gana A", 2.0, 10000, None, None)
    t.handle_update({"callback_query": {"id": "q", "data": f"set:{bid}:ganada", "message": {"chat": {"id": 7}}}})
    assert db.list_bets()[0]["profit"] == 10000
    t.handle_update({"message": {"chat": {"id": 7}, "text": "/presupuesto 800.000"}})
    assert t.bankroll() == 800000


def test_webhook_exige_secreto(client, monkeypatch):
    monkeypatch.setattr(t, "TOKEN", "123:abc")
    got = []
    monkeypatch.setattr(t, "submit", lambda upd: got.append(upd))
    assert client.post("/api/telegram/webhook", json={"update_id": 1}).status_code == 403
    r = client.post("/api/telegram/webhook", json={"update_id": 1},
                    headers={"X-Telegram-Bot-Api-Secret-Token": "otro"})
    assert r.status_code == 403 and not got
    r = client.post("/api/telegram/webhook", json={"update_id": 2},
                    headers={"X-Telegram-Bot-Api-Secret-Token": t.webhook_secret()})
    assert r.status_code == 200 and got == [{"update_id": 2}]


def test_webhook_apagado_sin_token(client):
    assert client.post("/api/telegram/webhook", json={}).status_code == 403


def test_url_publica(monkeypatch):
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://cuota-justa.onrender.com/")
    assert t.public_url() == "https://cuota-justa.onrender.com"
    monkeypatch.delenv("RENDER_EXTERNAL_URL")
    assert t.public_url() == ""


def test_botones_sobreviven_reinicio(sent):
    key = t._put({"match": "A vs B"})
    t._ctx.clear()  # el servidor gratis se durmio
    assert t._get(key) == {"match": "A vs B"}


def test_cron_liquida_y_avisa(client, sent, monkeypatch):
    monkeypatch.setattr(t, "TOKEN", "123:abc")
    monkeypatch.setattr(t.results, "settle_pending", lambda: {"settled": 0})
    r = client.post("/api/results/refresh")
    assert r.status_code == 200 and r.json()["telegram"]["telegram"] is True
