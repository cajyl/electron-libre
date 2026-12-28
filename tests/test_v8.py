"""v0.8 (charge réelle du 7/12/2026 sur LY500) : charge rapide reconnue, vrai tarif IZIVIA Lyon,
bornes favorites en direct, retour terrain tiré de la charge."""

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import yaml
from fastapi.testclient import TestClient

from chargeplan import db, favorites, session
from chargeplan.api import create_app
from chargeplan.energy import heure
from chargeplan.pricing import evaluate_tariff, load_network_rules, match_rule, rule_tariff
from chargeplan.profiles import load_profile
from chargeplan.vehicle import VehicleState, store_state

from .test_v2 import ROOT, svc  # noqa: F401  (fixture réutilisée)

P = ZoneInfo("Europe/Paris")
LY500 = {"id_station": "FRGLYPEXEMPLE1", "operator": "IZIVIA", "name": "LY500 - Rue Exemple", "max_dc_kw": 24}


def _rules():
    return load_network_rules(yaml.safe_load((ROOT / "chargeplan" / "data" / "networks.yaml").read_text()))


def test_tarif_izivia_lyon_temps_le_jour_forfait_la_nuit():
    prof = load_profile(ROOT / "profiles" / "renault_scenic_etech_87.yaml", {"ac_effective_kw": 7.4})
    r = match_rule(_rules(), LY500, True, fallback=True)
    t = rule_tariff(r, True)
    sl = prof.simulate_charge(57, 80, 20, True)
    minutes = sum(x[0] for x in sl)
    day, _ = evaluate_tariff(t, datetime(2026, 12, 7, 9, 18, tzinfo=P), sl)
    assert abs(day - 0.10 * minutes) < 0.15          # 6 €/h à la minute
    night, det = evaluate_tariff(t, datetime(2026, 12, 7, 21, 0, tzinfo=P), sl)
    kwh = sum(x[1] for x in sl)
    assert abs(night - (6 + 0.38 * max(0, kwh - 20))) < 0.1 and "forfait 6,00" in det
    # l'AC en journée paie le temps à 7,4 kW : cher ; la nuit, bien moins
    ac = rule_tariff(match_rule(_rules(), LY500, False, fallback=True), False)
    sl_ac = prof.simulate_charge(57, 80, 22, False)
    kwh_ac = sum(x[1] for x in sl_ac)
    assert evaluate_tariff(ac, datetime(2026, 12, 7, 9, 0, tzinfo=P), sl_ac)[0] / kwh_ac > 0.75
    assert evaluate_tariff(ac, datetime(2026, 12, 7, 21, 0, tzinfo=P), sl_ac)[0] / kwh_ac < 0.4


def test_le_tarif_de_rue_ne_s_applique_pas_aux_hubs_rapides():
    rules = _rules()
    hub = {"id_station": "FRGLYPEXEMPLE3", "operator": "IZIVIA", "name": "LY300 - Hub Exemple", "max_dc_kw": 100}
    rue = {"id_station": "FRGLYPEXEMPLE9", "operator": "IZIVIA", "name": "LY900", "max_dc_kw": 24}
    assert match_rule(rules, hub, True, fallback=True).match.get("min_dc_kw") == 61  # sa grille à lui (8/12/2026)
    assert match_rule(rules, rue, True, fallback=True).match.get("max_dc_kw") == 24


def _state(svc, t, soc, **kw):  # noqa: F811
    ts = t.astimezone(timezone.utc).isoformat(timespec="seconds")
    st = VehicleState(ts=ts, data_ts=ts, soc=soc, lat=45.9025, lon=1.7336, **kw)
    store_state(svc.con, st)
    return st


def test_charge_rapide_reconnue_par_le_temps_restant_de_la_voiture(svc):  # noqa: F811
    db.set_meta(svc.con, "vehicle:limit", "80")
    now = datetime(2026, 12, 7, 9, 19, tzinfo=P)
    # mesuré le 7/12 : 57 %, limite 80 %, 76 min restantes en DC ; en AC il en faudrait environ 180
    st = _state(svc, now, 57, plug=1, charge_state=1.0, charge_remaining_min=76)
    assert 15 < session.car_implied_kw(svc, st) < 17 and session.looks_dc(svc, st)
    ac = _state(svc, now, 57, plug=1, charge_state=1.0, charge_remaining_min=185)
    assert not session.looks_dc(svc, ac)
    # sans limite connue, on reste prudent : 100 % supposés, seuil plus haut
    svc.con.execute("DELETE FROM meta WHERE key='vehicle:limit'")
    assert not session.looks_dc(svc, ac)


