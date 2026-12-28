"""Les coups de pouce du quotidien, avec trois choix à chaque fois : oui, plus tard, non.

1. **Le rappel du soir** (20 h par défaut) : la voiture n'est pas branchée et la batterie est sous le seuil
   (50 %) ou sous ce que demande un trajet des 36 prochaines heures :
   « Voiture à brancher ce soir », avec le %, la borne la plus proche et sa disponibilité. Boutons : *Dans 1 h*, *Autre heure…*, *Pas ce soir*.
2. **La question du branchement** : 2 min après l'arrivée du courant, le résumé de la charge et l'heure de rappel
   proposée (`suggest`) : un peu avant l'heure limite s'il y en a une, le matin si la charge finit dans la nuit,
   sinon quand l'objectif sera atteint. Boutons : *Oui, à 7 h 45*, *Autre heure…*, *Non merci*. Sans courant au bout
   de 4 min, c'est « Branchée, mais elle ne charge pas » qui part (22/12/2026).

3. **La veille d'un trajet** (18 h) : chaque départ du lendemain, même si la batterie suffit, qu'il soit noté dans
   l'appli ou dans le calendrier de la voiture.

Chaque rappel reporté revérifie la situation avant de partir : si la voiture a été branchée entre-temps,
ou débranchée, il ne part pas.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, time, timedelta, timezone
from urllib.parse import quote

from . import db, notify, programs, session
from .chargers import haversine_km
from .energy import fr, heure
from .money import eur as euros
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
        need = svc.trip_need(36)
    except Exception:  # noqa: BLE001  (agenda ou itinéraire injoignable : le seuil suffit)
        log.debug("besoin des prochains trajets indisponible", exc_info=True)
        need = None
    asked = programs.need(svc, 24, now)   # un programme : la veille seulement, pas le samedi pour le lundi
    if asked and (need is None or asked.soc > need.soc):
        need = asked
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
    """La mieux classée des environs, pas forcément la plus proche : « Borne conseillée : Izivia, Rue de l'Exemple (Lyon), 1/2 libre, 250 m, ≈ 0,55 €/kWh. »"""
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
    prix = f", {euros(e['eur_kwh'])}/kWh" if e.get("eur_kwh") is not None else ""
    return f"Borne conseillée : {e['name']}, à {dist} : {e['mode']} {e['announced_kw']:g} kW{dispo}{prix}."


def evening_message(svc, st, why: str, snoozed: bool = False) -> tuple[str, str]:
    km = f" (environ {st.autonomy_km:.0f} km)" if st.autonomy_km else ""
    title = "Rappel : voiture à brancher" if snoozed else "Voiture à brancher ce soir"
    body = f"Batterie à {st.soc:.0f} %{km} : {why}."
    near = _nearest_line(svc, st)
    return title, body + (f"\n{near}" if near else "")


def evening_actions(svc, key: str) -> list:
    api = svc.cfg["api"]
    return [notify.action_http("Dans 1 h", api, f"/api/reminders/snooze?key={key}&minutes=60"),
            notify.action_view("Autre heure…", api, f"/rappel?key={key}"),
            notify.action_http("Pas ce soir", api, f"/api/reminders/off?key={key}")]


def evening_time(svc) -> str:
    """L'heure du rappel du soir : celle choisie dans l'appli, sinon celle de la configuration."""
    return db.get_meta(svc.con, "evening_time") or svc.cfg["evening"]["time"]


def set_evening_time(svc, hm: str) -> None:
    t = _hm(hm)
    if not time(16) <= t <= time(23):
        raise ValueError("rappel du soir : entre 16 h et 23 h")
    db.set_meta(svc.con, "evening_time", t.strftime("%H:%M"))


