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
from datetime import datetime, timedelta, timezone

from . import db, hours, notify
from .chargers import display_name, haversine_km, pricing_for
from .optimize import ChargeAdvice, Need, Policy, advise
from .vehicle import CHARGE_ENDED, VehicleState

log = logging.getLogger(__name__)
HOME_ID = "MAISON"


def _utc(s: str) -> datetime:
    return datetime.fromisoformat(s)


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


def car_implied_kw(svc, st: VehicleState) -> float | None:
    """Puissance entrant dans la batterie, déduite du temps restant annoncé par la voiture.

    Mesuré le 7/12/2026 (Scénic, charge DC à 20 kW, limite réglée à 80 %) : `chargingRemainingTime` est le
    temps jusqu'à la limite de charge (76 min à 57 %, comme le combiné et My Renault). Il faut donc connaître la
    limite ; sans elle, on suppose 100 %.
    """
    if not st.charge_remaining_min or st.soc is None or not st.charging:
        return None
    lim = db.get_meta(svc.con, "vehicle:limit")
    target = float(lim) if lim else 100.0
    if target <= st.soc + 1:
        return None
    return (target - st.soc) / 100 * svc.profile.usable_kwh / (st.charge_remaining_min / 60)


def looks_dc(svc, st: VehicleState, sess: dict | None = None) -> bool:
    """Charge rapide (DC) ? La voiture du 7/12/2026 ne renvoie pas sa puissance : on regarde son temps restant,
    puis la montée du % depuis le branchement. Au-delà de ce que le chargeur embarqué sait faire, c'est du DC."""
    if (st.power_kw or 0) > 23:
        return True
    ac = svc.profile.ac_effective_kw or svc.profile.ac_max_kw
    k = car_implied_kw(svc, st)
    known_limit = db.get_meta(svc.con, "vehicle:limit") is not None
    if k is not None and k > ac * (1.6 if known_limit else 2.6):
        return True
    if sess and st.soc is not None and sess.get("start_soc") is not None:
        t0 = datetime.fromisoformat(sess["start_ts"])
        t0 = t0 if t0.tzinfo else t0.replace(tzinfo=timezone.utc)
        hours = (_when(st) - t0).total_seconds() / 3600
        pts = st.soc - sess["start_soc"]
        if hours >= 8 / 60 and pts >= 2:
            return pts / 100 * svc.profile.usable_kwh / hours > ac * 1.6
    return False


def compute_advice(svc, station: dict | None, st: VehicleState, now: datetime,
                   power_kw: float | None = None, dc: bool | None = None) -> ChargeAdvice:
    if dc is None:
        dc = bool((st.power_kw or 0) > 23 or (station and station.get("has_dc") and not station.get("has_t2")))
    if dc and not power_kw and (st.soc or 0) < 85:
        # en DC, la durée annoncée par la voiture vaut mieux que la fiche de la borne, tant qu'on est loin de la fin
        # (au-delà de 85 %, elle compte le ralentissement de fin de charge : la convertir en puissance fausse tout)
        k = car_implied_kw(svc, st)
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
    adv = advise(svc.profile, float(charger_kw), dc, float(st.soc or 0), now, tariff, simple, need, pol,
                 car_limit=int(float(lim)) if lim else None)
    # une borne qui ferme (parking, magasin) impose aussi son heure limite
    close = hours.closes_at((station or {}).get("hours"), now.astimezone(svc.tz))
    if close and (adv.unplug_by is None or close < adv.unplug_by):
        adv.unplug_by = close
        adv.unplug_reason = f"la station ferme à {close:%H:%M} ({station['hours']})"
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
    now = now or datetime.now(svc.tz)
    name = sess["station_name"]
    kw = derived_power_kw(svc, sess, st, min_minutes=15)  # la puissance mesurée passe avant les estimations
    adv = compute_advice(svc, {"id_station": sess["id_station"], "name": name,
                               **(_station_row(svc, sess["id_station"]) or {})}, st, now, power_kw=kw,
                         dc=bool(sess["dc"]))
    svc.con.execute("UPDATE charge_session SET advice=?, target_soc=? WHERE id=?",
                    (json.dumps(adv.to_dict()), adv.target_soc, sess["id"]))
    svc.con.commit()
    _schedule_reminders(svc, sess["id"], adv, name)
    return adv.to_dict()


