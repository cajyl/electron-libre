import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from chargeplan import db, irve
from chargeplan.chargers import ChargeRequest, evaluate_station, near
from chargeplan.energy import trip_energy
from chargeplan.geo import Route
from chargeplan.planner import Place, plan_trip
from chargeplan.pricing import estimate_cost, evaluate_tariff, parse_tarification, tariff_from_rows
from chargeplan.vehicle import VehicleState, detect_stall

from .conftest import ROUTE

PARIS = ZoneInfo("Europe/Paris")
SCHEMA = Path(__file__).resolve().parent / "fixtures"
PLANNING = {"reserve_pct": 15, "min_arrival_at_stop_pct": 8, "corridor_km": 3, "min_dc_kw": 50,
            "time_value_eur_h": 15, "horizon_h": 72, "max_charge_pct": 85}


def _station(con, sid):
    return con.execute("SELECT * FROM station WHERE id_station=?", (sid,)).fetchone()


# ---------------------------------------------------------------- énergie

def test_granges_valmont_en_hiver(profile):
    e = trip_energy(profile, 110, 0.8, 2.0, reserve_pct=15)
    # 18,5 de base, +28 % autoroute (26,2 kWh/100 mesurés à 130 km/h), +19,5 % froid : environ 28,3 kWh/100
    assert 27.5 < e.kwh_100 < 29
    assert 34 < e.soc_used_pct < 37
    assert 49 < e.departure_soc_needed_pct < 52
    mild = trip_energy(profile, 110, 0.0, 20.0)
    assert mild.kwh_100 == pytest.approx(18.5)


def test_charge_ac_7kw_et_dc(profile):
    # 2 h à 7 kW : environ +14 % sur 87 kWh (rendement 90 %)
    minutes = profile.charge_time_min(16, 30, 22, dc=False)
    assert 100 < minutes < 125
    # DC 10 -> 45 % sur 120 kW : un quart d'heure environ
    assert 12 < profile.charge_time_min(10, 45, 120, dc=True) < 20


# ---------------------------------------------------------------- prix

@pytest.mark.parametrize("text,kwh,minute,session", [
    ("0,336 € TTC / kWh", 0.336, None, 0),
    ("45 cts/kWh", 0.45, None, 0),
    ("6€/h", None, 0.1, 0),
    ("1€ par session + 0,25 €/kWh", 0.25, None, 1.0),
    ("Frais de connexion 0,50 € puis 0,04 €/min", None, 0.04, 0.5),
    ("0,30€/kWh de 9h à 11h30, 0,35€/kWh le reste du temps", 0.35, None, 0),
])
def test_parse_tarification(text, kwh, minute, session):
    p = parse_tarification(text)
    assert p.energy_eur_kwh == (pytest.approx(kwh) if kwh is not None else None)
    assert p.time_eur_min == (pytest.approx(minute) if minute is not None else None)
    assert p.session_eur == pytest.approx(session)


def test_frais_occupation_non_comptes_comme_temps_de_charge():
    p = parse_tarification("0,30 €/kWh, 0.36€/min après la recharge")
    assert p.time_eur_min is None and p.energy_eur_kwh == 0.30
    assert any("occupation" in n for n in p.notes)


def test_prix_au_temps_converti_pour_ta_voiture(profile):
    # le piège d'Aix : 6 €/h quel que soit le débit, et le Scénic ne prend que 7 kW ici
    slices = profile.simulate_charge(20, 60, 22, dc=False)
    c = estimate_cost(slices, datetime.now(PARIS), parse_tarification("6€/h"))
    assert c.eur_per_kwh == pytest.approx(6 / 7, rel=0.02)


def test_tarif_ocpi_v3_jour_nuit_et_duree():
    import csv
    rows = list(csv.DictReader(open(SCHEMA / "tarifs.csv", encoding="utf-8")))
    t = tariff_from_rows(rows)
    night = datetime(2026, 12, 5, 2, 0, tzinfo=PARIS)
    day = datetime(2026, 12, 5, 10, 0, tzinfo=PARIS)
    one_hour_7kw = [(60.0, 7.0, 7.0)]
    assert evaluate_tariff(t, night, one_hour_7kw)[0] == pytest.approx(7 * 0.20834, rel=1e-3)
    assert evaluate_tariff(t, day, one_hour_7kw)[0] == pytest.approx(7 * 0.33334, rel=1e-3)
    # au-delà de 2 h, 4 €/h de temps s'ajoutent
    three_h = [(180.0, 21.0, 7.0)]
    total, _ = evaluate_tariff(t, day, three_h)
    assert total == pytest.approx(21 * 0.33334 + 4.0, rel=1e-2)


# ---------------------------------------------------------------- import IRVE

def test_import_v2_et_corrections(con):
    n = con.execute("SELECT COUNT(*) FROM station").fetchone()[0]
    assert n == 9
    err = _station(con, "FRERRINV")
    assert err["lat"] == pytest.approx(46.087) and err["lon"] == pytest.approx(2.133)  # coordonnées remises à l'endroit
    assert err["max_kw"] == pytest.approx(22)  # 22000 W -> 22 kW
    rows = db.stations_in_bbox(con, 2.033, 45.987, 2.283, 46.137)
    assert {r["id_station"] for r in rows} >= {"FRIZFPFAST901", "FRLDLPLFR9001", "FRALLEGO9000001"}


