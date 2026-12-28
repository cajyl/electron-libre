"""Tes données dans un tableur (24/12/2026) : les recharges et les trajets, en CSV comme Excel et Numbers l'ouvrent en français
(points-virgules, virgule décimale, heure d'ici). Les montants sont TTC, et le disent."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone

FOREVER = 36500   # jours


def _text(v) -> str:
    """Un nom de borne vient de la base nationale : s'il commence comme une formule, un tableur l'exécuterait."""
    s = " ".join(str(v or "").split())
    return f"'{s}" if s[:1] in ("=", "+", "-", "@") else s


def _num(v, digits: int = 1) -> str:
    if v is None:
        return ""
    s = f"{v:.{digits}f}"
    return (s.rstrip("0").rstrip(".") if digits == 1 else s).replace(".", ",")


def _when(svc, ts: str | None) -> str:
    if not ts:
        return ""
    t = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return f"{(t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(svc.tz):%d/%m/%Y %H:%M}"


def _csv(head: list[str], rows) -> str:
    out = io.StringIO()
    w = csv.writer(out, delimiter=";")
    w.writerow(head)
    w.writerows(rows)
    return "\ufeff" + out.getvalue()   # sans cette marque, Excel lit mal les accents


def charges(svc) -> str:
    return _csv(["Début", "Fin", "Borne", "Type", "% avant", "% après", "kWh", "Minutes", "Payé (€ TTC)", "Estimé (€ TTC)", "Note"], (
        (_when(svc, c["start_ts"]), _when(svc, c["end_ts"]), _text(c.get("station_name")), c.get("kind") or "", _num(c["soc_start"]),
         _num(c["soc_end"]), _num(c["kwh"]), _num(c["minutes"], 0), _num(c.get("paid_eur"), 2), _num(c.get("est_eur"), 2),
         _text(c.get("note"))) for c in svc.charge_history(FOREVER)))


def drives(svc) -> str:
    return _csv(["Départ", "Arrivée", "km", "kWh", "kWh/100 km", "% au départ", "% à l'arrivée", "Vitesse moyenne (km/h)", "Température (°C)"], (
        (_when(svc, d["start_ts"]), _when(svc, d["end_ts"]), _num(d["km"]), _num(d["kwh"]),
         _num(d["kwh"] / d["km"] * 100 if d["km"] and d["kwh"] is not None else None), _num(d["soc_start"]), _num(d["soc_end"]),
         _num(d["avg_kmh"], 0), _num(d["temp_c"])) for d in svc.con.execute("SELECT * FROM drive ORDER BY start_ts DESC")))
