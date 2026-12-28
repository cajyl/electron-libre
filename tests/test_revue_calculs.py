"""Revue complète, lot 1 (23/12/2026) : les calculs, un essai par défaut, vu échouer avant la correction."""

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from chargeplan import insights, optimize, planner, stats
from chargeplan.pricing import load_network_rules, rule_tariff
from chargeplan.vehicle import VehicleState, store_state

from .test_enchainement import (GRANGES, HOME, JEUDI, NOW, SEJOUR, VALMONT, _agenda, _car, _note, s)  # noqa: F401
from .test_v2 import svc  # noqa: F401

P = ZoneInfo("Europe/Paris")


def _roule(s, soc, when, km, at=HOME, gps=None):  # noqa: F811
    """En route, la voiture envoie son % ; sa position et son kilométrage n'avancent qu'une fois garée."""
    ts = when.astimezone(timezone.utc).isoformat(timespec="seconds")
    store_state(s.con, VehicleState(ts=ts, data_ts=ts, soc=soc, plug=0, charge_state=0.4, lat=at[0], lon=at[1],
                                    gps_ts=gps or ts, mileage_km=km))


def _retour(s, when):  # noqa: F811
    return next(t for t in s.upcoming_trip_list(24 * 7, now=when) if t.get("leg") == "retour")


# ---- 1.1 : à l'heure du départ d'un séjour, l'aller disparaissait et le retour semblait tenir sans recharge
def test_en_route_vers_un_sejour_l_aller_reste_compte(s, monkeypatch):  # noqa: F811
    _agenda(s, monkeypatch, SEJOUR)
    avant = JEUDI - timedelta(minutes=10)
    _roule(s, 85, avant, 1000)
    attendu = _retour(s, avant)["soc_before"]
    assert attendu < 50
    # parti, sans nouvelle de la voiture depuis le relevé de 8 h 50
    assert _retour(s, JEUDI + timedelta(minutes=10))["soc_before"] == pytest.approx(attendu, abs=1.5)
    # en route : 79 % relevés, toujours la position de la maison
    _roule(s, 79, JEUDI + timedelta(minutes=41), 1000)
    assert _retour(s, JEUDI + timedelta(minutes=42))["soc_before"] == pytest.approx(attendu, abs=2)
    assert insights.brief(s, JEUDI + timedelta(minutes=42))["title"].startswith("Recharge sur place")
    # arrivée : plus rien à retirer, le % relevé fait foi
    _roule(s, 48, JEUDI + timedelta(hours=2), 1140, at=GRANGES)
    assert _retour(s, JEUDI + timedelta(hours=2, minutes=1))["soc_before"] == pytest.approx(48 - 3 * 3, abs=2)


def test_arret_recharge_en_route_vers_un_sejour(s, monkeypatch):  # noqa: F811
    """Garée à mi-chemin (Valmont, à 125 km de là) : il reste la route depuis cet endroit, pas l'aller entier."""
    _agenda(s, monkeypatch, SEJOUR)
    _roule(s, 40, JEUDI - timedelta(minutes=10), 1000)
    _roule(s, 90, JEUDI + timedelta(minutes=50), 1030, at=VALMONT)
    r = _retour(s, JEUDI + timedelta(minutes=51))
    reste = s.plan("Les Granges", JEUDI, origin=f"{VALMONT[0]},{VALMONT[1]}", soc=100).energy.soc_used_pct
    assert r["soc_before"] == pytest.approx(90 - reste - 3 * 3, abs=2)


# ---- 1.2 : aller-retour, « Pour rentrer (0 km) » tant que la position connue est celle de la maison
def test_aller_retour_en_route_ne_dit_pas_zero_km(s, monkeypatch):  # noqa: F811
    onze = NOW.replace(hour=11)
    note = "DESCRIPTION:Trajet ajouté depuis Électron libre\\, aller-retour\n"
    _agenda(s, monkeypatch, ("Valmont", "Valmont", onze, onze + timedelta(hours=3), note))
    _roule(s, 100, onze - timedelta(minutes=20), 1000)
    plein = s.upcoming_trip_list(24, now=onze - timedelta(minutes=15))[0]
    _roule(s, 99, onze + timedelta(minutes=16), 1000)
    t = s.upcoming_trip_list(24, now=onze + timedelta(minutes=17))[0]
    assert "0 km" not in t["plan"].headline and t["plan"].verdict == "ok"
    assert t["soc_left"] == pytest.approx(plein["soc_left"], abs=1)
    # arrivé à Valmont : il ne reste que le retour
    _roule(s, 92, onze + timedelta(minutes=50), 1030, at=VALMONT)
    t = s.upcoming_trip_list(24, now=onze + timedelta(minutes=51))[0]
    assert t["plan"].headline.startswith("Pour rentrer (30 km)")
    # rentré avant la fin de l'événement : le trajet est fait
    _roule(s, 85, onze + timedelta(hours=2), 1060)
    t = s.upcoming_trip_list(24, now=onze + timedelta(hours=2, minutes=1))[0]
    assert t["soc_left"] == 85 and "0 km" not in t["plan"].headline