def notif_kinds(svc) -> list[tuple[str, str, str]]:
    """(famille, titre, ce que ça fait), avec l'heure du soir choisie."""
    at = heure(datetime.strptime(evening_time(svc), "%H:%M"))
    return [(k, t, h.replace("À 20 h", f"À {at}")) for k, (t, h, _) in notify.KINDS.items()]


def evening_soon(svc, now: datetime) -> bool:
    """Le rappel du soir va peut-être faire sonner un iPhone : on demande plus souvent à la voiture si elle est branchée."""
    from . import push
    at = datetime.combine(_local(svc, now).date(), _hm(evening_time(svc)), svc.tz)
    return -timedelta(minutes=EVENING_WAIT_MIN) <= at - now <= timedelta(minutes=10) and push.evening_alarm_on(svc)


EVENING_FRESH_MIN, EVENING_WAIT_MIN = 4, 12   # une alarme ne se déclenche que sur des nouvelles fraîches de la voiture


def _remember_trips(svc, now: datetime) -> None:
    """Les trajets à charger que ce rappel couvre : un trajet noté après lui n'a, lui, encore rien dit."""
    from .service import ACT
    try:
        trips = [t for t in svc.upcoming_trip_list(36, now=now) if t.get("plan") and t["plan"].verdict in ACT]
    except Exception:  # noqa: BLE001
        trips = []
    db.set_meta(svc.con, "evening:trips", _told_trips(now, trips))


def _told_trips(now: datetime, trips: list[dict]) -> str:
    return json.dumps({"day": now.date().isoformat(), "trips": {t["id"]: t["depart"] for t in trips}})


def evening_told(svc, trip: dict, now: datetime) -> bool:
    """Le rappel de ce soir a-t-il dit ce trajet ? Vrai jusqu'à 7 h : à minuit il était oublié, et le téléphone sonnait à 3 h.
    Avancé depuis de plus d'une heure, ou rappel jamais parti (envois en panne) : rien n'a été dit."""
    d, day = json.loads(db.get_meta(svc.con, "evening:trips") or "{}"), (now - timedelta(hours=7)).date().isoformat()
    then = d.get("trips", {}).get(trip["id"]) if d.get("day") == day else None
    if not then or datetime.fromisoformat(trip["depart"]) < datetime.fromisoformat(then) - timedelta(hours=1):
        return False
    r = notify.get(svc.con, f"{EVENING_PREFIX}{day}")
    lost = r and r["cancelled"] and not r["sent_ts"] and db.get_meta(svc.con, f"evening:{day}") != "pas ce soir"
    return not lost


def evening_heard(svc, st=None) -> bool:
    """Le rappel du soir arrivera-t-il jusqu'à toi ? Éteint dans tes réglages, il ne remplace aucune alerte de trajet."""
    return bool(svc.cfg["evening"]["enabled"]) and notify.allowed(evening_kind(svc, st or latest_state(svc.con)))


def evening_tick(svc, now: datetime | None = None) -> str:
    from . import push
    c = svc.cfg["evening"]
    if not c["enabled"] and not push.evening_alarm_on(svc):
        return "désactivé"
    now = _local(svc, now or datetime.now(svc.tz))
    at = _hm(evening_time(svc))
    if not at <= now.time() < max(_hm(c["until"]), at.replace(hour=at.hour + 1) if at.hour < 23 else time(23, 59)):
        return "rien"
    day = now.date().isoformat()
    if db.get_meta(svc.con, f"evening:{day}"):
        return "déjà fait"
    ok, why, st = evening_reason(svc, now)
    if not ok and not svc.agenda_read and now < datetime.combine(now.date(), at, now.tzinfo) + timedelta(minutes=45):
        return "attend le calendrier"   # injoignable : « pas besoin » serait dit sans connaître les trajets
    if ok and push.evening_alarm_on(svc) and now - _last_check(svc, st) > timedelta(minutes=EVENING_FRESH_MIN) \
            and now < datetime.combine(now.date(), at, now.tzinfo) + timedelta(minutes=EVENING_WAIT_MIN):
        return "attend des nouvelles de la voiture"   # branchée depuis cinq minutes, elle ne doit pas faire sonner
    db.set_meta(svc.con, f"evening:{day}", "envoyé" if ok else "pas besoin")
    if not ok:
        return "pas besoin"
    if evening_heard(svc, st):
        _remember_trips(svc, now)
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
    ready = notify.ready(svc.cfg["notify"])
    at = svc.cfg["planning"].get("eve_time")
    return {"ready": ready, "eve_at": at if ready and at and on["veille"] else None, "battery": ready and on["trajet"]}


