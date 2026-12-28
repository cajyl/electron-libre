"""Suivi d'une session de charge, du branchement au débranchement.

À chaque relevé de la voiture :
- branchement détecté -> on identifie la borne (GPS de la voiture, ou la maison), on calcule
  l'objectif et l'heure limite, on prévient, on programme les rappels ;
- pendant la charge -> objectif atteint, batterie pleine, puissance anormale, erreur de charge ;
- débranchement -> bilan (kWh, coût estimé) et annulation des rappels restants.
"""

from __future__ import annotations

import json
import logging
import time as _time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from statistics import median

from . import db, hours, notify
from .chargers import display_name, haversine_km, pricing_for
from .energy import heure
from .money import eur as euros
from .optimize import LIMIT_WHY, ChargeAdvice, Need, Policy, advise
from .pricing import estimate_cost
from .vehicle import CHARGE_ENDED, PLANNED, VehicleState, state_of

log = logging.getLogger(__name__)
HOME_ID = "MAISON"
UNKNOWN_STATION = "\nBorne non identifiée : ajoute son tarif dans « Mon tarif » pour un calcul exact."


def _utc(s: str) -> datetime:
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def open_session(con) -> dict | None:
    r = con.execute("SELECT * FROM charge_session WHERE end_ts IS NULL ORDER BY id DESC LIMIT 1").fetchone()
    return dict(r) if r else None


def locate_station(svc, st: VehicleState) -> dict | None:
    """Borne où la voiture est branchée : la maison, ou la station IRVE la plus proche (< 150 m)."""
    home = svc.home_place()
    home_charger = bool(svc.cfg["home"].get("charger_kw"))  # pas de prise à la maison : jamais "maison"
    if home_charger and st.lat and st.lon and home and haversine_km(st.lat, st.lon, home.lat, home.lon) < 0.15:
        return svc.home_station()
    if (not st.lat or not st.lon) and home and home_charger:
        return svc.home_station()  # pas de GPS : on suppose la maison si elle a une borne
    if not st.lat or not st.lon:
        return None
    d = 0.003
    best, best_d = None, 0.15
    for r in svc.con.execute(
            "SELECT s.* FROM station s JOIN station_rtree t ON t.id=s.id WHERE t.min_lon<=? AND t.max_lon>=? "
            "AND t.min_lat<=? AND t.max_lat>=?", (st.lon + d, st.lon - d, st.lat + d, st.lat - d)):
        dist = haversine_km(st.lat, st.lon, r["lat"], r["lon"])
        if dist < best_d:
            best, best_d = dict(r), dist
    return best


def _station_pricing(svc, station: dict | None, dc: bool, at: datetime):
    if not station:
        return None, None
    tariff, simple, _, _ = pricing_for(svc.con, svc.rules, station, dc, at)
    return tariff, simple


def ceiling_kw(svc, station: dict | None, dc: bool, soc: float | None = None) -> float | None:
    """Ce que la borne et la voiture peuvent donner ensemble de mieux, en kW ; None si on ne sait rien de la borne."""
    if dc:
        top = (station or {}).get("max_dc_kw")
        return svc.profile.dc_power_kw(float(soc if soc is not None else 50), float(top)) if top else None
    top = (station or {}).get("max_ac_kw") or (station or {}).get("max_kw")
    return svc.profile.ac_power_kw(float(top) if top else 999.0)


def point_kwh(svc) -> float:
    """Ce que vaut un point de % affiché, en kWh dans la batterie : la médiane des charges passées de la voiture (0,79 à
    0,86 au lieu de 0,87 sur le Scénic, relevé du 22/12/2026), sinon la batterie du profil."""
    full = svc.profile.usable_kwh / 100
    seen = [r[0] for r in svc.con.execute(
        "SELECT kwh / (soc_end - soc_start) FROM charge_history WHERE source='renault' AND kwh > 0 "
        "AND soc_end - soc_start >= 20 ORDER BY start_ts DESC LIMIT 20")]
    return min(1.1 * full, max(0.85 * full, median(seen))) if len(seen) >= 3 else full


def top_weight(svc) -> float:
    """Ce que demande un point de % tout en haut (au-dessus de `profile.top_from`), par rapport aux autres : appris sur les
    charges passées, énergie = a x points du bas + b x points du haut (moindres carrés). Mesuré le 22/12/2026 sur 33 charges
    du Scénic : 1,24. Sans assez de charges, 1 : aucun effet."""
    cut = svc.profile.top_from
    rows = [(max(0.0, min(r[1], cut) - r[0]), max(0.0, r[1] - max(r[0], cut)), r[2]) for r in svc.con.execute(
        "SELECT soc_start, soc_end, kwh FROM charge_history WHERE source='renault' AND kwh > 0 "
        "AND soc_end - soc_start >= 15 ORDER BY start_ts DESC LIMIT 60")]
    if len(rows) < 8 or sum(1 for _, h, _ in rows if h >= 5) < 4:
        return 1.0
    ll, hh, lh = sum(x * x for x, _, _ in rows), sum(h * h for _, h, _ in rows), sum(x * h for x, h, _ in rows)
    lk, hk, det = sum(x * k for x, _, k in rows), sum(h * k for _, h, k in rows), ll * hh - lh * lh
    if det <= 1e-6:
        return 1.0
    low, high = (lk * hh - hk * lh) / det, (hk * ll - lk * lh) / det
    return min(1.5, max(1.0, high / low)) if low > 0 else 1.0


def tuned(svc, v: dict, dc: bool):
    """Le profil de la voiture, réglé sur la charge en cours (`v` : ce que rend `speed`). En alternatif, le rythme constaté fait
    foi : le 22/12/2026, un point toutes les 6,8 min, quand la puissance de la borne en prévoyait 7,8. En continu, la courbe
    du profil a été mesurée avec ses propres points : on n'y touche pas."""
    if dc:
        return svc.profile
    return replace(svc.profile, usable_kwh=100 * point_kwh(svc), top_weight=top_weight(svc), ac_point_min=v.get("point_min"))


def _possible(svc, kw: float, station: dict | None, dc: bool, soc: float | None) -> float:
    """Une vitesse estimée d'après le % ne dépasse pas ce que la borne et la voiture savent faire : un % affiché avance par
    à-coups (22/12/2026 : 9,2 kW lus sur une borne de 7,4). Très au-dessus, c'est la fiche de la borne qui est fausse : en
    alternatif, reste la limite de la voiture."""
    top = ceiling_kw(svc, station, dc, soc)
    if top and kw <= 1.5 * top:
        return min(kw, top)
    return kw if dc else min(kw, svc.profile.ac_power_kw(999.0))


def no_dc(station: dict | None) -> bool:
    """La base dit que cette borne n'a aucune prise rapide."""
    return bool(station) and station.get("has_dc") is not None and not station.get("has_dc")


def _old_remaining(svc, st: VehicleState) -> bool:
    """Le temps restant est-il celui d'avant ? La voiture garde le dernier (« 17 min », de la charge précédente) tant
    qu'elle n'en a pas calculé un nouveau : le 22/12/2026, il a fait passer une borne de 7 kW pour une borne très rapide."""
    row = svc.con.execute("SELECT charge_remaining_min m FROM vehicle_state WHERE ts < ? AND charge_state IS NOT NULL "
                          "AND charge_state != 1.0 ORDER BY ts DESC LIMIT 1", (st.ts,)).fetchone()
    return bool(row and row["m"] is not None and row["m"] == st.charge_remaining_min)