def _schedule_reminders(svc, sid: int, adv: ChargeAdvice, name: str) -> None:
    """Rappels d'heure limite (frais, fermeture) : automatiques, parce qu'ils évitent de payer.
    Le rappel « viens débrancher » est un choix (question du branchement, `nudges`)."""
    con = svc.con
    notify.cancel(con, f"sess{sid}:deadline")
    margin = timedelta(minutes=svc.cfg["charging"]["unplug_margin_min"])
    if adv.unplug_by:
        notify.schedule(con, f"sess{sid}:deadline-early", adv.unplug_by - margin,
                        f"Débranche avant {adv.unplug_by:%H:%M}", f"{name} : {adv.unplug_reason}.", 4,
                        ["alarm_clock"], None, f"plugged:{sid}", kind="heure_limite")
        notify.schedule(con, f"sess{sid}:deadline", adv.unplug_by,
                        "Toujours branchée !", f"{name} : {adv.unplug_reason}. Chaque minute compte.", 5,
                        ["rotating_light"], None, f"plugged:{sid}", kind="heure_limite")


def start_session(svc, st: VehicleState, now: datetime) -> dict:
    station = locate_station(svc, st)
    name = display_name(station) if station else "borne inconnue"
    dc = True if looks_dc(svc, st) else None
    adv = compute_advice(svc, station, st, now, dc=dc)
    con = svc.con
    cur = con.execute(
        "INSERT INTO charge_session(start_ts, id_station, station_name, lat, lon, dc, start_soc, last_soc, last_ts, "
        "target_soc, advice) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (now.astimezone(timezone.utc).isoformat(timespec="seconds"), (station or {}).get("id_station"), name,
         st.lat, st.lon, adv.dc, st.soc, st.soc, st.ts, adv.target_soc, json.dumps(adv.to_dict())))
    con.commit()
    sid = cur.lastrowid
    extra = ""
    mode = svc.cfg["charging"]["car_limit"]
    prov = svc.provider()
    if getattr(prov, "supports_limit", False) and adv.target_soc < 100 and mode == "auto":
        svc.pending_limit = adv.target_soc  # appliqué par la boucle asynchrone
    if not station:
        extra = "\nBorne non identifiée : ajoute son tarif dans « Mon tarif » pour un calcul exact."
    # 5 min après le branchement : résumé et « je te rappelle de venir la débrancher ? »
    from .nudges import schedule_plug_question
    schedule_plug_question(svc, sid, adv, name, now, extra)
    _schedule_reminders(svc, sid, adv, name)
    return open_session(con)


def end_priority(svc, adv: dict, now: datetime) -> int:
    """Priorité des messages de fin de charge : 4 le jour ; entre 22 h et 7 h, 2 (sans sonnerie) quand rien ne presse,
    c'est-à-dire sans heure limite de débranchement (revue d'usage du 16/12/2026 : « 80 % atteints » à 3 h du matin
    pour une charge de nuit)."""
    h = now.astimezone(svc.tz).hour
    return 2 if (h >= 22 or h < 7) and not adv.get("unplug_by") else 4