def eve_message(svc, t: dict) -> tuple[str, str, int]:
    """(titre, texte, priorité) : la date d'abord, puis ce qu'il en est de la batterie."""
    dep, p = _local(svc, datetime.fromisoformat(t["depart"])), t.get("plan")
    what = t["title"] + (" (retour)" if t.get("leg") == "retour" else "")
    if p is None:  # sans la route, l'heure d'un événement ordinaire est celle de l'arrivée
        title = f"Demain : {what}" if t.get("all_day") else f"Demain à {heure(dep)} : {what}"
        return title, "Je n'ai pas pu calculer la route : vérifie ta batterie avant de partir.", 3
    title = f"Demain : {what}" if t.get("all_day") else f"Demain, départ à {heure(dep)} : {what}"
    lines, prio = [], 3
    if p.verdict == "ok":   # le % à l'arrivée ; « il t'en faut 51 % », marge comprise, se lisait comme un manque
        said = p.headline.removeprefix("Batterie suffisante : ")
        lines.append(f"{said[:1].upper()}{said[1:]}")
    else:
        lines += [p.headline, *p.advice]
        prio = 3 if p.verdict in ("inconnu", "en_charge", "retour") else 4
    if t.get("needs_place"):
        lines.append("Lieu deviné d'après le titre : précise-le dans Trajets.")
    from . import comfort
    if t.get("all_day") and comfort.auto_on(svc):
        lines.append("Pas d'heure dans ton calendrier : la clim ne partira pas toute seule. Donne l'heure avec « Je pars à ».")
    return title, "\n".join(lines), prio


def eve_tick(svc, now: datetime | None = None) -> list[str]:
    """Un rappel par départ du lendemain, une seule fois. ntfy injoignable : réessayé jusqu'à `eve_until`."""
    c, cfg = svc.cfg["planning"], svc.cfg["notify"]
    now = _local(svc, now or datetime.now(svc.tz))
    if not c.get("eve_time") or not (_hm(c["eve_time"]) <= now.time() < _hm(c["eve_until"])):
        return []
    if not notify.ready(cfg) or not notify.allowed("veille"):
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
        if notify.seen(svc.con, key):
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


EVENING_FROM, MORNING = time(21, 0), time(7, 30)   # entre les deux, personne ne ressort débrancher une charge lente


