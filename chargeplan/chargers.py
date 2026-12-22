"""Vue "station + ta voiture" : fiabilité, puissance réelle, durée et prix effectif."""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from . import db, hours
from .energy import quand
from .pricing import (NetworkRule, SimplePrice, Tariff, estimate_cost, match_rule, parse_structured,
                      parse_tarification, rule_price, rule_tariff, tariff_from_rows, tariff_to_simple)
from .profiles import VehicleProfile
from .reliability import score_station


@dataclass
class ChargeRequest:
    soc_from: float
    soc_to: float
    start: datetime
    mode: str = "auto"  # auto | dc | ac
    cold: bool = False


def price_window(soc_from: float, soc_to: float) -> tuple[float, float]:
    """Charge de référence pour afficher un prix : batterie déjà pleine ou presque, on simule les 30 derniers
    points avant l'objectif plutôt qu'une charge vide (« 0,00 € » affiché à 100 %, vu le 7/12/2026)."""
    return (soc_from, soc_to) if soc_to - soc_from >= 10 else (max(0.0, soc_to - 30), soc_to)


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _dyn_rows(con, id_station: str) -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT d.*, p.dc AS pdc_dc FROM pdc p JOIN dyn d ON d.id_pdc = p.id_pdc WHERE p.id_station=?",
        (id_station,))]


# ---- nom lisible ------------------------------------------------------------------
# La base donne des noms comme « LFR3675EVCP05 » (Lidl) ou « Qwello France SAS/ae185b76-63c3-... » :
# illisibles dans une notification. On reconstruit « Lidl, Avenue X (Ambérieu-en-Bugey) ».

_CODE = re.compile(r"^[A-Z0-9_*#.\-]{6,}$")
_SUFFIX = re.compile(r"\s*(?:\|.*|\bS\.?A\.?S\.?U?\b|\bS\.?A\.?\b|\bGmbH\b|\bSARL\b|\bFrance\b)\s*", re.I)
_CITY_AFTER_CP = re.compile(r"\b\d{4,5}\s+([A-Za-zÀ-ÿ'][A-Za-zÀ-ÿ' -]*?)(?:\s+France)?\s*$")
_CITY_BEFORE_CP = re.compile(r"([A-Za-zÀ-ÿ'][A-Za-zÀ-ÿ' -]*?)\s+\d{5}(?:\s+France)?\s*$")


def _brand(st: dict) -> str:
    for k in ("enseigne", "operator"):
        b = _SUFFIX.sub(" ", (st.get(k) or "")[:120]).strip(" -/")
        if b and not b.isdigit() and not _CODE.match(b):
            return " ".join(b.split())
    return "Borne"


def _short_address(addr: str | None) -> tuple[str, str]:
    """(rue, commune) à partir d'une adresse IRVE, au mieux."""
    a = re.sub(r"[\s,]+France$", "", " ".join((addr or "")[:300].replace("\n", " ").split()), flags=re.I)
    if not a:
        return "", ""
    parts = [x.strip() for x in a.split(",") if x.strip()]
    city = ""
    for i, part in enumerate(parts[:-1]):
        if re.fullmatch(r"\d{4,5}", part):  # « Avenue X 70, 01500, Ambérieu-en-Bugey »
            city = parts[i + 1]
            return parts[0] if i > 0 else "", city.title() if city.isupper() else city
    for rx in (_CITY_AFTER_CP, _CITY_BEFORE_CP):
        m = rx.search(parts[-1]) or rx.search(a)
        if m:
            city = m.group(1).strip().title() if m.group(1).isupper() else m.group(1).strip()
            break
    street = parts[0]
    street = re.sub(r"\s*\d{4,5}\s+\S.*$", "", street).strip() if re.search(r"\d{5}", street) else street
    if city and street.lower() == city.lower():
        street = ""
    return street, city


def display_name(st: dict) -> str:
    name = " ".join((st.get("name") or "")[:200].split())
    name = re.sub(r"/[A-Za-z0-9-]{6,}$", "", name).strip()  # « Freshmile France/LME75FW9CBSP3A »
    brand = _brand(st)
    clean = " ".join(_SUFFIX.sub(" ", name).split())
    words = clean.split()
    clean = " ".join(w for i, w in enumerate(words) if i == 0 or w.lower() != words[i - 1].lower())
    generic = (not clean or _CODE.match(name) or name.isdigit()
               or (clean.lower() == brand.lower() and len(clean.split()) <= 2))
    if not generic:
        return clean
    street, city = _short_address(st.get("address"))
    if street and city:
        return f"{brand}, {street} ({city})"
    return f"{brand} {city or street}".strip()


# ---- prix : règle perso > tarif OCPI v3 > texte structuré > texte libre ---------------


def _type_text(con, id_station: str, dc: bool) -> str | None:
    """Texte de tarif des points du bon type (AC ou DC), le plus puissant d'abord."""
    r = con.execute("SELECT tariff_text FROM pdc WHERE id_station=? AND dc=? AND tariff_text IS NOT NULL "
                    "ORDER BY power_kw DESC LIMIT 1", (id_station, int(dc))).fetchone()
    return r["tariff_text"] if r else None