# ---- 1.3 : 300 km mesurés en hiver effaçaient l'effet du froid
def test_la_calibration_d_hiver_garde_l_effet_du_froid(svc):  # noqa: F811
    t0 = datetime.now(timezone.utc) - timedelta(days=20)
    for i, temp in enumerate((0, 2, 5, 8, 10, 12, 3, 6)):
        a = t0 + timedelta(days=i)
        svc.con.execute("INSERT INTO drive(start_ts, end_ts, km, kwh, soc_start, soc_end, avg_kmh, temp_c, highway_share) "
                        "VALUES(?,?,?,?,80,70,50,?,0)", (a.isoformat(), (a + timedelta(hours=1)).isoformat(), 40, 8.4, temp))
    svc.con.commit()
    c = svc.profile.consumption
    froid = c.cold_penalty_per_deg
    cal = stats.calibrate(svc.con, highway_factor=c.highway_factor)
    assert cal.km >= 300 and not cal.usable and "temps doux" in cal.note
    svc.apply_calibration()
    assert c.cold_penalty_per_deg == froid > 0


# ---- 1.5 : l'heure limite d'un tarif à la durée reculait à chaque relevé
def test_l_heure_limite_ne_recule_pas_pendant_la_charge(svc):  # noqa: F811
    regle = load_network_rules({"networks": [{"match": {"operator": "x"}, "label": "durée", "ac": {"eur_kwh": 0.3}, "windows": [
        {"from": "00:00", "to": "00:00", "after_min": 295, "eur_min": 0.02}]}]})[0]
    tarif = rule_tariff(regle, False)
    t0 = datetime(2027, 1, 12, 18, 0, tzinfo=P)
    limites = {optimize.advise(svc.profile, 7.4, False, 40 + 5 * k, t0 + timedelta(hours=k), tarif,
                               plugged_since=t0).unplug_by for k in range(4)}
    assert limites == {t0 + timedelta(minutes=295)}


# ---- 1.6 : chargée à 100 %, les trajets étaient comptés depuis l'objectif (80 %)
def test_une_charge_au_dela_de_l_objectif_compte_le_vrai_pourcentage(s):  # noqa: F811
    _car(s, 100, plug=1, cs=1.0)
    s.con.execute("INSERT INTO charge_session(start_ts, start_soc, last_soc, dc, target_soc, advice) VALUES(?,?,?,0,80,?)",
                  ((NOW - timedelta(hours=10)).isoformat(), 40, 100,
                   json.dumps({"target_soc": 80, "eta_target": (NOW - timedelta(hours=3)).isoformat()})))
    s.con.commit()
    _note(s, "Valmont", VALMONT, NOW + timedelta(hours=2), True)
    assert s.upcoming_trip_list(24, now=NOW)[0]["soc_before"] > 98


# ---- 1.10 : aller et retour notés à part, l'aller comptait double dans la charge demandée
def test_le_besoin_ne_double_pas_un_aller_dont_le_retour_est_note(s):  # noqa: F811
    from chargeplan import chain
    _car(s, 100)
    _note(s, "Valmont", VALMONT, NOW + timedelta(hours=2), False)
    _note(s, "Maison", HOME, NOW + timedelta(hours=11), False)
    trips = s.upcoming_trip_list(24, now=NOW)
    un = trips[0]["plan"].energy.soc_used_pct
    assert chain.need(s, trips)[0] == pytest.approx(2 * un + s.cfg["planning"]["reserve_pct"], abs=1.5)


# ---- 1.12 : un % à virgule faisait disparaître l'heure de fin
@pytest.mark.parametrize("soc", [x / 2 for x in range(0, 160)])
def test_l_heure_de_fin_existe_pour_tout_pourcentage(svc, soc):  # noqa: F811
    now = datetime(2027, 1, 12, 18, 0, tzinfo=P)
    a = optimize.advise(svc.profile, 7.4, False, soc, now)
    b = optimize.advise(svc.profile, 7.4, False, soc + 0.25, now)
    assert a.eta_target and b.eta_target and b.eta_target < a.eta_target