def car_implied_kw(svc, st: VehicleState, max_kw: float | None = None) -> float | None:
    """Puissance entrant dans la batterie, déduite du temps restant annoncé par la voiture.

    Mesuré le 7/12/2026 (Scénic, charge DC à 20 kW, limite réglée à 80 %) : `chargingRemainingTime` est le
    temps jusqu'à la limite de charge (76 min à 57 %, comme le combiné et My Renault). Il faut donc connaître la
    limite ; sans elle, on suppose 100 %. Avec `max_kw`, un chiffre que la borne ne peut pas donner est écarté.
    """
    if not st.charge_remaining_min or st.soc is None or not st.charging or _old_remaining(svc, st):
        return None
    lim = db.get_meta(svc.con, "vehicle:limit")
    target = float(lim) if lim else 100.0
    if target <= st.soc + 1:
        return None
    k = (target - st.soc) / 100 * svc.profile.usable_kwh / (st.charge_remaining_min / 60)
    return None if max_kw and k > max_kw * 1.35 else k


def looks_dc(svc, st: VehicleState, sess: dict | None = None, station: dict | None = None) -> bool:
    """Charge rapide (DC) ? La voiture du 7/12/2026 ne renvoie pas sa puissance : on regarde son temps restant,
    puis la montée du % depuis le branchement. Au-delà de ce que le chargeur embarqué sait faire, c'est du DC."""
    if (st.power_kw or 0) > 23:
        return True
    ac = svc.profile.ac_effective_kw or svc.profile.ac_max_kw
    station = station or _station_row(svc, (sess or {}).get("id_station"))
    k = None if no_dc(station) else car_implied_kw(svc, st)   # pas de prise rapide : ce chiffre ne peut rien prouver
    known_limit = db.get_meta(svc.con, "vehicle:limit") is not None
    if k is not None and k > ac * (1.6 if known_limit else 2.6):
        return True
    if sess and st.soc is not None and sess.get("start_soc") is not None:
        hours = (_when(st) - power_since(sess)).total_seconds() / 3600
        pts = st.soc - sess["start_soc"]
        if hours >= 8 / 60 and pts >= 2:
            return pts / 100 * svc.profile.usable_kwh / hours > ac * 1.6
    return False


def compute_advice(svc, station: dict | None, st: VehicleState, now: datetime,
                   power_kw: float | None = None, dc: bool | None = None) -> ChargeAdvice:
    if dc is None:
        dc = bool((st.power_kw or 0) > 23 or (station and station.get("has_dc") and not station.get("has_t2")))
    top = ceiling_kw(svc, station, dc, st.soc)
    if dc and not power_kw and (st.soc or 0) < 85:
        # en DC, la durée annoncée par la voiture vaut mieux que la fiche de la borne, tant qu'on est loin de la fin
        # (au-delà de 85 %, elle compte le ralentissement de fin de charge : la convertir en puissance fausse tout)
        k = car_implied_kw(svc, st, top)
        if k:
            power_kw = k / svc.profile.charge_efficiency_dc
    if power_kw:
        charger_kw = power_kw
    elif station:
        charger_kw = (station.get("max_dc_kw") if dc else station.get("max_ac_kw")) or station.get("max_kw") or 7.4
    else:
        charger_kw = st.power_kw or 7.4
    tariff, simple = _station_pricing(svc, station, dc, now)
    need = svc.upcoming_need()
    c = svc.cfg["charging"]
    pol = Policy(c["daily_target_pct"], c["dc_target_pct"], c["max_target_pct"], c["max_marginal_eur_kwh"],
                 c["unplug_margin_min"])
    lim = db.get_meta(svc.con, "vehicle:limit")
    cur = open_session(svc.con)
    v = speed(svc, cur, st, now) if st.charging and not dc else {}
    since = now - _when(st)   # le % est celui du relevé : les heures partent de là, pas de maintenant
    start = now - since if st.charging and timedelta(0) <= since <= timedelta(minutes=15) else now
    adv = advise(tuned(svc, v, dc), float(charger_kw), dc, float(st.soc or 0), start, tariff, simple, need, pol,
                 car_limit=int(float(lim)) if lim else None,
                 plugged_since=datetime.fromisoformat(cur["start_ts"]) if cur else None)
    # une borne qui ferme (parking, magasin) impose aussi son heure limite
    close = hours.closes_at((station or {}).get("hours"), now.astimezone(svc.tz))
    if close and (adv.unplug_by is None or close < adv.unplug_by):
        adv.unplug_by = close
        adv.unplug_reason = f"la station ferme à {heure(close)} ({station['hours']})"
        if adv.eta_target and close < adv.eta_target:
            adv.warnings.append(f"elle ferme avant que tu atteignes {adv.target_soc} %")
    return adv


def readvise(svc, now: datetime | None = None) -> dict | None:
    """Recalcule le conseil de la session en cours (après un changement de limite, par exemple)."""
    sess = open_session(svc.con)
    from .vehicle import latest_state
    st = latest_state(svc.con)
    if not sess or not st:
        return None
    adv = _advice_now(svc, sess, st, now or datetime.now(svc.tz))
    d = _save(svc, sess, adv)
    _schedule_reminders(svc, sess["id"], adv, sess["station_name"])
    return d


def _advice_now(svc, sess: dict, st: VehicleState, now: datetime) -> ChargeAdvice:
    kw = speed(svc, sess, st, now)["kw"]  # la puissance constatée passe avant la fiche de la borne
    return compute_advice(svc, {"id_station": sess["id_station"], "name": sess["station_name"],
                                **(_station_row(svc, sess["id_station"]) or {})}, st, now, power_kw=kw, dc=bool(sess["dc"]))


def advice_of(svc, sess: dict, now: datetime | None = None) -> dict:
    """Le conseil de la charge en cours : à lire ici, jamais dans la base. Gardé avec la charge, il vient des vraies distances ;
    pour une IA, il se refait avec des lieux arrondis, objectif, heures et raison compris (28/12/2026)."""
    from .service import is_coarse, leaving_charge_out, no_charge
    from .vehicle import latest_state
    if not is_coarse():
        return json.loads(sess["advice"] or "{}")
    st = latest_state(svc.con)
    if st is None or no_charge():   # le conseil dépend des trajets, et leur batterie du conseil : la boucle s'arrête ici
        return {}
    who = (sess["id"], sess["dc"], sess["id_station"], st.ts, st.soc, db.get_meta(svc.con, "vehicle:limit"))
    kept = getattr(svc, "_ai_advice", None)
    if now is None and kept and kept[0] == who and _time.monotonic() - kept[1] < 90:
        return dict(kept[2])
    try:
        with leaving_charge_out():
            adv = _advice_now(svc, sess, st, now or datetime.now(svc.tz)).to_dict()
    except Exception:  # noqa: BLE001  (impossible à refaire : rien, plutôt que l'exact)
        log.warning("conseil de charge pour une IA", exc_info=True)
        adv = {}
    if now is None:
        svc._ai_advice = (who, _time.monotonic(), adv)
    return dict(adv)


def _schedule_reminders(svc, sid: int, adv: ChargeAdvice, name: str) -> None:
    """Rappels d'heure limite (frais, fermeture) : automatiques, parce qu'ils évitent de payer.
    Le rappel « viens débrancher » est un choix (question du branchement, `nudges`)."""
    schedule_deadlines(svc, sid, adv.unplug_by, adv.unplug_reason, name)


