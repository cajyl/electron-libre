"""Les offres à conditions : un prix qui demande une appli, un abonnement ou une heure (24/12/2026).

Elles se lisent sur la fiche d'une borne et ne changent ni le prix affiché ni le classement : ceux-là valent pour tout le monde.
Liste et sources : section `offers` de `data/networks.yaml`. Une offre finie disparaît d'elle-même."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from functools import cache

import yaml

from . import money
from .config import PKG
from .energy import heure
from .pricing import NetworkRule, SimplePrice, match_rule


@dataclass(frozen=True)
class Offer:
    label: str
    how: str
    source: str
    verified: date | None = None
    ac: float | None = None
    dc: float | None = None
    stations: frozenset[str] = frozenset()
    match: dict = field(default_factory=dict)
    start: date | None = None
    until: date | None = None       # inclus
    hours: tuple[str, str] | None = None

    @staticmethod
    def read(d: dict) -> "Offer":
        h = d.get("start_between")
        return Offer(d["label"], d["how"], d["source"], d.get("verified"), d.get("ac"), d.get("dc"), frozenset(d.get("stations") or ()),
                     d.get("match") or {}, d.get("from"), d.get("until"), (h[0], h[1]) if h else None)

    def covers(self, st: dict, dc: bool) -> bool:
        if self.stations:
            return st.get("id_station") in self.stations
        one = SimplePrice(energy_eur_kwh=0)
        return bool(self.match) and match_rule([NetworkRule(self.match, one, one, [])], st, dc) is not None

    def at_hour(self, at: datetime) -> bool:
        if not self.hours:
            return True
        a, b, now = *self.hours, f"{at:%H:%M}"
        return a <= now < b if a < b else now >= a or now < b


@cache
def all_offers() -> list[Offer]:
    return [Offer.read(d) for d in yaml.safe_load((PKG / "data" / "networks.yaml").read_text(encoding="utf-8")).get("offers", [])]


def for_station(st: dict, dc: bool, at: datetime) -> list[dict]:
    """Les offres qui valent ce jour-là pour cette borne, prêtes à afficher."""
    out, day = [], at.date()
    for o in all_offers():
        price = o.dc if dc else o.ac
        if price is None or (o.start and day < o.start) or (o.until and day > o.until) or not o.covers(st, dc):
            continue
        text = f"{money.fine(price)}/kWh"
        if o.hours:
            a, b = (heure(at.replace(hour=int(h[:2]), minute=int(h[3:]))) for h in o.hours)
            text += f" de {a} à {b}"
        text += f" {o.how}" + (f", jusqu'au {o.until:%d/%m/%Y}" if o.until else "")
        out.append({"label": o.label, "text": text, "now": o.at_hour(at), "url": o.source})
    return out
