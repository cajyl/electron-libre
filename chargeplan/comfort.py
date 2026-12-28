"""Préchauffage (ou clim) automatique avant chaque départ connu.

Départs pris en compte : agenda (heure de départ = début de l'événement - trajet - marge),
trajets déclarés dans la question de la semaine, « Je pars à 8 h 10 » saisi d'un clic, et les programmes (`programs.py`).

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
from urllib.parse import quote

from . import db, drive, notify, programs, security, vehicle
from .energy import heure
from .pricing import later

log = logging.getLogger(__name__)

HVAC_FRESH_MIN = 10  # un « en marche » remonté par la voiture il y a plus longtemps n'est plus affirmé
HVAC_KEEP_H = 3      # au-delà, un état ou une commande restés sans nouvelles ne disent plus rien


def note_command(svc, action: str, now: datetime | None = None) -> None:
    """Retient la dernière commande de clim envoyée (« start » ou « stop ») : la voiture ne confirme qu'à ses
    propres moments, parfois jamais (mesuré le 8/12/2026)."""
    now = now or datetime.now(timezone.utc)
    db.set_meta(svc.con, "hvac:cmd", json.dumps({"action": action, "ts": _utc(now)}))


def _hm(d: datetime, tz) -> str:
    return heure(d.astimezone(tz))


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
        _drop(svc, lambda r: not _asked(r["key"]))   # oubliés et non « écartés » : remis dès que le mode auto revient
    else:
        plan_comfort(svc, datetime.now(svc.tz))


def _asked(key: str) -> bool:
    """Un départ qu'il a noté lui-même (« Je pars à », un programme) : préparé même quand le mode auto est coupé."""
    return key.startswith(("hvac:dep", "hvac:prog"))


def _drop(svc, which) -> None:
    """Retire les lancements en attente que `which` désigne, avec leur annonce."""
    for r in svc.con.execute("SELECT * FROM scheduled_action WHERE kind='hvac_start' AND status='pending'").fetchall():
        if which(r):
            svc.con.execute("DELETE FROM scheduled_action WHERE key=?", (r["key"],))
            notify.cancel(svc.con, r["key"])
    svc.con.commit()


def forget(svc, prefix: str) -> None:
    """Oublie ce qui était prévu, ou écarté, pour un départ que tu viens de changer : on repart de zéro."""
    _drop(svc, lambda r: r["key"].startswith(prefix))
    for r in svc.con.execute("SELECT key FROM scheduled_action WHERE status='skipped'").fetchall():
        if r["key"].startswith(prefix):
            svc.con.execute("DELETE FROM scheduled_action WHERE key=?", (r["key"],))
    svc.con.commit()


def action_key(did: str, depart: datetime) -> str:
    """Un départ, un lancement : la clé dit le jour, pas l'heure. Une route recalculée décale le départ de quelques
    minutes, et avec l'heure dans la clé chaque recalcul ajoutait un lancement (revue du 23/12/2026)."""
    return f"hvac:{did}:{depart:%Y%m%d}"


NEAR = timedelta(minutes=programs.SAME_DEPARTURE_MIN)   # à moins de 45 min, c'est le même départ : une seule clim


def _depart_of(row) -> datetime | None:
    try:
        return datetime.fromisoformat(json.loads(row["payload"] or "{}")["depart"])
    except (KeyError, TypeError, ValueError):
        return None


def _served(svc, key: str, depart: datetime) -> bool:
    """Ce départ a déjà eu sa clim, ou son « Pas cette fois », sous une autre clé : l'identifiant d'un événement contient son
    heure, et un rendez-vous glissé de dix minutes lançait la clim deux fois (contre-relecture du 24/12/2026)."""
    for r in svc.con.execute("SELECT key, payload FROM scheduled_action WHERE kind='hvac_start' AND key != ? "
                             "AND status IN ('done', 'running', 'skipped')", (key,)):
        was = _depart_of(r)
        if was and abs(was - depart) <= NEAR:
            return True
    return False


