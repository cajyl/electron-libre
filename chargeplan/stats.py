"""Consommation réelle : trajets reconstitués, stats par température et type de route, calibration.

Source de la température : le capteur extérieur de la voiture (hvac-status Renault) quand il
répond, sinon la météo à l'heure et au lieu du départ. Les relevés étant espacés (30 min),
on raisonne sur des trajets entiers et on pondère par les kilomètres : un 1 % de batterie
vaut 0,87 kWh, les petits trajets seuls seraient trop bruités.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone

BINS = [(-99, 0, "< 0 °C"), (0, 5, "0 à 5 °C"), (5, 10, "5 à 10 °C"), (10, 15, "10 à 15 °C"),
        (15, 20, "15 à 20 °C"), (20, 25, "20 à 25 °C"), (25, 30, "25 à 30 °C"), (30, 99, "> 30 °C")]
ROADS = [(0, 40, "ville"), (40, 75, "route"), (75, 999, "autoroute")]


@dataclass
class Calibration:
    base_kwh_100: float | None
    cold_per_deg: float | None
    hot_per_deg: float | None
    km: float
    drives: int
    usable: bool
    note: str


MIN_KM = 10  # en dessous, l'arrondi du % (0,87 kWh) et le chauffage pèsent plus que la route


def _highway_share(route_fn, s, e, km: float) -> float | None:
    """Part d'autoroute du trajet, d'après l'itinéraire entre les deux positions. None : à redemander plus tard.

    Si l'itinéraire direct ne colle pas au compteur (aller-retour, détour, position en retard), on garde une part
    moyenne plutôt qu'une fausse précision."""
    if None in (s["lat"], s["lon"], e["lat"], e["lon"]):
        return 0.5 if km > 40 else 0.1
    rt = route_fn((s["lat"], s["lon"]), (e["lat"], e["lon"]))
    if rt.approximate:
        return None
    if abs(rt.distance_km - km) > 0.25 * km:
        return 0.5 if km > 40 else 0.1
    return rt.highway_share