# ---- 1.13 : la nuit du changement d'heure, la fin était fausse d'une heure
def test_la_nuit_du_changement_d_heure(svc):  # noqa: F811
    soir = datetime(2027, 3, 27, 23, 0, tzinfo=P)
    normal = datetime(2027, 3, 20, 23, 0, tzinfo=P)
    duree = [(a.eta_target.astimezone(timezone.utc) - t.astimezone(timezone.utc)) for t in (soir, normal)
             for a in [optimize.advise(svc.profile, 7.4, False, 20, t)]]
    assert abs(duree[0] - duree[1]) < timedelta(minutes=1)


# ---- 1.7 : « aucun arrêt atteignable » alors qu'il en faut simplement deux
def test_une_route_a_deux_arrets_ne_dit_pas_qu_il_n_y_en_a_aucun(svc):  # noqa: F811
    from chargeplan.geo import Route
    for i, (sid, lat) in enumerate((("A1", 46.0), ("A2", 47.0), ("A3", 48.0)), 900):
        svc.con.execute("INSERT INTO station(id, id_station, name, lat, lon, max_kw, max_dc_kw, has_dc, has_ccs, n_pdc, hours) "
                        "VALUES(?,?,?,?,1.0,150,150,1,1,4,'24/7')", (i, sid, f"Aire {sid}", lat))
        svc.con.execute("INSERT INTO station_rtree VALUES(?,1,1,?,?)", (i, lat, lat))
        for k in range(4):
            svc.con.execute("INSERT INTO pdc(id_pdc, id_station, power_kw, dc, ccs) VALUES(?,?,150,1,1)", (f"{sid}{k}", sid))
            svc.con.execute("INSERT INTO dyn(id_pdc, etat, occupation, horodatage) VALUES(?,'en_service','libre',?)",
                            (f"{sid}{k}", datetime.now(timezone.utc).isoformat()))
    svc.con.commit()
    a, b = planner.Place(45.0, 1.0, "ici"), planner.Place(51.0, 1.0, "là-bas")
    p = planner.plan_trip(svc.con, svc.profile, svc.rules, a, b, datetime.now(P) + timedelta(hours=2), 100.0,
                          svc.cfg["planning"], lambda o, d: Route(780.0, 450.0, [o, d], 0.9), lambda *_: 5.0)
    assert "ucun arrêt" not in p.headline and "au moins deux arrêts" in p.headline
    assert "km " in p.headline and "Aire A" in p.headline


# ---- 1.4 : trajets perdus ou sous-comptés
T0 = datetime(2027, 1, 12, 8, 0, tzinfo=timezone.utc)


def _releves(con, *rows):
    """(minutes, %, km, branchée, état de charge)"""
    con.execute("DELETE FROM vehicle_state")
    con.execute("DELETE FROM drive")
    base = datetime.now(timezone.utc) - timedelta(days=5)
    for m, soc, km, plug, cs in rows:
        ts = (base + timedelta(minutes=m)).isoformat(timespec="seconds")
        store_state(con, VehicleState(ts=ts, data_ts=ts, soc=soc, mileage_km=km, plug=plug, charge_state=cs))


def _conso(svc):  # noqa: F811
    stats.extract_drives(svc.con, 87.0)
    c = svc.profile.consumption
    svc.con.execute("UPDATE drive SET temp_c=20, highway_share=0")
    utiles = stats._useful(svc.con, c.highway_factor)
    return [round(d["kwh"] / d["km"] * 100, 1) for d in svc.con.execute("SELECT * FROM drive")], len(utiles)


ROUTE = [(0, 90, 1000, 0, 0.0), (15, 84, 1000, 0, 0.0), (30, 78, 1000, 0, 0.0), (45, 70, 1000, 0, 0.0)]


def test_un_trajet_qui_finit_branche_est_garde(svc):  # noqa: F811
    _releves(svc.con, *ROUTE, (60, 62, 1000, 0, 0.0), (66, 60, 1100, 1, 1.0), (90, 75, 1100, 1, 1.0))
    assert _conso(svc) == ([26.1], 1)


