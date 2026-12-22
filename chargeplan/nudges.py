"""Les coups de pouce du quotidien, avec trois choix à chaque fois : oui, plus tard, non.

1. **Le rappel du soir** (20 h par défaut) : la voiture n'est pas branchée et la batterie est sous le seuil
   (50 %) ou sous ce que demande un trajet des 36 prochaines heures :
   « Hey pépère, t'aurais pas oublié de charger la bagnole ? », avec le %, la borne la plus proche et sa
   disponibilité. Boutons : *Dans 1 h*, *Autre heure…*, *Pas ce soir*.
2. **La question du branchement** : 5 min après le branchement, le résumé de la charge et « je te rappelle
   de venir la débrancher ? ». Boutons : *Oui, à 23:40* (quand l'objectif sera atteint), *Autre heure…*,
   *Non merci*.

3. **La veille d'un trajet** (18 h) : chaque départ du lendemain, même si la batterie suffit, qu'il soit noté dans
   l'appli ou dans le calendrier de la voiture.

Chaque rappel reporté revérifie la situation avant de partir : si la voiture a été branchée entre-temps,
ou débranchée, il ne part pas.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, time, timedelta

from . import db, notify, session
from .chargers import haversine_km
from .energy import fr
from .vehicle import latest_state

log = logging.getLogger(__name__)

EVENING_PREFIX = "soir:"


def _hm(s: str) -> time:
    h, m = s.split(":")[:2]
    return time(int(h), int(m))


def _local(svc, d: datetime) -> datetime:
    return d.astimezone(svc.tz)


# --------------------------------------------------------------------------- rappel du soir


def where_is_car(svc, st) -> tuple[bool | None, float | None]:
    """(loin de la maison ?, distance en km). None : position de la voiture ou de la maison inconnue."""
    home = svc.home_place()
    if not home or st is None or st.lat is None or st.lon is None:
        return None, None
    d = haversine_km(st.lat, st.lon, home.lat, home.lon)
    return d > svc.cfg["evening"]["away_km"], d


def evening_reason(svc, now: datetime) -> tuple[bool, str, object]:
    """(faut-il rappeler, pourquoi, dernier état). Ne regarde pas l'heure.

    Le rappel compte surtout loin de la maison (décision d'Augustin, 6/12/2026) : là-bas, seuil normal
    (50 %) et surtout « assez pour rentrer ». À la maison (7/12/2026 : « pas aller charger le lundi matin alors
    qu'on n'a rien de prévu ») : seulement si la batterie est vraiment basse (25 %), si un trajet l'exige, ou si
    la batterie prévue à ton rythme conseille de brancher ce soir.
    Position inconnue : on fait comme si la voiture était loin (le cas le plus prudent).
    """
    st = latest_state(svc.con)
    if st is None or st.soc is None:
        return False, "batterie inconnue", st
    if st.plugged or session.open_session(svc.con):
        return False, "déjà branchée", st
    c = svc.cfg["evening"]
    away, _ = where_is_car(svc, st)
    threshold = c["below_pct_home"] if away is False else c["below_pct"]
    why = f"sous {threshold} %" if st.soc < threshold else ""
    if away:
        try:
            back = svc.plan("maison", origin=f"{st.lat},{st.lon}", soc=st.soc)
            if st.soc < back.soc_target:
                why = (f"pour rentrer à la maison il en faut {back.soc_target:.0f} % "
                       f"({back.distance_km:.0f} km, {back.temp_c:.0f} °C)")
        except Exception:  # noqa: BLE001  (itinéraire injoignable : le seuil suffit)
            log.debug("trajet de retour incalculable", exc_info=True)
    try:
        need = svc.upcoming_need(36)
    except Exception:  # noqa: BLE001  (agenda ou itinéraire injoignable : le seuil suffit)
        log.debug("besoin des prochains trajets indisponible", exc_info=True)
        need = None
    if need and st.soc < need.soc:
        why = f"il te faut {need.soc:.0f} % pour {need.why}"
    if not why and away is False:
        try:
            from . import insights
            fc = insights.forecast(svc, now, days=2)
            cb = (fc or {}).get("charge_by")
            if cb and cb.get("advise") and datetime.fromisoformat(cb["advise"]).astimezone(svc.tz).date() <= now.date():
                why = f"à ton rythme, tu passeras {cb['reason']}"
        except Exception:  # noqa: BLE001
            log.debug("batterie prévue indisponible", exc_info=True)
    return bool(why), why, st


def evening_kind(svc, st) -> str:
    """Famille de la notification (réglable) : à la maison ou dehors (position inconnue : dehors, par prudence)."""
    away, _ = where_is_car(svc, st)
    return "soir_maison" if away is False else "soir_dehors"


def _nearest_line(svc, st) -> str:
    """« La plus proche : Izivia, Rue de l'Exemple (Lyon), 1/2 libre, 250 m, ≈ 0,55 €/kWh. »"""
    if st is None or st.lat is None:
        place = svc.home_place()
        if not place:
            return ""
        where = (place.lat, place.lon)
    else:
        where = (st.lat, st.lon)
    try:
        res = svc.nearby(where, radius_km=svc.cfg["evening"]["nearby_km"], soc_from=st.soc if st else None,
                         soc_to=80, limit=1)
    except Exception:  # noqa: BLE001
        log.debug("bornes proches indisponibles", exc_info=True)
        return ""
    if not res:
        return ""
    e = res[0]
    rt = e["realtime"]
    dispo = f", {rt['free']}/{rt['total']} libre{'s' if rt['free'] > 1 else ''}" if rt["total"] else ""
    dist = f"{e['distance_km'] * 1000:.0f} m" if e["distance_km"] < 1 else f"{fr(e['distance_km'])} km"
    prix = f", ≈ {fr(e['eur_kwh'], 2)} €/kWh" if e.get("eur_kwh") is not None else ""
    return f"La plus proche : {e['name']}, à {dist} : {e['mode']} {e['announced_kw']:g} kW{dispo}{prix}."


def evening_message(svc, st, why: str, snoozed: bool = False) -> tuple[str, str]:
    km = f" (≈ {st.autonomy_km:.0f} km)" if st.autonomy_km else ""
    title = ("Toujours pas branchée !" if snoozed
             else "Hey pépère, t'aurais pas oublié de charger la bagnole ?")
    body = f"Batterie à {st.soc:.0f} %{km} : {why}."
    near = _nearest_line(svc, st)
    return title, body + (f"\n{near}" if near else "")


def evening_actions(svc, key: str) -> list:
    api = svc.cfg["api"]
    return [notify.action_http("Dans 1 h", api, f"/api/reminders/snooze?key={key}&minutes=60"),
            notify.action_view("Autre heure…", api, f"/rappel?key={key}"),
            notify.action_http("Pas ce soir", api, f"/api/reminders/off?key={key}")]


def evening_tick(svc, now: datetime | None = None) -> str:
    c = svc.cfg["evening"]
    if not c["enabled"]:
        return "désactivé"
    now = _local(svc, now or datetime.now(svc.tz))
    if not (_hm(c["time"]) <= now.time() < _hm(c["until"])):
        return "rien"
    day = now.date().isoformat()
    if db.get_meta(svc.con, f"evening:{day}"):
        return "déjà fait"
    ok, why, st = evening_reason(svc, now)
    db.set_meta(svc.con, f"evening:{day}", "envoyé" if ok else "pas besoin")
    if not ok:
        return "pas besoin"
    key = f"{EVENING_PREFIX}{day}"
    title, body = evening_message(svc, st, why)
    notify.schedule(svc.con, key, now, title, body, 4, ["electric_plug"], evening_actions(svc, key), "evening",
                    kind=evening_kind(svc, st))
    svc.reminders_tick(now)
    return "envoyé"


# --------------------------------------------------------------------------- la veille d'un trajet
# 22/12/2026 : « est-ce que je vais pas rater la date ? » Jusque-là, un trajet ne faisait parler de lui que si la batterie
# ne suffisait pas.


def trip_alerts(svc) -> dict:
    """Ce qui partira vraiment pour un trajet, réglages compris : l'appli l'écrit en clair là où on le note."""
    from . import insights
    on = insights.notif_prefs(svc.con)
    ready = bool(svc.cfg["notify"].get("topic"))
    at = svc.cfg["planning"].get("eve_time")
    return {"ready": ready, "eve_at": at if ready and at and on["veille"] else None, "battery": ready and on["trajet"]}


def _hour_text(d: datetime) -> str:
    return f"{d.hour} h" + (f" {d.minute:02d}" if d.minute else "")


def eve_message(svc, t: dict) -> tuple[str, str, int]:
    """(titre, texte, priorité) : la date d'abord, puis ce qu'il en est de la batterie."""
    from .service import km_text
    dep, p = _local(svc, datetime.fromisoformat(t["depart"])), t.get("plan")
    what = t["title"] + (" (retour)" if t.get("leg") == "retour" else "")
    if p is None:  # sans la route, l'heure d'un événement ordinaire est celle de l'arrivée
        title = f"Demain : {what}" if t.get("all_day") else f"Demain à {_hour_text(dep)} : {what}"
        return title, "Je n'ai pas pu calculer la route : vérifie ta batterie avant de partir.", 3
    title = f"Demain : {what}" if t.get("all_day") else f"Demain, départ à {_hour_text(dep)} : {what}"
    lines, prio = [], 3
    if p.verdict == "ok":
        lines.append(f"Tu as assez de batterie : {p.soc_now:.0f} %, il t'en faut {p.soc_target:.0f} % "
                     f"({km_text(p.distance_km, t.get('round_trip'))}).")
    else:
        lines += [p.headline, *p.advice]
        prio = 3 if p.verdict in ("inconnu", "en_charge", "retour") else 4
    if t.get("needs_place"):
        lines.append("Lieu deviné d'après le titre : précise-le dans Trajets.")
    return title, "\n".join(lines), prio


def eve_tick(svc, now: datetime | None = None) -> list[str]:
    """Un rappel par départ du lendemain, une seule fois. ntfy injoignable : réessayé jusqu'à `eve_until`."""
    c, cfg = svc.cfg["planning"], svc.cfg["notify"]
    now = _local(svc, now or datetime.now(svc.tz))
    if not c.get("eve_time") or not (_hm(c["eve_time"]) <= now.time() < _hm(c["eve_until"])):
        return []
    if not cfg.get("topic") or not notify.allowed("veille"):
        return []
    from .service import trip_alert_key, trip_stage
    since = datetime.combine(now.date(), _hm(c["eve_time"]), now.tzinfo)
    url = notify.click_url(svc.cfg["api"], "/#/trajets")
    sent = []
    for t in svc.upcoming_trip_list(36, now=now):
        dep = _local(svc, datetime.fromisoformat(t["depart"]))
        if not t.get("reminded") or dep.date() != now.date() + timedelta(days=1):
            continue
        if t.get("noted_ts") and _local(svc, datetime.fromisoformat(t["noted_ts"])) >= since:
            continue  # tu viens de le noter : pas la peine de te le rappeler dans la minute
        # déplacé à un autre jour : rappelé de nouveau la veille. Le jour d'un événement est déjà dans son identifiant ;
        # son heure de départ, elle, se recalcule avec la route et ne doit pas faire un second rappel
        key = f"veille:{t['id']}" + (f":{t['depart']}" if t["source"] == "semaine" else "")
        if svc.con.execute("SELECT 1 FROM alert_sent WHERE key=?", (key,)).fetchone():
            continue
        title, body, prio = eve_message(svc, t)
        if not notify.send(cfg, title, body, prio, ["calendar"], url, kind="veille"):
            continue
        notify.once(svc.con, key)
        sent.append(key)
        p = t.get("plan")
        if p:  # l'état de la batterie vient d'être dit : pas la même alerte dans la foulée
            hours = (datetime.fromisoformat(p.depart) - now).total_seconds() / 3600
            notify.once(svc.con, trip_alert_key(t, p, trip_stage(hours)))
    return sent


# --------------------------------------------------------------------------- question du branchement


def ask_key(sid: int) -> str:
    return f"sess{sid}:ask"


def unplug_key(sid: int) -> str:
    return f"sess{sid}:unplug"


def schedule_plug_question(svc, sid: int, adv, name: str, now: datetime, extra: str = "", delay_min: int = 5) -> None:
    """5 min après le branchement : le résumé de la charge, et « je te rappelle de venir la débrancher ? »."""
    from .optimize import summary_fr
    api = svc.cfg["api"]
    _, body = summary_fr(adv, name)
    first = (notify.action_http(f"Oui, à {_local(svc, adv.eta_target):%H:%M}", api,
                                f"/api/session/remind?sid={sid}&at=target")
             if adv.eta_target else
             notify.action_http("Oui, dans 1 h", api, f"/api/session/remind?sid={sid}&minutes=60"))
    notify.schedule(svc.con, ask_key(sid), now + timedelta(minutes=delay_min), f"Branchée à {name}",
                    body + extra + "\nJe te rappelle de venir la débrancher ?", 3, ["electric_plug"],
                    [first, notify.action_view("Autre heure…", api, f"/rappel?key={ask_key(sid)}"),
                     notify.action_http("Non merci", api, f"/api/session/remind?sid={sid}&off=1")],
                    f"plugged:{sid}", kind="branchement")


def unplug_actions(svc, sid: int) -> list:
    api = svc.cfg["api"]
    return [notify.action_http("Dans 15 min", api, f"/api/reminders/snooze?key={unplug_key(sid)}&minutes=15"),
            notify.action_view("Autre heure…", api, f"/rappel?key={unplug_key(sid)}"),
            notify.action_http("C'est fait", api, f"/api/session/remind?sid={sid}&off=1")]


def remind_unplug(svc, sid: int, at: str | None = None, minutes: float | None = None,
                  until: datetime | None = None, off: bool = False, now: datetime | None = None,
                  soc: float | None = None) -> dict:
    """Le choix fait depuis la notification ou la page : à l'objectif, dans X min, à telle heure, ou non."""
    now = now or datetime.now(svc.tz)
    sess = svc.con.execute("SELECT * FROM charge_session WHERE id=?", (sid,)).fetchone()
    if not sess:
        raise ValueError("session inconnue")
    notify.cancel(svc.con, ask_key(sid))
    if off:
        svc.con.execute("UPDATE charge_session SET remind='off' WHERE id=?", (sid,))
        svc.con.commit()
        notify.cancel(svc.con, unplug_key(sid))
        return {"remind": "off"}
    adv = json.loads(sess["advice"] or "{}")
    if soc is not None:  # « quand elle sera à 90 % »
        from . import insights
        m = insights.milestones(svc, now, steps=(int(soc),)) or {}
        step = next(iter(m.get("steps") or []), None)
        if not step:
            raise ValueError(f"palier de {soc:.0f} % déjà atteint ou incalculable")
        due, mode = datetime.fromisoformat(step["at"]), "time"
    elif at == "target":
        if not adv.get("eta_target"):
            raise ValueError("heure d'arrivée à l'objectif inconnue")
        due, mode = datetime.fromisoformat(adv["eta_target"]), "target"
    elif until is not None:
        due, mode = until, "time"
    else:
        due, mode = now + timedelta(minutes=minutes or 60), "time"
    name = sess["station_name"] or "la borne"
    dl = f" Avant {_local(svc, datetime.fromisoformat(adv['unplug_by'])):%H:%M} au plus tard." if adv.get("unplug_by") else ""
    title = (f"{adv.get('target_soc', sess['target_soc']):.0f} % atteints (prévu) : viens débrancher"
             if mode == "target" else "C'est l'heure de débrancher")
    notify.schedule(svc.con, unplug_key(sid), due, title, f"{name}.{dl}", 4, ["alarm_clock"],
                    unplug_actions(svc, sid), f"plugged:{sid}")
    svc.con.execute("UPDATE charge_session SET remind=? WHERE id=?", (mode, sid))
    svc.con.commit()
    return {"remind": mode, "at": _local(svc, due).isoformat(timespec="minutes")}


# --------------------------------------------------------------------------- report et arrêt (tous rappels)


def snooze(svc, key: str, minutes: float | None = None, until: datetime | None = None,
           now: datetime | None = None) -> datetime:
    now = now or datetime.now(svc.tz)
    due = until or now + timedelta(minutes=minutes or 60)
    r = notify.get(svc.con, key)
    if r is None:
        raise ValueError("rappel inconnu")
    if key.startswith(EVENING_PREFIX):
        db.set_meta(svc.con, f"evening:{key[len(EVENING_PREFIX):]}", "reporté")
    # un rappel reporté, c'est une alarme : priorité haute
    notify.reschedule(svc.con, key, due, priority=5)
    return due


def turn_off(svc, key: str) -> None:
    if key.startswith(EVENING_PREFIX):
        db.set_meta(svc.con, f"evening:{key[len(EVENING_PREFIX):]}", "pas ce soir")
    notify.cancel(svc.con, key)


def check(svc, condition: str, reminder: dict):
    """Au moment d'envoyer : la situation tient-elle toujours ? Peut aussi rafraîchir le message."""
    if condition == "evening":
        ok, why, st = evening_reason(svc, datetime.now(svc.tz))
        if not ok:
            return False
        # un rappel reporté (priorité 5) parle comme une relance
        title, body = evening_message(svc, st, why, snoozed=reminder.get("priority") == 5)
        return {"title": title, "body": body}
    if condition.startswith("plugged:"):
        sid = int(condition.split(":")[1])
        sess = session.open_session(svc.con)
        st = latest_state(svc.con)
        return bool(sess and sess["id"] == sid and st and st.plugged)
    return True


def context(svc, key: str) -> dict:
    """Ce que la page « Autre heure… » doit savoir pour proposer les bons choix."""
    r = notify.get(svc.con, key)
    if r is None:
        raise ValueError("rappel inconnu")
    kind = ("soir" if key.startswith(EVENING_PREFIX) else "session" if key.startswith("sess")
            else "stationnement" if key.startswith("parking:") else "autre")
    out = {"key": key, "title": r["title"], "body": r["body"], "due": r["due_ts"], "kind": kind}
    if kind == "stationnement":
        pk = svc.parking()
        out["parking"] = {k: pk.get(k) for k in ("end", "paused", "snooze_until", "next_reminder")} | {
            "hour": pk["settings"]["hour"]}
    if out["kind"] == "session":
        sid = int(key[4:].split(":")[0])
        sess = svc.con.execute("SELECT * FROM charge_session WHERE id=?", (sid,)).fetchone()
        adv = json.loads(sess["advice"] or "{}") if sess else {}
        out.update(sid=sid, open=bool(sess and not sess["end_ts"]), eta_target=adv.get("eta_target"),
                   target_soc=adv.get("target_soc"), unplug_by=adv.get("unplug_by"),
                   can_limit=bool(getattr(svc.provider(), "supports_limit", False)))
    return out