def test_session_corrigee_en_dc_puis_retour_terrain(svc):  # noqa: F811
    db.set_meta(svc.con, "vehicle:limit", "80")
    t0 = datetime(2026, 12, 7, 9, 18, tzinfo=P)
    svc.con.execute("INSERT INTO station(id_station, name, operator, lat, lon, has_t2, has_dc, has_ccs, max_kw, "
                    "max_ac_kw, max_dc_kw, n_pdc) VALUES('FRGLYPEXEMPLE1', 'LY500 - Rue Exemple', 'IZIVIA', "
                    "45.9025, 1.7336, 1, 1, 1, 24, 22, 24, 4)")
    sid = svc.con.execute("SELECT id FROM station WHERE id_station='FRGLYPEXEMPLE1'").fetchone()["id"]
    svc.con.execute("INSERT INTO station_rtree VALUES(?, 1.7336, 1.7336, 45.9025, 45.9025)", (sid,))
    svc.con.commit()
    st = _state(svc, t0, 57, plug=1, charge_state=1.0)  # premier relevé : pas encore de temps restant
    assert session.on_vehicle_state(svc, st, t0) == "start"
    assert not session.open_session(svc.con)["dc"]
    st = _state(svc, t0 + timedelta(minutes=4), 59, plug=1, charge_state=1.0, charge_remaining_min=69)
    session.on_vehicle_state(svc, st, t0 + timedelta(minutes=4))
    sess = session.open_session(svc.con)
    adv = json.loads(sess["advice"])
    # facturé à la minute : on vise plus haut que la limite (80 %), et on prévient que la voiture coupera à 80 %
    # en DC, IZIVIA arrête de compter quand la charge s'arrête (facture du 7/12/2026) : pas d'occupation à craindre
    assert sess["dc"] and adv["dc"] and adv["target_soc"] > 80 and "occupation" not in (adv["unplug_reason"] or "")
    assert any("remonte la limite" in w for w in adv["warnings"])
    for m, soc in ((20, 65), (40, 72), (64, 80), (70, 80)):
        _state(svc, t0 + timedelta(minutes=m), soc, plug=1, charge_state=1.0 if soc < 80 else 0.2)
    done = t0 + timedelta(minutes=75)
    session.on_vehicle_state(svc, _state(svc, done, 80, plug=0, charge_state=0.4), done)
    ci = dict(svc.con.execute("SELECT * FROM checkin WHERE source='session'").fetchone())
    assert ci["status"] == "ok" and ci["id_station"] == "FRGLYPEXEMPLE1"
    # 23 points en 64 min (fin de charge, pas débranchement), soit ~20 kW côté borne : sous les 24 annoncés
    assert ci["observed_kw"] and 19 < ci["observed_kw"] < 21.5 and "57 → 80 %" in ci["note"]


def test_favorites_rangs_distance_et_etat(svc):  # noqa: F811
    con = svc.con
    for sid, lat, lon in (("FRGLYPEXEMPLE1", 45.9025, 1.7336), ("FRQWCVALMONT", 46.611, 1.695), ("FRX3", 45.907, 1.733)):
        con.execute("INSERT INTO station(id_station, name, operator, lat, lon, has_t2, has_dc, has_ccs, max_kw, "
                    "max_ac_kw, max_dc_kw, n_pdc) VALUES(?, ?, 'X', ?, ?, 1, 1, 1, 24, 22, 24, 2)", (sid, sid, lat, lon))
        con.execute("INSERT INTO pdc(id_pdc, id_station, power_kw, ac, dc, t2, ccs) VALUES(?, ?, 24, 0, 1, 0, 1)",
                    (sid + "1", sid))
    now = datetime(2026, 12, 7, 8, 30, tzinfo=timezone.utc)
    con.execute("INSERT INTO dyn(id_pdc, etat, occupation, horodatage, fetched_at) VALUES(?,?,?,?,?)",
                ("FRGLYPEXEMPLE11", "en_service", "occupe", "2026-12-07 08:14:35.833000+00:00", now.isoformat()))
    con.execute("INSERT INTO dyn(id_pdc, etat, occupation, horodatage, fetched_at) VALUES(?,?,?,?,?)",
                ("FRX31", "inconnu", "inconnu", "2026-11-23 10:04:00+00:00", now.isoformat()))
    con.commit()
    favorites.set_rank(con, "FRGLYPEXEMPLE1", 1)
    favorites.set_rank(con, "FRQWCVALMONT", 1)  # la nouvelle 1re pousse l'ancienne en 2e
    favorites.set_rank(con, "FRX3", 3)
    assert favorites.ranks(con) == {"FRQWCVALMONT": 1, "FRGLYPEXEMPLE1": 2, "FRX3": 3}
    store_state(con, VehicleState(ts=now.isoformat(), soc=60, lat=45.9025, lon=1.7336, plug=1))
    f = favorites.items(svc, now=now + timedelta(minutes=2))
    assert [e["id_station"] for e in f["items"]] == ["FRGLYPEXEMPLE1", "FRX3"]  # Valmont, à 78 km : masquée
    assert f["far"][0]["id_station"] == "FRQWCVALMONT" and not f["stale"]
    pts = {e["id_station"]: e["points"][0] for e in f["items"]}
    assert pts["FRGLYPEXEMPLE1"]["state"] == "occupe" and pts["FRGLYPEXEMPLE1"]["since"].startswith("2026-12-07T08:14")
    assert pts["FRX3"]["state"] == "muet"
    favorites.set_rank(con, "FRQWCVALMONT", None)
    assert favorites.ranks(con) == {"FRGLYPEXEMPLE1": 1, "FRX3": 2}
    c = TestClient(create_app(svc, with_jobs=False))
    assert c.post("/api/favorites", json={"id_station": "INCONNUE", "rank": 1}).status_code == 404
    assert c.get("/api/home").json()["favorites"] == {"FRGLYPEXEMPLE1": 1, "FRX3": 2}


def test_paye_a_la_minute_on_charge_au_dela_de_80(svc):  # noqa: F811
    from chargeplan.optimize import advise, paid_by_the_minute
    prof = load_profile(ROOT / "profiles" / "renault_scenic_etech_87.yaml", {"ac_effective_kw": 7.4})
    t = rule_tariff(match_rule(_rules(), LY500, True, fallback=True), True)
    day = datetime(2026, 12, 7, 9, 40, tzinfo=P)
    from chargeplan.optimize import billed_by_time
    assert billed_by_time(t, day) and not billed_by_time(t, datetime(2026, 12, 7, 21, 0, tzinfo=P))
    assert not paid_by_the_minute(t, day)  # en DC, plus rien de compté une fois la charge finie
    a = advise(prof, 24, True, 66, day, t, car_limit=80)
    # mesuré le 7/12/2026 sur LY500 : 15 kW tenus de 80 à 99 %, le kWh reste vers 0,40 € : on va à 100 %, pas 80
    assert a.target_soc == 100 and "minute" in a.target_reason
    assert max(m[1] for m in a.marginal) < 0.45
    assert any("coupera à 80 %" in w for w in a.warnings) and a.unplug_by < a.eta_target