def departures(svc, now: datetime, hours: float = 24, trips: bool = True, regular: bool = True) -> list[dict]:
    out = []

    def add(found: list[dict]) -> None:
        """Deux départs à moins de 45 min, c'est le même : le plus explicite l'emporte (« Je pars à », puis un trajet,
        puis un programme)."""
        for d in sorted(found, key=lambda d: d["depart"]):
            if all(abs(d["depart"] - x["depart"]) > NEAR for x in out):
                out.append(d)

    noted = []
    end = (now + timedelta(hours=hours)).isoformat()
    for r in svc.con.execute("SELECT * FROM departure WHERE depart_ts >= ? AND depart_ts <= ?",
                             (now.isoformat(), end)):
        noted.append({"id": f"dep{r['id']}", "title": r["title"] or "Départ",
                      "depart": datetime.fromisoformat(r["depart_ts"]), "manual": True,
                      "temp": r["temp_c"] if "temp_c" in r.keys() else None})
    out += noted   # chacun a été demandé : aucun n'en efface un autre
    if trips:   # une invitation d'un tiers ne lance jamais la clim ; une IA non plus, même par ce détour (23/12/2026)
        # ni un événement « journée entière » : son heure est supposée, la clim a chauffé pour rien le 24/12/2026
        add([{"id": t["id"], "title": t["title"], "depart": datetime.fromisoformat(t["depart"]), "manual": False}
             for t in svc.upcoming_trip_list(hours, now=now) if not t.get("invited") and not t.get("by_ai") and not t.get("all_day")])
    if regular:
        add(programs.departures(svc, now, hours))
    return sorted(out, key=lambda d: d["depart"])


def add_departure(svc, at: datetime, title: str | None = None, temp: float | None = None) -> dict:
    at = (at if at.tzinfo else at.replace(tzinfo=svc.tz)).astimezone(svc.tz)   # les départs se comparent en heure d'ici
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