def schedule_deadlines(svc, sid: int, unplug_by: datetime | None, why: str | None, name: str) -> None:
    con = svc.con
    notify.cancel(con, f"sess{sid}:deadline")
    margin = timedelta(minutes=svc.cfg["charging"]["unplug_margin_min"])
    if unplug_by:
        from .nudges import _local, near_own_reminder
        early = unplug_by - margin
        if not near_own_reminder(svc, sid, early):   # ton propre rappel tombe au même moment : un seul message
            notify.schedule(con, f"sess{sid}:deadline-early", early,
                            f"À débrancher avant {heure(_local(svc, unplug_by))}", f"{name} : {why}.",
                            4, ["alarm_clock"], None, f"plugged:{sid}", kind="heure_limite", expires=unplug_by)
        notify.schedule(con, f"sess{sid}:deadline", unplug_by,
                        "La voiture est toujours branchée", f"{name} : {why}.", 5,
                        ["rotating_light"], None, f"plugged:{sid}", kind="heure_limite")


def start_session(svc, st: VehicleState, now: datetime) -> dict:
    station = locate_station(svc, st)
    name = display_name(station) if station else "borne inconnue"
    dc = True if looks_dc(svc, st, station=station) else None
    adv = compute_advice(svc, station, st, now, dc=dc)
    flowing = st.charging or st.charge_state is None   # état inconnu (saisie à la main) : on fait confiance au branchement
    con = svc.con
    cur = con.execute(
        "INSERT INTO charge_session(start_ts, id_station, station_name, lat, lon, dc, start_soc, last_soc, last_ts, "
        "target_soc, advice, charge_start_ts) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (now.astimezone(timezone.utc).isoformat(timespec="seconds"), (station or {}).get("id_station"), name,
         st.lat, st.lon, adv.dc, st.soc, st.soc, st.ts, adv.target_soc, json.dumps(adv.to_dict()),
         _when(st).isoformat(timespec="seconds") if flowing else None))
    con.commit()
    sid = cur.lastrowid
    mode = svc.cfg["charging"]["car_limit"]
    prov = svc.provider()
    if getattr(prov, "supports_limit", False) and adv.target_soc < 100 and mode == "auto":
        svc.pending_limit = adv.target_soc  # appliqué par la boucle asynchrone
    from .nudges import schedule_no_charge, schedule_plug_question
    _resume_reminder(svc, sid, adv, now)
    if flowing:   # 2 min après l'arrivée du courant : résumé et « je te rappelle de venir la débrancher ? »
        schedule_plug_question(svc, sid, adv, name, now, "" if station else UNKNOWN_STATION)
    else:         # aucun courant : c'est ça qu'il faut dire, pendant que tu es encore à côté
        schedule_no_charge(svc, sid, now)
    _schedule_reminders(svc, sid, adv, name)
    return open_session(con)


def aims_at(svc, sess: dict, soc: float | None) -> float:
    """Ce que la charge vise, à ce moment : l'objectif, puis, une fois passé, la limite réglée dans la voiture si elle est plus
    haute. Une seule règle pour l'écran, la coupure, le silence et la fin (revue du 23/12/2026 : passé 80 %, une borne qui
    coupait à 84 % n'était plus signalée, alors que l'appli annonçait 100 %)."""
    from .service import is_coarse
    lim = db.get_meta(svc.con, "vehicle:limit")
    goal = advice_of(svc, sess).get("target_soc") if is_coarse() and sess.get("id") else sess.get("target_soc")
    lim, goal = min(100.0, float(lim or 100)), float(goal or 100)
    if soc is not None and soc >= goal - 0.5 and db.get_meta(svc.con, "vehicle:limit"):
        return max(goal, lim)
    return min(goal, lim)


def _save(svc, sess: dict, adv: ChargeAdvice, dc: bool | None = None) -> dict:
    """Le conseil et l'objectif de la charge s'écrivent ensemble : séparés, l'écran visait 100 % et le message disait 95 %."""
    d = adv.to_dict()
    sess["advice"], sess["target_soc"] = json.dumps(d), adv.target_soc
    sess["dc"] = sess.get("dc") if dc is None else dc
    svc.con.execute("UPDATE charge_session SET advice=?, target_soc=?, dc=? WHERE id=?",
                    (sess["advice"], sess["target_soc"], sess["dc"], sess["id"]))
    svc.con.commit()
    return d


def end_priority(svc, adv: dict, now: datetime) -> int:
    """Priorité des messages de fin de charge : 4 le jour ; entre 22 h et 7 h, 2 (sans sonnerie) quand rien ne presse,
    c'est-à-dire sans heure limite de débranchement dans l'heure (revue d'usage du 16/12/2026 : « 80 % atteints » à 3 h du
    matin pour une charge de nuit ; l'heure limite de 8 h a déjà sa propre alerte à 7 h 45, revue du 23/12/2026)."""
    by = adv.get("unplug_by")
    soon = bool(by) and datetime.fromisoformat(by) - now <= timedelta(hours=1)
    return 2 if notify.night(now.astimezone(svc.tz)) and not soon else 4


