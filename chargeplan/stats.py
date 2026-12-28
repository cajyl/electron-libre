"""Consommation réelle : trajets reconstitués, stats par température et type de route, calibration.

Source de la température : le capteur extérieur de la voiture (hvac-status Renault) quand il
répond, sinon la météo à l'heure et au lieu du départ. Les relevés étant espacés (30 min),
on raisonne sur des trajets entiers et on pondère par les kilomètres : un 1 % de batterie
vaut 0,87 kWh, les petits trajets seuls seraient trop bruités.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone

from .vehicle import BY_HAND

BINS = [(-99, 0, "< 0 °C"), (0, 5, "0 à 5 °C"), (5, 10, "5 à 10 °C"), (10, 15, "10 à 15 °C"),
        (15, 20, "15 à 20 °C"), (20, 25, "20 à 25 °C"), (25, 30, "25 à 30 °C"), (30, 99, "> 30 °C")]
ROADS = [(0, 0.1, "ville"), (0.1, 0.6, "route"), (0.6, 9, "autoroute")]   # part d'autoroute de l'itinéraire


@dataclass
class Calibration:
    base_kwh_100: float | None
    cold_per_deg: float | None
    hot_per_deg: float | None
    km: float
    drives: int
    usable: bool
    note: str


ROLLING_MIN = 45  # entre deux baisses du % d'un même trajet ; au-delà, la voiture était garée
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


def _seen(r) -> datetime:
    """L'heure de la voiture quand elle est connue : le serveur relit parfois un vieux relevé."""
    t = datetime.fromisoformat((r["data_ts"] or r["ts"]).replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _left_at(rows: list, i: int) -> int:
    """Le relevé du départ. En route, la voiture envoie son % mais pas son kilométrage, qui n'avance qu'une fois garée
    (23/12/2026 : de 92 à 86 % au même kilométrage, puis 85 % et 28 km d'un coup, comptés 1 % au lieu de 7).
    On remonte donc de baisse en baisse, au même kilométrage, tant qu'elles se suivent de près. Un point repris dans une
    descente, ou un trou de relevés pendant lequel elle a perdu 3 % et plus, c'est encore la route."""
    start, last = i, _seen(rows[i + 1])
    for j in range(i, 0, -1):
        r, prev = rows[j], rows[j - 1]
        if prev["mileage_km"] != r["mileage_km"] or prev["plug"] or r["plug"] or prev["soc"] < r["soc"] - 2:
            break
        if last - _seen(r) > timedelta(minutes=ROLLING_MIN) and r["soc"] - rows[j + 1]["soc"] < 3:
            break
        if prev["soc"] > r["soc"]:
            start, last = j - 1, _seen(r)
    return start


CHARGING = 1.0
CLOSE_MIN = 10  # un relevé pris en charge à moins de 10 min du départ ou de l'arrivée vaut encore


def _arrived(a, b) -> float | None:
    """Le % à l'arrivée quand le premier relevé garé est déjà branché ; None s'il ne dit plus rien du trajet."""
    if not b["plug"]:
        return b["soc"]
    if b["charge_state"] == CHARGING and _seen(b) - _seen(a) > timedelta(minutes=CLOSE_MIN):
        return None
    return min(a["soc"], b["soc"])


def _unsure(rows: list, k: int) -> bool:
    """Parti d'une borne sans relevé récent : le % du départ est plus bas que le vrai."""
    r = rows[k]
    if r["plug"] and r["charge_state"] == CHARGING:
        return _seen(rows[k + 1]) - _seen(r) > timedelta(minutes=CLOSE_MIN)
    prev = rows[k - 1] if k else None
    return bool(prev and prev["plug"] and prev["charge_state"] == CHARGING and r["soc"] > prev["soc"]
                and _seen(r) - _seen(prev) > timedelta(minutes=2 * CLOSE_MIN))


def extract_drives(con, usable_kwh: float, temp_fn=None, route_fn=None, days: int = 120) -> int:
    """Reconstitue les trajets à partir des relevés et les enregistre (table `drive`).

    La température et la part d'autoroute déjà connues d'un trajet sont gardées : sans `temp_fn`, un recalcul les
    effaçait, et la conso par température restait vide (corrigé le 22/12/2026)."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = con.execute("SELECT * FROM vehicle_state WHERE ts >= ? AND mileage_km IS NOT NULL AND soc IS NOT NULL "
                       "AND COALESCE(source, '') <> ? ORDER BY ts", (since, BY_HAND)).fetchall()
    drives = []
    cur = None
    for i, (a, b) in enumerate(zip(rows, rows[1:])):
        dkm = b["mileage_km"] - a["mileage_km"]
        end = _arrived(a, b) if dkm > 0.5 else None
        if end is not None:
            if cur is None:
                k = _left_at(rows, i)
                cur = {"start": rows[k], "temps": [], "doubtful": _unsure(rows, k)}
            cur["end"], cur["soc"] = b, end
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
        dsoc = s["soc"] - d["soc"]
        if km < 3 or dsoc <= 0 or km > 900:
            continue
        hours = max(0.1, (datetime.fromisoformat(e["ts"]) - datetime.fromisoformat(s["ts"])).total_seconds() / 3600)
        # le même trajet, déjà en base : même départ, ou même arrivée (son départ avait été mal placé)
        old = con.execute("SELECT * FROM drive WHERE start_ts=? OR end_ts=? ORDER BY start_ts=? DESC LIMIT 1",
                          (s["ts"], e["ts"], s["ts"])).fetchone()
        temp, src = (old["temp_c"], old["temp_source"]) if old else (None, None)
        share = old["highway_share"] if old and old["end_ts"] == e["ts"] else None
        con.execute("DELETE FROM drive WHERE end_ts=? AND start_ts<>?", (e["ts"], s["ts"]))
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
                    "temp_source, highway_share, doubtful) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (s["ts"], e["ts"], km, dsoc / 100 * usable_kwh, s["soc"], d["soc"], km / hours, temp, src, share,
                     int(d["doubtful"])))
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


def _per_100(rows: list[dict]) -> float | None:
    """kWh aux 100 km, sans les trajets dont le % de départ ou d'arrivée est douteux : leurs km restent dans le total."""
    sure = [r for r in rows if not r["doubtful"]]
    km = sum(r["km"] for r in sure)
    return round(sum(r["kwh"] for r in sure) / km * 100, 1) if km >= 20 else None


def by_temperature(con, since=None, until=None) -> list[dict]:
    out = []
    rows = _rows(con, since, until)
    for lo, hi, label in BINS:
        sel = [r for r in rows if r["temp_c"] is not None and lo <= r["temp_c"] < hi]
        km = sum(r["km"] for r in sel)
        kwh = sum(r["kwh"] for r in sel)
        out.append({"label": label, "lo": lo, "hi": hi, "km": round(km), "kwh": round(kwh, 1),
                    "drives": len(sel), "kwh_100": _per_100(sel)})
    return out


def by_road(con, since=None, until=None) -> list[dict]:
    out = []
    rows = _rows(con, since, until)
    for lo, hi, label in ROADS:
        sel = [r for r in rows if lo <= (r["highway_share"] or 0) < hi]
        out.append({"label": label, "km": round(sum(r["km"] for r in sel)), "kwh_100": _per_100(sel)})
    return out


def totals(con, since=None, until=None) -> dict:
    rows = _rows(con, since, until)
    km = sum(r["km"] for r in rows)
    kwh = sum(r["kwh"] for r in rows)
    return {"km": round(km), "kwh": round(kwh, 1), "drives": len(rows),
            "kwh_100": _per_100(rows)}


def _useful(con, highway_factor: float, since: str | None = None) -> list[dict]:
    """Les trajets qui renseignent sur la conso, l'effet de l'autoroute enlevé (`kwh` ramené à un usage mixte)."""
    out = []
    for r in _rows(con, since):
        if r["temp_c"] is None or r["km"] < MIN_KM or r["doubtful"]:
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
                           f"{km_all:.0f} km mesurés, il en faut {min_km} pour régler les prévisions sur ta conduite")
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
        # mesurée en hiver seulement, la base contient déjà le froid et sa pente tombe à zéro : elle effaçait celle du
        # profil (revue du 23/12/2026). D'ici là, `observed_base` règle la conso, et le froid reste celui du profil.
        note = f"{km_all:.0f} km mesurés ; il manque {80 - mild_km:.0f} km par temps doux pour régler l'effet du froid"
    return Calibration(round(base, 2), cold, hot, km_all, len(rows), not provisional, note)


def calibration_dict(c: Calibration) -> dict:
    return asdict(c)
