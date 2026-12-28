"""Retour du 22/12/2026 au soir : branchée sur une borne lente, la voiture attendait le courant (état 0,3) et l'appli
disait « en charge » partout, avec une fin dans l'heure : un vieux « 17 min restantes », gardé par la voiture depuis la charge
d'avant, avait été lu comme une borne très rapide."""

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from chargeplan import api_v1, db, insights, notify, nudges, session
from chargeplan.vehicle import VehicleState, latest_state, store_state

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)

P = ZoneInfo("Europe/Paris")
T0 = datetime(2027, 1, 12, 19, 20, tzinfo=P)
AC = (46.0400, 2.0880)   # borne d'essai sans prise rapide, 22 kW en alternatif


def releve(svc, t, soc, state, remaining=17.0, plug=1):  # noqa: F811
    ts = t.astimezone(timezone.utc).isoformat(timespec="seconds")
    st = VehicleState(ts=ts, data_ts=ts, soc=soc, plug=plug, charge_state=state, charge_remaining_min=remaining,
                      lat=AC[0], lon=AC[1])
    store_state(svc.con, st)
    session.on_vehicle_state(svc, st, t)
    return st


def test_en_attente_de_courant_n_est_pas_en_charge(svc):  # noqa: F811
    st = releve(svc, T0, 53, 0.3)
    assert st.plugged and not st.charging and st.waiting
    b = insights.brief(svc, T0 + timedelta(minutes=6))
    assert b["title"] == "Branchée, mais elle ne charge pas." and b["tone"] == "bad"


def test_une_borne_lente_ne_devient_jamais_rapide(svc):  # noqa: F811
    db.set_meta(svc.con, "vehicle:limit", "100")
    releve(svc, T0, 53, 0.3)
    s = session.current(svc)
    adv = s["advice"]
    assert not s["dc"] and not adv["dc"] and adv["charger_kw"] <= 22
    # même « en charge » avec le vieux temps restant : la borne n'a pas de prise rapide, le chiffre est écarté
    st = releve(svc, T0 + timedelta(minutes=2), 53, 1.0)
    assert not session.looks_dc(svc, st, session.open_session(svc.con))
    assert session.car_implied_kw(svc, st, max_kw=7.4) is None
    adv = session.current(svc)["advice"]
    # 47 % à 7,4 kW au plus : au moins 5 h, jamais une heure
    assert datetime.fromisoformat(adv["eta_full"]) > T0 + timedelta(hours=5)


def test_vitesse_en_direct(svc):  # noqa: F811
    db.set_meta(svc.con, "vehicle:limit", "100")
    releve(svc, T0, 53, 0.3)
    v = session.speed(svc, now=T0 + timedelta(minutes=6))
    assert v["status"] == "waiting" and v["kw"] is None and v["tone"] == "bad"
    # le courant arrive 24 min plus tard ; la voiture annonce son temps restant : 47 % en 6 h 30, soit 7 kW environ à la borne
    t1 = T0 + timedelta(minutes=24)
    releve(svc, t1, 53, 1.0, remaining=390)
    v = session.speed(svc, now=t1 + timedelta(minutes=1))
    assert v["status"] == "charging" and 6 < v["kw"] < 7.6 and v["tone"] == "ok" and v["source"] == "voiture"
    # puis la montée du % fait foi : un point toutes les 8 min, c'est 7 kW ; toutes les 30 min, 2 kW
    for k in range(1, 5):
        releve(svc, t1 + timedelta(minutes=8 * k), 53 + k, 1.0, remaining=390 - 8 * k)
    v = session.speed(svc, now=t1 + timedelta(minutes=33))
    assert v["source"] == "montée du %" and 6 < v["kw"] < 7.8 and v["tone"] == "ok"


def test_jamais_plus_vite_que_la_borne_et_la_voiture(svc):  # noqa: F811
    """Mesuré le 22/12/2026 sur une borne de 7 kW : un point toutes les 6 à 7 min, lu bien au-dessus de ce que la voiture
    sait prendre. L'estimation s'arrête à ce que la borne et la voiture savent faire."""
    db.set_meta(svc.con, "vehicle:limit", "100")
    t, reste = T0, 395
    releve(svc, t, 54, 1.0, remaining=reste)
    for k, s in enumerate((430, 415, 400, 365), 1):
        t += timedelta(seconds=s)
        releve(svc, t, 54 + k, 1.0, remaining=reste - 9 * k)
    v = session.speed(svc, now=t)
    assert v["source"] == "montée du %" and 6.8 <= v["kw"] <= v["expected_kw"] <= 7.5 and v["tone"] == "ok"
    assert session.derived_power_kw(svc, session.open_session(svc.con), latest_state(svc.con), 20) <= 7.5