def update_session(svc, sess: dict, st: VehicleState, now: datetime) -> None:
    con, n = svc.con, svc.cfg["notify"]
    sid = sess["id"]
    adv = json.loads(sess["advice"] or "{}")
    con.execute("UPDATE charge_session SET last_soc=?, last_ts=? WHERE id=?", (st.soc, st.ts, sid))
    con.commit()
    name = sess["station_name"]
    if not sess.get("charge_start_ts"):
        if st.charge_state is not None and not st.charging and not _charged_before(svc, sess):
            if st.charge_state == -1.0:
                notify.deliver(con, n, f"sess{sid}:error", "Erreur de charge",
                               f"{name} : la voiture signale une erreur de charge.", 5, ["warning"], kind="anomalie")
            _refresh_advice(svc, sess, st, now)   # toujours rien : les heures ne partent pas d'un vieux calcul
            return
        # le courant arrive enfin : tout se recalcule à partir de maintenant, et la question du débranchement part
        t0, soc0 = _charged_before(svc, sess) or (_when(st), st.soc)
        sess["charge_start_ts"], sess["start_soc"] = t0.isoformat(timespec="seconds"), soc0
        con.execute("UPDATE charge_session SET charge_start_ts=?, start_soc=? WHERE id=?",
                    (sess["charge_start_ts"], soc0, sid))
        con.commit()
        notify.cancel(con, f"sess{sid}:nocharge")
        if not st.charging:   # il a coulé un instant, puis plus rien
            _watch_cut(svc, sess, st, now)
        new = _refresh_advice(svc, sess, st, now)
        if not sess.get("remind"):   # déjà répondu dans l'appli : la question ne se repose pas
            from .nudges import schedule_plug_question
            # une charge programmée démarre à 0 h 30 : personne n'est à côté, rien à demander en sonnant
            alone = notify.night(now.astimezone(svc.tz)) and now - plugged_since(svc, sess) > timedelta(minutes=30)
            schedule_plug_question(svc, sid, new, name, now, "" if sess.get("id_station") else UNKNOWN_STATION,
                                   priority=2 if alone else 3)
        return
    just_said = False
    if st.soc is not None and st.soc >= (sess["target_soc"] or 101) - 0.5 and not sess["target_notified"]:
        # Renault est resté muet de 75 à 100 % : c'est la fin qui se dit, plus bas, pas « 80 % atteints »
        just_said = not (st.soc >= 99.5 > sess["target_soc"])
        remind = sess.get("remind")
        if remind == "target":
            notify.cancel(con, f"sess{sid}:unplug")  # l'objectif est là : le vrai message remplace le prévu
        if just_said and remind != "off":
            from .nudges import unplug_actions
            dl = adv.get("unplug_by")
            lim = float(db.get_meta(con, "vehicle:limit") or 0)
            on = f" Sinon elle continue jusqu'à {lim:.0f} %, ta limite." if st.charging and lim >= sess["target_soc"] + 5 else ""
            notify.deliver(con, n, f"sess{sid}:objectif", f"{sess['target_soc']:.0f} % atteints", f"{name} : tu peux débrancher"
                           + (f" (avant {heure(datetime.fromisoformat(dl).astimezone(svc.tz))})." if dl else ".") + on,
                           end_priority(svc, adv, now), ["white_check_mark"], None, unplug_actions(svc, sid),
                           kind="fin_charge", condition=f"plugged:{sid}")
        con.execute("UPDATE charge_session SET target_notified=1 WHERE id=?", (sid,))
        con.commit()
        sess["target_notified"] = 1
    if (status_of(svc, sess, st) == "ended" or (st.soc or 0) >= 99.5) and not sess["full_notified"]:
        # « 100 % atteints » vient de le dire : pas de second message pour la même chose
        if not just_said and (not sess["target_notified"] or (st.soc or 0) >= 99.5):
            idle = "" if not adv.get("unplug_by") else f" Attention : {adv.get('unplug_reason')}."
            notify.deliver(con, n, f"sess{sid}:finie", f"Charge terminée ({st.soc:.0f} %)",
                           f"{name} : la voiture ne charge plus.{idle}", end_priority(svc, adv, now), ["battery"],
                           kind="fin_charge", condition=f"plugged:{sid}")
        con.execute("UPDATE charge_session SET full_notified=1, target_notified=1 WHERE id=?", (sid,))
        con.commit()
    if st.charge_state == -1.0:
        notify.deliver(con, n, f"sess{sid}:error", "Erreur de charge", f"{name} : la voiture signale une erreur de charge.", 5,
                       ["warning"], kind="anomalie")
    _watch_cut(svc, sess, st, now)
    # prise pour une charge lente alors que c'est du DC (borne qui a les deux) : on corrige tout de suite
    if not adv.get("dc") and st.charging and looks_dc(svc, st, sess):
        new = compute_advice(svc, {"id_station": sess["id_station"], "name": name,
                                   **(_station_row(svc, sess["id_station"]) or {})}, st, now, dc=True)
        _save(svc, sess, new, dc=True)
        _schedule_reminders(svc, sid, new, name)
        if sess.get("remind") == "target" and new.eta_target:
            notify.reschedule(con, f"sess{sid}:unplug", new.eta_target)
        return
    # puissance différente de l'hypothèse : on recalcule les heures et les rappels
    v = speed(svc, sess, st, now)
    kw = v["kw"]
    if kw and kw > 0.5 and adv.get("charger_kw"):
        assumed = adv["charger_kw"]
        car_max = svc.profile.dc_max_kw if adv.get("dc") else svc.profile.ac_power_kw(assumed)
        if abs(kw - min(assumed, car_max)) / max(1.0, min(assumed, car_max)) > 0.2:
            new = compute_advice(svc, {"id_station": sess["id_station"], "name": name,
                                       **(_station_row(svc, sess["id_station"]) or {})}, st, now, kw, dc=bool(sess["dc"]))
            adv = _save(svc, sess, new)
            _schedule_reminders(svc, sid, new, name)
            if sess.get("remind") == "target" and new.eta_target:
                notify.reschedule(con, f"sess{sid}:unplug", new.eta_target)  # l'objectif arrive plus tard
        elif v.get("point_min") and not adv.get("dc"):
            adv = _follow_pace(svc, sess, st, now, adv, kw)
    if v["tone"] == "bad" and v["status"] == "charging":
        from .nudges import elsewhere_line
        eta = adv.get("eta_target")
        when = f" À ce rythme, {adv['target_soc']} % {_moment(svc, eta, now)}." if eta and kw else ""
        notify.deliver(con, n, f"sess{sid}:lente", "Charge très lente",
                       f"{name} : {v['label']}.{when}{elsewhere_line(svc, st, sess['id_station'])}", 5, ["turtle"],
                       kind="anomalie", condition=f"plugged:{sid}")


DRIFT_MIN = 3   # en dessous, l'heure affichée ne bouge pas : inutile de la faire trembler


def _follow_pace(svc, sess: dict, st: VehicleState, now: datetime, adv: dict, kw: float) -> dict:
    """L'heure de l'objectif suit le rythme constaté : dès qu'elle s'écarte de 3 min, elle est recalée, partout à la fois."""
    old, sid = adv.get("eta_target"), sess["id"]
    if not old or st.soc is None or st.soc >= (adv.get("target_soc") or 0) - 0.5:
        return adv
    new = compute_advice(svc, {"id_station": sess["id_station"], "name": sess["station_name"],
                               **(_station_row(svc, sess["id_station"]) or {})}, st, now, kw, dc=False)
    if not new.eta_target or new.target_soc != adv["target_soc"] \
            or abs((new.eta_target - datetime.fromisoformat(old)).total_seconds()) < DRIFT_MIN * 60:
        return adv
    d = _save(svc, sess, new)
    if d.get("unplug_by") != adv.get("unplug_by"):
        _schedule_reminders(svc, sid, new, sess["station_name"])
    if sess.get("remind") == "target" and notify.pending(svc.con, f"sess{sid}:unplug"):   # déjà parti : il ne se répète pas
        notify.reschedule(svc.con, f"sess{sid}:unplug", new.eta_target)
    return d


CUT_MIN = 3   # le courant revient souvent seul en une minute : on ne réveille personne pour ça


def _watch_cut(svc, sess: dict, st: VehicleState, now: datetime) -> None:
    """Le courant s'est coupé en route, loin de l'objectif : c'est le moment de le savoir, pas au retour. L'alerte part au
    bout de 3 min, si c'est toujours vrai (`nudges.check`), et de nouveau si ça recommence plus tard."""
    key = f"sess{sess['id']}:coupure"
    if st.charging:
        return notify.cancel(svc.con, key)
    if status_of(svc, sess, st) != "waiting" or st.soc is None or st.soc >= aims_at(svc, sess, st.soc) - 1:
        return
    prev = svc.con.execute("SELECT charge_state c FROM vehicle_state WHERE ts < ? AND plug = 1 AND charge_state >= 0 "
                           "ORDER BY ts DESC LIMIT 1", (st.ts,)).fetchone()
    if prev and prev["c"] == 1.0:
        notify.schedule(svc.con, f"{key}:{st.ts}", now + timedelta(minutes=CUT_MIN),
                        f"La charge s'est arrêtée à {st.soc:.0f} %", "", _urgency(svc, sess, st, now), None, None,
                        f"cut:{sess['id']}", kind="anomalie")


def _enough(sess: dict, soc: float | None) -> bool:
    """L'objectif est atteint : ce qui reste à charger jusqu'à la limite est en plus."""
    if soc is None:
        return False
    return soc >= (sess["target_soc"] or 0) - 0.5 or json.loads(sess.get("advice") or "{}").get("target_reason") == LIMIT_WHY


def _urgency(svc, sess: dict, st: VehicleState, now: datetime) -> int:
    """Une charge arrêtée avant l'objectif fait sonner, même la nuit ; au-delà, le nécessaire est là : rien ne presse."""
    if not _enough(sess, st.soc):
        return 5
    return 2 if notify.night(now.astimezone(svc.tz)) else 3


