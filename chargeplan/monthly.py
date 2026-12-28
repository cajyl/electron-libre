"""Bilan du mois : ce que la voiture a consommé, ce que la recharge a coûté, ce qu'on a bien
ou mal fait (débranché trop tard, charge bloquée, arrivée sur la réserve, préchauffages...).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import fuel, notify, stats
from .money import eur as euros
from .pricing import rates_at

MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
        "novembre", "décembre"]
# Médiane nationale sans abonnement, relevée en octobre 2026 (sert de point de comparaison)
REFERENCE_EUR_KWH = 0.44


def month_bounds(year: int, month: int, tz: str) -> tuple[datetime, datetime]:
    z = ZoneInfo(tz)
    start = datetime(year, month, 1, tzinfo=z)
    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=z)
    return start, end


def _u(d: datetime) -> str:
    return d.astimezone(timezone.utc).isoformat(timespec="seconds")


def _overstay_cost(svc, sess: dict, minutes: float) -> float | None:
    """Coût estimé du temps resté branché après l'heure limite."""
    adv = json.loads(sess["advice"] or "{}")
    if not adv.get("unplug_by"):
        return None
    from .chargers import pricing_for
    from .session import _station_row
    st = _station_row(svc, sess["id_station"])
    if not st:
        return None
    tariff, _, _, _ = pricing_for(svc.con, svc.rules, st, bool(sess["dc"]), datetime.fromisoformat(adv["unplug_by"]))
    if tariff is None:
        return None
    r = rates_at(tariff, datetime.fromisoformat(adv["unplug_by"]) + timedelta(minutes=1))
    per_h = max(r["eur_h_idle"], r["eur_h_charging"])
    return per_h * minutes / 60


def charges(svc, year: int, month: int) -> list[dict]:
    """Les recharges d'un mois (à l'heure d'ici), la dernière d'abord : tout ce que la voiture a vu, suivi par l'appli ou non.
    Le message du 1er, l'écran et une IA comptent la même chose (revue du 23/12/2026 : 3 recharges annoncées, 8 à l'écran).
    Une voiture qui ne donne pas son historique, ou une charge finie qu'il ne montre pas (compte à reconnecter, panne chez Renault) :
    celles que l'appli a suivies."""
    start, end = month_bounds(year, month, svc.cfg["timezone"])

    def at(v: str) -> datetime:
        t = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    days = max(0, (datetime.now(timezone.utc) - start).days) + 2
    history = svc.charge_history(days)
    out = [c for c in history if start <= at(c["start_ts"]) < end]
    known = bool(svc.con.execute("SELECT 1 FROM charge_history LIMIT 1").fetchone())
    margin = timedelta(minutes=45)     # comme `charge_history` : l'appli voit une charge à son relevé suivant

    def seen(x) -> bool:
        a, b = at(x["start_ts"]) - margin, at(x["end_ts"]) + margin
        return any(a <= at(c["end_ts"] or c["start_ts"]) and at(c["start_ts"]) <= b for c in history)
    for x in svc.con.execute("SELECT * FROM charge_session WHERE start_ts >= ? AND start_ts < ? ORDER BY start_ts DESC", (_u(start), _u(end))):
        if known and (not x["end_ts"] or seen(x)):
            continue
        kwh = x["kwh"] or 0
        minutes = round((at(x["end_ts"]) - at(x["start_ts"])).total_seconds() / 60) if x["end_ts"] else None
        out.append({"start_ts": x["start_ts"], "end_ts": x["end_ts"], "soc_start": x["start_soc"], "soc_end": x["last_soc"],
                    "kwh": round(kwh, 1), "kwh_grid": round(kwh, 1), "minutes": minutes, "avg_kw": None, "fast": bool(x["dc"]),
                    "kind": "avortée" if kwh < 0.5 else "rapide" if x["dc"] else "lente", "id_station": x["id_station"],
                    "station_name": x["station_name"], "station_source": "suivie par l'appli", "paid_eur": None, "est_eur": x["cost"]})
    return sorted(out, key=lambda c: at(c["start_ts"]), reverse=True)


def price(c: dict) -> float | None:
    """Ce qu'a coûté une recharge : le prix payé que tu as saisi, sinon l'estimation."""
    return c["paid_eur"] if c.get("paid_eur") is not None else c.get("est_eur")