def test_notifications_reglables(svc):  # noqa: F811
    from chargeplan import notify
    c = TestClient(create_app(svc, with_jobs=False))
    lst = c.get("/api/notifications").json()
    assert {x["kind"] for x in lst} >= {"soir_maison", "soir_dehors", "heure_limite"} and all(x["on"] for x in lst)
    assert c.post("/api/notifications", json={"soir_maison": False}).json()["soir_maison"] is False
    assert c.post("/api/notifications", json={"inconnue": True}).status_code == 400
    assert not notify.allowed("soir_maison") and notify.allowed("soir_dehors") and notify.allowed(None)
    # un rappel déjà programmé d'une famille coupée entre-temps ne part pas
    now = datetime.now(timezone.utc)
    notify.schedule(svc.con, "soir:test", now, "Hey", "corps", 4, kind="soir_maison")
    notify.schedule(svc.con, "soir:test2", now, "Hey", "corps", 4, kind="soir_dehors")
    notify.send_due(svc.con, svc.cfg["notify"], now=now + timedelta(seconds=1))
    assert [t for t, *_ in svc.sent] == ["Hey"]
    assert notify.get(svc.con, "soir:test")["cancelled"] == 1


def test_meteo_actuelle_et_tendance():
    from chargeplan import geo

    class R:
        def __init__(self, d): self.d = d
        def raise_for_status(self): return self
        def json(self): return self.d

    class C:
        def get(self, url, params=None):
            return R({"current": {"temperature_2m": -0.3, "weather_code": 56, "is_day": 1},
                      "hourly": {"time": [f"2026-12-07T{h:02d}:00" for h in range(10, 22)],
                                 "temperature_2m": [-0.3, 0, 0.5, 1, 2.2, 2, 1.5, 1, 0.5, 0, 0, -0.5],
                                 "weather_code": [56, 56, 56, 3, 3, 2, 2, 3, 3, 61, 61, 61],
                                 "precipitation_probability": [80, 70, 60, 20, 10, 5, 5, 10, 30, 70, 80, 80]}})
    w = geo.weather_now(45.897, 1.733, client=C())
    assert w["label"] == "bruine verglaçante" and w["icon"] == "pluie" and w["trend"] == "jusqu'à 13 h environ"
    assert w["min"] == -0.5 and w["max"] == 2.2


def test_historique_des_charges_annote(svc):  # noqa: F811
    svc.con.execute("INSERT INTO station(id_station, name, operator, lat, lon, has_t2, has_dc, has_ccs, max_kw, "
                    "max_ac_kw, max_dc_kw, n_pdc) VALUES('FRGLYPEXEMPLE2', 'LY501 - Place Exemple', 'IZIVIA', "
                    "45.9109, 1.7303, 1, 1, 1, 24, 22, 24, 4)")
    svc.con.execute("INSERT INTO charge_history(start_ts, soc_start, soc_end, kwh, minutes) "
                    "VALUES('2026-12-04T10:58:16Z', 33, 50, 14.15, 33)")
    svc.con.commit()
    c = TestClient(create_app(svc, with_jobs=False))
    h = c.get("/api/charges/history?days=4000").json()[0]
    assert h["kind"] == "24 kW" and h["station_name"] is None and h["est_eur"] is None
    r = c.post("/api/charges/annotate", json={"start_ts": "2026-12-04T10:58:16Z", "id_station": "FRGLYPEXEMPLE2",
                                              "paid_eur": 3.3}).json()
    # 6 €/h à la minute (tarif de rue IZIVIA Lyon), vendredi 11 h 58 : 33 min = 3,30 €
    assert r["station_name"].startswith("LY501") and r["est_eur"] == 3.3 and r["paid_eur"] == 3.3
    assert r["station_source"] == "indiquée par toi"
    assert c.post("/api/charges/annotate", json={"start_ts": "inconnue"}).status_code == 404
    assert c.get("/api/vehicle/image/droite").status_code == 404  # pas encore récupérée
    assert c.get("/api/vehicle/image/../../config").status_code == 404


def test_paliers_et_rappel_a_90(svc):  # noqa: F811
    from chargeplan import insights, notify, nudges
    db.set_meta(svc.con, "vehicle:limit", "100")
    t0 = datetime(2026, 12, 7, 9, 18, tzinfo=P)
    now = t0 + timedelta(minutes=60)
    svc.con.execute("INSERT INTO charge_session(start_ts, start_soc, advice, dc, station_name) VALUES(?,?,?,1,?)",
                    (t0.astimezone(timezone.utc).isoformat(), 57, json.dumps({"target_soc": 95, "charger_kw": 24}),
                     "LY500"))
    svc.con.commit()
    _state(svc, now, 81, plug=1, charge_state=1.0, charge_remaining_min=80)
    m = insights.milestones(svc, now)
    # 24 points en 60 min : ~22 kW ; la fin ralentit (courbe de la voiture au-dessus de 90 %)
    assert 19 < m["kw"] < 25 and [x["soc"] for x in m["steps"]] == [85, 90, 95, 100]
    t = [datetime.fromisoformat(x["at"]) for x in m["steps"]]
    assert (t[3] - t[2]) > (t[1] - t[0]) and m["car"]["soc"] == 100
    sid = svc.con.execute("SELECT id FROM charge_session").fetchone()["id"]
    r = nudges.remind_unplug(svc, sid, soc=90, now=now)
    assert r["at"] == datetime.fromisoformat(m["steps"][1]["at"]).isoformat(timespec="seconds")
    assert notify.get(svc.con, nudges.unplug_key(sid))["due_ts"]


