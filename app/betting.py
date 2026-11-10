"""Matematica de apuestas: probabilidad implicita, margen, valor esperado y Kelly."""
from __future__ import annotations

from app import config


def implied(odds: float) -> float:
    return 1.0 / odds


def remove_margin(odds: list[float]) -> list[float]:
    """Probabilidades 'justas' del mercado quitando el margen de la casa (metodo proporcional)."""
    inv = [1 / o for o in odds]
    s = sum(inv)
    return [p / s for p in inv]


def margin(odds: list[float]) -> float:
    return sum(1 / o for o in odds) - 1


def edge(prob: float, odds: float) -> float:
    """Valor esperado por unidad apostada. >0 significa apuesta con valor."""
    return prob * odds - 1


def kelly_stake(prob: float, odds: float, bankroll: float,
                fraction: float | None = None, cap: float | None = None) -> float:
    """Kelly fraccionado con tope. Devuelve el monto a apostar (0 si no hay valor)."""
    fraction = config.KELLY_FRACTION if fraction is None else fraction
    cap = config.MAX_STAKE_PCT if cap is None else cap
    b = odds - 1
    if b <= 0:
        return 0.0
    f = (prob * b - (1 - prob)) / b
    if f <= 0:
        return 0.0
    return round(bankroll * min(f * fraction, cap), 0)


def blend(model_p: float, market_p: float | None, w_model: float = 0.6) -> float:
    """Mezcla modelo y mercado. El mercado ya contiene mucha informacion (lesiones,
    alineaciones); mezclar reduce falsos 'value bets' por errores del modelo."""
    if market_p is None:
        return model_p
    return w_model * model_p + (1 - w_model) * market_p


# Grupos de mercados mutuamente excluyentes para quitar margen correctamente
MARKET_GROUPS = [
    ["1", "X", "2"],
    ["OVER_2.5", "UNDER_2.5"],
    ["OVER_1.5", "UNDER_1.5"],
    ["OVER_3.5", "UNDER_3.5"],
    ["BTTS_SI", "BTTS_NO"],
]

MARKET_LABELS = {
    "1": "Gana local", "X": "Empate", "2": "Gana visitante",
    "1X": "Local o empate", "X2": "Empate o visitante", "12": "Local o visitante",
    "BTTS_SI": "Ambos marcan: sí", "BTTS_NO": "Ambos marcan: no",
}


def label(market: str) -> str:
    if market in MARKET_LABELS:
        return MARKET_LABELS[market]
    kind, line = market.split("_")
    return f"{'Más' if kind == 'OVER' else 'Menos'} de {line} goles"


def evaluate(model_markets: dict[str, float], book_odds: dict[str, float],
             bankroll: float, min_edge: float | None = None, w_model: float = 0.6,
             reference_odds: dict[str, float] | None = None) -> list[dict]:
    """Compara probabilidades del modelo contra las cuotas de BetPlay.

    `reference_odds` (consenso de varias casas) se usa, si existe, como la
    probabilidad del mercado: es mas fiable que la de una sola casa.
    """
    min_edge = config.MIN_EDGE if min_edge is None else min_edge
    market_fair: dict[str, float] = {}
    for source in (book_odds, reference_odds or {}):
        for group in MARKET_GROUPS:
            if all(source.get(k) for k in group):
                for k, p in zip(group, remove_margin([source[k] for k in group])):
                    market_fair[k] = p

    out = []
    for mkt, odds in book_odds.items():
        if not odds or mkt not in model_markets or odds <= 1:
            continue
        p_model = model_markets[mkt]
        p = blend(p_model, market_fair.get(mkt), w_model)
        e = edge(p, odds)
        out.append({
            "market": mkt, "label": label(mkt), "odds": odds,
            "p_model": round(p_model, 4),
            "p_market": round(market_fair[mkt], 4) if mkt in market_fair else round(implied(odds), 4),
            "p_final": round(p, 4),
            "fair_odds": round(1 / p, 2) if p > 0 else None,
            "edge": round(e, 4),
            "value": e >= min_edge,
            "stake": kelly_stake(p, odds, bankroll) if e >= min_edge else 0.0,
            "consensus_odds": (reference_odds or {}).get(mkt),
        })
    return sorted(out, key=lambda r: -r["edge"])
