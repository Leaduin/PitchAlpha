"""xG aproximado a partir de tiros (sin datos de posicion de cada tiro).

Se ajusta por liga, usando solo partidos pasados:
    goles ~ b_arco * tiros_al_arco + b_fuera * tiros_fuera
Mide la calidad de las ocasiones creadas y concedidas, que es mucho mas
estable que los goles (los goles dependen mucho de la suerte en la definicion).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

DEFAULT_COEF = (0.30, 0.03)  # valores tipicos si no hay datos suficientes


def has_shots(df: pd.DataFrame) -> bool:
    return all(c in df.columns for c in ("hs", "as_", "hst", "ast")) and df["hst"].notna().mean() > 0.8


def fit_coef(df: pd.DataFrame) -> tuple[float, float]:
    d = df.dropna(subset=["hs", "as_", "hst", "ast"])
    if len(d) < 100:
        return DEFAULT_COEF
    sot = np.concatenate([d["hst"], d["ast"]]).astype(float)
    off = np.clip(np.concatenate([d["hs"] - d["hst"], d["as_"] - d["ast"]]).astype(float), 0, None)
    goals = np.concatenate([d["hg"], d["ag"]]).astype(float)
    X = np.column_stack([sot, off])
    coef, *_ = np.linalg.lstsq(X, goals, rcond=None)
    b_on, b_off = float(max(coef[0], 0.05)), float(max(coef[1], 0.0))
    return b_on, b_off


def add_xg(df: pd.DataFrame, coef: tuple[float, float] | None = None) -> pd.DataFrame:
    """Agrega columnas xg_h / xg_a. Si faltan tiros, usa los goles reales."""
    df = df.copy()
    if not has_shots(df):
        df["xg_h"], df["xg_a"] = df["hg"].astype(float), df["ag"].astype(float)
        return df
    b_on, b_off = coef or fit_coef(df)
    xg_h = b_on * df["hst"] + b_off * (df["hs"] - df["hst"]).clip(lower=0)
    xg_a = b_on * df["ast"] + b_off * (df["as_"] - df["ast"]).clip(lower=0)
    df["xg_h"] = xg_h.fillna(df["hg"]).astype(float)
    df["xg_a"] = xg_a.fillna(df["ag"]).astype(float)
    return df