def test_calendrier_dedie_un_evenement_est_un_trajet():
    from chargeplan import agenda
    ics = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:a1
DTSTART;TZID=Europe/Paris:20261208T090000
DTEND;TZID=Europe/Paris:20261208T100000
SUMMARY:Départ Aix-en-Provence
END:VEVENT
BEGIN:VEVENT
UID:a2
DTSTART;TZID=Europe/Paris:20261209T090000
DTEND;TZID=Europe/Paris:20261209T100000
SUMMARY:Fin abonnement résident EasyPark
END:VEVENT
BEGIN:VEVENT
UID:a3
DTSTART;TZID=Europe/Paris:20261210T080000
DTEND;TZID=Europe/Paris:20261210T090000
SUMMARY:Chalet
LOCATION:Valmont
END:VEVENT
END:VCALENDAR"""
    now = datetime(2026, 12, 7, 12, 0, tzinfo=P)
    trips = agenda.upcoming_trips("x", 24 * 7, ["visio"], now=now, text=ics, dedicated=True)
    assert [(t.title, t.location) for t in trips] == [("Départ Aix-en-Provence", "Aix-en-Provence"), ("Chalet", "Valmont")]
    # un agenda ordinaire ne garde que les événements avec un lieu
    assert [t.location for t in agenda.upcoming_trips("x", 24 * 7, ["visio"], now=now, text=ics)] == ["Valmont"]


def test_retour_terrain_sur_une_seule_prise(svc):  # noqa: F811
    con = svc.con
    con.execute("INSERT INTO station(id_station, name, operator, lat, lon, has_t2, has_dc, has_ccs, max_kw, max_ac_kw, "
                "max_dc_kw, n_pdc) VALUES('S1', 'LY500', 'IZIVIA', 45.9025, 1.7336, 1, 1, 1, 24, 22, 24, 2)")
    for pdc in ("S1A", "S1B"):
        con.execute("INSERT INTO pdc(id_pdc, id_station, power_kw, ac, dc, t2, ccs) VALUES(?, 'S1', 24, 0, 1, 0, 1)", (pdc,))
    con.execute("INSERT INTO dyn(id_pdc, etat, occupation, horodatage, fetched_at) VALUES('S1B', 'inconnu', 'inconnu', "
                "'2026-11-23 10:04:00+00:00', ?)", (datetime.now(timezone.utc).isoformat(),))
    con.commit()
    svc.checkin("S1", "ko", note="écran éteint, badge et appli refusés", id_pdc="S1B")
    favorites.set_rank(con, "S1", 1)
    store_state(con, VehicleState(ts=datetime.now(timezone.utc).isoformat(), soc=60, lat=45.9025, lon=1.7336))
    e = favorites.items(svc)["items"][0]
    b = next(p for p in e["points"] if p["id_pdc"] == "S1B")
    assert b["state"] == "hs" and b["label"].startswith("ne démarre pas")
    # la station n'est pas jugée sur cette seule prise
    assert e["reliability"]["usable"] and not any("panne" in w for w in e["reliability"]["reasons"])


def test_abonnement_resident_depuis_le_calendrier(svc, monkeypatch):  # noqa: F811
    from chargeplan import agenda, notify
    svc.cfg.raw.setdefault("agenda", {})
    monkeypatch.setitem(svc.cfg["agenda"], "ical_url", "x")
    monkeypatch.setitem(svc.cfg["agenda"], "dedicated", True)
    ics = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:p1
DTSTART;TZID=Europe/Paris:20261224T220000
DTEND;TZID=Europe/Paris:20261224T230000
SUMMARY:Fin abonnement résident EasyPark
END:VEVENT
END:VCALENDAR"""
    monkeypatch.setattr(agenda, "_fetch", lambda url, max_age_s=300: ics)
    now = datetime(2026, 12, 7, 10, 0, tzinfo=P)
    svc.set_parking(zone="6900000", price_eur=15)
    pk = svc.parking(now)
    assert pk["source"] == "calendrier" and pk["end"].startswith("2026-12-24T22:00") and pk["zone"] == "6900000"
    assert svc.parking_tick(now) == "trop tôt"
    # 2 jours avant, à 19 h, puis chaque jour tant que rien n'est noté, même après la fin
    assert svc.parking_tick(datetime(2026, 12, 22, 12, 0, tzinfo=P)) == "programmé"
    r = notify.get(svc.con, "parking:202612242200:20261222")
    assert r["due_ts"].startswith("2026-12-22T18:00") and r["kind"] == "stationnement"
    assert svc.parking_tick(datetime(2026, 12, 27, 9, 0, tzinfo=P)) == "programmé"
    assert notify.get(svc.con, "parking:202612242200:20261227")["title"] == "Stationnement : abonnement terminé"
    # renouvellement noté : nouvelle date, les rappels en attente s'annulent
    svc.set_parking(end="2027-01-26T22:00")
    assert notify.get(svc.con, "parking:202612242200:20261227")["cancelled"] == 1
    # réglage : pas tous les jours, seulement 2 jours avant et le jour même
    svc.set_parking_settings(daily=False)
    assert svc.parking_tick(datetime(2027, 1, 25, 10, 0, tzinfo=P)) == "pas aujourd'hui"
    assert svc.parking_tick(datetime(2027, 1, 26, 10, 0, tzinfo=P)) == "programmé"