def update_session(svc, sess: dict, st: VehicleState, now: datetime) -> None:
    con, n = svc.con, svc.cfg["notify"]
    sid = sess["id"]
    adv = json.loads(sess["advice"] or "{}")
    con.execute("UPDATE charge_session SET last_soc=?, last_ts=? WHERE id=?", (st.soc, st.ts, sid))
    con.commit()
    name = sess["station_name"]
    if st.soc is not None and st.soc >= (sess["target_soc"] or 101) - 0.5 and not sess["target_notified"]:
        remind = sess.get("remind")
        if remind == "target":
            notify.cancel(con, f"sess{sid}:unplug")  # l'objectif est là : le vrai message remplace le prévu
        if remind != "off":
            from .nudges import unplug_actions
            dl = adv.get("unplug_by")
            notify.send(n, f"{sess['target_soc']:.0f} % atteints", f"{name} : tu peux débrancher"
                        + (f" (avant {datetime.fromisoformat(dl):%H:%M})." if dl else "."), end_priority(svc, adv, now),
                        ["white_check_mark"],
                        None, unplug_actions(svc, sid), kind="fin_charge")
        con.execute("UPDATE charge_session SET target_notified=1 WHERE id=?", (sid,))
        con.commit()
    if (st.charge_state == CHARGE_ENDED or (st.soc or 0) >= 99.5) and not sess["full_notified"]:
        already = sess["target_notified"] or (st.soc is not None and st.soc >= (sess["target_soc"] or 101) - 0.5)
        if not already or (st.soc or 0) >= 99.5:
            idle = "" if not adv.get("unplug_by") else f" Attention : {adv.get('unplug_reason')}."
            notify.send(n, f"Charge terminée ({st.soc:.0f} %)", f"{name} : la voiture ne charge plus.{idle}",
                        end_priority(svc, adv, now), ["battery"], kind="fin_charge")
        con.execute("UPDATE charge_session SET full_notified=1, target_notified=1 WHERE id=?", (sid,))
        con.commit()
    if st.charge_state == -1.0 and notify.once(con, f"sess{sid}:error"):
        notify.send(n, "Erreur de charge", f"{name} : la voiture signale une erreur de charge.", 5, ["warning"],
                    kind="anomalie")
    # prise pour une charge lente alors que c'est du DC (borne qui a les deux) : on corrige tout de suite
    if not adv.get("dc") and st.charging and looks_dc(svc, st, sess):
        new = compute_advice(svc, {"id_station": sess["id_station"], "name": name,
                                   **(_station_row(svc, sess["id_station"]) or {})}, st, now, dc=True)
        con.execute("UPDATE charge_session SET advice=?, dc=1 WHERE id=?", (json.dumps(new.to_dict()), sid))
        con.commit()
        _schedule_reminders(svc, sid, new, name)
        if sess.get("remind") == "target" and new.eta_target:
            notify.reschedule(con, f"sess{sid}:unplug", new.eta_target)
        return
    # puissance très différente de l'hypothèse : on recalcule ETA et rappels
    kw = st.power_kw if st.power_kw is not None else derived_power_kw(svc, sess, st)
    if kw and kw > 0.5 and adv.get("charger_kw"):
        assumed = adv["charger_kw"]
        car_max = svc.profile.dc_max_kw if adv.get("dc") else svc.profile.ac_power_kw(assumed)
        if abs(kw - min(assumed, car_max)) / max(1.0, min(assumed, car_max)) > 0.4:
            new = compute_advice(svc, {"id_station": sess["id_station"], "name": name,
                                       **(_station_row(svc, sess["id_station"]) or {})}, st, now, kw)
            con.execute("UPDATE charge_session SET advice=? WHERE id=?", (json.dumps(new.to_dict()), sid))
            con.commit()
            _schedule_reminders(svc, sid, new, name)
            if sess.get("remind") == "target" and new.eta_target:
                notify.reschedule(con, f"sess{sid}:unplug", new.eta_target)  # l'objectif arrive plus tard
            if new.warnings and notify.once(con, f"sess{sid}:slow:{int(kw)}"):
                eta = f" vers {new.eta_target:%H:%M}" if new.eta_target else ""
                notify.send(n, f"Charge plus lente : {kw:.1f} kW".replace(".", ","),
                            f"{name} : {new.target_soc} %{eta}. " + " ; ".join(new.warnings), 4, ["turtle"],
                            kind="anomalie")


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
    t0 = datetime.fromisoformat(sess["start_ts"])
    t0 = t0 if t0.tzinfo else t0.replace(tzinfo=timezone.utc)
    hours = (_when(st) - t0).total_seconds() / 3600
    if hours * 60 < min_minutes or st.soc - sess["start_soc"] < 2:
        return None  # trop tôt, ou % pas encore bougé : un pas de 1 % fausserait tout
    eff = svc.profile.charge_efficiency_dc if sess.get("dc") else svc.profile.charge_efficiency_ac
    return (st.soc - sess["start_soc"]) / 100 * svc.profile.usable_kwh / eff / hours


