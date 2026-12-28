"""« Si tu es juste » : sur un trajet serré, ce que chaque geste rapporte en points de batterie.

Les chiffres sont des mesures publiées (voir `docs/FAITS.md`), prises au plus bas de leur fourchette : quelqu'un qui
compte sur ces points pour arriver ne doit jamais en trouver moins.
"""

from __future__ import annotations

from .energy import TripEnergy, whole
from .profiles import VehicleProfile

# conso à 110 km/h rapportée à celle à 130 (22,1 et 26,2 kWh/100 mesurés sur le Scénic par Automobile Propre)
AT_110 = 22.1 / 26.2
# chauffage à 0 °C dehors : 1,5 kWh la première heure, 1,2 par heure ensuite (bas de la fourchette de 14 voitures)
FIRST_HOUR_KWH, NEXT_HOUR_KWH = 1.5, 1.2
CABIN_C = 20.0
SEATS_KWH_H = 0.15  # siège et volant chauffants, gardés allumés à la place
TIGHT_PCT = 20.0  # au-dessus à l'arrivée, le trajet n'est pas serré
REACH_PCT = -8.0  # en dessous, aucun geste n'y suffit : le proposer serait dangereux
WORTH_PCT = 1.0  # moins d'un point ne se voit pas sur le tableau de bord


def slower(profile: VehicleProfile, en: TripEnergy, minutes: float) -> dict | None:
    """Rouler à 110 sur les portions à 130."""
    km = en.distance_km * max(0.0, min(1.0, en.highway_share))
    f = profile.consumption.highway_factor
    whole_trip = 1 + (f - 1) * en.highway_share
    kwh = km / 100 * en.kwh_100 / whole_trip * f * (1 - AT_110)
    points = profile.soc_from_kwh(kwh)
    if points < WORTH_PCT:
        return None
    return {"key": "vitesse", "title": "Rouler à 110 km/h sur l'autoroute", "points": round(points, 1),
            "minutes": round(km * 60 * (1 / 110 - 1 / 130)), "detail": f"{km:.0f} km d'autoroute"}


def heating(profile: VehicleProfile, en: TripEnergy, minutes: float) -> dict | None:
    """Couper le chauffage et garder les sièges et le volant chauffants."""
    if en.temp_c is None or en.temp_c >= profile.consumption.mild_temp_c:
        return None
    hours = minutes / 60
    kwh = FIRST_HOUR_KWH * min(1.0, hours) + NEXT_HOUR_KWH * max(0.0, hours - 1)
    kwh *= min(1.2, (CABIN_C - en.temp_c) / CABIN_C)
    # le trajet a été calculé avec un froid compté aux km : on ne rend pas plus que ce qu'il a retiré
    c = profile.consumption
    cold = min(c.cold_penalty_max, (c.mild_temp_c - en.temp_c) * c.cold_penalty_per_deg)
    kwh = min(kwh - SEATS_KWH_H * hours, en.energy_kwh * cold / (1 + cold))
    points = profile.soc_from_kwh(kwh)
    if points < WORTH_PCT:
        return None
    return {"key": "chauffage", "title": "Couper le chauffage", "points": round(points, 1), "minutes": 0,
            "detail": "en gardant sièges et volant chauffants"}


def advise(profile: VehicleProfile, en: TripEnergy, minutes: float, soc: float | None) -> dict | None:
    """Rien sur un trajet large, rien non plus quand il est hors de portée."""
    if soc is None:
        return None
    arrival = soc - en.soc_used_pct
    if not REACH_PCT <= arrival < TIGHT_PCT:
        return None
    gestures = [g for g in (slower(profile, en, minutes), heating(profile, en, minutes)) if g]
    if not gestures:
        return None
    after = arrival + sum(g["points"] for g in gestures)
    enough = after >= en.reserve_pct
    if arrival >= en.reserve_pct:
        text = f"Avec ces gestes, tu arriverais avec environ {whole(after)} % au lieu de {whole(arrival)} %."
    elif enough:
        text = (f"Avec ces gestes, tu arriverais avec environ {whole(after)} %, au-dessus de ta marge de "
                f"{en.reserve_pct:.0f} %, sans arrêt.")
    elif after > 0:
        text = (f"Avec ces gestes, tu arriverais avec environ {whole(after)} %, sous ta marge de {en.reserve_pct:.0f} % : "
                "prévois quand même une recharge.")
    else:
        text = "Ces gestes ne suffisent pas pour arriver : la recharge est nécessaire."
    return {"arrival": whole(max(0.0, arrival)), "arrival_with": whole(max(0.0, after)), "enough": enough,
            "gestures": gestures, "text": text}


__all__ = ["advise", "slower", "heating"]