def _checkins(con, id_station: str) -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT * FROM checkin WHERE id_station=? ORDER BY ts DESC LIMIT 20", (id_station,))]


def _tariff(con, tarif_ids_json: str | None):
    try:
        ids = json.loads(tarif_ids_json or "[]")
    except json.JSONDecodeError:
        ids = []
    for tid in ids:
        rows = [dict(r) for r in con.execute(
            "SELECT tarif_id, element_index, restrictions, components AS price_components, min_price, max_price "
            "FROM tariff WHERE tarif_id=? ORDER BY element_index", (tid,))]
        if rows:
            return tariff_from_rows(rows)
    return None


def _empty_tariff(t, st: dict) -> bool:
    """Un tarif publié tout à zéro sur une borne qui ne se dit pas gratuite : un champ laissé vide, pas un cadeau
    (22 points le 22/12/2026, dont 21 de Bump au texte « Inconnu » ; « 0,00 € » s'affichait et attirait l'arrêt)."""
    return not st.get("free") and all(not float(c.get("price") or 0) for e in t.elements for c in e.components)


def _type_tariff(con, id_station: str | None, dc: bool):
    """Tarif publié pour les points du bon type (AC ou DC), le plus puissant d'abord."""
    if not id_station:
        return None
    r = con.execute("SELECT t.tarif_id FROM pdc p JOIN pdc_tariff t ON t.id_pdc = p.id_pdc "
                    "WHERE p.id_station=? AND p.dc=? ORDER BY p.power_kw DESC LIMIT 1", (id_station, int(dc))).fetchone()
    return _tariff(con, json.dumps([r["tarif_id"]])) if r else None


def pricing_for(con, rules: list[NetworkRule], st: dict, dc: bool, at: datetime
                ) -> tuple[Tariff | None, SimplePrice | None, str, SimplePrice | None]:
    """(tarif évaluable minute par minute, prix simple, source, prix affiché).

    Ordre : ton tarif > prix publié par l'opérateur (QualiCharge) > grilles nationales vérifiées > tarif OCPI v3 >
    texte structuré > texte libre > prix habituel du réseau (repli, quand la borne ne publie rien d'exploitable).
    """
    fields = {k: st.get(k) for k in ("operator", "enseigne", "name", "id_station", "address", "max_dc_kw")}

    def from_rule(rule, source):
        price = rule_price(rule, dc, at)
        if source == "réseau":
            price.notes.insert(0, "prix habituel du réseau : cette borne ne publie pas le sien")
        return (rule_tariff(rule, dc) if rule.has_schedule() else None), price, source, price

    rule = match_rule(rules, fields, dc)
    if rule and rule.personal:
        return from_rule(rule, "manuel")
    t = _type_tariff(con, st.get("id_station"), dc)  # prix publié par l'opérateur (QualiCharge)
    if t is not None and not _empty_tariff(t, st):
        disp = tariff_to_simple(t, at)
        disp.source, disp.confidence = "qualicharge", 0.9
        disp.notes = list(disp.notes) + ["prix publié par l'opérateur (QualiCharge, données ouvertes)"]
        return t, None, "qualicharge", disp
    if rule:
        return from_rule(rule, "manuel")
    t = _tariff(con, st.get("tarif_ids"))
    if t is not None and not _empty_tariff(t, st):
        return t, None, "irve_v3", tariff_to_simple(t, at)
    text = (_type_text(con, st["id_station"], dc) if st.get("id_station") else None) or st.get("tariff_text")
    t = parse_structured(text)
    if t is not None:
        disp = tariff_to_simple(t, at)
        disp.source, disp.confidence = "irve_texte", 0.7
        return t, None, "irve_texte", disp
    free = st.get("free")
    simple = parse_tarification(text, bool(free) if free is not None else None)
    if not simple.known:
        fb = match_rule(rules, fields, dc, fallback=True)
        if fb:
            return from_rule(fb, "réseau")
    return None, simple, simple.source, simple


