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


def extract_drives(con, usable_kwh: float, temp_fn=None, days: int = 120) -> int:
    """Reconstitue les trajets à partir des relevés et les enregistre (table `drive`)."""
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
        temp, src = None, None
        if d["temps"]:
            temp, src = sum(d["temps"]) / len(d["temps"]), "voiture"
        elif temp_fn and s["lat"] is not None:
            temp = temp_fn(s["lat"], s["lon"], datetime.fromisoformat(s["ts"]))
            src = "météo" if temp is not None else None
        con.execute("INSERT OR REPLACE INTO drive VALUES(?,?,?,?,?,?,?,?,?)",
                    (s["ts"], e["ts"], km, dsoc / 100 * usable_kwh, s["soc"], e["soc"], km / hours, temp, src))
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


def calibrate(con, mild=(15.0, 25.0), cold_ref=15.0, hot_ref=25.0, min_km=300) -> Calibration:
    rows = [r for r in _rows(con) if r["temp_c"] is not None and r["km"] >= 5]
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