def _charged_before(svc, sess: dict) -> tuple[datetime, float] | None:
    """Le premier relevé « en charge » de cette session, s'il y en a déjà eu un (heure de la voiture, %)."""
    r = svc.con.execute("SELECT ts, data_ts, soc FROM vehicle_state WHERE ts >= ? AND charge_state = 1.0 AND soc IS NOT "
                        "NULL ORDER BY ts LIMIT 1",
                        (_utc(sess["start_ts"]).astimezone(timezone.utc).isoformat(timespec="seconds"),)).fetchone()
    return (_utc(r["data_ts"] or r["ts"]), r["soc"]) if r else None


def _moment(svc, iso: str, now: datetime) -> str:
    """« vers 21 h 40 », « demain vers 8 h 05 »."""
    d = datetime.fromisoformat(iso).astimezone(svc.tz)
    days = (d.date() - now.astimezone(svc.tz).date()).days
    return {0: "", 1: "demain "}.get(days, f"le {d:%d/%m} ") + f"vers {heure(d)}"


def _refresh_advice(svc, sess: dict, st: VehicleState, now: datetime) -> ChargeAdvice:
    """Le conseil refait à neuf (rapide ou lente, heures, heure limite), avec la vitesse constatée s'il y en a une."""
    station = {"id_station": sess["id_station"], "name": sess["station_name"],
               **(_station_row(svc, sess["id_station"]) or {})} if sess.get("id_station") else None
    dc = True if looks_dc(svc, st, sess, station) else None
    new = compute_advice(svc, station, st, now, speed(svc, {**sess, "dc": bool(dc)}, st, now)["kw"], dc=dc)
    _save(svc, sess, new, dc=new.dc)
    _schedule_reminders(svc, sess["id"], new, sess["station_name"])
    return new


# ---------------------------------------------------------------- la vitesse de charge, en direct
STATUS_TEXT = {"waiting": "aucun courant ne passe", "planned": "charge programmée, elle attend son heure",
               "ended": "charge terminée", "error": "la voiture signale une erreur de charge"}


def status_of(svc, sess: dict | None, st: VehicleState | None) -> str | None:
    """charging, waiting (branchée sans courant), planned, ended, error, ou None (débranchée, ou état inconnu)."""
    if st is None or not st.plugged:
        return None
    if st.charging:
        return "charging"
    if st.charge_state == PLANNED:
        return "planned"
    if st.charge_state == -1.0:
        return "error"
    lim = min(float(db.get_meta(svc.con, "vehicle:limit") or 100), 100.0)
    if st.charge_state == CHARGE_ENDED:
        # « terminée » loin de l'objectif : c'est la borne qui a mis fin à la charge, pas la batterie qui est pleine
        goal = aims_at(svc, sess or {}, st.soc)
        return "waiting" if st.soc is not None and st.soc < goal - 1 else "ended"
    if st.waiting and st.soc is not None and st.soc >= lim - 0.5:
        return "ended"
    return "waiting" if st.waiting else None


def plugged_since(svc, sess: dict) -> datetime:
    """L'heure du branchement d'après la voiture : notre premier relevé peut arriver quelques minutes plus tard."""
    t = _utc(sess["start_ts"])
    r = svc.con.execute("SELECT data_ts FROM vehicle_state WHERE ts >= ? AND plug = 1 ORDER BY ts LIMIT 1",
                        ((t.astimezone(timezone.utc) - timedelta(seconds=5)).isoformat(timespec="seconds"),)).fetchone()
    return min(t, _utc(r["data_ts"])) if r and r["data_ts"] else t


SILENT_MIN, SILENT_MAX = 25, 90


def _longest_gap(svc, sess: dict) -> float:
    """Le plus long silence de cette charge d'où la voiture est revenue en chargeant toujours (min) : normal pour elle."""
    rows = svc.con.execute("SELECT data_ts, MIN(charge_state) c FROM vehicle_state WHERE ts >= ? AND data_ts IS NOT NULL "
                           "GROUP BY data_ts ORDER BY data_ts",
                           (_utc(sess["start_ts"]).astimezone(timezone.utc).isoformat(timespec="seconds"),)).fetchall()
    return max(((_utc(b["data_ts"]) - _utc(a["data_ts"])).total_seconds() / 60
                for a, b in zip(rows, rows[1:]) if a["c"] == b["c"] == 1.0), default=0.0)


def _silent_after(soc: float | None, minutes_per_point: float | None, gap: float = 0.0) -> float:
    """Au bout de combien de minutes sans nouvelle on ne peut plus dire « en charge ». En charge, la voiture parle à chaque
    point de % (mesuré les 7 et 22/12/2026 : au plus 8 min entre deux envois) : trois points sans un mot, c'est anormal. Une autre
    voiture peut parler moins souvent : un silence dont elle est déjà revenue ne compte plus comme une alarme."""
    if (soc or 0) >= 97:   # la fin de charge ralentit beaucoup
        return SILENT_MAX
    return min(SILENT_MAX, max(SILENT_MIN, 3 * (minutes_per_point or 0), min(60, 1.5 * gap)))


def _last_charging(svc, sess: dict) -> datetime | None:
    """La dernière fois que la voiture s'est dite en charge pendant cette session, ou qu'elle a gagné un point sans le dire."""
    last, top = None, None
    for r in svc.con.execute("SELECT ts, data_ts, charge_state, soc FROM vehicle_state WHERE ts >= ? ORDER BY ts",
                             (_utc(sess["start_ts"]).astimezone(timezone.utc).isoformat(timespec="seconds"),)):
        if r["charge_state"] == 1.0 or (last and None not in (r["soc"], top) and r["soc"] > top):
            last = _utc(r["data_ts"] or r["ts"])
        top = max((x for x in (top, r["soc"]) if x is not None), default=None)
    return last


def power_since(sess: dict) -> datetime:
    """Depuis quand le courant passe : le branchement ne compte pas quand la borne a tardé."""
    return _utc(sess.get("charge_start_ts") or sess["start_ts"])


def _steps(svc, sess: dict) -> tuple[list[tuple[datetime, float]], datetime | None, datetime | None]:
    """Les moments où le % a gagné un point, puis le début et la fin de ce qu'on a vu (heures de la voiture). Un % qui recule puis
    revient (60, 61, 60, 61) n'a rien gagné : compté deux fois, il divisait par zéro (24/12/2026)."""
    rows, seen = [], set()
    since = power_since(sess).astimezone(timezone.utc) - timedelta(minutes=1)
    for r in svc.con.execute("SELECT ts, data_ts, soc FROM vehicle_state WHERE ts >= ? AND charge_state = 1.0 "
                             "AND soc IS NOT NULL ORDER BY ts", (since.isoformat(timespec="seconds"),)):
        ref = r["data_ts"] or r["ts"]
        if ref not in seen:
            seen.add(ref)
            t = datetime.fromisoformat(ref.replace("Z", "+00:00"))
            rows.append((t if t.tzinfo else t.replace(tzinfo=timezone.utc), float(r["soc"])))
    if not rows:
        return [], None, None
    ups, top = [], rows[0][1]
    for r in rows[1:]:
        if r[1] > top:
            ups.append(r)
            top = r[1]
    return ups, rows[0][0], rows[-1][0]