def test_l_historique_d_avant_toi_ne_compte_pas(svc):  # noqa: F811
    from chargeplan import insights
    now = datetime(2026, 12, 7, 9, 0, tzinfo=P)
    for days_ago, a, b in ((150, 10, 100), (120, 20, 100), (30, 40, 100), (20, 30, 100), (10, 30, 100)):
        t = (now - timedelta(days=days_ago)).astimezone(timezone.utc).isoformat(timespec="seconds")
        svc.con.execute("INSERT INTO charge_history(start_ts, soc_start, soc_end, kwh, minutes) VALUES(?,?,?,?,?)",
                        (t, a, b, (b - a) * 0.87, 300))
    svc.con.commit()
    assert len(svc.charge_history(400)) == 5
    insights.set_prefs(svc.con, owned_since=(now - timedelta(days=60)).date().isoformat(), owned_km=12000)
    assert len(svc.charge_history(400)) == 3
    store_state(svc.con, VehicleState(ts=now.astimezone(timezone.utc).isoformat(), soc=50))
    assert insights.daily_rate(svc.con, now, days=400)["charges"] == 3
    assert insights.get_prefs(svc.con)["owned_km"] == 12000


def test_sejour_aller_retour_et_lieu_a_preciser(svc, monkeypatch):  # noqa: F811
    from chargeplan import agenda
    monkeypatch.setitem(svc.cfg["agenda"], "ical_url", "x")
    monkeypatch.setitem(svc.cfg["agenda"], "dedicated", True)
    ics = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:valmont@google.com