def test_un_point_vaut_ce_que_les_charges_passees_montrent(svc):  # noqa: F811
    full = svc.profile.usable_kwh / 100
    assert session.point_kwh(svc) == full                       # pas d'historique : la batterie du profil
    for j, (a, b, kwh) in enumerate(((15, 85, 55.0), (20, 100, 63.5), (30, 100, 58.0), (6, 7, 5.0))):
        svc.con.execute("INSERT INTO charge_history(start_ts, end_ts, soc_start, soc_end, kwh, minutes, status, source) "
                        "VALUES(?,?,?,?,?,500,'ok','renault')", (f"2026-11-0{j + 1}T20:00:00Z", f"2026-11-0{j + 2}T05:00:00Z", a, b, kwh))
    got = session.point_kwh(svc)                                # la charge d'un point est trop courte pour compter
    assert 0.78 < got < 0.84 if full > 0.8 else got <= full * 1.1


def test_charge_trop_lente_dite_tout_de_suite(svc):  # noqa: F811
    db.set_meta(svc.con, "vehicle:limit", "100")
    releve(svc, T0, 53, 1.0, remaining=1500)   # 47 % en 25 h : moins de 2 kW
    v = session.speed(svc, now=T0 + timedelta(minutes=1))
    assert v["kw"] < 2.2 and v["tone"] == "bad" and "lente" in v["label"]
    # sans temps restant, un % immobile depuis 40 min borne la vitesse par le haut
    svc.con.execute("DELETE FROM vehicle_state")
    svc.con.execute("DELETE FROM charge_session")
    releve(svc, T0, 53, 1.0, remaining=None)
    releve(svc, T0 + timedelta(minutes=40), 53, 1.0, remaining=None)
    v = session.speed(svc, now=T0 + timedelta(minutes=41))
    assert v["kw"] is None and v["max_kw"] < 2 and v["tone"] == "bad" and "moins de" in v["label"]


def test_alerte_quand_ca_ne_charge_pas(svc, monkeypatch):  # noqa: F811
    sent = []
    monkeypatch.setattr(notify, "send", lambda cfg, title, body, *a, **k: sent.append((title, body, k.get("kind"))) or True)
    releve(svc, T0, 53, 0.3)
    svc.reminders_tick(T0 + timedelta(minutes=2))
    assert not sent                                   # le temps de passer le badge
    releve(svc, T0 + timedelta(minutes=4), 53, 0.3)
    svc.reminders_tick(T0 + timedelta(minutes=5))
    assert [s[0] for s in sent] == ["Branchée, mais elle ne charge pas"] and sent[0][2] == "anomalie"
    # le courant arrive : la question du débranchement part à ce moment-là, avec la bonne heure
    t1 = T0 + timedelta(minutes=20)
    releve(svc, t1, 53, 1.0, remaining=390)
    svc.reminders_tick(t1 + timedelta(minutes=6))
    assert len(sent) == 2 and sent[1][0] == "Ça charge : 7 kW" and sent[1][2] == "branchement"
    svc.reminders_tick(t1 + timedelta(minutes=60))
    assert len(sent) == 2


def test_pas_d_alerte_si_le_courant_arrive_vite(svc, monkeypatch):  # noqa: F811
    sent = []
    monkeypatch.setattr(notify, "send", lambda cfg, title, body, *a, **k: sent.append(title) or True)
    releve(svc, T0, 53, 0.3)
    releve(svc, T0 + timedelta(minutes=3), 53, 1.0, remaining=390)
    svc.reminders_tick(T0 + timedelta(minutes=5))
    assert sent == ["Ça charge : 7 kW"]


def test_charge_programmee_dite_comme_telle(svc, monkeypatch):  # noqa: F811
    sent = []
    monkeypatch.setattr(notify, "send", lambda cfg, title, body, *a, **k: sent.append((title, body)) or True)
    releve(svc, T0, 53, 0.1)
    svc.reminders_tick(T0 + timedelta(minutes=5))
    assert "programmée" in sent[0][1]
    assert session.speed(svc, now=T0 + timedelta(minutes=6))["status"] == "planned"