def test_une_descente_ne_coupe_pas_le_trajet(svc):  # noqa: F811
    """En montagne, la batterie reprend un point : le départ reste celui d'en bas."""
    _releves(svc.con, *ROUTE, (55, 71, 1000, 0, 0.0), (75, 60, 1100, 0, 0.0))
    assert _conso(svc) == ([26.1], 1)


def test_un_trou_de_releves_en_route_ne_coupe_pas_le_trajet(svc):  # noqa: F811
    _releves(svc.con, (0, 90, 1000, 0, 0.0), (10, 87, 1000, 0, 0.0), (70, 76, 1000, 0, 0.0), (85, 60, 1100, 0, 0.0))
    assert _conso(svc) == ([26.1], 1)


def test_partie_d_une_borne_le_trajet_ne_compte_pas_dans_la_conso(svc):  # noqa: F811
    """Le dernier % relevé en charge est loin du vrai départ : les km comptent, pas la conso."""
    _releves(svc.con, (0, 77, 1000, 1, 1.0), (75, 60, 1100, 0, 0.0))
    assert len(_conso(svc)[0]) == 1 and _conso(svc)[1] == 0


# ---- 1.8 : les premiers jours, l'historique des charges mêlait les grands trajets au rythme ordinaire
def test_le_rythme_des_premiers_jours_ignore_les_grands_trajets(svc):  # noqa: F811
    now = datetime.now(P)
    soc = 80.0
    for k in range(12):     # une charge tous les 3 jours, 9 % entre deux ; deux vacances à 60 % le jour
        d = now - timedelta(days=36 - 3 * k)
        avant = soc - (9 if k not in (4, 8) else 69)
        svc.con.execute("INSERT INTO charge_history(start_ts, soc_start, soc_end) VALUES(?,?,80)",
                        (d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), avant))
    _car(svc, 71, when=now)
    r = insights.daily_rate(svc.con, now)
    assert 2.5 <= r["pct_day"] <= 3.6 and r["charges"] == 12


# ---- 1.15 : « jusqu'à dimanche 2 soir » pour un dimanche dans plus d'un mois
def test_une_date_lointaine_dit_le_mois():
    now = datetime(2027, 3, 20, 10, 0, tzinfo=P)
    assert insights.day_name(datetime(2027, 5, 2, 20, 0, tzinfo=P), now) == "dimanche 2 mai"
    assert insights.day_name(datetime(2027, 4, 4, 20, 0, tzinfo=P), now) == "dimanche 4"


# ---- 1.9 : un trajet noté, ou parti avant minuit, gonflait le rythme ordinaire
def _jour(svc, now, k, drop, km, odo, hour=9):  # noqa: F811
    d = (now - timedelta(days=k)).replace(hour=0, minute=0)
    soc = 90.0
    for h in range(0, 24, 3):
        gone = h >= hour
        ts = (d + timedelta(hours=h)).astimezone(timezone.utc).isoformat(timespec="seconds")
        store_state(svc.con, VehicleState(ts=ts, data_ts=ts, soc=soc - (drop if gone else 0),
                                          mileage_km=odo + (km if gone else 0), plug=0))
    ts = (d + timedelta(hours=23, minutes=30)).astimezone(timezone.utc).isoformat(timespec="seconds")
    store_state(svc.con, VehicleState(ts=ts, data_ts=ts, soc=90.0, mileage_km=odo + km, plug=1, charge_state=0.2))


def test_un_trajet_note_ne_gonfle_pas_le_rythme_ordinaire(svc):  # noqa: F811
    now, odo = datetime.now(P).replace(hour=8, minute=0, second=0, microsecond=0), 1000
    for k in range(10, 0, -1):
        note = k == 3
        _jour(svc, now, k, 15 if note else 3, 59 if note else 12, odo)
        odo += 59 if note else 12
    avant = insights.ordinary_rate(svc.con, now)["pct_day"]
    svc.con.execute("INSERT INTO planned_trip(title, lat, lon, depart_ts, round_trip) VALUES('Valmont', 45.5, 5.9, ?, 1)",
                    ((now - timedelta(days=3)).replace(hour=9).isoformat(),))
    assert insights.ordinary_rate(svc.con, now)["pct_day"] < avant - 0.7


