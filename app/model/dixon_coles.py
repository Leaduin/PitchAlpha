"""Modelo Dixon-Coles (Poisson bivariado corregido) con ponderacion temporal.

Cada equipo tiene un parametro de ataque y de defensa. Los goles esperados son
    local:     exp(ataque_local + defensa_visitante + ventaja_local)
    visitante: exp(ataque_visitante + defensa_local)
Los partidos recientes pesan mas (decaimiento exponencial `xi`).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.stats import poisson

from app.model import xg


@dataclass
class DixonColes:
    xi: float = 0.0019          # decaimiento por dia (~vida media de 1 ano)
    reg: float = 0.02           # regularizacion L2 (estabiliza equipos con pocos datos)
    xg_weight: float = 0.0      # 0 = solo goles, 1 = solo xG por tiros
    xg_coef: tuple[float, float] | None = None
    xg_used: bool = False
    teams: list[str] = field(default_factory=list)
    attack: dict[str, float] = field(default_factory=dict)
    defence: dict[str, float] = field(default_factory=dict)
    home_adv: float = 0.25
    rho: float = -0.05
    n_matches: int = 0
    fitted_until: pd.Timestamp | None = None

    def fit(self, df: pd.DataFrame, ref_date: pd.Timestamp | None = None) -> "DixonColes":
        df = df.dropna(subset=["hg", "ag"])
        ref_date = ref_date or df["date"].max()
        df = df[df["date"] <= ref_date]
        teams = sorted(set(df["home"]) | set(df["away"]))
        idx = {t: i for i, t in enumerate(teams)}
        n = len(teams)
        hi = df["home"].map(idx).to_numpy()
        ai = df["away"].map(idx).to_numpy()
        hg = df["hg"].to_numpy(dtype=float)
        ag = df["ag"].to_numpy(dtype=float)
        x, y = hg, ag
        self.xg_used = False
        if self.xg_weight > 0 and xg.has_shots(df):
            # Objetivo = mezcla de goles reales y xG por tiros (coeficientes
            # ajustados solo con estos datos de entrenamiento: sin mirar el futuro)
            self.xg_coef = xg.fit_coef(df)
            d = xg.add_xg(df, self.xg_coef)
            x = (1 - self.xg_weight) * hg + self.xg_weight * d["xg_h"].to_numpy(dtype=float)
            y = (1 - self.xg_weight) * ag + self.xg_weight * d["xg_a"].to_numpy(dtype=float)
            self.xg_used = True
        days = (ref_date - df["date"]).dt.days.to_numpy(dtype=float)
        w = np.exp(-self.xi * days)

        # La correccion de marcadores bajos se basa en el marcador real
        m00 = (hg == 0) & (ag == 0)
        m01 = (hg == 0) & (ag == 1)
        m10 = (hg == 1) & (ag == 0)
        m11 = (hg == 1) & (ag == 1)

        def unpack(p):
            att = p[:n] - p[:n].mean()
            return att, p[n:2 * n], p[-2], p[-1]

        def nll_grad(p):
            att, dfn, home, rho = unpack(p)
            log_lam = att[hi] + dfn[ai] + home
            log_mu = att[ai] + dfn[hi]
            lam, mu = np.exp(log_lam), np.exp(log_mu)
            tau = np.ones_like(lam)
            tau[m00] = 1 - lam[m00] * mu[m00] * rho
            tau[m01] = 1 + lam[m01] * rho
            tau[m10] = 1 + mu[m10] * rho
            tau[m11] = 1 - rho
            tau = np.clip(tau, 1e-10, None)
            ll = np.log(tau) + x * log_lam - lam + y * log_mu - mu
            f = -(w * ll).sum() + self.reg * (np.sum(att ** 2) + np.sum(dfn ** 2))

            # Gradiente analitico (mucho mas rapido que diferencias finitas)
            g_lam = x - lam
            g_mu = y - mu
            g_rho = np.zeros_like(lam)
            g_lam[m00] -= lam[m00] * mu[m00] * rho / tau[m00]
            g_mu[m00] -= lam[m00] * mu[m00] * rho / tau[m00]
            g_rho[m00] = -lam[m00] * mu[m00] / tau[m00]
            g_lam[m01] += lam[m01] * rho / tau[m01]
            g_rho[m01] = lam[m01] / tau[m01]
            g_mu[m10] += mu[m10] * rho / tau[m10]
            g_rho[m10] = mu[m10] / tau[m10]
            g_rho[m11] = -1 / tau[m11]
            g_lam, g_mu, g_rho = w * g_lam, w * g_mu, w * g_rho

            g_att = np.bincount(hi, g_lam, n) + np.bincount(ai, g_mu, n)
            g_dfn = np.bincount(ai, g_lam, n) + np.bincount(hi, g_mu, n)
            g_att = -(g_att - g_att.mean()) + 2 * self.reg * att
            g_dfn = -g_dfn + 2 * self.reg * dfn
            grad = np.concatenate([g_att, g_dfn, [-g_lam.sum(), -g_rho.sum()]])
            return f, grad

        p0 = np.concatenate([np.zeros(n), np.zeros(n), [0.25, -0.05]])
        bounds = [(-3, 3)] * (2 * n) + [(-1, 1), (-0.3, 0.3)]
        res = minimize(nll_grad, p0, jac=True, method="L-BFGS-B", bounds=bounds,
                       options={"maxiter": 1000})
        att, dfn, home, rho = unpack(res.x)

        self.teams = teams
        self.attack = dict(zip(teams, att))
        self.defence = dict(zip(teams, dfn))
        self.home_adv, self.rho = float(home), float(rho)
        self.n_matches = len(df)
        self.fitted_until = ref_date
        return self

    def expected_goals(self, home: str, away: str) -> tuple[float, float]:
        for t in (home, away):
            if t not in self.attack:
                raise KeyError(f"Equipo desconocido para el modelo: {t}")
        lam = np.exp(self.attack[home] + self.defence[away] + self.home_adv)
        mu = np.exp(self.attack[away] + self.defence[home])
        return float(lam), float(mu)

    def score_matrix(self, home: str, away: str, max_goals: int = 10) -> np.ndarray:
        lam, mu = self.expected_goals(home, away)
        g = np.arange(max_goals + 1)
        m = np.outer(poisson.pmf(g, lam), poisson.pmf(g, mu))
        m[0, 0] *= 1 - lam * mu * self.rho
        m[0, 1] *= 1 + lam * self.rho
        m[1, 0] *= 1 + mu * self.rho
        m[1, 1] *= 1 - self.rho
        return m / m.sum()

    def predict(self, home: str, away: str) -> dict:
        m = self.score_matrix(home, away)
        lam, mu = self.expected_goals(home, away)
        g = np.arange(m.shape[0])
        total = g[:, None] + g[None, :]
        p_home = float(np.tril(m, -1).sum())
        p_draw = float(np.trace(m))
        p_away = float(np.triu(m, 1).sum())
        markets = {
            "1": p_home, "X": p_draw, "2": p_away,
            "1X": p_home + p_draw, "X2": p_draw + p_away, "12": p_home + p_away,
            "BTTS_SI": float(m[1:, 1:].sum()),
            "BTTS_NO": float(1 - m[1:, 1:].sum()),
        }
        for line in (0.5, 1.5, 2.5, 3.5, 4.5):
            over = float(m[total > line].sum())
            markets[f"OVER_{line}"] = over
            markets[f"UNDER_{line}"] = 1 - over
        flat = [((i, j), float(m[i, j])) for i in range(6) for j in range(6)]
        top = sorted(flat, key=lambda t: -t[1])[:6]
        return {
            "home": home, "away": away,
            "xg_home": round(lam, 2), "xg_away": round(mu, 2),
            "markets": markets,
            "top_scores": [{"score": f"{i}-{j}", "prob": p} for (i, j), p in top],
        }

    def ratings(self) -> list[dict]:
        rows = [{"team": t, "attack": round(self.attack[t], 3),
                 "defence": round(self.defence[t], 3),
                 "strength": round(self.attack[t] - self.defence[t], 3)} for t in self.teams]
        return sorted(rows, key=lambda r: -r["strength"])