def test_rappel_avant_l_heure_limite_et_pas_en_pleine_nuit(svc):  # noqa: F811
    class A:
        eta_target = datetime(2027, 1, 13, 0, 40, tzinfo=P)
        unplug_by = datetime(2027, 1, 13, 8, 1, tzinfo=P)
        target_soc = 80
    s = nudges.suggest(svc, A.eta_target, A.unplug_by, T0)
    assert s["at"] == datetime(2027, 1, 13, 7, 45, tzinfo=P) and s["mode"] == "time"
    # sans heure limite, une charge finie à 0 h 40 : au matin, pas en pleine nuit
    s = nudges.suggest(svc, A.eta_target, None, T0)
    assert s["at"] == datetime(2027, 1, 13, 7, 30, tzinfo=P)
    # en journée, sans heure limite : à la fin de la charge
    day = datetime(2027, 1, 12, 14, 0, tzinfo=P)
    s = nudges.suggest(svc, day + timedelta(hours=2), None, day)
    assert s["at"] == day + timedelta(hours=2) and s["mode"] == "target"
    # l'heure limite tombe avant la fin de la charge : c'est elle qui compte
    s = nudges.suggest(svc, day + timedelta(hours=5), day + timedelta(hours=3), day)
    assert s["at"] == day + timedelta(hours=2, minutes=45)


def test_ce_que_l_iphone_recoit(svc):  # noqa: F811
    db.set_meta(svc.con, "vehicle:limit", "100")
    releve(svc, T0, 53, 0.3)
    g = api_v1.glance(svc, T0 + timedelta(minutes=6))
    assert g.car.plugged and g.car.charging is False
    assert g.charge.status == "waiting" and g.charge.eta_target is None and g.charge.eta_full is None
    releve(svc, T0 + timedelta(minutes=20), 53, 1.0, remaining=390)
    g = api_v1.glance(svc, T0 + timedelta(minutes=21))
    assert g.car.charging and g.charge.status == "charging" and 6 < g.charge.speed_kw < 7.6
    assert g.charge.speed_label and g.charge.speed_tone == "ok" and g.charge.eta_target
    assert g.charge.remind_suggestion


def test_releves_serres_juste_apres_le_branchement(svc):  # noqa: F811
    from chargeplan import drive
    now = datetime.now(timezone.utc)
    releve(svc, now, 53, 0.3)
    assert drive.peek_minutes(svc, now + timedelta(minutes=1)) == 2      # la petite question, quatre fois moins lourde
    svc.cfg["vehicle"]["peek_minutes"] = 0                                 # coupée : les relevés complets se resserrent
    assert drive.poll_minutes(svc, now + timedelta(minutes=1)) == 3
    assert drive.poll_minutes(svc, now + timedelta(minutes=45)) == svc.cfg["vehicle"]["poll_minutes_charging"]
    assert json.loads(session.open_session(svc.con)["advice"]) and latest_state(svc.con).waiting


# ---------------------------------------------------------------- l'heure de fin suit le rythme constaté
# Une charge en alternatif, inventée à l'allure d'une vraie : l'heure de chaque point de % et le temps restant annoncé par la
# voiture, bien trop long ; notre calcul, plafonné à la puissance de la borne, prévoyait 1 min de trop par point.
SOIR = [(54, "20:15:00", 390), (55, "20:22:00", 381), (56, "20:29:00", 372), (57, "20:35:30", 363), (58, "20:42:00", 355),
        (59, "20:49:00", 346), (61, "21:02:30", 329), (62, "21:09:00", 321), (63, "21:15:30", 313), (64, "21:22:30", 305),
        (65, "21:29:00", 297), (66, "21:36:00", 289), (67, "21:43:00", 281)]


def _a(h):
    return datetime.combine(T0.date(), datetime.strptime(h, "%H:%M:%S").time(), T0.tzinfo)


def rejoue(svc, jusqu_a):  # noqa: F811
    db.set_meta(svc.con, "vehicle:limit", "100")
    for soc, h, reste in SOIR:
        if soc <= jusqu_a:
            t = _a(h)
            releve(svc, t, soc, 1.0, remaining=reste)
    return t