def evaluate_station(con, row, profile: VehicleProfile, rules: list[NetworkRule],
                     req: ChargeRequest, now: datetime | None = None) -> dict:
    st = dict(row)
    now = now or datetime.now(timezone.utc)
    car_dc = profile.dc_connector == "combo_ccs"
    can_dc = bool(st["has_dc"] and st["has_ccs"] and car_dc and (st["max_dc_kw"] or 0) > 0)
    can_ac = bool(st["has_t2"])
    if req.mode == "dc":
        dc = can_dc
    elif req.mode == "ac":
        dc = False
    else:
        dc = can_dc
    compatible = dc or can_ac
    if req.mode == "dc" and not can_dc:
        compatible = False

    checkins = _checkins(con, st["id_station"])
    dyn = _dyn_rows(con, st["id_station"])

    tariff, simple, tsource, display = pricing_for(con, rules, st, dc, req.start)
    price_known = tariff is not None or bool(simple and simple.known)

    rel = score_station(st, dyn, checkins, price_known, now, want_dc=dc)

    announced_kw = (st["max_dc_kw"] if dc else (st["max_ac_kw"] or min(st["max_kw"] or 0, 22))) or 0
    charger_kw = min(announced_kw, rel.observed_kw) if rel.observed_kw else announced_kw
    slices = profile.simulate_charge(req.soc_from, req.soc_to, charger_kw, dc, req.cold) if compatible else []
    cost = estimate_cost(slices, req.start, simple, tariff, tsource,
                         confidence=display.confidence if display and tsource in ("manuel", "réseau") else None)
    car_kw = (sum(s[1] for s in slices) / (cost.minutes / 60)) if cost.minutes else 0.0

    is_open = hours.is_open(st.get("hours"), req.start.astimezone(_tz(req.start)))
    notes = list(display.notes) if display else []
    if is_open is False:
        nxt = hours.opens_at(st.get("hours"), req.start)
        notes.insert(0, "fermée à cette heure" + (f", ouvre {quand(nxt)}" if nxt else "") + f" ({st['hours']})")
    elif not hours.always_open(st.get("hours")):
        close = hours.closes_at(st.get("hours"), req.start)
        if close and cost.minutes and close < req.start.__class__.fromtimestamp(
                req.start.timestamp() + cost.minutes * 60, req.start.tzinfo):
            notes.insert(0, f"ferme à {close:%H:%M}, avant la fin de la charge")
    rt = [d for d in dyn if bool(d.get("pdc_dc")) == dc] or dyn
    return {
        "id_station": st["id_station"],
        "name": display_name(st),
        "raw_name": st["name"],
        "address": st["address"],
        "operator": st["operator"],
        "enseigne": st["enseigne"],
        "lat": st["lat"],
        "lon": st["lon"],
        "n_pdc": st["n_pdc"],
        "announced_kw": announced_kw,
        "observed_kw": rel.observed_kw,
        "mode": "DC" if dc else "AC",
        "compatible": compatible,
        "open": is_open,
        "car_avg_kw": round(car_kw, 1),
        "soc_from": req.soc_from,
        "soc_to": req.soc_to,
        "minutes": round(cost.minutes),
        "kwh": round(cost.energy_kwh, 1),
        "eur": None if cost.total_eur is None else round(cost.total_eur, 2),
        "eur_kwh": None if cost.eur_per_kwh is None else round(cost.eur_per_kwh, 3),
        "price": {
            "source": cost.source,
            "detail": cost.detail,
            "eur_kwh_affiche": display.energy_eur_kwh if display else None,
            "eur_min_affiche": display.time_eur_min if display else None,
            "texte": st["tariff_text"],
            "notes": notes,
            "confidence": cost.confidence,
        },
        "reliability": asdict(rel),
        "realtime": {
            "free": sum(1 for d in rt if d.get("occupation") == "libre" and d.get("etat") == "en_service"),
            "total": len(rt),
            "updated": max((d.get("horodatage") or "" for d in rt), default=None),
        },
        "access": st["access"],
        "hours": st["hours"],
    }


def _tz(d: datetime):
    return d.tzinfo or timezone.utc


def near(con, lat: float, lon: float, radius_km: float, profile: VehicleProfile, rules, req: ChargeRequest,
         min_kw: float = 0, limit: int = 15, include_unusable: bool = False, include_closed: bool = False,
         time_value_eur_h: float = 15.0) -> list[dict]:
    dlat = radius_km / 111.0
    dlon = radius_km / (111.0 * max(0.2, math.cos(math.radians(lat))))
    rows = db.stations_in_bbox(con, lon - dlon, lat - dlat, lon + dlon, lat + dlat)
    out = []
    for r in rows:
        d = haversine_km(lat, lon, r["lat"], r["lon"])
        if d > radius_km:
            continue
        ev = evaluate_station(con, r, profile, rules, req)
        if not ev["compatible"] or ev["announced_kw"] < min_kw:
            continue
        if not include_unusable and not ev["reliability"]["usable"]:
            continue
        if not include_closed and ev["open"] is False:
            continue
        ev["distance_km"] = round(d, 1)
        out.append(ev)
    out.sort(key=lambda e: rank_key(e, time_value_eur_h))
    return out[:limit]


def rank_key(e: dict, time_value_eur_h: float = 15.0) -> float:
    """Plus petit = meilleur. Coût + valeur du temps + pénalité de fiabilité."""
    eur = e["eur"] if e["eur"] is not None else (e["kwh"] * 0.65)  # prix inconnu : on suppose cher
    minutes = e["minutes"] + e.get("detour_min", 0) + e.get("distance_km", 0) * 2 * 60 / 50
    penalty = (100 - e["reliability"]["score"]) * 0.08
    if not e["reliability"]["usable"]:
        penalty += 1000
    return eur + time_value_eur_h * minutes / 60 + penalty
