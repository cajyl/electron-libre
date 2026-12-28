"""Ce qu'on envoie pour noter un trajet ou un tarif : les mêmes formulaires pour l'API des applis et pour une IA reliée."""

from __future__ import annotations

import unicodedata
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"   # « 08:00 » : rien d'autre n'entre dans une heure (ni dans la page)
DAY = r"^20\d{2}-\d{2}-\d{2}"
MONTH = r"^20\d{2}-(0[1-9]|1[0-2])$"
MINUTES_MAX = 60 * 24 * 62   # un rappel se reporte de deux mois au plus


def one_line(v):
    """Un texte saisi tient sur une ligne : ni retour, ni caractère de commande, ni signe qui inverse le sens de lecture. Une IA
    trompée pouvait écrire un titre de plusieurs lignes, qui avait l'air de venir de l'appli (revue du 23/12/2026)."""
    if not isinstance(v, str):
        return v
    return " ".join("".join(" " if unicodedata.category(c)[0] == "C" and c != "\u200d" else c for c in v).split())


Line = Annotated[str, BeforeValidator(one_line)]


class Entry(BaseModel):
    """Tout ce qu'on reçoit : jamais l'infini ni « pas un nombre » (une seule valeur gardée faisait échouer les écrans)."""
    model_config = ConfigDict(allow_inf_nan=False)


class TripIn(Entry):
    where: Line = Field(..., max_length=200)
    day: str = Field(..., max_length=10)  # AAAA-MM-JJ
    slot: str = "matin"
    time: str | None = Field(None, pattern=HHMM)   # l'heure exacte ; sinon celle du créneau
    round_trip: bool = False
    title: Line | None = Field(None, max_length=120)
    # un lieu déjà choisi sur la carte ou dans une liste : `where` est alors son nom, rien n'est géocodé
    address: Line | None = Field(None, max_length=200)
    lat: float | None = Field(None, ge=-90, le=90)
    lon: float | None = Field(None, ge=-180, le=180)

    def args(self) -> tuple:
        return (self.where, self.day, self.slot, self.round_trip, self.title, self.time, self.address, self.lat, self.lon)


class TariffIn(Entry):
    eur_kwh: float | None = Field(None, ge=0, le=10)
    eur_min: float | None = Field(None, ge=0, le=10)
    time_from: str | None = Field(None, pattern=HHMM)   # le prix à la minute ne s'applique qu'entre time_from et time_to
    time_to: str | None = Field(None, pattern=HHMM)
    idle_eur_min: float | None = Field(None, ge=0, le=10)
    idle_from: str | None = Field(None, pattern=HHMM)
    idle_to: str | None = Field(None, pattern=HHMM)
    session_eur: float | None = Field(None, ge=0, le=100)
    note: Line | None = Field(None, max_length=300)


def tariff_rule(t: TariffIn) -> dict:
    base = {"eur_kwh": t.eur_kwh}
    rule: dict = {"label": "mon tarif", "note": t.note or "saisi depuis la carte"}
    if t.eur_min and t.time_from and t.time_to:
        rule["windows"] = [{"from": t.time_from, "to": t.time_to, "eur_min": t.eur_min}]
    elif t.eur_min:
        base["eur_min"] = t.eur_min
    if t.idle_eur_min:
        idle = {"eur_min": t.idle_eur_min}
        if t.idle_from and t.idle_to:
            idle.update({"from": t.idle_from, "to": t.idle_to})
        rule["idle"] = [idle]
    if t.session_eur:
        rule["session_eur"] = t.session_eur
    rule["ac"] = dict(base)
    rule["dc"] = dict(base)
    rule["form"] = t.model_dump()
    return rule