def speed(svc, sess: dict | None = None, st: VehicleState | None = None, now: datetime | None = None) -> dict:
    """La vitesse de charge du moment, au mieux de ce qu'on sait (demande du 22/12/2026 : « voir si je suis en 7, auquel
    cas je ne m'inquiète pas ; si c'est 1 ou 2, je débranche et je vais ailleurs »).

    La voiture ne donne pas sa puissance (mesuré les 7 et 22/12/2026). Dans l'ordre : sa puissance si elle la donne ; la
    montée du %, dès deux points gagnés ; le temps restant qu'elle annonce, connu dès la première minute ; et un % qui ne
    bouge pas, qui borne la vitesse par le haut. `expected_kw` : ce que la borne et la voiture peuvent faire de mieux.
    """
    from .vehicle import latest_state
    st = st or latest_state(svc.con)
    sess = sess or open_session(svc.con)
    now = now or datetime.now(timezone.utc)
    status = status_of(svc, sess, st)
    out = {"status": status, "kw": None, "max_kw": None, "expected_kw": None, "source": None, "tone": "ok", "label": None,
           "point_min": None, "seen": _when(st).isoformat(timespec="seconds") if st else None}
    if status is None and sess and st.plugged and (sure := _last_charging(svc, sess)):
        # un état inconnu après « en charge » (« indisponible ») : au bout de 25 min sans un point gagné, on ne sait plus
        if (now - sure).total_seconds() / 60 > SILENT_MIN:
            out.update(status="silent", tone="warn", seen=sure.isoformat(timespec="seconds"),
                       label=f"sans nouvelle de la charge depuis {heure(sure.astimezone(svc.tz))}")
        return out
    if status is None or not sess:
        return out
    if status != "charging":
        out["label"] = STATUS_TEXT[status]
        out["tone"] = {"waiting": "bad", "error": "bad"}.get(status, "ok")
        if status == "waiting":
            from .nudges import NO_CHARGE_MIN
            if sess.get("charge_start_ts"):
                out["label"] = "le courant ne passe plus"
            elif now - plugged_since(svc, sess) < timedelta(minutes=NO_CHARGE_MIN):   # le temps de passer le badge
                out["tone"], out["label"] = "wait", "attend le courant"
        return out
    dc = bool(sess.get("dc"))
    eff = svc.profile.charge_efficiency_dc if dc else svc.profile.charge_efficiency_ac
    expected = ceiling_kw(svc, _station_row(svc, sess.get("id_station")), dc, st.soc)
    out["expected_kw"] = round(expected, 1) if expected else None
    point = point_kwh(svc) / eff                          # un point de %, vu de la borne
    every, first, last = _steps(svc, sess)
    window = (20 if dc else 60) * 60                      # la vitesse du moment, pas la moyenne depuis le branchement
    ups = [u for u in every if (last - u[0]).total_seconds() <= window]
    if st.power_kw is not None:
        out["kw"], out["source"] = st.power_kw, "mesurée"
    elif len(ups) >= 2 and (ups[-1][0] - ups[0][0]).total_seconds() >= 5 * 60:
        h = (ups[-1][0] - ups[0][0]).total_seconds() / 3600
        out["kw"], out["source"] = (ups[-1][1] - ups[0][1]) * point / h, "montée du %"
        if not dc:   # le rythme lui-même, sans passer par des kW : c'est lui qui donne l'heure de fin
            cut, w = svc.profile.top_from, top_weight(svc)
            pts = sum(max(0.0, min(b, cut) - a) + w * max(0.0, b - max(a, cut)) for a, b in [(ups[0][1], ups[-1][1])])
            best = svc.profile.usable_kwh / 100 / (svc.profile.ac_power_kw(999.0) * eff) * 60
            out["point_min"] = max(0.8 * best, 60 * h / pts)   # un % qui saute n'annonce pas l'impossible
    elif len(every) < 2 and (st.soc or 0) - (sess.get("start_soc") or 1e9) >= 4 and derived_power_kw(svc, sess, st, 15):
        out["kw"], out["source"] = derived_power_kw(svc, sess, st, 15), "montée du %"   # relevés manquants : la moyenne
    else:
        k = car_implied_kw(svc, st, None if dc or not expected else expected)
        if k:
            out["kw"], out["source"] = k / eff, "voiture"
    if out["kw"] is not None and out["source"] != "mesurée":
        out["kw"] = _possible(svc, out["kw"], _station_row(svc, sess.get("id_station")), dc, st.soc)
    if last and st.power_kw is None:   # plus un seul point depuis un moment : elle ne va pas plus vite que ça
        flat_h = (last - (every[-1][0] if every else first)).total_seconds() / 3600
        if flat_h >= 0.25 and (st.soc or 0) < 97:
            top = point / flat_h
            if top < 0.7 * (out["kw"] or expected or 0):
                out.update(kw=None, max_kw=round(top, 1), source="% immobile")
    pace = out["kw"] or out["max_kw"] or expected
    if (now - _when(st)).total_seconds() / 60 > _silent_after(
            st.soc, point / pace * 60 if pace else None, _longest_gap(svc, sess)):
        out.update(status="silent", kw=None, max_kw=None, source=None, tone="warn",
                   label=f"sans nouvelle de la voiture depuis {heure(_when(st).astimezone(svc.tz))}")
        return out
    seen = out["kw"] if out["kw"] is not None else out["max_kw"]
    if seen is None:
        out["label"] = "vitesse connue dans quelques minutes"
        return out
    if out["kw"] is not None:
        out["kw"] = round(out["kw"], 1)
    ratio = seen / expected if expected else 1.0
    text = f"{seen:.1f} kW".replace(".", ",").replace(",0 kW", " kW")
    text = f"moins de {text}" if out["kw"] is None else text if out["source"] == "mesurée" else f"environ {text}"
    want = f"{expected:.1f} kW".replace(".", ",").replace(",0 kW", " kW") if expected else ""
    if (st.soc or 0) >= 97 or ratio >= 0.7:
        out["label"] = f"{text}, normal pour cette borne" if expected else text
    elif ratio >= 0.4:
        out["tone"], out["label"] = "warn", f"{text}, au lieu de {want}"
    else:
        out["tone"], out["label"] = "bad", f"{text}, très lente ({want} attendus)"
    return out


def watch(svc, now: datetime | None = None) -> dict | None:
    """Chaque minute pendant une charge, même quand Renault ne répond plus : si la voiture se tait alors qu'elle devrait
    gagner un point de % toutes les quelques minutes, on ne sait plus si elle charge, et il faut le dire. Rend l'état
    (`speed`). Une panne de Renault n'est pas un signe d'arrêt : elle se dit sans sonner."""
    from .vehicle import latest_state
    sess, st = open_session(svc.con), latest_state(svc.con)
    if not sess or st is None:
        return None
    now = now or datetime.now(svc.tz)
    v = speed(svc, sess, st, now)
    if v["status"] == "silent" and st.soc is not None and st.soc < aims_at(svc, sess, st.soc) - 1:
        since = heure(datetime.fromisoformat(v["seen"]).astimezone(svc.tz))
        cause, prio = "La charge s'est peut-être arrêtée : regarde l'appli de l'opérateur, ou passe voir.", 5
        if svc.health(now).get("vehicle") == "auth":
            cause, prio = "Renault demande de te reconnecter : je ne peux plus vérifier.", 4
        elif (svc.last_ok_minutes(now) or 0) >= 15:
            if _enough(sess, st.soc):
                return v   # l'objectif est atteint et la voiture n'y est pour rien : rien à en dire
            cause, prio = "Renault ne répond plus : je ne peux plus vérifier. La charge continue sans doute.", 2
        notify.deliver(svc.con, svc.cfg["notify"], f"sess{sess['id']}:silence:{v['seen']}", "Plus de nouvelles de la charge",
                       f"{sess['station_name']} : rien reçu de la voiture depuis {since}, à {st.soc:.0f} %. {cause}",
                       min(prio, _urgency(svc, sess, st, now)), ["warning"], kind="anomalie")
    return v