def test_sous_le_plancher_a_cause_d_un_trajet_dit_lequel(svc):  # noqa: F811
    now = datetime.now(P)
    _car(svc, 80, when=now)
    plan = type("P", (), {"energy": type("E", (), {"soc_used_pct": 62.0})(), "soc_target": 77.0, "distance_km": 200.0})()
    trip = {"plan": plan, "depart": (now + timedelta(days=1)).isoformat(), "title": "Valmont"}
    fc = insights.forecast(svc, now, trips=[trip])
    assert fc["trips"][0]["ok"] and fc["charge_by"]["reason"] == "sous 20 % après Valmont"


def test_le_type_de_route_vient_de_l_itineraire(svc):  # noqa: F811
    svc.con.execute("DELETE FROM drive")
    svc.con.execute("INSERT INTO drive(start_ts, end_ts, km, kwh, soc_start, soc_end, avg_kmh, temp_c, highway_share) "
                    "VALUES('2027-01-10T08:00:00+00:00','2027-01-10T18:00:00+00:00',91,24,90,62,9,5,0.75)")
    assert {r["label"]: r["km"] for r in stats.by_road(svc.con)} == {"ville": 0, "route": 0, "autoroute": 91}


# ---- contre-relecture du 24/12/2026 : une course juste avant, un arrêt en chemin
def test_une_course_juste_avant_ne_compte_pas_dans_la_route(s, monkeypatch):  # noqa: F811
    """Rentrée d'une course vingt minutes avant de partir : le retour s'affichait à 0 % pendant tout l'aller."""
    _agenda(s, monkeypatch, SEJOUR)
    _roule(s, 86, JEUDI - timedelta(minutes=50), 1000)
    _roule(s, 85, JEUDI - timedelta(minutes=20), 1003)
    attendu = _retour(s, JEUDI - timedelta(minutes=10))["soc_before"]
    _roule(s, 70, JEUDI + timedelta(minutes=41), 1003)
    assert _retour(s, JEUDI + timedelta(minutes=42))["soc_before"] == pytest.approx(attendu, abs=2)


def test_repartie_d_un_arret_ce_qui_est_deja_brule_ne_compte_pas_deux_fois(s, monkeypatch):  # noqa: F811
    _agenda(s, monkeypatch, SEJOUR)
    _roule(s, 60, JEUDI - timedelta(minutes=10), 1000)
    _roule(s, 90, JEUDI + timedelta(minutes=30), 1030, at=VALMONT)
    _roule(s, 75, JEUDI + timedelta(minutes=70), 1030, at=VALMONT)
    reste = s.plan("Les Granges", JEUDI, origin=f"{VALMONT[0]},{VALMONT[1]}", soc=100).energy.soc_used_pct
    assert _retour(s, JEUDI + timedelta(minutes=71))["soc_before"] == pytest.approx(90 - reste - 3 * 3, abs=2)


def test_aller_retour_apres_une_course_ne_dit_pas_zero_km(s, monkeypatch):  # noqa: F811
    onze = NOW.replace(hour=11)
    note = "DESCRIPTION:Trajet ajouté depuis Électron libre\\, aller-retour\n"
    _agenda(s, monkeypatch, ("Valmont", "Valmont", onze, onze + timedelta(hours=3), note))
    _roule(s, 100, onze - timedelta(minutes=50), 1000)
    _roule(s, 99, onze - timedelta(minutes=20), 1003)
    _roule(s, 97, onze + timedelta(minutes=16), 1003)
    t = s.upcoming_trip_list(24, now=onze + timedelta(minutes=17))[0]
    assert "0 km" not in t["plan"].headline and t["plan"].headline.startswith("En route"), t["plan"].headline


# ---- seconde contre-relecture du 24/12/2026 : demi-tour, course après l'heure, départ d'ailleurs
def test_demi_tour_rentree_a_la_maison_plus_rien_a_retirer(s, monkeypatch):  # noqa: F811
    _agenda(s, monkeypatch, SEJOUR)
    _roule(s, 90, JEUDI - timedelta(minutes=10), 1000)
    _roule(s, 70, JEUDI + timedelta(minutes=80), 1200)
    dedans = _retour(s, JEUDI + timedelta(minutes=110))["soc_before"]
    assert dedans > 55, dedans       # le % relevé, moins les jours ordinaires ; l'aller n'est plus à faire


def test_une_course_apres_l_heure_n_est_pas_le_trajet(s, monkeypatch):  # noqa: F811
    onze = NOW.replace(hour=11)
    note = "DESCRIPTION:Trajet ajouté depuis Électron libre\\, aller-retour\n"
    _agenda(s, monkeypatch, ("Valmont", "Valmont", onze, onze + timedelta(hours=3), note))
    _roule(s, 90, onze - timedelta(minutes=50), 1000)
    _roule(s, 89, onze + timedelta(minutes=10), 1006)
    t = s.upcoming_trip_list(24, now=onze + timedelta(minutes=12))[0]
    assert "maison" not in t["plan"].headline and t["spent"] > 5, t["plan"].headline