def _station_row(svc, id_station: str | None) -> dict | None:
    if not id_station:
        return None
    if id_station == HOME_ID:
        return svc.home_station()
    r = svc.con.execute("SELECT * FROM station WHERE id_station=?", (id_station,)).fetchone()
    return dict(r) if r else None


def close_session(svc, sess: dict, st: VehicleState, now: datetime) -> None:
    con = svc.con
    sid = sess["id"]
    if st.soc is not None and st.soc > (sess["last_soc"] or 0):
        sess["last_soc"] = st.soc  # le dernier relevé branché peut dater d'avant la fin de charge
        con.execute("UPDATE charge_session SET last_soc=? WHERE id=?", (st.soc, sid))
    gained = max(0.0, (sess["last_soc"] or 0) - (sess["start_soc"] or 0))
    eff = svc.profile.charge_efficiency_dc if sess["dc"] else svc.profile.charge_efficiency_ac
    kwh = gained / 100 * svc.profile.usable_kwh / eff
    adv = json.loads(sess["advice"] or "{}")
    cost = kwh * adv["eur_kwh_to_target"] if adv.get("eur_kwh_to_target") is not None else None
    con.execute("UPDATE charge_session SET end_ts=?, kwh=?, cost=? WHERE id=?",
                (now.astimezone(timezone.utc).isoformat(timespec="seconds"), kwh, cost, sid))
    con.commit()
    notify.cancel(con, f"sess{sid}:")
    learn_from_session(svc, sess, kwh)
    if gained >= 1:
        notify.send(svc.cfg["notify"], f"Débranchée à {sess['last_soc']:.0f} %",
                    f"{sess['station_name']} : +{gained:.0f} % (≈ {kwh:.1f} kWh".replace(".", ",")
                    + (f", ≈ {cost:.2f} €".replace(".", ",") if cost is not None else "") + ").", 2, ["receipt"],
                    kind="fin_charge")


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
    note = (f"charge du {t0.astimezone(svc.tz):%d/%m %H:%M}, {sess['start_soc']:.0f} → {sess['last_soc']:.0f} %"
            + (f", {avg_kw:.1f} kW en moyenne".replace(".", ",") if avg_kw else ""))
    svc.con.execute("INSERT INTO checkin(id_station, ts, status, observed_kw, note, source) VALUES(?,?,?,?,?,?)",
                    (station, datetime.now(timezone.utc).isoformat(timespec="seconds"), "ok", observed, note,
                     "session"))
    svc.con.commit()
    return {"avg_kw": avg_kw, "observed_kw": observed, "note": note}


def on_vehicle_state(svc, st: VehicleState, now: datetime | None = None) -> str:
    now = now or datetime.now(svc.tz)
    sess = open_session(svc.con)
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


def current(svc) -> dict | None:
    sess = open_session(svc.con)
    if not sess:
        return None
    sess["advice"] = json.loads(sess["advice"] or "{}")
    sess["reminders"] = notify.pending(svc.con, f"sess{sess['id']}:")
    return sess


__all__ = ["on_vehicle_state", "current", "compute_advice", "locate_station", "Need"]