def verdict(svc, now: datetime | None = None) -> str:
    """« Est-ce que ça charge ? », en une ou deux phrases (Siri, bouton Action). Aucun lieu : l'iPhone peut être verrouillé."""
    from .vehicle import latest_state
    now = now or datetime.now(svc.tz)
    sess, st = open_session(svc.con), latest_state(svc.con)
    if st is None or st.soc is None:
        return "Je n'ai pas encore de nouvelle de la voiture."
    pct = f"{st.soc:.0f} %"
    if not st.plugged:
        return f"Non, elle n'est pas branchée. Batterie à {pct}."
    v = speed(svc, sess, st, now)
    if v["status"] == "charging":
        adv = json.loads((sess or {}).get("advice") or "{}")
        kw = v["kw"] or v["max_kw"]
        how = "" if not kw else f" : {'moins de' if v['kw'] is None else 'environ'} {_fr(kw)} kW"
        slow = ", c'est très lent" if v["tone"] == "bad" else ""
        when = f", {adv['target_soc']} % {_moment(svc, adv['eta_target'], now)}" \
            if adv.get("eta_target") and st.soc < (adv.get("target_soc") or 0) else ""
        return f"Oui, ça charge{how}{slow}. {pct}{when}."
    if v["status"] == "silent":
        return f"Je ne peux pas le confirmer : aucune nouvelle de la voiture depuis {heure(_when(st).astimezone(svc.tz))}, à {pct}."
    if v["status"] == "planned":
        return f"Pas encore : une charge programmée attend son heure. Batterie à {pct}."
    if v["status"] == "ended":
        return f"La charge est terminée, à {pct}."
    if v["status"] == "waiting" and v["tone"] == "wait":
        return f"Pas encore : elle est branchée et attend le courant. Batterie à {pct}."
    if v["status"] in ("waiting", "error"):
        return f"Non : elle est branchée, mais aucun courant ne passe. Batterie à {pct}."
    return f"Elle est branchée, à {pct}, mais la voiture ne dit pas si elle charge."


def _fr(x: float) -> str:
    return f"{x:.1f}".removesuffix(".0").replace(".", ",")


