"""« Et avec une voiture à essence ? » : les kilomètres du mois au prix moyen de l'essence en France (24/12/2026).

Prix : fichier public des carburants (data.economie.gouv.fr, Licence Ouverte), moyenne du SP95-E10 des stations qui ont changé leur
prix depuis dix jours, demandée une fois par jour ; la demande ne dit rien de toi ni de l'endroit où tu es. Consommation :
`fuel.l_100`, la moyenne des voitures à essence en France en 2024 (6,7 L aux 100, CCFA d'après le ministère), à remplacer par celle
de ton ancienne voiture."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

import httpx

from . import db, money, net
from .energy import fr
from .money import eur as euros

log = logging.getLogger(__name__)
URL = "https://data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/prix-des-carburants-en-france-flux-instantane-v2/records"
PLAUSIBLE = (0.8, 4.0)   # € par litre
STATIONS_MIN = 500       # une moyenne sur une poignée de stations ne dit rien du pays


def refresh(svc, now: datetime | None = None) -> bool:
    """Le prix moyen du jour, gardé pour le mois. Sans réponse utilisable, rien ne change."""
    now = now or datetime.now(svc.tz)
    if not svc.cfg["fuel"]["l_100"] or db.get_meta(svc.con, "fuel:checked") == f"{now:%Y-%m-%d}":
        return False
    since = f"{now - timedelta(days=10):%Y-%m-%d}"
    try:
        r = net.get_json(URL, {"select": "avg(e10_prix) as e10,count(e10_prix) as n", "limit": 1,
                               "where": f"e10_maj>=date'{since}' and e10_prix>{PLAUSIBLE[0]} and e10_prix<{PLAUSIBLE[1]}"})
        eur, n = float(r["results"][0]["e10"]), int(r["results"][0]["n"])
    except (httpx.HTTPError, net.Paused, ValueError, KeyError, IndexError, TypeError) as e:
        log.warning("prix de l'essence indisponible : %s", type(e).__name__)
        return False
    db.set_meta(svc.con, "fuel:checked", f"{now:%Y-%m-%d}")
    if n < STATIONS_MIN or not PLAUSIBLE[0] < eur < PLAUSIBLE[1]:
        return False
    db.set_meta(svc.con, f"fuel:{now:%Y-%m}", json.dumps({"eur_l": round(eur, 3), "day": f"{now:%Y-%m-%d}", "stations": n}))
    return True


def price(svc, month: str) -> dict | None:
    """Le prix du litre ce mois-là (« 2026-11 »), sinon celui du mois connu le plus proche."""
    rows = {k[5:]: v for k, v in svc.con.execute(f"SELECT key, value FROM {db._meta(svc.con, 'fuel:')} WHERE key LIKE 'fuel:20%'")}
    if not rows:
        return None

    def n(m):
        return int(m[:4]) * 12 + int(m[5:7])
    best = min(rows, key=lambda m: (abs(n(m) - n(month)), m))
    return json.loads(rows[best])


def mine(cost: float, spent: float | None) -> str | None:
    """Ce que la même route a coûté en électricité, et l'écart : fait sur les montants arrondis, ceux qu'on lit."""
    if spent is None:
        return None
    gap = round(money.shown(cost)) - round(money.shown(spent))
    return f"La tienne : {euros(spent, 0)}, " + (f"soit {abs(gap)} {money.unit()} de {'moins' if gap > 0 else 'plus'}" if gap else "autant")


def compare(svc, month: str, km: float, spent: float | None) -> dict | None:
    """Ce que ces kilomètres auraient coûté ; `spent` : ce qu'ils ont coûté en électricité, quand on le sait."""
    l_100, p = svc.cfg["fuel"]["l_100"], price(svc, month)
    if not l_100 or not p or not km:
        return None
    cost = km * l_100 / 100 * p["eur_l"]
    return {"eur": round(cost, 2), "saved_eur": None if spent is None else round(cost - spent, 2), "l_100": l_100, **p,
            "mine": mine(cost, spent),
            "text": f"Une voiture à essence : environ {euros(cost, 0)} pour ces {fr(round(km), 0)} km "
                    f"({fr(l_100)} L aux 100, {euros(p['eur_l'])} le litre)"}