def suggest(svc, eta_target: datetime | None, unplug_by: datetime | None, now: datetime, dc: bool = False) -> dict | None:
    """L'heure de rappel à proposer. « Vers 21 h, c'est sûr que je ne vais pas ressortir » (22/12/2026) : quand la charge
    finit dans la nuit, on propose un peu avant l'heure limite, sinon le matin ; en charge rapide, tu es à côté."""
    limit = None
    if unplug_by:
        limit = _local(svc, unplug_by) - timedelta(minutes=svc.cfg["charging"]["unplug_margin_min"])
        limit = limit.replace(minute=limit.minute // 5 * 5, second=0, microsecond=0)   # 7 h 45, pas 7 h 46
        if limit <= now:
            limit = None
    if eta_target is None:
        return {"at": limit, "mode": "time", "why": "juste avant l'heure limite"} if limit else None
    eta = _local(svc, eta_target)
    if limit and limit < eta:
        return {"at": limit, "mode": "time", "why": "juste avant l'heure limite"}
    if not dc and (eta.time() >= EVENING_FROM or eta.time() < MORNING):
        if limit:
            return {"at": limit, "mode": "time", "why": "juste avant l'heure limite"}
        day = eta.date() + timedelta(days=1 if eta.time() >= EVENING_FROM else 0)
        return {"at": datetime.combine(day, MORNING, eta.tzinfo), "mode": "time", "why": "au matin, la charge finit cette nuit"}
    return {"at": eta, "mode": "target", "why": "quand l'objectif sera atteint"}


def _day_hour(svc, d: datetime, now: datetime) -> str:
    """« à 16 h 10 », « demain à 7 h 45 »."""
    d = _local(svc, d)
    return ("demain " if d.date() == _local(svc, now).date() + timedelta(days=1) else "") + f"à {heure(d)}"


def suggestion_query(s: dict) -> str:
    return "at=target" if s["mode"] == "target" else "until=" + quote(s["at"].isoformat(timespec="minutes"), safe="")


def plug_message(svc, sid: int, adv: dict, name: str, now: datetime, extra: str = "") -> tuple[str, str, list]:
    """(titre, texte, boutons) de la question du branchement, d'après le conseil du moment (`ChargeAdvice.to_dict`)."""
    api = svc.cfg["api"]
    at = lambda k: datetime.fromisoformat(adv[k]) if adv.get(k) else None  # noqa: E731
    eta, limit = at("eta_target"), at("unplug_by")
    # une bannière d'iPhone montre deux ou trois lignes : la vitesse, la fin, le prix, l'heure limite, la question.
    # Le pourquoi (tarif, ménager la batterie) est dans l'appli.
    there = eta is not None and eta <= now   # branchée au-dessus de l'objectif : rien à attendre, ni heure ni prix
    body = f"{name} : " + (f"déjà à {adv['target_soc']} %" if there else f"{adv['target_soc']} %"
                           + (f" vers {heure(_local(svc, eta))}" if eta else ""))
    if adv.get("cost_to_target") is not None and not there:
        body += f", environ {euros(adv['cost_to_target'])}"
    body += "."
    if limit:
        body += f" À débrancher avant {heure(_local(svc, limit))}."
    title = "Ça charge"
    if svc.con.execute("SELECT 1 FROM alert_sent WHERE key=?", (f"sess{sid}:lente",)).fetchone():
        # « Charge très lente » vient de donner la vitesse et la fin : deux messages à la même minute, et ils se contredisaient
        title, body = "Quand la débrancher ?", f"{name}." + (f" À débrancher avant {heure(_local(svc, limit))}." if limit else "")
    body += "".join(f"\nAttention : {w}." for w in adv.get("warnings") or []) + extra
    own = notify.get(svc.con, unplug_key(sid))
    if own and not own["cancelled"] and not own["sent_ts"]:   # gardé d'un branchement à l'autre : on le dit, sans redemander
        from . import push
        return title, (f"{body}\nTon rappel {_day_hour(svc, datetime.fromisoformat(own['due_ts']), now)} est gardé."
                       + (" Pour l'alarme, ouvre l'appli une fois." if push.alarm_wanted(svc.con) else "")), []
    s = suggest(svc, eta, limit, now, bool(adv.get("dc")))
    if s:
        first = notify.action_http(f"Oui, à {heure(s['at'])}", api, f"/api/session/remind?sid={sid}&{suggestion_query(s)}")
        ask = f"\nTe rappeler {_day_hour(svc, s['at'], now)} ?"
    else:
        first = notify.action_http("Oui, dans 1 h", api, f"/api/session/remind?sid={sid}&minutes=60")
        ask = "\nTe rappeler dans 1 h ?"
    return title, body + ask, [first, notify.action_view("Autre heure…", api, f"/rappel?key={ask_key(sid)}"),
                               notify.action_http("Non merci", api, f"/api/session/remind?sid={sid}&off=1")]


def schedule_plug_question(svc, sid: int, adv, name: str, now: datetime, extra: str = "", delay_min: int = 2,
                           priority: int = 3) -> None:
    """2 min après l'arrivée du courant (5 avant le 22/12/2026 : tu es déjà loin) : la confirmation que ça charge, le résumé,
    et l'heure de rappel proposée pour débrancher. Tout est refait au moment d'envoyer (`check`), avec la vitesse."""
    title, body, acts = plug_message(svc, sid, adv.to_dict(), name, now, extra)
    notify.schedule(svc.con, ask_key(sid), now + timedelta(minutes=delay_min), title, body, priority, ["electric_plug"], acts,
                    f"plugged:{sid}", kind="branchement")


NO_CHARGE_MIN = 4      # le temps de passer le badge et que la borne réponde
NO_CHARGE_WAIT = 10    # pas de nouveau relevé d'ici là : on attend encore un peu avant de parler


def schedule_no_charge(svc, sid: int, now: datetime) -> None:
    """Branchée sans courant : prévenir pendant que tu es encore à côté. Le texte se fait au moment d'envoyer. Le délai part
    du branchement vu par la voiture, pas de notre relevé."""
    sess = session.open_session(svc.con)
    since = session.plugged_since(svc, sess) if sess and sess["id"] == sid else now
    notify.schedule(svc.con, f"sess{sid}:nocharge", max(since + timedelta(minutes=NO_CHARGE_MIN), now + timedelta(minutes=1)),
                    "Branchée, mais elle ne charge pas", "", 5, None, None, f"nocharge:{sid}", kind="anomalie")


def no_charge_message(svc, sess: dict, st, status: str) -> tuple[str, str]:
    title = "Branchée, mais elle ne charge pas"
    name = sess["station_name"]
    if status == "planned":
        return title, (f"{name} : une charge programmée est réglée dans la voiture, elle attend son heure. Pour charger "
                       "tout de suite, passe en charge immédiate dans My Renault ou sur l'écran de la voiture.")
    return title, (f"{name} : aucun courant ne passe, {st.soc:.0f} % de batterie. Repasse ton badge, ou essaie une autre "
                   f"prise.{elsewhere_line(svc, st, sess.get('id_station'))}")


def _last_check(svc, st) -> datetime:
    """La dernière fois que Renault a répondu : un relevé enregistré, ou une petite question sans rien de neuf."""
    t = [datetime.fromisoformat(st.ts)]
    ok = db.get_meta(svc.con, "vehicle:last_ok")
    if ok:
        t.append(datetime.fromisoformat(ok))
    return max(x if x.tzinfo else x.replace(tzinfo=timezone.utc) for x in t)


def elsewhere_line(svc, st, exclude: str | None = None) -> str:
    """La meilleure borne libre à côté, pour ne pas faire le tour du quartier ; rien si on n'en connaît pas."""
    if st is None or st.lat is None:
        return ""
    try:
        found = svc.nearby((st.lat, st.lon), radius_km=svc.cfg["evening"]["nearby_km"], soc_from=st.soc, soc_to=80, limit=12)
    except Exception:  # noqa: BLE001
        log.debug("bornes proches indisponibles", exc_info=True)
        return ""
    for e in found:
        rt = e.get("realtime") or {}
        if e["id_station"] == exclude or not rt.get("free") or (e.get("reliability") or {}).get("usable") is False:
            continue
        dist = f"{round(e['distance_km'] * 1000, -1):.0f} m" if e["distance_km"] < 1 else f"{fr(e['distance_km'])} km"
        prix = f", environ {euros(e['eur_kwh'])} le kWh" if e.get("eur_kwh") is not None else ""
        return f"\nLibre à {dist} : {e['name']}, {e['announced_kw']:g} kW{prix}."
    return ""


def near_own_reminder(svc, sid: int, at: datetime, minutes: int = 20) -> bool:
    """Ton propre rappel de débranchement tombe-t-il à ce moment-là ? (trois messages en un quart d'heure, le 23/12/2026)"""
    r = notify.get(svc.con, unplug_key(sid))
    if not r or r.get("cancelled") or r.get("sent_ts"):
        return False
    return abs((datetime.fromisoformat(r["due_ts"]) - at).total_seconds()) <= minutes * 60


def alarms(svc, sess: dict) -> list[dict]:
    """Les moments où l'iPhone peut sonner comme un réveil (AlarmKit, 23/12/2026) : ton rappel, et le dernier moment avant
    que ça coûte. Le message « toujours branchée » reste un message. La charge finie, la liste est vide : l'iPhone annule."""
    why = {unplug_key(sess["id"]): "rappel", f"sess{sess['id']}:deadline-early": "limite"}
    return [{"at": r["due_ts"], "why": why[r["key"]]} for r in notify.pending(svc.con, f"sess{sess['id']}:") if r["key"] in why]


def unplug_due_soon(svc, now: datetime, minutes: int = 20) -> bool:
    """Un rappel de débranchement approche : on demande plus souvent à la voiture si elle est encore branchée, pour ne pas
    sonner pour rien."""
    sess = session.open_session(svc.con)
    return bool(sess) and any(timedelta(minutes=-2) <= datetime.fromisoformat(a["at"]) - now <= timedelta(minutes=minutes)
                              for a in alarms(svc, sess))


def unplug_actions(svc, sid: int) -> list:
    api = svc.cfg["api"]
    return [notify.action_http("Dans 15 min", api, f"/api/reminders/snooze?key={unplug_key(sid)}&minutes=15"),
            notify.action_view("Autre heure…", api, f"/rappel?key={unplug_key(sid)}"),
            notify.action_http("C'est fait", api, f"/api/session/remind?sid={sid}&off=1&done=1")]


def _unplug_body(svc, sess, due: datetime) -> str:
    """« Mairie. Au plus tard à 15 h 30. », l'heure limite seulement si elle est encore à venir quand ça sonne."""
    by = json.loads(sess["advice"] or "{}").get("unplug_by")
    limit = datetime.fromisoformat(by) if by else None
    return f"{sess['station_name'] or 'la borne'}." + (f" Au plus tard à {heure(_local(svc, limit))}." if limit and limit > due else "")


def remind_unplug(svc, sid: int, at: str | None = None, minutes: float | None = None,
                  until: datetime | None = None, off: bool = False, now: datetime | None = None,
                  soc: float | None = None, done: bool = False) -> dict:
    """Le choix fait depuis la notification ou la page : à l'objectif, dans X min, à telle heure, ou non. `done` : elle est
    débranchée, plus rien à surveiller."""
    now = now or datetime.now(svc.tz)
    sess = svc.con.execute("SELECT * FROM charge_session WHERE id=?", (sid,)).fetchone()
    if not sess:
        raise ValueError("session inconnue")
    notify.cancel(svc.con, ask_key(sid))
    adv = json.loads(sess["advice"] or "{}")
    name = sess["station_name"] or "la borne"
    limit = datetime.fromisoformat(adv["unplug_by"]) if adv.get("unplug_by") else None
    watch = lambda: limit and session.schedule_deadlines(svc, sid, limit, adv.get("unplug_reason"), name)  # noqa: E731
    if off:
        svc.con.execute("UPDATE charge_session SET remind='off' WHERE id=?", (sid,))
        svc.con.commit()
        notify.cancel(svc.con, unplug_key(sid))
        if done:
            notify.cancel(svc.con, f"sess{sid}:deadline")
        else:
            watch()   # ton rappel couvrait l'alerte d'avant l'heure limite : sans lui, elle revient
        return {"remind": "off"}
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
    title = (f"{adv.get('target_soc', sess['target_soc']):.0f} % prévus à cette heure"
             if mode == "target" else "C'est l'heure de débrancher")
    # un premier rappel a déjà sonné : on repart d'une ligne neuve, sinon le nouveau choix était accepté et oublié
    svc.con.execute("DELETE FROM reminder WHERE key=? AND sent_ts IS NOT NULL", (unplug_key(sid),))
    notify.schedule(svc.con, unplug_key(sid), due, title, _unplug_body(svc, sess, due), 4, ["alarm_clock"],
                    unplug_actions(svc, sid), f"plugged:{sid}")
    watch()
    svc.con.execute("UPDATE charge_session SET remind=? WHERE id=?", (mode, sid))
    svc.con.commit()
    return {"remind": mode, "at": _local(svc, due).isoformat(timespec="seconds")}


# --------------------------------------------------------------------------- report et arrêt (tous rappels)


def _open_unplug(svc, key: str) -> int | None:
    """La session en cours dont `key` est le rappel de débranchement."""
    sess = session.open_session(svc.con)
    return sess["id"] if sess and key == unplug_key(sess["id"]) else None


def snooze(svc, key: str, minutes: float | None = None, until: datetime | None = None,
           now: datetime | None = None) -> datetime:
    now = now or datetime.now(svc.tz)
    due = until or now + timedelta(minutes=minutes or 60)
    r = notify.get(svc.con, key)
    if r is None:
        sid = _open_unplug(svc, key)   # « 80 % atteints » propose « Dans 15 min » sans qu'un rappel ait été accepté avant
        if sid is None:
            raise ValueError("rappel inconnu")
        remind_unplug(svc, sid, until=due, now=now)
        return due
    if key.startswith(EVENING_PREFIX):
        db.set_meta(svc.con, f"evening:{key[len(EVENING_PREFIX):]}", "reporté")
    if (sid := _open_unplug(svc, key)) is not None:   # l'heure limite est peut-être passée d'ici là
        body = _unplug_body(svc, svc.con.execute("SELECT * FROM charge_session WHERE id=?", (sid,)).fetchone(), due)
        svc.con.execute("UPDATE reminder SET body=? WHERE key=?", (body, key))
    # un rappel reporté, c'est une alarme : priorité haute
    notify.reschedule(svc.con, key, due, priority=5)
    return due


def turn_off(svc, key: str) -> bool:
    """Arrête ce rappel-là. False s'il n'existe pas : une clé vide ou coupée les annulait tous (revue du 23/12/2026)."""
    r = notify.get(svc.con, key)
    if r is None:
        return False
    if key.startswith(EVENING_PREFIX):
        db.set_meta(svc.con, f"evening:{key[len(EVENING_PREFIX):]}", "pas ce soir")
    svc.con.execute("UPDATE reminder SET cancelled=1 WHERE key=? AND sent_ts IS NULL", (key,))
    svc.con.commit()
    return True


def check(svc, condition: str, reminder: dict, now: datetime | None = None):
    """Au moment d'envoyer : la situation tient-elle toujours ? Peut aussi rafraîchir le message, ou dire « attends »."""
    if condition.startswith("nocharge:"):
        sess, st = session.open_session(svc.con), latest_state(svc.con)
        if not sess or sess["id"] != int(condition.split(":")[1]) or not st:
            return False
        status = session.status_of(svc, sess, st)
        if status not in ("waiting", "planned"):
            return False
        # un seul relevé, celui du branchement : le courant a pu arriver depuis, on attend le suivant
        now = now or datetime.now(svc.tz)
        first = datetime.fromisoformat(sess["start_ts"])
        late = (now - datetime.fromisoformat(reminder["due_ts"])).total_seconds() / 60
        if status == "waiting" and (_last_check(svc, st) - first).total_seconds() < 90 and late < NO_CHARGE_WAIT:
            return "attends"
        title, body = no_charge_message(svc, sess, st, status)
        return {"title": title, "body": body}
    if condition.startswith("cut:"):
        sess, st = session.open_session(svc.con), latest_state(svc.con)
        if not sess or sess["id"] != int(condition.split(":")[1]) or not st or st.soc is None \
                or session.status_of(svc, sess, st) not in ("waiting", "error"):
            return False
        now = now or datetime.now(svc.tz)
        cut = datetime.fromisoformat(reminder["key"].split(":coupure:", 1)[1])
        late = (now - datetime.fromisoformat(reminder["due_ts"])).total_seconds() / 60
        if (_last_check(svc, st) - cut).total_seconds() < 60 and late < NO_CHARGE_WAIT:
            return "attends"
        return {"title": f"La charge s'est arrêtée à {st.soc:.0f} %",
                "body": f"{sess['station_name']} : la voiture est branchée, mais le courant ne passe plus. Regarde l'écran de la "
                        "borne ou l'appli de l'opérateur."}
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
        # prise inconnue (% écrit à la main, Renault en panne) : le rappel accepté sonne, un rappel de trop vaut mieux qu'un oubli
        ask = reminder["key"].endswith(":ask")
        if not (sess and sess["id"] == sid and st and (st.plugged or st.plug is None and not ask)):
            return False
        if reminder["key"] == unplug_key(sid) and sess.get("remind") == "target" and st.soc is not None and st.plugged:
            return {"title": f"Batterie à {st.soc:.0f} %, objectif {sess['target_soc']:.0f} %"}   # le vrai %, pas celui prévu
        if not ask:
            return True                # « viens la débrancher » vaut quoi que fasse la charge
        v = session.speed(svc, sess, st, now)
        if v["status"] is None:        # état inconnu (saisie à la main)
            return True
        if v["status"] in ("waiting", "silent", "error"):
            return "attends"           # « ça charge » ne part que si c'est vrai à cet instant
        if v["status"] != "charging":
            return False
        kw = v["kw"] or v["max_kw"]
        title, body, acts = plug_message(svc, sid, json.loads(sess["advice"] or "{}") or {"target_soc": sess["target_soc"]},
                                         sess["station_name"], now or datetime.now(svc.tz),
                                         "" if sess["id_station"] else session.UNKNOWN_STATION)
        if title == "Ça charge":
            title += (", mais très lentement" if v["tone"] == "bad" else "") + (f" : {session._fr(kw)} kW" if kw else "")
        return {"title": title, "body": body, "actions": acts}
    return True


def context(svc, key: str) -> dict:
    """Ce que la page « Autre heure… » doit savoir pour proposer les bons choix."""
    r = notify.get(svc.con, key)
    if r is None and _open_unplug(svc, key) is not None:   # rien d'accepté encore : la page sert à choisir l'heure
        r = {"title": "Quand la débrancher ?", "body": session.open_session(svc.con)["station_name"] or "", "due_ts": None}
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
                   suggestion=suggestion_view(svc, sess, adv) if sess else None,
                   can_limit=bool(getattr(svc.provider(), "supports_limit", False)))
    return out



def suggestion_view(svc, sess: dict, adv: dict, now: datetime | None = None) -> dict | None:
    """L'heure proposée, pour les applis : {at, label, query} (`query` : ce qu'on envoie à /session/remind)."""
    now, sess = now or datetime.now(svc.tz), dict(sess)
    when = lambda k: datetime.fromisoformat(adv[k]) if adv.get(k) else None  # noqa: E731
    s = suggest(svc, when("eta_target"), when("unplug_by"), now, bool(sess.get("dc")))
    if not s or s["at"] <= now:
        return None
    label = _day_hour(svc, s["at"], now)
    return {"at": s["at"].isoformat(timespec="minutes"), "label": f"{label[:1].upper()}{label[1:]}, {s['why']}",
            "query": suggestion_query(s)}