def extract_drives(con, usable_kwh: float, temp_fn=None, route_fn=None, days: int = 120) -> int:
    """Reconstitue les trajets à partir des relevés et les enregistre (table `drive`).

    La température et la part d'autoroute déjà connues d'un trajet sont gardées : sans `temp_fn`, un recalcul les
    effaçait, et la conso par température restait vide (corrigé le 22/12/2026)."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = con.execute("SELECT * FROM vehicle_state WHERE ts >= ? AND mileage_km IS NOT NULL AND soc IS NOT NULL "
                       "ORDER BY ts", (since,)).fetchall()
    drives = []
    cur = None
    for a, b in zip(rows, rows[1:]):
        dkm = b["mileage_km"] - a["mileage_km"]
        moving = dkm > 0.5 and not b["plug"]
        if moving:
            if cur is None:
                cur = {"start": a, "end": b, "temps": []}
            else:
                cur["end"] = b
            for r in (a, b):
                if r["outside_temp"] is not None:
                    cur["temps"].append(r["outside_temp"])
        elif cur is not None:
            drives.append(cur)
            cur = None
    if cur is not None:
        drives.append(cur)
    n = 0
    for d in drives:
        s, e = d["start"], d["end"]
        km = e["mileage_km"] - s["mileage_km"]
        dsoc = s["soc"] - e["soc"]
        if km < 3 or dsoc <= 0 or km > 900:
            continue
        hours = max(0.1, (datetime.fromisoformat(e["ts"]) - datetime.fromisoformat(s["ts"])).total_seconds() / 3600)
        old = con.execute("SELECT * FROM drive WHERE start_ts=?", (s["ts"],)).fetchone()
        temp, src = (old["temp_c"], old["temp_source"]) if old else (None, None)
        share = old["highway_share"] if old and old["end_ts"] == e["ts"] else None
        if share is None and route_fn and km >= MIN_KM:
            share = _highway_share(route_fn, s, e, km)
        if d["temps"]:
            temp, src = sum(d["temps"]) / len(d["temps"]), "voiture"
        elif temp is not None:
            pass
        elif temp_fn and s["lat"] is not None:
            temp = temp_fn(s["lat"], s["lon"], datetime.fromisoformat(s["ts"]))
            src = "météo" if temp is not None else None
        con.execute("INSERT OR REPLACE INTO drive(start_ts, end_ts, km, kwh, soc_start, soc_end, avg_kmh, temp_c, "
                    "temp_source, highway_share) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (s["ts"], e["ts"], km, dsoc / 100 * usable_kwh, s["soc"], e["soc"], km / hours, temp, src, share))
        n += 1
    con.commit()
    return n


def _rows(con, since: str | None = None, until: str | None = None):
    q, args = "SELECT * FROM drive WHERE 1=1", []
    if since:
        q += " AND start_ts >= ?"
        args.append(since)
    if until:
        q += " AND start_ts < ?"
        args.append(until)
    return [dict(r) for r in con.execute(q, args)]


def by_temperature(con, since=None, until=None) -> list[dict]:
    out = []
    rows = _rows(con, since, until)
    for lo, hi, label in BINS:
        sel = [r for r in rows if r["temp_c"] is not None and lo <= r["temp_c"] < hi]
        km = sum(r["km"] for r in sel)
        kwh = sum(r["kwh"] for r in sel)
        out.append({"label": label, "lo": lo, "hi": hi, "km": round(km), "kwh": round(kwh, 1),
                    "drives": len(sel), "kwh_100": round(kwh / km * 100, 1) if km >= 20 else None})
    return out


def by_road(con, since=None, until=None) -> list[dict]:
    out = []
    rows = _rows(con, since, until)
    for lo, hi, label in ROADS:
        sel = [r for r in rows if lo <= (r["avg_kmh"] or 0) < hi]
        km = sum(r["km"] for r in sel)
        kwh = sum(r["kwh"] for r in sel)
        out.append({"label": label, "km": round(km), "kwh_100": round(kwh / km * 100, 1) if km >= 20 else None})
    return out


def totals(con, since=None, until=None) -> dict:
    rows = _rows(con, since, until)
    km = sum(r["km"] for r in rows)
    kwh = sum(r["kwh"] for r in rows)
    return {"km": round(km), "kwh": round(kwh, 1), "drives": len(rows),
            "kwh_100": round(kwh / km * 100, 1) if km >= 20 else None}


def _useful(con, highway_factor: float, since: str | None = None) -> list[dict]:
    """Les trajets qui renseignent sur la conso, l'effet de l'autoroute enlevé (`kwh` ramené à un usage mixte)."""
    out = []
    for r in _rows(con, since):
        if r["temp_c"] is None or r["km"] < MIN_KM:
            continue
        share = r["highway_share"] if r["highway_share"] is not None else 0.0
        out.append({**r, "kwh": r["kwh"] / (1 + (highway_factor - 1) * share)})
    return out


def observed_base(con, c, days: int = 60, min_km: float = 150) -> float | None:
    """Conso mesurée (kWh/100 km), ramenée à un usage mixte par temps doux : la même unité que `reference_kwh_100`.

    Les prévisions remettent ensuite le froid et l'autoroute du trajet prévu. La moyenne brute, utilisée avant le
    22/12/2026, les contenait déjà : ils comptaient deux fois (36,6 kWh/100 prévus pour un trajet mesuré à 26,8)."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    km = kwh = 0.0
    for r in _useful(con, c.highway_factor, since):
        cold = min(c.cold_penalty_max, max(0.0, c.mild_temp_c - r["temp_c"]) * c.cold_penalty_per_deg)
        hot = min(0.25, max(0.0, r["temp_c"] - c.hot_temp_c) * c.hot_penalty_per_deg)
        km += r["km"]
        kwh += r["kwh"] / (1 + cold + hot)
    return kwh / km * 100 if km >= min_km else None


def calibrate(con, mild=(15.0, 25.0), cold_ref=15.0, hot_ref=25.0, min_km=300, highway_factor=1.0) -> Calibration:
    rows = _useful(con, highway_factor)
    km_all = sum(r["km"] for r in rows)
    if km_all < min_km:
        return Calibration(None, None, None, km_all, len(rows), False,
                           f"{km_all:.0f} km mesurés, il en faut {min_km} pour calibrer")
    mild_rows = [r for r in rows if mild[0] <= r["temp_c"] <= mild[1]]
    mild_km = sum(r["km"] for r in mild_rows)
    provisional = mild_km < 80
    if not provisional:
        base = sum(r["kwh"] for r in mild_rows) / mild_km * 100
    else:
        # pas encore de trajets par temps doux : on part du trajet le plus doux connu
        warmest = sorted(rows, key=lambda r: -r["temp_c"])[:max(3, len(rows) // 5)]
        base = sum(r["kwh"] for r in warmest) / sum(r["km"] for r in warmest) * 100

    def slope(sel, x_of):
        num = sum(x_of(r) * ((r["kwh"] / r["km"] * 100) / base - 1) * r["km"] for r in sel)
        den = sum(x_of(r) ** 2 * r["km"] for r in sel)
        return max(0.0, min(0.05, num / den)) if den > 0 and sum(r["km"] for r in sel) >= 100 else None

    cold = slope([r for r in rows if r["temp_c"] < cold_ref], lambda r: cold_ref - r["temp_c"])
    hot = slope([r for r in rows if r["temp_c"] > hot_ref], lambda r: r["temp_c"] - hot_ref)
    note = f"calibré sur {km_all:.0f} km ({len(rows)} trajets)"
    if provisional:
        note += ", base provisoire en attendant des trajets par temps doux"
    return Calibration(round(base, 2), cold, hot, km_all, len(rows), True, note)


def calibration_dict(c: Calibration) -> dict:
    return asdict(c)