def money_of(rows: list[dict]) -> dict:
    """Énergie et coût d'un lot de recharges. Une recharge avortée ne compte pas parmi celles « au prix inconnu »."""
    priced = [c for c in rows if price(c) is not None]
    eur, grid = sum(price(c) for c in priced), sum(c.get("kwh_grid") or c.get("kwh") or 0 for c in priced)
    return {"sessions": len(rows), "kwh_charged": round(sum(c.get("kwh") or 0 for c in rows), 1), "eur": round(eur, 2) if priced else None,
            "eur_kwh": round(eur / grid, 3) if priced and grid else None, "kwh_priced": round(grid, 1),
            "unpriced": sum(1 for c in rows if price(c) is None and (c.get("kwh") or 0) >= 0.5)}


def road_cost(rows: list[dict], kwh_100: float | None) -> float | None:
    """Euros aux 100 km : l'énergie mesurée en route, au prix moyen payé à la borne (pertes de la charge comprises). Le total du mois divisé
    par les kilomètres donnait 40 € aux 100 km un mois où les relevés avaient commencé après les charges (vu le 24/12/2026).
    Rien si plus de la moitié de l'énergie rechargée est sans prix."""
    known = [c for c in rows if price(c) is not None and c.get("kwh")]
    kwh = sum(c["kwh"] for c in known)
    if kwh_100 is None or not kwh or kwh * 2 < sum(c.get("kwh") or 0 for c in rows):
        return None
    return round(kwh_100 * sum(price(c) for c in known) / kwh, 2)


def _km(con, s: str, e: str) -> int:
    """Les kilomètres du mois au compteur : les petits trajets, trop courts pour la conso, manquaient (18 km sur 285)."""
    q = "SELECT mileage_km FROM vehicle_state WHERE mileage_km IS NOT NULL AND ts {} ORDER BY ts {} LIMIT 1"
    last = con.execute(q.format("< ? AND ts >= ?", "DESC"), (e, s)).fetchone()
    first = con.execute(q.format("< ?", "DESC"), (s,)).fetchone() or con.execute(q.format(">= ?", ""), (s,)).fetchone()
    return max(0, round(last[0] - first[0])) if first and last else 0


def _idle_minutes(con, sess, limit: datetime) -> float:
    """Minutes branchée sans charger après l'heure limite : tant qu'elle chargeait, rien n'était perdu."""
    end = datetime.fromisoformat(sess["end_ts"])
    ts = con.execute("SELECT MAX(ts) FROM vehicle_state WHERE charge_state=1.0 AND ts > ? AND ts <= ?", (_u(limit), _u(end))).fetchone()[0]
    return (end - max(limit, datetime.fromisoformat(ts) if ts else limit)).total_seconds() / 60


def _s(n: int) -> str:
    return "s" if n > 1 else ""


