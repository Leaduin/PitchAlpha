"""Cruce de nombres de equipos entre fuentes (ESPN vs football-data)."""
from __future__ import annotations

import difflib
import re
import unicodedata

STOP = {"fc", "cf", "afc", "sc", "club", "cd", "ac", "as", "ss", "us", "sv", "fk", "the", "de", "ca",
        "calcio", "cp", "sad", "rcd", "ud", "sd", "rc", "vfb", "vfl", "tsg", "fsv", "1", "04", "05", "1899"}

ALIASES = {
    "manchester united": "man united", "manchester city": "man city",
    "nottingham forest": "nott m forest", "wolverhampton wanderers": "wolves",
    "tottenham hotspur": "tottenham", "newcastle united": "newcastle", "west ham united": "west ham",
    "brighton hove albion": "brighton", "leeds united": "leeds", "ipswich town": "ipswich",
    "leicester city": "leicester", "sheffield united": "sheffield united", "hull city": "hull",
    "coventry city": "coventry", "atletico madrid": "ath madrid", "athletic bilbao": "ath bilbao",
    "athletic club": "ath bilbao", "real sociedad": "sociedad", "celta vigo": "celta",
    "rayo vallecano": "vallecano", "espanyol": "espanol", "real betis": "betis",
    "deportivo alaves": "alaves", "internazionale": "inter", "inter milan": "inter", "ac milan": "milan",
    "bayern munich": "bayern munich", "borussia dortmund": "dortmund",
    "borussia monchengladbach": "m gladbach", "bayer leverkusen": "leverkusen",
    "eintracht frankfurt": "ein frankfurt", "paris saint germain": "paris sg",
    "olympique marseille": "marseille", "olympique lyonnais": "lyon", "psv eindhoven": "psv eindhoven",
    "sporting cp": "sp lisbon", "sporting": "sp lisbon",
    "deportivo": "la coruna", "deportivo la coruna": "la coruna", "fc cologne": "koln",
    "cologne": "koln", "stade rennais": "rennes", "queens park rangers": "qpr",
    "pumas unam": "unam pumas", "lafc": "los angeles", "la galaxy": "los angeles galaxy",
}


def norm(name: str) -> str:
    s = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    full = " ".join(s.split())
    if full in ALIASES:
        return ALIASES[full]
    toks = [t for t in full.split() if t not in STOP]
    return " ".join(toks) or full


def matcher(known: list[str]):
    """Devuelve una funcion que traduce un nombre externo al nombre del modelo (o None)."""
    by_norm = {norm(k): k for k in known}
    keys = list(by_norm)

    def match(name: str) -> str | None:
        if name in known:
            return name
        n = norm(name)
        if n in by_norm:
            return by_norm[n]
        for k in keys:  # "america cali" vs "america de cali"
            if n and k and (n in k or k in n) and min(len(n), len(k)) >= 4:
                return by_norm[k]
        close = difflib.get_close_matches(n, keys, n=1, cutoff=0.72)
        return by_norm[close[0]] if close else None

    return match