def remove_departure(svc, did: int) -> None:
    svc.con.execute("DELETE FROM departure WHERE id=?", (did,))
    svc.con.commit()
    forget(svc, f"hvac:dep{did}:")
    plan_comfort(svc, datetime.now(svc.tz))   # un trajet à la même heure, dont ce départ avait pris la place, revient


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
            for d in departures(svc, now, hours=48, trips=False, regular=False)]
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
    planned, keep = [], set()
    home = svc.car_place() or svc.home_place()
    for d in departures(svc, now, hours=25, trips=auto_on(svc)):  # 25 : « 8 h 10 » dit à 8 h 07 vaut pour demain
        temp = svc.temp_fn(home.lat, home.lon, d["depart"]) if home else None
        lead, why = lead_minutes(temp, cfg)
        key = action_key(d["id"], d["depart"])
        if lead is None:
            continue
        keep.add(key)
        start = later(d["depart"], -lead)
        row = svc.con.execute("SELECT * FROM scheduled_action WHERE key=?", (key,)).fetchone()
        was = _depart_of(row) if row else None
        if was and abs(was - d["depart"]) > NEAR and row["status"] != "running":
            # le même trajet, à une autre heure du jour : ce qui a été annoncé, écarté ou lancé ne vaut plus pour lui
            svc.con.execute("DELETE FROM scheduled_action WHERE key=?", (key,))
            svc.con.execute("DELETE FROM reminder WHERE key=?", (f"{key}:ask",))
            row = None
        if row and row["status"] != "pending":
            continue
        if row is None and not d.get("manual") and _served(svc, key, d["depart"]):
            continue
        late = start < now - timedelta(minutes=2)
        if late:
            # « Je pars dans un quart d'heure » : trop tard pour le temps voulu, mais mieux vaut chauffer un peu
            if not d.get("manual") or row or d["depart"] < now + timedelta(minutes=5):
                continue
            start = now
        say = d.get("say") or d["title"]
        payload = {"temp": d.get("temp") or cfg["target_temp_c"], "title": d["title"], "say": say,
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
        q = quote(key, safe="")   # l'heure d'un trajet porte un « + », qu'une adresse lit comme une espace
        notify.schedule(svc.con, f"{key}:ask", start - timedelta(minutes=cfg["notice_min"]),
                        f"{_what(why)} à {heure(start)} pour {say}",
                        f"Départ à {heure(d['depart'])}, {why}. Lancement à {heure(start)} ({_deg(payload['temp'])} °C visés).",
                        3, ["fire" if "clim" not in why else "snowflake"], [
                            notify.action_http("Pas cette fois", api, f"/api/comfort/skip?key={q}"),
                            notify.action_http("Lancer maintenant", api, f"/api/comfort/start?key={q}"),
                        ], kind="prechauffage", expires=start)

    def stale(r) -> bool:
        """Prévu pour un départ qui n'existe plus : trajet déplacé, supprimé, ou temps devenu doux."""
        if r["key"] in keep:
            return False
        dep = _depart_of(r)
        if dep is not None and dep <= now:
            return False   # l'heure est passée sans lancement (serveur arrêté) : `run_due` le dira
        return svc.agenda_read or r["key"].startswith("hvac:prog")   # agenda injoignable : on ne sait pas, on garde
    _drop(svc, stale)
    return planned


def _deg(t: float) -> str:
    return f"{t:g}".replace(".", ",")


def _what(why: str | None) -> str:
    return "Clim" if "clim" in (why or "") else "Chauffage"


def skip(svc, key: str) -> bool:
    """« Pas cette fois ». False si rien de tel n'est prévu."""
    row = svc.con.execute("SELECT status FROM scheduled_action WHERE key=?", (key,)).fetchone()
    if not row:
        return False
    svc.con.execute("UPDATE scheduled_action SET status='skipped' WHERE key=? AND status='pending'", (key,))
    svc.con.commit()
    notify.cancel(svc.con, key)
    return row["status"] in ("pending", "skipped")


def _reserve(svc, key: str) -> bool:
    """Prend le lancement pour soi avant d'appeler Renault, dont la réponse peut tarder : le bouton et la tâche de fond ne
    l'envoient pas tous les deux."""
    n = svc.con.execute("UPDATE scheduled_action SET status='running' WHERE key=? AND status='pending'", (key,)).rowcount
    svc.con.commit()
    return n > 0


def _settle(svc, key: str, status: str, result: str | None = None) -> None:
    svc.con.execute("UPDATE scheduled_action SET status=?, result=COALESCE(?, result) WHERE key=?", (status, result, key))
    svc.con.commit()


def recover(svc) -> None:
    """Au démarrage : un lancement resté « en cours » a été coupé par l'arrêt du serveur, il redevient à faire."""
    svc.con.execute("UPDATE scheduled_action SET status='pending' WHERE status='running'")
    svc.con.commit()


BY_HAND_MIN = 30   # une clim lancée à la main vaut pour un départ dont la clim partait dans la demi-heure


async def start_now(svc, key: str | None = None, temperature: float | None = None) -> str:
    prov = svc.provider()
    if not getattr(prov, "supports_hvac", False):
        raise ValueError("ce fournisseur ne sait pas lancer le chauffage")
    if key and not _reserve(svc, key):
        row = svc.con.execute("SELECT status FROM scheduled_action WHERE key=?", (key,)).fetchone()
        if row and row["status"] in ("running", "done"):
            return "déjà lancé"
        key = None   # écarté, manqué ou oublié entre-temps : le bouton reste une demande, on lance
    payload = svc.con.execute("SELECT payload FROM scheduled_action WHERE key=?", (key,)).fetchone() if key else None
    temp = temperature or (json.loads(payload["payload"] or "{}").get("temp") if payload else None) \
        or svc.cfg["comfort"]["target_temp_c"]
    try:
        await prov.hvac_start(temp)
    except BaseException:
        if key:
            _settle(svc, key, "pending")   # raté : le lancement prévu garde sa chance
        raise
    note_command(svc, "start")
    soon = _utc(datetime.now(timezone.utc) + timedelta(minutes=BY_HAND_MIN))
    near = [r["key"] for r in svc.con.execute("SELECT key FROM scheduled_action WHERE kind='hvac_start' AND status='pending' "
                                              "AND due_ts <= ?", (soon,))]
    for k in [*([key] if key else []), *near]:
        _settle(svc, k, "done", "lancé à la demande")
        notify.cancel(svc.con, k)
    return "lancé"


AUTO_MIN_SOC = 30   # sous ce %, voiture débranchée, le mode auto ne lance pas la clim


GIVE_UP_MIN = 5   # Renault en panne : on réessaie chaque minute, jusqu'à 5 min avant le départ


async def run_due(svc, now: datetime | None = None) -> list[str]:
    now = now or datetime.now(timezone.utc)
    due = "SELECT * FROM scheduled_action WHERE kind='hvac_start' AND status='pending' AND due_ts <= ?"
    if not svc.con.execute(due, (_utc(now),)).fetchone():
        return []
    try:
        plan_comfort(svc, now.astimezone(svc.tz))   # le trajet a pu être déplacé ou supprimé depuis le dernier calcul
    except Exception as e:  # noqa: BLE001  (agenda ou météo en panne : on lance ce qui était prévu)
        log.warning("préchauffage, plan non revu : %s", security.safe(e))
    done = []

    def tell(r, *a, **kw) -> None:   # l'envoi rate : repris chaque minute, comme les autres messages (24/12/2026)
        notify.deliver(svc.con, svc.cfg["notify"], f"hvac-dit:{r['key']}:{r['due_ts']}", *a, kind="prechauffage", **kw)

    for r in svc.con.execute(due, (_utc(now),)).fetchall():
        p = json.loads(r["payload"] or "{}")
        key, say, what = r["key"], p.get("say") or p.get("title") or "ton départ", _what(p.get("why"))
        depart = _depart_of(r) or datetime.fromisoformat(r["due_ts"]) + timedelta(minutes=20)
        if not _asked(key) and not auto_on(svc):  # mode auto coupé entre-temps
            skip(svc, key)
            continue
        if depart <= now:
            _settle(svc, key, "missed")
            if now - depart < timedelta(hours=12):
                tell(r, f"{what} non lancé{'e' if what == 'Clim' else ''}",
                     f"Départ de {_hm(depart, svc.tz)} pour {say} : le serveur ne tournait pas à l'heure du lancement.", 2, ["car"])
            continue
        if drive.rolling(svc, now):
            _settle(svc, key, "skipped", "déjà en route")
            continue
        if not key.startswith("hvac:dep"):
            # lancement automatique : pas sur une batterie basse et débranchée (16/12/2026) ; un départ noté à la main
            # (« Je pars à ») reste servi, c'est une demande explicite
            soc, st = svc.soc_now()
            if st is not None and not st.plugged and soc is not None and soc < AUTO_MIN_SOC:
                _settle(svc, key, "skipped", f"batterie à {soc:.0f} %, débranchée")
                tell(r, f"{what} non lancé{'e' if what == 'Clim' else ''}",
                     f"Batterie à {soc:.0f} % et voiture débranchée : l'autonomie est gardée pour {say}.", 2, ["car"])
                continue
        if not _reserve(svc, key):
            continue   # le bouton vient de le lancer
        try:
            if svc.cfg["comfort"].get("dry_run"):
                result = "simulation"
            else:
                await svc.provider().hvac_start(p.get("temp", 21))
                note_command(svc, "start", now)
                result = "lancé"
        except Exception as e:  # noqa: BLE001
            log.warning("préchauffage : %s", security.safe(e))
            if vehicle.passing_error(e) and depart - now > timedelta(minutes=GIVE_UP_MIN):
                _settle(svc, key, "pending", security.safe(e))   # nouvel essai à la minute suivante
                continue
            _settle(svc, key, "failed", security.safe(e))
            tell(r, f"{what} non lancé{'e' if what == 'Clim' else ''}",
                 f"{vehicle.explain(e)} Départ à {_hm(depart, svc.tz)} pour {say}.", 4, ["warning"])
            continue
        except BaseException:   # arrêt du serveur pendant l'appel : à reprendre
            _settle(svc, key, "pending")
            raise
        _settle(svc, key, "done", result)
        # bouton « Arrêter » seulement si la table de renault-api documente l'arrêt pour ce modèle (Scénic : oui depuis 0.6.4)
        can_stop = svc.supports("actions/hvac-stop")
        tell(r, f"{what} lancé{'e' if what == 'Clim' else ''} pour {say}",
             f"{str(p.get('why', ''))[:1].upper()}{str(p.get('why', ''))[1:]}, {_deg(p.get('temp', 21))} °C visés. "
             "La voiture coupe d'elle-même.", 2, ["car"],
             actions=[notify.action_http("Arrêter", svc.cfg["api"], "/api/comfort/stop")] if can_stop else None)
        done.append(key)
    return done


def upcoming(svc) -> list[dict]:
    return [{**dict(r), "payload": json.loads(r["payload"] or "{}")} for r in svc.con.execute(
        "SELECT * FROM scheduled_action WHERE kind='hvac_start' ORDER BY due_ts DESC LIMIT 20")]