def report(svc, year: int, month: int) -> dict:
    start, end = month_bounds(year, month, svc.cfg["timezone"])
    s, e = _u(start), _u(end)
    stats.extract_drives(svc.con, svc.profile.usable_kwh, svc.temp_fn)
    tot = stats.totals(svc.con, s, e)
    km = max(tot["km"], _km(svc.con, s, e))
    rows = charges(svc, year, month)
    m = money_of(rows)
    cost_100 = road_cost(rows, tot["kwh_100"])
    by_station: dict[str, dict] = {}
    good, bad = [], []
    for c in rows:
        b = by_station.setdefault(c.get("station_name") or "inconnue", {"sessions": 0, "kwh": 0.0, "eur": 0.0})
        b["sessions"] += 1
        b["kwh"] += c.get("kwh") or 0
        b["eur"] += price(c) or 0
    for x in svc.con.execute("SELECT * FROM charge_session WHERE start_ts >= ? AND start_ts < ? ORDER BY start_ts", (s, e)):
        adv = json.loads(x["advice"] or "{}")
        if not adv.get("unplug_by") or not x["end_ts"] or (x["kwh"] or 0) < 0.5:
            continue
        late = _idle_minutes(svc.con, x, datetime.fromisoformat(adv["unplug_by"]))
        when = datetime.fromisoformat(x["start_ts"]).astimezone(svc.tz).strftime("%d/%m")
        if late > 5:
            c = _overstay_cost(svc, x, late)
            bad.append({"what": f"{when}, {x['station_name']} : débranchée {late:.0f} min après l'heure limite",
                        "eur": round(c, 2) if c is not None else None})
        else:
            good.append(f"{when}, {x['station_name']} : débranchée à temps")
    stalls = svc.con.execute("SELECT COUNT(*) FROM alert_sent WHERE key LIKE 'stall:%' AND ts >= ? AND ts < ?",
                             (s, e)).fetchone()[0]
    if stalls:
        bad.append({"what": f"{stalls} charge{_s(stalls)} bloquée{_s(stalls)}", "eur": None})
    low = svc.con.execute("SELECT COUNT(*) FROM drive WHERE start_ts >= ? AND start_ts < ? AND soc_end < ?",
                          (s, e, svc.cfg["planning"]["reserve_pct"])).fetchone()[0]
    if low:
        bad.append({"what": f"{low} trajet{_s(low)} terminé{_s(low)} sous {svc.cfg['planning']['reserve_pct']} % de batterie",
                    "eur": None})
    hvac = svc.con.execute("SELECT COUNT(*) FROM scheduled_action WHERE kind='hvac_start' AND status='done' "
                           "AND due_ts >= ? AND due_ts < ?", (s, e)).fetchone()[0]
    if hvac:
        good.append(f"{hvac} préchauffage{_s(hvac)} automatique{_s(hvac)}")
    saved = (REFERENCE_EUR_KWH - m["eur_kwh"]) * m["kwh_priced"] if m["eur_kwh"] is not None else 0
    if saved > 0:
        good.append(f"Environ {euros(saved)} économisés par rapport au prix médian des bornes publiques")
    return {
        "month": f"{year}-{month:02d}",
        "label": f"{MOIS[month - 1]} {year}",
        "km": km,
        "kwh_used": tot["kwh"],
        "kwh_100": tot["kwh_100"],
        **m,
        "saved_eur": round(saved, 2) if saved > 0 else None,
        "fuel": fuel.compare(svc, f"{year}-{month:02d}", km, None if cost_100 is None else cost_100 * km / 100),
        "eur_100km": cost_100,
        "charges": rows,
        "by_station": sorted([{"name": k, **{kk: round(vv, 2) for kk, vv in v.items()}} for k, v in by_station.items()],
                             key=lambda b: -b["kwh"]),
        "by_temperature": stats.by_temperature(svc.con, s, e),
        "by_road": stats.by_road(svc.con, s, e),
        "good": good,
        "bad": bad,
        "overstay_eur": round(sum(b["eur"] or 0 for b in bad), 2),
        "calibration": stats.calibration_dict(
            stats.calibrate(svc.con, highway_factor=svc.profile.consumption.highway_factor)),
    }


def summary_text(r: dict) -> str:
    """Le message du 1er : ce que l'écran du mois dit, en trois lignes. Une ligne sans rien à dire n'y est pas."""
    fr = lambda x: f"{x:.1f}".replace(".", ",")  # noqa: E731
    lines = []
    if r["km"]:
        lines.append(f"{r['km']} km" + (f", {fr(r['kwh_100'])} kWh/100 km." if r["kwh_100"] is not None else "."))
    n, unknown = r["sessions"], r.get("unpriced") or 0
    if n:
        t = f"{n} recharge{_s(n)}, {fr(r['kwh_charged'])} kWh"
        if r["eur"] is None:
            t += ", prix inconnu"
        else:
            t += f", environ {euros(r['eur'])}" + (f" ({euros(r['eur_kwh'], 3)}/kWh)" if r["eur_kwh"] else "")
            t += f", sauf {unknown} au prix inconnu" if unknown else ""
        lines.append(t + ".")
    if r["bad"]:
        rest = len(r["bad"]) - 1
        lines.append(f"À corriger : {r['bad'][0]['what']}" + (f" ({rest} autre{_s(rest)} dans l'appli)" if rest else "")
                     + (f", {euros(r['overstay_eur'])} perdus." if r["overstay_eur"] else "."))
    if r.get("saved_eur"):
        lines.append(f"Environ {euros(r['saved_eur'])} de moins qu'au prix médian des bornes publiques.")
    return "\n".join(lines)


def maybe_send(svc, now: datetime | None = None) -> str:
    now = now or datetime.now(svc.tz)
    if now.day > 3 or now.hour < 9:   # le 1er, ou le lendemain si le serveur était arrêté
        return "rien"
    prev = (now.replace(day=1) - timedelta(days=1))
    key = f"monthly:{prev:%Y-%m}"
    if notify.seen(svc.con, key):
        return "déjà envoyé"
    r = report(svc, prev.year, prev.month)
    if not r["sessions"] and not r["km"]:
        return "mois vide"
    notify.deliver(svc.con, svc.cfg["notify"], key, f"Bilan de {r['label']}", summary_text(r), 3, ["bar_chart"], None,
                   [notify.action_view("Voir le bilan", svc.cfg["api"], f"/?m={r['month']}#/bilan")], kind="bilan")
    return "envoyé"