DTSTART;VALUE=DATE:20261211
DTEND;VALUE=DATE:20261214
SUMMARY:Séjour Valmont
END:VEVENT
BEGIN:VEVENT
UID:granges@google.com
DTSTART;VALUE=DATE:20261218
DTEND;VALUE=DATE:20261222
SUMMARY:Séjour aux Granges
LOCATION:Les Granges, France
END:VEVENT
END:VCALENDAR"""
    monkeypatch.setattr(agenda, "_fetch", lambda url, max_age_s=300: ics)
    now = datetime(2026, 12, 7, 11, 0, tzinfo=P)
    trips = svc.upcoming_trip_list(hours=45 * 24, now=now, with_plan=False)
    legs = [(t["title"], t.get("leg"), t["where"], t["needs_place"], t["depart"][:16]) for t in trips]
    assert legs == [("Séjour Valmont", "aller", "Valmont", True, "2026-12-11T09:00"),
                    ("Séjour Valmont", "retour", "Valmont", True, "2026-12-13T15:00"),
                    ("Séjour aux Granges", "aller", "Les Granges, France", False, "2026-12-18T09:00"),
                    ("Séjour aux Granges", "retour", "Les Granges, France", False, "2026-12-21T15:00")]
    # tu précises l'adresse : elle suit l'événement même si tu changes ses dates
    svc.set_agenda_override("valmont@google.com", where="Valmont-le-Haut")
    ics2 = ics.replace("20261211", "20261210")
    monkeypatch.setattr(agenda, "_fetch", lambda url, max_age_s=300: ics2)
    t = svc.upcoming_trip_list(hours=45 * 24, now=now, with_plan=False)[0]
    assert t["where"] == "Valmont-le-Haut" and not t["needs_place"] and t["depart"].startswith("2026-12-10")
    svc.set_agenda_override("granges@google.com", ignore=True)
    assert all(x["uid"] != "granges@google.com" for x in svc.upcoming_trip_list(hours=45 * 24, now=now, with_plan=False))


def test_courbe_dc_lente_mesuree_le_7_12():
    prof = load_profile(ROOT / "profiles" / "renault_scenic_etech_87.yaml")
    # LY500, 24 kW DC, 0 °C : 57 à 80 % en 56 min, 80 à 100 % en 72 min (relevés Renault à la minute)
    assert abs(prof.charge_time_min(57, 80, 22.5, True) - 56) < 3
    assert abs(prof.charge_time_min(80, 100, 24, True) - 72) < 4
    # une borne rapide garde la courbe haute puissance (56 kW à 80 %)
    assert prof.dc_power_kw(80, 150) == 56 and prof.dc_power_kw(85, 24) < 16


def test_prix_affiche_batterie_pleine():
    from chargeplan.chargers import price_window
    # à 100 %, on ne montre pas une charge vide à « 0,00 € » mais le prix des 30 derniers points
    assert price_window(100, 100) == (70, 100) and price_window(95, 100) == (70, 100)
    assert price_window(40, 80) == (40, 80)


def test_boutons_signes_sans_jeton_dans_la_notification(svc):  # noqa: F811
    from chargeplan import notify
    api = {"public_url": "https://voiture.example", "token": "jeton.de.test.assez.long.pour.les.tests"}
    a = notify.action_http("Rien de prévu", api, "/api/week/none")
    assert "s3cret" not in json.dumps(a) and "headers" not in a and "sig=" in a["url"] and "exp=" in a["url"]
    v = notify.action_view("Ouvrir", api, "/#/trajets")
    assert "token" not in v["url"] and v["url"].endswith("/#/trajets")
    # la signature vaut pour ce chemin et ces paramètres, pas pour d'autres, et pas après expiration
    p = notify.signed_path(api, "/api/reminders/snooze?key=k1&minutes=60", now=1000)
    q = [tuple(x.split("=")) for x in p.split("?")[1].split("&")]
    assert notify.check_signed(api["token"], "/api/reminders/snooze", q, now=1001)
    assert not notify.check_signed(api["token"], "/api/reminders/snooze", [("minutes", "600") if k == "minutes" else (k, w) for k, w in q], now=1001)
    assert not notify.check_signed(api["token"], "/api/reminders/off", q, now=1001)
    assert not notify.check_signed(api["token"], "/api/reminders/snooze", q, now=1000 + notify.ACTION_TTL_S + 5)
    # par l'API : le bouton signé passe, sans signature non, le jeton complet toujours
    svc.cfg["api"]["token"] = "jeton.de.test.assez.long.pour.les.tests"
    try:
        c = TestClient(create_app(svc, with_jobs=False))
        url = notify.signed_path(svc.cfg["api"], "/api/week/none")
        assert c.post(url).status_code == 200
        assert c.post("/api/week/none").status_code == 401
        assert c.post(url.replace("/week/none", "/week/snooze")).status_code == 401
        assert c.post("/api/week/none", headers={"Authorization": "Bearer jeton.de.test.assez.long.pour.les.tests"}).status_code == 200
        assert c.post("/api/week/none", headers={"Authorization": "Bearer faux"}).status_code == 401
    finally:
        svc.cfg["api"]["token"] = None


def test_api_fermee_sans_jeton_hors_de_la_machine(svc):  # noqa: F811
    svc.cfg["api"]["token"] = None
    app = create_app(svc, with_jobs=False)
    assert TestClient(app).get("/api/prefs").status_code == 200                      # la machine elle-même
    assert TestClient(app, client=("100.64.0.7", 50000)).get("/api/prefs").status_code == 401   # le réseau
    # un relais local (tailscale serve, Caddy) ne fait pas passer une requête d'ailleurs pour locale
    assert TestClient(app).get("/api/prefs", headers={"X-Forwarded-For": "100.64.0.7"}).status_code == 401


def test_bouton_essai_des_notifications(svc):  # noqa: F811
    from chargeplan import notify
    svc.cfg["api"]["token"] = "jeton.de.test.assez.long.pour.les.tests"
    try:
        c = TestClient(create_app(svc, with_jobs=False))
        url = notify.signed_path(svc.cfg["api"], "/api/ping")
        assert c.post(url).json()["ok"] and c.get("/api/ping?token=jeton.de.test.assez.long.pour.les.tests").json()["last"]
    finally:
        svc.cfg["api"]["token"] = None


def test_journal_des_requetes_sans_cle():
    import logging
    from chargeplan.cli import _RedactQuery
    r = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', ("1.2.3.4:5", "GET", "/api/vehicle/image/droite?token=s3cret&x=1", "1.1", 200), None)
    _RedactQuery().filter(r)
    assert "s3cret" not in r.getMessage() and "/api/vehicle/image/droite?… " in r.getMessage()


def test_api_v1_contrat_des_applis(svc):  # noqa: F811
    svc.cfg["api"]["token"] = "jeton.de.test.assez.long.pour.les.tests"
    try:
        c = TestClient(create_app(svc, with_jobs=False))
        H = {"Authorization": "Bearer jeton.de.test.assez.long.pour.les.tests"}
        assert c.get("/api/v1/glance").status_code == 401
        now = datetime.now(timezone.utc)
        # un relevé envoyé par l'appli de la voiture : enregistré, et la charge démarre
        r = c.post("/api/v1/vehicle/readings", headers=H, json={"ts": now.isoformat(), "soc": 41, "range_km": 160,
                                                                  "plugged": True, "charging": True, "source": "voiture"})
        assert r.status_code == 200 and r.json()["stored"] and r.json()["session"] == "start"
        # un relevé plus ancien que le dernier connu est ignoré
        old = c.post("/api/v1/vehicle/readings", headers=H, json={"ts": (now - timedelta(hours=2)).isoformat(), "soc": 30})
        assert old.json() == {"stored": False, "session": "none"}
        g = c.get("/api/v1/glance", headers=H).json()
        assert g["v"] == 1 and g["car"]["soc"] == 41 and g["car"]["plugged"] is True and g["brief"]["title"]
        assert set(g) >= {"updated_at", "name", "car", "limit_pct", "charge", "brief", "next_trip", "favorite", "weather"}
        assert g["weather"]["temp"] == 3.0 and g["weather"]["icon"] == "nuage"  # la météo à la voiture
        assert c.get("/api/v1/vehicle", headers=H).json()["soc"] == 41
        assert c.post("/api/v1/vehicle/readings", headers=H, json={"ts": now.isoformat(), "soc": 140}).status_code == 422
        # les bornes autour d'un point, pour l'écran de la voiture : coordonnées, prix, fiabilité
        near = c.get("/api/v1/chargers/near?lat=46.054&lon=2.120&radius_km=30", headers=H)
        assert near.status_code == 200 and near.json()
        b = near.json()[0]
        assert {"id_station", "name", "lat", "lon", "distance_km", "dc", "eur_kwh", "reliability", "reasons",
                "favorite_rank"} <= set(b) and len(b["reasons"]) <= 2
        assert c.get("/api/v1/chargers/near?lat=46.037", headers=H).status_code == 422
        # les onglets de l'appli iPhone : trajets et batterie prévue, bilan du mois, notifications par thème
        tr = c.get("/api/v1/trips", headers=H)
        assert tr.status_code == 200 and set(tr.json()) >= {"trips", "forecast", "calendar_connected"}
        mo = c.get("/api/v1/month", headers=H).json()
        assert set(mo) >= {"month", "eur", "kwh", "charges", "by_temperature", "good", "bad"} and len(mo["month"]) == 7
        assert c.get("/api/v1/month?m=2026-13", headers=H).status_code == 422
        # arrêter la clim : refusé proprement quand le fournisseur ne sait pas le faire (pas de voiture dans les tests)
        assert c.post("/api/v1/climate/stop", headers=H).status_code in (409, 502)
        # retrouver la voiture : refusé proprement sans fournisseur qui sait le faire
        assert c.post("/api/v1/vehicle/lights", headers=H).status_code == 409
        assert c.post("/api/v1/vehicle/horn", headers=H).status_code == 409
        ns = c.get("/api/v1/notifications", headers=H).json()
        assert ns and {n["group"] for n in ns} <= {"batterie", "charge", "stationnement", "voiture"}
        k = ns[0]["kind"]
        after = c.post("/api/v1/notifications", headers=H, json={k: not ns[0]["on"]}).json()
        assert next(n for n in after if n["kind"] == k)["on"] is (not ns[0]["on"])
        assert c.post("/api/v1/notifications", headers=H, json={"inconnue": True}).status_code == 400
        # l'appli web : la liste de « Mes tarifs »
        assert c.get("/api/my-tariffs", headers=H).status_code == 200
        # décrite dans le schéma OpenAPI (servi seulement avec api.docs, 16/12/2026 ; ici lu directement)
        assert c.get("/openapi.json").status_code == 404
        paths = c.app.openapi()["paths"]
        assert {"/api/v1/glance", "/api/v1/vehicle/readings", "/api/v1/charge/limit", "/api/v1/chargers/near",
                "/api/v1/trips", "/api/v1/month", "/api/v1/notifications"} <= set(paths)
    finally:
        svc.cfg["api"]["token"] = None


def test_sauvegarde_de_nuit(svc, tmp_path, monkeypatch):  # noqa: F811
    import gzip
    import sqlite3
    from datetime import date
    from chargeplan import backup
    monkeypatch.setattr(type(svc.cfg), "data_dir", property(lambda self: tmp_path))
    tz = svc.tz
    assert backup.tick(svc, datetime(2026, 12, 8, 2, 0, tzinfo=tz)) == "rien"       # trop tôt dans la nuit
    out = backup.tick(svc, datetime(2026, 12, 8, 3, 30, tzinfo=tz))
    assert "electron-libre-2026-12-08.sqlite.gz" in out
    assert backup.tick(svc, datetime(2026, 12, 8, 4, 0, tzinfo=tz)) == "rien"       # une seule fois par nuit
    gz = tmp_path / "backups" / "electron-libre-2026-12-08.sqlite.gz"
    raw = tmp_path / "copie.sqlite"
    raw.write_bytes(gzip.decompress(gz.read_bytes()))
    assert sqlite3.connect(raw).execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    # rotation : 14 nuits, puis un dimanche par semaine sur 8 semaines
    for k in range(1, 90):
        (tmp_path / "backups" / f"electron-libre-{(date(2026, 12, 8) - timedelta(days=k)).isoformat()}.sqlite.gz").write_bytes(b"x")
    backup.prune(tmp_path, date(2026, 12, 8))
    kept = sorted(p.name[15:25] for p in (tmp_path / "backups").glob("*.gz"))
    assert len([d for d in kept if (date(2026, 12, 8) - date.fromisoformat(d)).days < 14]) == 14
    assert all(date.fromisoformat(d).weekday() == 6 for d in kept if (date(2026, 12, 8) - date.fromisoformat(d)).days >= 14)
    assert len(kept) <= 14 + 8


def test_etat_de_la_clim_honnete(svc):  # noqa: F811
    """La voiture ne remonte l'état de sa clim qu'à ses moments (8/12/2026) : on n'affirme que ce qu'on sait."""
    from chargeplan import comfort
    svc.con.execute("DELETE FROM meta WHERE key='hvac:cmd'")
    now = datetime(2026, 12, 8, 10, 20, tzinfo=timezone.utc)
    assert comfort.hvac_view(svc, "on", "2026-12-08T10:15:00Z", now)["state"] == "on"
    v = comfort.hvac_view(svc, "on", "2026-12-08T10:00:00Z", now)
    assert v["state"] == "on_stale" and "11 h" in v["label"]  # heure de Paris
    assert comfort.hvac_view(svc, "on", "2026-12-08T05:00:00Z", now)["state"] is None
    assert comfort.hvac_view(svc, "on", None, now)["state"] is None
    assert comfort.hvac_view(svc, "off", "2026-12-08T10:00:00Z", now)["state"] == "off"
    # l'arrêt demandé après le dernier état de la voiture : dit tel quel, jusqu'à ce qu'elle réponde
    comfort.note_command(svc, "stop", datetime(2026, 12, 8, 10, 11, 37, tzinfo=timezone.utc))
    v = comfort.hvac_view(svc, "on", "2026-12-08T10:10:52Z", now)
    assert v["state"] == "stopping" and v["label"].startswith("arrêt demandé à 11 h 11")
    assert comfort.hvac_view(svc, "off", "2026-12-08T10:18:00Z", now)["state"] == "off"
    comfort.note_command(svc, "start", datetime(2026, 12, 8, 10, 19, tzinfo=timezone.utc))
    assert comfort.hvac_view(svc, "off", "2026-12-08T10:18:00Z", now)["state"] == "starting"


def test_clim_avant_les_departs(svc):  # noqa: F811
    """Mode auto et « Je pars à » (8/12/2026) : la voiture prête au départ, réglable depuis les applis."""
    svc.cfg["api"]["token"] = "jeton.de.test.assez.long.pour.les.tests"
    svc.cfg["comfort"]["dry_run"] = True  # pas de vraie voiture : on programme sans rien lancer
    try:
        c = TestClient(create_app(svc, with_jobs=False))
        H = {"Authorization": "Bearer jeton.de.test.assez.long.pour.les.tests"}
        p = c.get("/api/v1/climate", headers=H).json()
        # mode auto éteint tant qu'on ne l'allume pas (16/12/2026), puis allumé depuis l'appli
        assert p["auto"] is False and p["available"] and p["heat_below_c"] == 12
        assert c.post("/api/v1/climate/auto", headers=H, json={"on": True}).json()["auto"] is True
        # un départ noté : 2 °C dehors (temp_fn des tests), donc lancement 20 min avant, à la température choisie
        at = datetime.now(svc.tz) + timedelta(hours=3)
        r = c.post("/api/v1/climate/departure", headers=H, json={"at": f"{at:%H:%M}", "temperature": 20}).json()
        assert r["ok"] and f"pour ton départ de {heure(at)}" in r["detail"] and "20 °C" in r["detail"]
        dep = r["plan"]["departures"][0]
        assert any(x["manual"] and x["temp"] == 20 for x in r["plan"]["planned"])
        # le mode auto coupé : le départ noté à la main reste préparé
        p = c.post("/api/v1/climate/auto", headers=H, json={"on": False}).json()
        assert p["auto"] is False and any(x["manual"] for x in p["planned"])
        # « Pas cette fois », puis retirer le départ
        key = next(x["key"] for x in p["planned"] if x["manual"])
        assert not any(x["key"] == key for x in c.post("/api/v1/climate/skip", headers=H, json={"key": key}).json()["planned"])
        assert c.delete(f"/api/v1/climate/departure/{dep['id']}", headers=H).json()["departures"] == []
        assert c.post("/api/v1/climate/departure", headers=H, json={"at": "pas une heure"}).status_code == 422
        assert c.post("/api/v1/climate/auto", headers=H, json={"on": True}).json()["auto"] is True
    finally:
        svc.cfg["api"]["token"] = None
        svc.cfg["comfort"]["dry_run"] = False


def test_je_pars_dans_un_quart_d_heure_lance_tout_de_suite(svc):  # noqa: F811
    """Trop tard pour les 20 min voulues : la clim part aussitôt, au lieu de « rien ne sera lancé » (22/12/2026)."""
    from chargeplan import comfort
    svc.cfg["comfort"]["dry_run"] = True
    try:
        at = datetime.now(svc.tz) + timedelta(minutes=12)
        detail = comfort.add_departure(svc, at)["detail"]
        assert detail.startswith("Clim lancée à") and "rien ne sera" not in detail
        due = svc.con.execute("SELECT key, due_ts FROM scheduled_action WHERE kind='hvac_start' AND status='pending'").fetchone()
        assert abs((datetime.fromisoformat(due["due_ts"]) - datetime.now(svc.tz)).total_seconds()) < 60
        # il vient de le demander : aucune notification pour confirmer
        assert not svc.con.execute("SELECT 1 FROM reminder WHERE key=?", (due["key"] + ":ask",)).fetchone()
        # la tâche de fond qui repasse ne repousse pas le lancement, et un départ dans 2 min ne lance rien
        assert comfort.plan_comfort(svc, datetime.now(svc.tz) + timedelta(minutes=4)) == []
        assert "rien ne sera lancé" in comfort.add_departure(svc, datetime.now(svc.tz) + timedelta(minutes=2))["detail"]
    finally:
        svc.con.execute("DELETE FROM departure")
        svc.con.execute("DELETE FROM scheduled_action")
        svc.con.commit()
        svc.cfg["comfort"]["dry_run"] = False


def test_hubs_izivia_de_lyon():
    """Grille Grand Lyon lue le 8/12/2026 : les hubs de 50 et 150 kW ont leur prix, pas celui des bornes de rue."""
    rules = _rules()
    hub = match_rule(rules, {"id_station": "FRGLYPEXEMPLE9", "operator": "IZIVIA", "max_dc_kw": 150}, dc=True, fallback=True)
    assert hub and hub.dc.energy_eur_kwh == 0.55
    mid = match_rule(rules, {"id_station": "FRGLYPEXEMPLE8", "operator": "IZIVIA", "max_dc_kw": 50}, dc=True, fallback=True)
    assert mid and mid.dc.energy_eur_kwh == 0.45
    rue = match_rule(rules, {"id_station": "FRGLYPEXEMPLE7", "operator": "IZIVIA", "max_dc_kw": 24}, dc=True, fallback=True)
    assert rue and rue.dc.energy_eur_kwh == 0.0 and rue.windows


def test_appairage_par_qr_code(svc):  # noqa: F811
    """Un QR code à usage unique remplace la clé à coller ; chaque appareil a sa clé, retirée d'un geste (8/12/2026)."""
    svc.cfg["api"]["token"] = "jeton.de.test.assez.long.pour.les.tests"
    svc.cfg["api"]["public_url"] = "https://exemple.invalid"
    try:
        c = TestClient(create_app(svc, with_jobs=False))
        H = {"Authorization": "Bearer jeton.de.test.assez.long.pour.les.tests"}
        assert c.post("/api/v1/pairing").status_code == 401  # il faut être déjà connecté pour montrer un QR code
        p = c.post("/api/v1/pairing", headers=H).json()
        assert p["url"].startswith("electronlibre://pair?s=https%3A%2F%2Fexemple.invalid&c=") and p["svg"].startswith("<svg")
        code = p["url"].split("&c=")[1]
        # le code s'échange sans clé, une seule fois
        k = c.post("/api/v1/pairing/claim", json={"code": code, "name": "iPhone d'essai"})
        assert k.status_code == 200 and k.json()["key"].startswith("el_")
        assert c.post("/api/v1/pairing/claim", json={"code": code}).status_code == 403
        assert c.post("/api/v1/pairing/claim", json={"code": "faux"}).status_code == 403
        key = {"Authorization": "Bearer " + k.json()["key"]}
        assert c.get("/api/v1/glance", headers=key).status_code == 200
        devs = c.get("/api/v1/devices", headers=key).json()
        assert [d["name"] for d in devs] == ["iPhone d'essai"]
        # une clé d'appareil ne relie ni ne retire rien : seule la clé principale le peut
        assert c.post("/api/v1/pairing", headers=key).status_code == 403
        assert c.delete(f"/api/v1/devices/{devs[0]['id']}", headers=key).status_code == 403
        # retiré : sa clé ne marche plus ; une clé inventée non plus
        assert c.delete(f"/api/v1/devices/{devs[0]['id']}", headers=H).json() == []
        assert c.get("/api/v1/glance", headers=key).status_code == 401
        assert c.get("/api/v1/glance", headers={"Authorization": "Bearer el_inventee"}).status_code == 401
    finally:
        svc.cfg["api"]["token"] = None
        svc.cfg["api"]["public_url"] = None