def historique(svc, charges):  # noqa: F811
    for j, (a, b, kwh) in enumerate(charges):
        svc.con.execute("INSERT INTO charge_history(start_ts, end_ts, soc_start, soc_end, kwh, minutes, status, source) "
                        "VALUES(?,?,?,?,?,500,'ok','renault')",
                        (f"2026-{1 + j // 28:02d}-{1 + j % 28:02d}T20:00:00Z", f"2026-{1 + j // 28:02d}-{1 + j % 28:02d}T23:00:00Z", a, b, kwh))


@pytest.mark.parametrize("vu", [57, 59, 61, 64])
def test_le_rythme_constate_donne_l_heure(svc, vu):  # noqa: F811
    t = rejoue(svc, vu)
    at = datetime.fromisoformat(insights.milestones(svc, t, steps=(67,))["steps"][0]["at"])
    assert abs((at - _a("21:43:00")).total_seconds()) <= 3 * 60


def test_l_heure_affichee_suit_la_charge(svc):  # noqa: F811
    """Restée la même toute la soirée alors que la voiture allait plus vite : elle se recale à chaque écart de 3 min."""
    rejoue(svc, 67)
    a = session.current(svc)["advice"]
    assert a["target_soc"] == 80
    at = datetime.fromisoformat(a["eta_target"]).astimezone(T0.tzinfo)
    assert "23:07" <= at.strftime("%H:%M") <= "23:16"
    # la même heure partout : la limite, les paliers et l'activité partent du même calcul
    m = {x["soc"]: datetime.fromisoformat(x["at"]) for x in insights.milestones(svc, _a("21:43:20"))["steps"]}
    assert abs((m[80] - at).total_seconds()) <= 3 * 60


def test_les_points_du_haut_prennent_plus_de_temps(svc):  # noqa: F811
    assert session.top_weight(svc) == 1.0                       # pas assez de charges passées : aucun effet
    historique(svc, [(a, b, 0.8 * (min(b, 85) - min(a, 85)) + 1.0 * max(0, b - max(a, 85)))
                     for a, b in ((13, 83), (22, 100), (31, 100), (58, 100), (76, 100), (83, 100), (36, 100), (17, 95), (40, 80), (20, 100))])
    assert session.top_weight(svc) == pytest.approx(1.25, abs=0.02)
    t = rejoue(svc, 67)
    m = {x["soc"]: datetime.fromisoformat(x["at"]) for x in insights.milestones(svc, t)["steps"]}
    assert (m[100] - m[90]) / (m[85] - m[80]) == pytest.approx(2 * 1.25, abs=0.1)


def test_un_historique_bizarre_ne_derange_pas_le_calcul(svc):  # noqa: F811
    historique(svc, [(20, 100, 200.0)] * 6 + [(84, 100, 1.0)] * 6)
    assert 1.0 <= session.top_weight(svc) <= 1.5


def test_le_rappel_de_debranchement_suit_sans_se_repeter(svc):  # noqa: F811
    rejoue(svc, 56)
    sid = session.open_session(svc.con)["id"]
    nudges.remind_unplug(svc, sid, at="target", now=_a("20:30:00"))
    key = nudges.unplug_key(sid)
    avant = notify.get(svc.con, key)
    assert avant is not None
    for soc, h, reste in SOIR[3:]:
        releve(svc, _a(h), soc, 1.0, remaining=reste)
    apres = notify.get(svc.con, key)["due_ts"]
    eta = datetime.fromisoformat(session.current(svc)["advice"]["eta_target"])
    assert abs((datetime.fromisoformat(apres) - eta).total_seconds()) < 60
    # déjà envoyé : un petit recalage ne le renvoie pas
    svc.con.execute("UPDATE reminder SET sent_ts=? WHERE key=?", (apres, key))
    releve(svc, _a("21:57:00"), 68, 1.0, remaining=274)
    releve(svc, _a("22:09:00"), 69, 1.0, remaining=267)
    assert notify.get(svc.con, key)["sent_ts"] is not None


def test_le_bilan_compte_ce_qu_un_point_vaut_vraiment(svc):  # noqa: F811
    """Un point facturé vaut un peu plus que le point utile : à 0,87 kWh le point, on en annonçait trop."""
    historique(svc, [(13, 83, 55.1), (22, 100, 61.8), (31, 100, 57.6)])
    t = rejoue(svc, 67)
    releve(svc, t + timedelta(minutes=5), 67, 0.0, plug=0)
    kwh = svc.con.execute("SELECT kwh FROM charge_session ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert kwh == pytest.approx(13 * session.point_kwh(svc) / svc.profile.charge_efficiency_ac, abs=0.05)