def test_import_v3_avec_tarifs(tmp_path):
    c = db.connect(tmp_path / "v3.sqlite")
    irve.import_static(c, SCHEMA / "statique_v3.csv")
    irve.import_tariffs(c, SCHEMA / "tarifs.csv")
    s = c.execute("SELECT * FROM station").fetchone()
    assert s["source"] == "irve_v3" and "FRELCT5" in s["tarif_ids"]


# ---------------------------------------------------------------- fiabilité

def test_mcdo_demonte_est_ecarte(con, profile, rules):
    req = ChargeRequest(16, 50, datetime.now(PARIS), "dc")
    mc = evaluate_station(con, _station(con, "FRIZFPFAST901"), profile, rules, req)
    assert mc["reliability"]["usable"] is False and mc["reliability"]["label"] == "à éviter"
    lidl = evaluate_station(con, _station(con, "FRLDLPLFR9001"), profile, rules, req)
    assert lidl["reliability"]["score"] >= 70
    assert lidl["price"]["source"] == "manuel" and lidl["eur_kwh"] == pytest.approx(0.39, abs=0.01)   # sans l'appli Lidl Plus


def test_near_granges_classe_les_bornes(con, profile, rules):
    req = ChargeRequest(16, 50, datetime.now(PARIS), "dc")
    res = near(con, 46.054, 2.120, 25, profile, rules, req)
    ids = [r["id_station"] for r in res]
    assert "FRIZFPFAST901" not in ids
    assert ids[0] == "FRLDLPLFR9001"  # Lidl : 0,39 €, fiable, proche


# ---------------------------------------------------------------- planificateur

def _route(o, d):
    return Route(110.0, 75.0, ROUTE, 0.8)


def _cold(lat, lon, when):
    return 2.0


@pytest.mark.parametrize("soc,verdict", [(16, "charge_before"), (32, "stop"), (55, "ok")])
def test_plan_granges_valmont(con, profile, rules, soc, verdict):
    o, d = Place(46.054, 2.120, "Les Granges"), Place(46.611, 1.695, "Valmont")
    depart = datetime.now(PARIS) + timedelta(hours=2)
    p = plan_trip(con, profile, rules, o, d, depart, soc, PLANNING, _route, _cold)
    assert p.verdict == verdict, p.headline
    if verdict == "stop":
        assert p.stops[0]["name"].startswith("Plaine")
    if verdict == "charge_before":
        assert p.nearby_now and p.nearby_now[0]["id_station"] == "FRLDLPLFR9001"


@pytest.mark.parametrize("soc", [None, 16, 90])
def test_jamais_plus_de_100_pour_cent_annonces(con, profile, rules, soc):
    """685 km : « il te faut 302 % » ne veut rien dire, on dit que même pleine la batterie ne suffit pas."""
    o, d = Place(46.054, 2.120, "Les Granges"), Place(46.611, 1.695, "Valmont")
    depart = datetime.now(PARIS) + timedelta(hours=2)
    p = plan_trip(con, profile, rules, o, d, depart, soc, PLANNING, lambda a, b: Route(685.0, 400.0, ROUTE, 0.8), _cold)
    assert p.soc_target > 100 and "ême pleine" in p.headline
    assert all(int(n) <= 100 for n in re.findall(r"(\d+) %", p.headline)), p.headline


def test_charge_maison(con, profile, rules):
    o, d = Place(46.054, 2.120, "Maison"), Place(46.611, 1.695, "Valmont")
    depart = datetime.now(PARIS) + timedelta(hours=12)
    p = plan_trip(con, profile, rules, o, d, depart, 20, PLANNING, _route, _cold,
                  home={"charger_kw": 7.4, "charge_limit_pct": 80}, at_home=True)
    assert p.verdict == "charge_home"


# ---------------------------------------------------------------- charge bloquée

def test_detection_charge_bloquee():
    t0 = datetime(2026, 12, 5, 13, 0, tzinfo=timezone.utc)
    states = [VehicleState(ts=(t0 + timedelta(minutes=10 * i)).isoformat(), soc=16.0, plug=1, charge_state=1.0,
                           power_kw=0.0) for i in range(4)]
    assert detect_stall(states)
    states[-1].power_kw = 7.0
    assert not detect_stall(states)


def test_un_tarif_publie_tout_a_zero_n_est_pas_gratuit(con, rules):
    """« 0,00 € » sur une aire d'autoroute dont le texte dit « Inconnu » (22/12/2026) : le prix est inconnu."""
    from chargeplan.chargers import pricing_for
    con.execute("INSERT INTO tariff(tarif_id, element_index, restrictions, components) VALUES('vide', 0, '{}', ?)",
                ('[{"type": "ENERGY", "price": 0.0, "step_size": 1}]',))
    st = {"operator": "Exemple", "name": "Aire d'essai", "tarif_ids": '["vide"]', "tariff_text": "Inconnu", "free": 0}
    t, simple, _, disp = pricing_for(con, rules, st, True, datetime.now(PARIS))
    assert t is None and not simple.known and disp.energy_eur_kwh is None
    t, *_ = pricing_for(con, rules, {**st, "free": 1}, True, datetime.now(PARIS))
    assert t is not None                      # annoncée gratuite : là, zéro veut bien dire gratuit