def test_partie_d_ailleurs_rentree_avant_l_heure(s, monkeypatch):  # noqa: F811
    onze = NOW.replace(hour=11)
    note = "DESCRIPTION:Trajet ajouté depuis Électron libre\\, aller-retour\n"
    _agenda(s, monkeypatch, ("Valmont", "Valmont", onze, onze + timedelta(hours=3), note))
    maison = s.home_place()
    _roule(s, 91, onze - timedelta(minutes=50), 1000, at=(maison.lat + 0.09, maison.lon))   # 10 km plus loin
    _roule(s, 90, onze - timedelta(minutes=30), 1010)
    _roule(s, 87, onze + timedelta(minutes=16), 1010)
    t = s.upcoming_trip_list(24, now=onze + timedelta(minutes=17))[0]
    assert t["plan"].headline.startswith("En route"), t["plan"].headline


# ---- troisième contre-relecture du 24/12/2026 : passée par la maison après l'heure, puis partie pour de bon
AILLEURS = (HOME[0] + 0.09, HOME[1])   # à 10 km


def _suivi(s, base, points, regards):  # noqa: F811
    """Relevés (minute, %, km, lieu), puis le % prévu pour le retour à chaque regard."""
    out, pts = {}, list(points)
    for r in regards:
        while pts and pts[0][0] <= r:
            k, soc, km, at = pts.pop(0)
            _roule(s, soc, base + timedelta(minutes=k), km, at=at)
        out[r] = _retour(s, base + timedelta(minutes=r))["soc_before"]
    return out


@pytest.mark.parametrize("points, regards", [
    # rentrée de 10 km à 9 h 10, partie pour de bon à 9 h 20
    ([(-60, 91, 990, AILLEURS), (10, 90, 1000, HOME), (32, 84, 1000, HOME), (42, 79, 1000, HOME), (62, 70, 1000, HOME)], [12, 35, 45, 65]),
    # demi-tour à 50 km, 25 min à la maison, puis partie
    ([(-10, 95, 1000, HOME), (75, 72, 1120, HOME), (112, 67, 1120, HOME), (122, 62, 1120, HOME), (150, 50, 1120, HOME)], [76, 113, 123, 151]),
    # course à cheval sur l'heure du départ
    ([(-60, 91, 990, HOME), (-5, 90, 1000, AILLEURS), (10, 89, 1010, HOME), (33, 84, 1010, HOME), (65, 70, 1010, HOME)], [12, 34, 66]),
    # rentrée à 9 h 10, encore à la maison à 9 h 45
    ([(-60, 91, 990, AILLEURS), (10, 90, 1000, HOME)], [12, 45, 90]),
])
def test_passee_par_la_maison_le_sejour_reste_a_faire(s, monkeypatch, points, regards):  # noqa: F811
    """Vingt minutes après, l'aller était cru abandonné : « Batterie suffisante » pour la suite, avec 30 points de trop."""
    _agenda(s, monkeypatch, SEJOUR)
    vus = _suivi(s, JEUDI, points, regards)
    assert max(vus.values()) - min(vus.values()) < 8, vus


@pytest.mark.parametrize("points", [
    [(-60, 91, 990, HOME), (-5, 90, 1000, AILLEURS), (10, 89, 1010, HOME)],   # à cheval sur l'heure
    [(-60, 91, 1000, HOME), (20, 86, 1026, HOME), (35, 83, 1026, HOME)],      # 26 km, pour un aller-retour à 30 km
])
def test_une_course_n_est_pas_l_aller_retour(s, monkeypatch, points):  # noqa: F811
    onze = NOW.replace(hour=11)
    note = "DESCRIPTION:Trajet ajouté depuis Électron libre\\, aller-retour\n"
    _agenda(s, monkeypatch, ("Valmont", "Valmont", onze, onze + timedelta(hours=3), note))
    for k, soc, km, at in points:
        _roule(s, soc, onze + timedelta(minutes=k), km, at=at)
    t = s.upcoming_trip_list(24, now=onze + timedelta(minutes=points[-1][0] + 1))[0]
    assert "maison" not in t["plan"].headline, t["plan"].headline
