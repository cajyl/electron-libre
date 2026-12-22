"""Préchauffage (ou clim) automatique avant chaque départ connu.

Départs pris en compte : agenda (heure de départ = début de l'événement - trajet - marge),
trajets déclarés dans la question de la semaine, et « Je pars à 8 h 10 » saisi d'un clic.

Déroulé pour un départ à 08:10 par 2 °C :
- 07:35 : notification « Je lance le chauffage à 07:50 (2 °C dehors) » avec
  [Pas cette fois] [Lancer maintenant] ;
- 07:50 : lancement (21 °C visés). La voiture coupe d'elle-même (durée non mesurée).
Si la voiture est branchée, l'énergie vient de la borne, pas de la batterie.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from . import db, notify, security

log = logging.getLogger(__name__)

HVAC_FRESH_MIN = 10  # un « en marche » remonté par la voiture il y a plus longtemps n'est plus affirmé
HVAC_KEEP_H = 3      # au-delà, un état ou une commande restés sans nouvelles ne disent plus rien


def note_command(svc, action: str, now: datetime | None = None) -> None:
    """Retient la dernière commande de clim envoyée (« start » ou « stop ») : la voiture ne confirme qu'à ses
    propres moments, parfois jamais (mesuré le 8/12/2026)."""
    now = now or datetime.now(timezone.utc)
    db.set_meta(svc.con, "hvac:cmd", json.dumps({"action": action, "ts": _utc(now)}))


def _hm(d: datetime, tz) -> str:
    d = d.astimezone(tz)
    return f"{d.hour} h {d.minute:02d}"


def hvac_view(svc, hvac: str | None, hvac_ts: str | None, now: datetime | None = None) -> dict:
    """L'état de la clim qu'on peut affirmer, pour les applis : `state` (on, on_stale, starting, stopping, off ou
    None si on ne sait rien), `label` (en clair, None s'il n'y a rien à dire) et `ts` (heure de l'état de la voiture).

    La voiture ne remonte l'état de sa clim qu'à ses propres moments : le 8/12/2026, une fois une minute après le
    lancement, puis plus rien pendant dix minutes, arrêt demandé compris. On n'affirme donc « en marche » que si
    l'état est récent, et une commande sans réponse est dite telle quelle.
    """
    now = now or datetime.now(timezone.utc)
    tz = svc.tz
    car_t = datetime.fromisoformat(hvac_ts.replace("Z", "+00:00")) if hvac_ts else None
    raw = db.get_meta(svc.con, "hvac:cmd")
    cmd = json.loads(raw) if raw else None
    cmd_t = datetime.fromisoformat(cmd["ts"]) if cmd else None
    keep = timedelta(hours=HVAC_KEEP_H)
    # une commande plus récente que le dernier état de la voiture : pas encore confirmée
    if cmd_t and now - cmd_t <= keep and (car_t is None or cmd_t > car_t):
        if cmd["action"] == "stop":
            return {"state": "stopping", "label": f"arrêt demandé à {_hm(cmd_t, tz)}, pas encore confirmé par la voiture",
                    "ts": hvac_ts}
        return {"state": "starting", "label": f"lancée à {_hm(cmd_t, tz)}, pas encore confirmée par la voiture",
                "ts": hvac_ts}
    if hvac == "on":
        if car_t and now - car_t <= timedelta(minutes=HVAC_FRESH_MIN):
            return {"state": "on", "label": "en marche", "ts": hvac_ts}
        if car_t and now - car_t <= keep:
            return {"state": "on_stale", "label": f"en marche à {_hm(car_t, tz)}, dernier état connu", "ts": hvac_ts}
        return {"state": None, "label": None, "ts": hvac_ts}  # trop vieux (ou sans heure) : on ne sait pas
    if hvac:
        return {"state": "off", "label": None, "ts": hvac_ts}
    return {"state": None, "label": None, "ts": hvac_ts}


def _utc(d: datetime) -> str:
    return d.astimezone(timezone.utc).isoformat(timespec="seconds")


def lead_minutes(temp_c: float | None, cfg: dict) -> tuple[int | None, str]:
    """Combien de minutes avant le départ lancer, et pourquoi. None = pas besoin."""
    if temp_c is None:
        return cfg["default_lead_min"], "température inconnue"
    if temp_c <= cfg["heat_below_c"]:
        lead = 30 if temp_c <= -5 else 25 if temp_c <= 0 else 20 if temp_c <= 5 else 15
        return lead, f"{temp_c:.0f} °C dehors"
    if temp_c >= cfg["cool_above_c"]:
        return (15 if temp_c >= 32 else 10), f"{temp_c:.0f} °C dehors (clim)"
    return None, f"{temp_c:.0f} °C dehors, pas besoin"


def auto_on(svc) -> bool:
    """Le mode auto : préparer la voiture avant chaque départ connu (calendrier, trajets), sans rien demander.
    Réglé dans les applis (8/12/2026) ; par défaut, ce que dit la config. Les départs notés à la main
    (« Je pars à 8 h 10 ») sont toujours préparés : c'est une demande explicite."""
    v = db.get_meta(svc.con, "comfort:auto")
    if v is None:   # jamais réglé dans une appli : éteint, sauf `comfort.auto: true` dans la config (16/12/2026)
        return bool(svc.cfg["comfort"]["enabled"] and svc.cfg["comfort"].get("auto"))
    return v == "1"


def set_auto(svc, on: bool) -> None:
    db.set_meta(svc.con, "comfort:auto", "1" if on else "0")
    if not on:  # les lancements déjà prévus pour le calendrier et les trajets sont annulés
        for r in svc.con.execute("SELECT key FROM scheduled_action WHERE kind='hvac_start' AND status='pending' "
                                 "AND key NOT LIKE 'hvac:dep%'").fetchall():
            skip(svc, r["key"])
    else:
        plan_comfort(svc, datetime.now(svc.tz))


def departures(svc, now: datetime, hours: float = 24, trips: bool = True) -> list[dict]:
    out = []
    if trips:
        for t in svc.upcoming_trip_list(hours, now=now):
            if t.get("invited"):
                continue   # une invitation d'un tiers ne lance jamais la clim (elle reste dans Trajets)
            out.append({"id": t["id"], "title": t["title"], "depart": datetime.fromisoformat(t["depart"]),
                        "manual": False})
    end = (now + timedelta(hours=hours)).isoformat()
    for r in svc.con.execute("SELECT * FROM departure WHERE depart_ts >= ? AND depart_ts <= ?",
                             (now.isoformat(), end)):
        out.append({"id": f"dep{r['id']}", "title": r["title"] or "Départ",
                    "depart": datetime.fromisoformat(r["depart_ts"]), "manual": True,
                    "temp": r["temp_c"] if "temp_c" in r.keys() else None})
    return sorted(out, key=lambda d: d["depart"])


def add_departure(svc, at: datetime, title: str | None = None, temp: float | None = None) -> dict:
    cur = svc.con.execute("INSERT INTO departure(depart_ts, title, created_ts, temp_c) VALUES(?,?,?,?)",
                          (at.isoformat(), title or "Départ", _utc(datetime.now(timezone.utc)), temp))
    svc.con.commit()
    plan_comfort(svc, datetime.now(svc.tz))
    did = cur.lastrowid
    row = svc.con.execute("SELECT * FROM scheduled_action WHERE key LIKE ? AND status='pending'",
                          (f"hvac:dep{did}:%",)).fetchone()
    tz = svc.tz
    if row:
        p = json.loads(row["payload"] or "{}")
        start = datetime.fromisoformat(row["due_ts"])
        detail = (f"Clim lancée à {_hm(start, tz)} pour ton départ de {_hm(at, tz)} ({p.get('why', '')}), "
                  f"{p.get('temp', 21):g} °C visés")
    else:
        home = svc.car_place() or svc.home_place()
        t = svc.temp_fn(home.lat, home.lon, at) if home else None
        _, why = lead_minutes(t, svc.cfg["comfort"])
        detail = (f"Départ de {_hm(at, tz)} noté : {why}, rien ne sera lancé"
                  if t is not None else f"Départ de {_hm(at, tz)} noté")
    return {"id": did, "depart": at.isoformat(timespec="minutes"), "planned": bool(row), "detail": detail}


def plan_view(svc, now: datetime | None = None) -> dict:
    """Ce que les applis montrent : le mode auto, les lancements prévus, les départs notés à la main."""
    now = now or datetime.now(svc.tz)
    cfg = svc.cfg["comfort"]
    planned = []
    for r in svc.con.execute("SELECT * FROM scheduled_action WHERE kind='hvac_start' AND status='pending' "
                             "AND due_ts >= ? ORDER BY due_ts", (_utc(now - timedelta(minutes=2)),)):
        p = json.loads(r["payload"] or "{}")
        planned.append({"key": r["key"], "title": p.get("title") or "Départ", "depart": p.get("depart"),
                        "start": r["due_ts"], "why": p.get("why"), "temp": p.get("temp"),
                        "manual": r["key"].startswith("hvac:dep")})
    deps = [{"id": int(d["id"][3:]), "title": d["title"], "depart": d["depart"].isoformat(timespec="minutes")}
            for d in departures(svc, now, hours=48, trips=False)]
    return {"auto": auto_on(svc), "available": bool(getattr(svc.provider(), "supports_hvac", False) or cfg.get("dry_run")),
            "target_temp_c": cfg["target_temp_c"], "heat_below_c": cfg["heat_below_c"],
            "cool_above_c": cfg["cool_above_c"], "planned": planned, "departures": deps}


def next_occurrence(svc, hhmm: str, now: datetime | None = None) -> datetime:
    now = now or datetime.now(svc.tz)
    h, m = map(int, hhmm.replace("h", ":").split(":")[:2])
    d = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return d if d > now + timedelta(minutes=5) else d + timedelta(days=1)


def plan_comfort(svc, now: datetime | None = None) -> list[str]:
    """(Re)programme le lancement pour chaque départ des prochaines 24 h."""
    cfg = svc.cfg["comfort"]
    if not cfg["enabled"] or not getattr(svc.provider(), "supports_hvac", False) and not cfg.get("dry_run"):
        return []
    now = now or datetime.now(svc.tz)
    api = svc.cfg["api"]
    planned = []
    home = svc.car_place() or svc.home_place()
    for d in departures(svc, now, hours=25, trips=auto_on(svc)):  # 25 : « 8 h 10 » dit à 8 h 07 vaut pour demain
        temp = svc.temp_fn(home.lat, home.lon, d["depart"]) if home else None
        lead, why = lead_minutes(temp, cfg)
        key = f"hvac:{d['id']}:{d['depart']:%Y%m%d%H%M}"
        if lead is None:
            continue
        start = d["depart"] - timedelta(minutes=lead)
        row = svc.con.execute("SELECT status FROM scheduled_action WHERE key=?", (key,)).fetchone()
        if row and row["status"] != "pending":
            continue
        late = start < now - timedelta(minutes=2)
        if late:
            # « Je pars dans un quart d'heure » : trop tard pour le temps voulu, mais mieux vaut chauffer un peu
            if not d.get("manual") or row or d["depart"] < now + timedelta(minutes=5):
                continue
            start = now
        payload = {"temp": d.get("temp") or cfg["target_temp_c"], "title": d["title"],
                   "depart": d["depart"].isoformat(), "why": why}
        svc.con.execute(
            "INSERT INTO scheduled_action(key, due_ts, kind, payload, created_ts) VALUES(?,?,?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET due_ts=excluded.due_ts, payload=excluded.payload "
            "WHERE scheduled_action.status='pending'",
            (key, _utc(start), "hvac_start", json.dumps(payload), _utc(now)))
        svc.con.commit()
        planned.append(key)
        if late:
            continue  # il vient de le demander : rien à confirmer
        notify.schedule(svc.con, f"{key}:ask", start - timedelta(minutes=cfg["notice_min"]),
                        f"{'Clim' if 'clim' in why else 'Chauffage'} à {start:%H:%M} pour {d['title']}",
                        f"Départ {d['depart']:%H:%M}, {why}. Je lance à {start:%H:%M} ({payload['temp']:g} °C visés).",
                        3, ["fire" if "clim" not in why else "snowflake"], [
                            notify.action_http("Pas cette fois", api, f"/api/comfort/skip?key={key}"),
                            notify.action_http("Lancer maintenant", api, f"/api/comfort/start?key={key}"),
                        ], kind="prechauffage")
    return planned


def skip(svc, key: str) -> None:
    svc.con.execute("UPDATE scheduled_action SET status='skipped' WHERE key=? AND status='pending'", (key,))
    svc.con.commit()
    notify.cancel(svc.con, key)


async def start_now(svc, key: str | None = None, temperature: float | None = None) -> str:
    temp = temperature or svc.cfg["comfort"]["target_temp_c"]
    prov = svc.provider()
    if not getattr(prov, "supports_hvac", False):
        raise ValueError("ce fournisseur ne sait pas lancer le chauffage")
    await prov.hvac_start(temp)
    note_command(svc, "start")
    if key:
        svc.con.execute("UPDATE scheduled_action SET status='done', result='lancé à la demande' WHERE key=?", (key,))
        svc.con.commit()
        notify.cancel(svc.con, key)
    return "lancé"


AUTO_MIN_SOC = 30   # sous ce %, voiture débranchée, le mode auto ne lance pas la clim


async def run_due(svc, now: datetime | None = None) -> list[str]:
    now = now or datetime.now(timezone.utc)
    done = []
    rows = svc.con.execute("SELECT * FROM scheduled_action WHERE status='pending' AND due_ts <= ?",
                           (_utc(now),)).fetchall()
    for r in rows:
        p = json.loads(r["payload"] or "{}")
        if r["kind"] != "hvac_start":
            continue
        if not r["key"].startswith("hvac:dep") and not auto_on(svc):  # mode auto coupé entre-temps
            skip(svc, r["key"])
            continue
        if now - datetime.fromisoformat(r["due_ts"]) > timedelta(minutes=20):
            svc.con.execute("UPDATE scheduled_action SET status='missed' WHERE key=?", (r["key"],))
            continue
        if not r["key"].startswith("hvac:dep"):
            # lancement automatique : pas sur une batterie basse et débranchée (16/12/2026) ; un départ noté à la main
            # (« Je pars à ») reste servi, c'est une demande explicite
            soc, st = svc.soc_now()
            if st is not None and not st.plugged and soc is not None and soc < AUTO_MIN_SOC:
                svc.con.execute("UPDATE scheduled_action SET status='skipped', result=? WHERE key=?",
                                (f"batterie à {soc:.0f} %, débranchée", r["key"]))
                notify.send(svc.cfg["notify"], "Préchauffage non lancé",
                            f"Batterie à {soc:.0f} % et voiture débranchée : je garde l'autonomie pour "
                            f"{p.get('title', 'ton départ')}.", 2, ["car"], kind="prechauffage")
                continue
        try:
            if svc.cfg["comfort"].get("dry_run"):
                result = "simulation"
            else:
                await svc.provider().hvac_start(p.get("temp", 21))
                note_command(svc, "start", now)
                result = "lancé"
            svc.con.execute("UPDATE scheduled_action SET status='done', result=? WHERE key=?", (result, r["key"]))
            # bouton « Arrêter » seulement si la table de renault-api documente l'arrêt pour ce modèle (Scénic : oui depuis 0.6.4)
            can_stop = svc.supports("actions/hvac-stop")
            notify.send(svc.cfg["notify"], f"Habitacle en route pour {p.get('title', 'ton départ')}",
                        f"{p.get('why', '')}, {p.get('temp', 21)} °C visés. La voiture coupe d'elle-même.", 2,
                        ["car"], None,
                        [notify.action_http("Arrêter", svc.cfg["api"], "/api/comfort/stop")] if can_stop else None,
                        kind="prechauffage")
            done.append(r["key"])
        except Exception as e:  # noqa: BLE001
            log.warning("préchauffage : %s", security.safe(e))
            svc.con.execute("UPDATE scheduled_action SET status='failed', result=? WHERE key=?",
                            (security.safe(e), r["key"]))
            notify.send(svc.cfg["notify"], "Préchauffage refusé par la voiture",
                        f"{e}. Batterie trop basse ? Lance-le depuis l'appli My Renault.", 4, ["warning"],
                        kind="prechauffage")
    svc.con.commit()
    return done


def upcoming(svc) -> list[dict]:
    return [{**dict(r), "payload": json.loads(r["payload"] or "{}")} for r in svc.con.execute(
        "SELECT * FROM scheduled_action WHERE kind='hvac_start' ORDER BY due_ts DESC LIMIT 20")]