def _when(st: VehicleState) -> datetime:
    t = datetime.fromisoformat((st.data_ts or st.ts).replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def derived_power_kw(svc, sess: dict, st: VehicleState, min_minutes: float = 30) -> float | None:
    """Puissance côté borne déduite de la montée du % depuis le branchement.

    Le Scénic a renvoyé `chargingInstantaneousPower` vide voiture débranchée (6/12/2026 ; à revérifier en
    charge). Sans ce calcul,
    une borne qui délivre 3 kW au lieu de 7 passerait inaperçue jusqu'à l'heure prévue.
    """
    if st.soc is None or sess.get("start_soc") is None:
        return None
    hours = (_when(st) - power_since(sess)).total_seconds() / 3600
    if hours * 60 < min_minutes or st.soc - sess["start_soc"] < 2:
        return None  # trop tôt, ou % pas encore bougé : un pas de 1 % fausserait tout
    eff = svc.profile.charge_efficiency_dc if sess.get("dc") else svc.profile.charge_efficiency_ac
    kw = (st.soc - sess["start_soc"]) * point_kwh(svc) / eff / hours
    return _possible(svc, kw, _station_row(svc, sess.get("id_station")), bool(sess.get("dc")), st.soc)


def _station_row(svc, id_station: str | None) -> dict | None:
    if not id_station:
        return None
    if id_station == HOME_ID:
        return svc.home_station()
    r = svc.con.execute("SELECT * FROM station WHERE id_station=?", (id_station,)).fetchone()
    return dict(r) if r else None


def real_cost(svc, sess: dict, kwh: float, end: datetime) -> float | None:
    """Le coût de la charge telle qu'elle s'est passée : le tarif de la borne suivi du branchement au débranchement, la
    montée du % donnant l'énergie de chaque moment, l'attente après la charge comprise. Le prix moyen du dernier conseil ne
    vaut que pour ce qu'il restait à charger : un forfait de 6 € compté sur 10 kWh annonçait près du double de la facture
    (22/12/2026)."""
    first, last = sess["start_soc"] or 0, sess["last_soc"] or 0
    station, dc = _station_row(svc, sess.get("id_station")), bool(sess["dc"])
    start = _utc(sess["start_ts"])
    tariff, simple = _station_pricing(svc, station, dc, start.astimezone(svc.tz))
    if last <= first or kwh <= 0 or (tariff is None and simple is None):
        return None
    seen = [(start, first)]
    for r in svc.con.execute("SELECT ts, data_ts, soc FROM vehicle_state WHERE ts >= ? AND plug = 1 AND soc IS NOT NULL "
                             "ORDER BY ts", (start.isoformat(timespec="seconds"),)):
        t, soc = _utc(r["data_ts"] or r["ts"]), min(float(r["soc"]), last)
        if soc > seen[-1][1] and seen[-1][0] < t <= end:
            seen.append((t, soc))
    if last > seen[-1][1]:   # le haut de la charge n'a été vu qu'au débranchement : au plus vite, jamais après
        kw = ceiling_kw(svc, station, dc, last) or 7.0
        t0, need = seen[-1][0], timedelta(hours=kwh * (last - seen[-1][1]) / (last - first) / kw)
        seen.append((max(t0 + timedelta(minutes=1), min(end, t0 + need)), last))
    slices = []
    for (t0, a), (t1, b) in zip(seen, seen[1:]):
        minutes, part = (t1 - t0).total_seconds() / 60, kwh * (b - a) / (last - first)
        slices.append((minutes, part, part / (minutes / 60)))
    idle = max(0.0, (end - seen[-1][0]).total_seconds() / 60)
    return estimate_cost(slices, start.astimezone(svc.tz), simple, tariff, idle_minutes=idle).total_eur


def close_session(svc, sess: dict, st: VehicleState, now: datetime) -> None:
    con = svc.con
    sid = sess["id"]
    if st.soc is not None and st.soc > (sess["last_soc"] or 0):
        sess["last_soc"] = st.soc  # le dernier relevé branché peut dater d'avant la fin de charge
        con.execute("UPDATE charge_session SET last_soc=? WHERE id=?", (st.soc, sid))
    gained = max(0.0, (sess["last_soc"] or 0) - (sess["start_soc"] or 0))
    eff = svc.profile.charge_efficiency_dc if sess["dc"] else svc.profile.charge_efficiency_ac
    kwh = gained * (svc.profile.usable_kwh / 100 if sess["dc"] else point_kwh(svc)) / eff
    cost = real_cost(svc, sess, kwh, min(now, _when(st)))
    con.execute("UPDATE charge_session SET end_ts=?, kwh=?, cost=? WHERE id=?",
                (now.astimezone(timezone.utc).isoformat(timespec="seconds"), kwh, cost, sid))
    con.commit()
    # un rappel attendait encore et l'objectif est loin : ce n'est sans doute pas toi qui l'as débranchée
    early = bool(gained >= 1 and sess.get("target_soc") and (sess["last_soc"] or 0) < sess["target_soc"] - 1
                 and notify.pending(con, f"sess{sid}:unplug"))
    _keep_reminder(svc, sid, now)
    notify.cancel(con, f"sess{sid}:")
    learn_from_session(svc, sess, kwh)
    if gained >= 1:
        notify.deliver(con, svc.cfg["notify"], f"sess{sid}:bilan", f"Débranchée à {sess['last_soc']:.0f} %"
                       + (f", avant les {sess['target_soc']:.0f} % prévus" if early else ""),
                       f"{sess['station_name']} : +{gained:.0f} % (environ {kwh:.1f} kWh".replace(".", ",")
                       + (f", {euros(cost)}" if cost is not None else "") + ").", 4 if early else 2, ["receipt"],
                       kind="fin_charge")


CARRY_MIN = 60   # rebranchée dans l'heure : c'est la même soirée, ton rappel tient toujours


def _keep_reminder(svc, sid: int, now: datetime) -> None:
    """Débranchée alors que ton rappel attendait encore : on le garde de côté. Rebranchée peu après (autre prise, borne qui
    ne donnait rien), il repart avec la nouvelle charge (23/12/2026 : une alarme du matin s'était perdue comme ça)."""
    from .nudges import unplug_key
    r = notify.get(svc.con, unplug_key(sid))
    kept = r and not r["cancelled"] and not r["sent_ts"]
    row = svc.con.execute("SELECT remind FROM charge_session WHERE id=?", (sid,)).fetchone()
    db.set_meta(svc.con, "session:carry", json.dumps(
        {"at": r["due_ts"], "mode": row["remind"], "ended": now.astimezone(timezone.utc).isoformat()}) if kept else "")


def _resume_reminder(svc, sid: int, adv: ChargeAdvice, now: datetime) -> None:
    from .nudges import remind_unplug
    c = json.loads(db.get_meta(svc.con, "session:carry") or "null")
    db.set_meta(svc.con, "session:carry", "")
    if not c or now - _utc(c["ended"]) > timedelta(minutes=CARRY_MIN):
        return
    if c["mode"] == "target" and adv.eta_target:
        remind_unplug(svc, sid, at="target", now=now)
    elif _utc(c["at"]) > now + timedelta(minutes=5):
        remind_unplug(svc, sid, until=_utc(c["at"]), now=now)


def learn_from_session(svc, sess: dict, kwh: float) -> dict | None:
    """Retour terrain tiré de ta propre charge (idées B6 et B10) : la borne marche, et en DC la puissance
    qu'elle donne vraiment si elle est en dessous de l'annonce (une borne de rue, 7/12/2026 : 20 kW pour 24 annoncés)."""
    station = sess.get("id_station")
    gained = (sess.get("last_soc") or 0) - (sess.get("start_soc") or 0)
    if not station or station == HOME_ID or gained < 5:
        return None
    t0 = datetime.fromisoformat(sess["start_ts"])
    t0 = t0 if t0.tzinfo else t0.replace(tzinfo=timezone.utc)
    t_end = None  # premier relevé où le % final est atteint : la charge s'arrête là, pas au débranchement
    for r in svc.con.execute("SELECT ts, data_ts, soc FROM vehicle_state WHERE ts >= ? ORDER BY ts",
                             (t0.astimezone(timezone.utc).isoformat(),)):
        if r["soc"] is not None and r["soc"] >= sess["last_soc"]:
            t_end = datetime.fromisoformat((r["data_ts"] or r["ts"]).replace("Z", "+00:00"))
            t_end = t_end if t_end.tzinfo else t_end.replace(tzinfo=timezone.utc)
            break
    hours = (t_end - t0).total_seconds() / 3600 if t_end else 0
    avg_kw = kwh / hours if hours >= 1 / 6 else None
    observed = None
    if sess.get("dc") and avg_kw:
        row = _station_row(svc, station) or {}
        mid = ((sess.get("start_soc") or 0) + (sess.get("last_soc") or 0)) / 2
        expected = min(row.get("max_dc_kw") or 999, svc.profile.dc_power_kw(mid, 999))
        if avg_kw < 0.9 * expected:
            observed = round(avg_kw, 1)
    note = (f"charge du {t0.astimezone(svc.tz):%d/%m} à {heure(t0.astimezone(svc.tz))}, {sess['start_soc']:.0f} → {sess['last_soc']:.0f} %"
            + (f", {avg_kw:.1f} kW en moyenne".replace(".", ",") if avg_kw else ""))
    svc.con.execute("INSERT INTO checkin(id_station, ts, status, observed_kw, note, source) VALUES(?,?,?,?,?,?)",
                    (station, datetime.now(timezone.utc).isoformat(timespec="seconds"), "ok", observed, note,
                     "session"))
    svc.con.commit()
    return {"avg_kw": avg_kw, "observed_kw": observed, "note": note}


def _left_since(svc, sess: dict, st: VehicleState) -> VehicleState | None:
    """Débranchée, partie, puis rebranchée ailleurs sans qu'on l'ait vu (Renault muet, serveur arrêté) : le dernier relevé de la
    charge d'avant, à fermer là. Il faut une batterie qui a baissé ET un déplacement : le compteur et la position arrivent
    souvent un relevé après le branchement, et chauffer l'habitacle sur une borne muette fait perdre quelques points."""
    from .drive import _moved
    if sess["last_soc"] is None or st.soc >= sess["last_soc"] - 2:
        return None
    r = svc.con.execute("SELECT * FROM vehicle_state WHERE ts < ? AND ts >= ? AND plug = 1 ORDER BY ts DESC LIMIT 1",
                        (st.ts, sess["start_ts"])).fetchone()
    was = state_of(r) if r else None
    return was if was and (_moved(was, replace(st, gps_ts=st.gps_ts or st.ts))) else None


def on_vehicle_state(svc, st: VehicleState, now: datetime | None = None) -> str:
    now = now or datetime.now(svc.tz)
    sess = open_session(svc.con)
    if st.soc is None:   # un relevé sans %, ça arrive : le dernier connu vaut mieux que zéro
        r = svc.con.execute("SELECT soc FROM vehicle_state WHERE soc IS NOT NULL AND ts <= ? ORDER BY ts DESC LIMIT 1", (st.ts,)).fetchone()
        if r is None:
            return "none"
        st = replace(st, soc=r["soc"])
    if sess and st.plugged and (was := _left_since(svc, sess, st)):
        close_session(svc, sess, was, _when(was))
        sess = None
    if st.plugged and not sess:
        start_session(svc, st, now)
        return "start"
    if sess and st.plugged:
        update_session(svc, sess, st, now)
        return "update"
    if sess and st.plug == 0:
        close_session(svc, sess, st, now)
        return "close"
    return "none"


def _beyond(svc, adv: dict, now: datetime | None = None) -> dict:
    """L'objectif est passé et la voiture charge toujours, parce que sa limite est plus haute : ce qu'elle vise maintenant,
    c'est sa limite. Sans ça, l'appli annonçait encore « 80 % vers 23 h 51 » à 2 h du matin."""
    from . import insights
    from .vehicle import latest_state
    st, lim, goal = latest_state(svc.con), db.get_meta(svc.con, "vehicle:limit"), adv.get("target_soc")
    if not (goal and lim and st and st.plugged and st.charging and st.soc is not None and st.soc >= goal - 0.5):
        return adv
    top = int(min(100.0, float(lim)))
    if top <= st.soc:
        return adv
    steps = (insights.milestones(svc, now, steps=(top,)) or {}).get("steps")
    return adv | {"target_soc": top, "target_reason": LIMIT_WHY, "beyond": goal, "cost_to_target": None,
                  "eta_target": steps[0]["at"] if steps else None}


def current(svc, now: datetime | None = None) -> dict | None:
    sess = open_session(svc.con)
    if not sess:
        return None
    sess["advice"] = _beyond(svc, advice_of(svc, sess, now), now)
    sess["reminders"] = notify.pending(svc.con, f"sess{sess['id']}:")
    return sess


__all__ = ["watch", "verdict", "on_vehicle_state", "current", "compute_advice", "locate_station", "speed", "status_of", "Need"]
