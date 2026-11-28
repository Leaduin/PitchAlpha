"""Tarjeta del partido (imagen PNG) para el bot: escudo de cada equipo, nombres, fecha y
la probabilidad de local / empate / visitante. Se manda como foto, no como enlace."""
from __future__ import annotations

import io

from PIL import Image, ImageDraw, ImageFont

W, H = 900, 470
BG, INK, MUTED, LINE, ACCENT = (6, 18, 13), (241, 247, 242), (131, 153, 139), (31, 58, 45), (214, 255, 61)
DRAW_COL = (76, 106, 91)


def _font(size: int, bold: bool = False):
    for name in (("DejaVuSans-Bold.ttf", "arialbd.ttf") if bold else ("DejaVuSans.ttf", "arial.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _hex(c: str | None, default=(102, 102, 102)) -> tuple[int, int, int]:
    try:
        c = (c or "").lstrip("#")
        rgb = tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
        # colores muy oscuros no se ven sobre el fondo: aclararlos
        return rgb if sum(rgb) > 120 else tuple(min(255, v + 90) for v in rgb)
    except (ValueError, IndexError):
        return default


def _crest(data: bytes | None, size: int) -> Image.Image | None:
    if not data:
        return None
    try:
        im = Image.open(io.BytesIO(data)).convert("RGBA")
        im.thumbnail((size, size), Image.LANCZOS)
        return im
    except Exception:  # noqa: BLE001
        return None


def _fit(draw, text: str, font_size: int, max_w: int, bold=True):
    size = font_size
    while size > 16:
        f = _font(size, bold)
        if draw.textlength(text, font=f) <= max_w:
            return f
        size -= 2
    return _font(16, bold)


def _center(draw, x, y, text, font, fill):
    w = draw.textlength(text, font=font)
    draw.text((x - w / 2, y), text, font=font, fill=fill)


def render(home: str, away: str, home_logo: bytes | None, away_logo: bytes | None,
           league: str, when: str, probs: dict | None, home_color: str | None = None,
           away_color: str | None = None, verdict: str | None = None) -> bytes:
    hc, ac = _hex(home_color, (214, 60, 60)), _hex(away_color, (60, 140, 214))
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    # franjas de color de cada club
    d.polygon([(0, 0), (W * 0.47, 0), (W * 0.40, 300), (0, 300)], fill=tuple(int(v * 0.35) for v in hc))
    d.polygon([(W * 0.60, 0), (W, 0), (W, 300), (W * 0.53, 300)], fill=tuple(int(v * 0.35) for v in ac))
    _center(d, W / 2, 16, league.upper(), _font(20, True), ACCENT)

    for x, logo, name in ((W * 0.22, home_logo, home), (W * 0.78, away_logo, away)):
        cr = _crest(logo, 130)
        if cr:
            img.paste(cr, (int(x - cr.width / 2), int(150 - cr.height / 2) - 20), cr)
        else:
            d.ellipse((x - 55, 75, x + 55, 185), outline=MUTED, width=3)
            _center(d, x, 112, name[:3].upper(), _font(34, True), INK)
        _center(d, x, 222, name, _fit(d, name, 32, 330), INK)
    _center(d, W / 2, 105, "VS", _font(52, True), ACCENT)
    _center(d, W / 2, 170, when, _fit(d, when, 20, 220, bold=False), INK)

    if probs:
        p1, px, p2 = (float(probs.get(k, 0)) for k in ("1", "X", "2"))
        tot = (p1 + px + p2) or 1
        x0, x1, y = 60, W - 60, 330
        widths = [p1 / tot, px / tot, p2 / tot]
        cur = x0
        for wf, col in zip(widths, (hc, DRAW_COL, ac)):
            nx = cur + (x1 - x0) * wf
            d.rectangle((cur, y, nx, y + 26), fill=col)
            cur = nx
        f = _font(24, True)
        labels = [(x0, f"{home[:18]} {round(p1 * 100)}%", "l"),
                  ((x0 + x1) / 2, f"Empate {round(px * 100)}%", "c"),
                  (x1, f"{away[:18]} {round(p2 * 100)}%", "r")]
        for x, t, a in labels:
            w = d.textlength(t, font=f)
            d.text((x if a == "l" else x - w if a == "r" else x - w / 2, y + 36), t, font=f, fill=INK)
    if verdict:
        _center(d, W / 2, 420, verdict, _fit(d, verdict, 26, W - 80), ACCENT)
    else:
        _center(d, W / 2, 425, "Cuota Justa · de cada 100 veces", _font(18), MUTED)
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()
