"""Bilan du mois : ce que la voiture a consommé, ce que la recharge a coûté, ce qu'on a bien
ou mal fait (débranché trop tard, charge bloquée, arrivée sur la réserve, préchauffages...).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import notify, stats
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


def report(svc, year: int, month: int) -> dict:
    start, end = month_bounds(year, month, svc.cfg["timezone"])
    s, e = _u(start), _u(end)
    stats.extract_drives(svc.con, svc.profile.usable_kwh, svc.temp_fn)
    tot = stats.totals(svc.con, s, e)
    sessions = [dict(r) for r in svc.con.execute(
        "SELECT * FROM charge_session WHERE start_ts >= ? AND start_ts < ? ORDER BY start_ts", (s, e))]
    kwh = sum(x["kwh"] or 0 for x in sessions)
    cost = sum(x["cost"] or 0 for x in sessions if x["cost"] is not None)
    kwh_priced = sum(x["kwh"] or 0 for x in sessions if x["cost"] is not None)
    by_station: dict[str, dict] = {}
    good, bad = [], []
    for x in sessions:
        b = by_station.setdefault(x["station_name"] or "inconnue", {"sessions": 0, "kwh": 0.0, "eur": 0.0})
        b["sessions"] += 1
        b["kwh"] += x["kwh"] or 0
        b["eur"] += x["cost"] or 0
        adv = json.loads(x["advice"] or "{}")
        if adv.get("unplug_by") and x["end_ts"]:
            late = (datetime.fromisoformat(x["end_ts"]) - datetime.fromisoformat(adv["unplug_by"])).total_seconds() / 60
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
        bad.append({"what": f"{stalls} charge(s) bloquée(s) détectée(s)", "eur": None})
    low = svc.con.execute("SELECT COUNT(*) FROM drive WHERE start_ts >= ? AND start_ts < ? AND soc_end < ?",
                          (s, e, svc.cfg["planning"]["reserve_pct"])).fetchone()[0]
    if low:
        bad.append({"what": f"{low} trajet(s) terminé(s) sous {svc.cfg['planning']['reserve_pct']} % de batterie",
                    "eur": None})
    hvac = svc.con.execute("SELECT COUNT(*) FROM scheduled_action WHERE kind='hvac_start' AND status='done' "
                           "AND due_ts >= ? AND due_ts < ?", (s, e)).fetchone()[0]
    if hvac:
        good.append(f"{hvac} préchauffage(s) automatique(s)")
    eur_kwh = cost / kwh_priced if kwh_priced else None
    saved = (REFERENCE_EUR_KWH - eur_kwh) * kwh_priced if eur_kwh is not None else None
    if saved and saved > 0:
        good.append(f"≈ {saved:.2f} € économisés par rapport au prix médian des bornes publiques".replace(".", ","))
    overstay_eur = sum(b["eur"] or 0 for b in bad)
    return {
        "month": f"{year}-{month:02d}",
        "label": f"{MOIS[month - 1]} {year}",
        "km": tot["km"],
        "kwh_used": tot["kwh"],
        "kwh_100": tot["kwh_100"],
        "sessions": len(sessions),
        "kwh_charged": round(kwh, 1),
        "eur": round(cost, 2),
        "eur_kwh": round(eur_kwh, 3) if eur_kwh is not None else None,
        "eur_100km": round(cost / tot["km"] * 100, 2) if tot["km"] and kwh_priced else None,
        "by_station": sorted([{"name": k, **{kk: round(vv, 2) for kk, vv in v.items()}} for k, v in by_station.items()],
                             key=lambda b: -b["kwh"]),
        "by_temperature": stats.by_temperature(svc.con, s, e),
        "by_road": stats.by_road(svc.con, s, e),
        "good": good,
        "bad": bad,
        "overstay_eur": round(overstay_eur, 2),
        "calibration": stats.calibration_dict(
            stats.calibrate(svc.con, highway_factor=svc.profile.consumption.highway_factor)),
    }


def summary_text(r: dict) -> str:
    def fr(x, d=1):
        return "?" if x is None else f"{x:.{d}f}".replace(".", ",")
    lines = [f"{r['km']} km, {fr(r['kwh_100'])} kWh/100 km.",
             f"{r['sessions']} recharges, {fr(r['kwh_charged'])} kWh, ≈ {fr(r['eur'], 2)} €"
             + (f" ({fr(r['eur_kwh'], 3)} €/kWh)." if r["eur_kwh"] else ".")]
    if r["bad"]:
        lines.append(f"À corriger : {len(r['bad'])} point(s)" + (f", ≈ {fr(r['overstay_eur'], 2)} € perdus."
                                                                 if r["overstay_eur"] else "."))
    if r["good"]:
        lines.append(f"Bien joué : {len(r['good'])} point(s).")
    return "\n".join(lines)


def maybe_send(svc, now: datetime | None = None) -> str:
    now = now or datetime.now(svc.tz)
    if now.day != 1 or now.hour < 9:
        return "rien"
    prev = (now.replace(day=1) - timedelta(days=1))
    key = f"monthly:{prev:%Y-%m}"
    if not notify.once(svc.con, key):
        return "déjà envoyé"
    r = report(svc, prev.year, prev.month)
    notify.send(svc.cfg["notify"], f"Bilan de {r['label']}", summary_text(r), 3, ["bar_chart"], None,
                [notify.action_view("Voir le bilan", svc.cfg["api"], f"/?m={r['month']}#/bilan")], kind="bilan")
    return "envoyé"
