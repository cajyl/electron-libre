"""Les chiffres que l'appli annonce : rythme sans les grands trajets, % nécessaire, température des trajets.

Trois erreurs trouvées le 21/12/2026 en rejouant les prévisions sur de vrais relevés : le rythme comptait les grands
trajets deux fois, la conso mesurée en hiver sur autoroute était majorée une seconde fois pour l'hiver et l'autoroute,
et la température de chaque trajet était effacée au recalcul suivant.
"""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from types import SimpleNamespace

import httpx
import pytest

from chargeplan import geo, insights, stats
from chargeplan.energy import trip_energy
from chargeplan.geo import Route
from chargeplan.vehicle import VehicleState, store_state

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)

P = ZoneInfo("Europe/Paris")
NOW = datetime(2026, 12, 21, 21, 0, tzinfo=P)


def _releve(svc, t, soc, km, plug=0, lat=46.6, lon=1.69):  # noqa: F811
    ts = t.astimezone(timezone.utc).isoformat(timespec="seconds")
    store_state(svc.con, VehicleState(ts=ts, data_ts=ts, soc=soc, plug=plug, mileage_km=km, lat=lat, lon=lon))


def _semaines(svc, days, km_jour, pct_jour, grand=None):  # noqa: F811
    """`days` jours de relevés toutes les 2 h ; `grand` = {jour: (km, %)} : un grand trajet ce jour-là, puis charge."""
    soc, km, t = 95.0, 10000.0, NOW - timedelta(days=days)
    for j in range(days):
        for h in range(0, 24, 2):
            _releve(svc, t + timedelta(days=j, hours=h), soc, km)
            soc, km = soc - pct_jour / 12, km + km_jour / 12
            if h == 10 and grand and j in grand:
                soc, km = soc - grand[j][1], km + grand[j][0]
            if soc < 25:
                _releve(svc, t + timedelta(days=j, hours=h + 1), 95.0, km, plug=1)
                soc = 95.0
    _releve(svc, NOW, soc, km)
    return soc


def _charges(svc, rows):  # noqa: F811
    for days_ago, a, b in rows:
        t = (NOW - timedelta(days=days_ago)).astimezone(timezone.utc).isoformat(timespec="seconds")
        svc.con.execute("INSERT INTO charge_history(start_ts, soc_start, soc_end, kwh, minutes) VALUES(?,?,?,?,?)",
                        (t, a, b, (b - a) * 0.87, 300))
    svc.con.commit()


# ---------------------------------------------------------------- rythme
def test_le_rythme_laisse_les_grands_trajets_a_part(svc):  # noqa: F811
    _charges(svc, [(50, 20, 100), (40, 20, 100), (30, 20, 100), (20, 20, 100), (15, 30, 95)])  # 8 % par jour environ
    _semaines(svc, 14, km_jour=9, pct_jour=2.5, grand={6: (150, 50)})
    r = insights.daily_rate(svc.con, NOW)
    assert r["pct_day"] == pytest.approx(2.5, abs=0.3)
    assert 12 <= r["days"] <= 14 and r["ordinary"] is True
    assert "grands trajets à part" in insights.forecast(svc, NOW, trips=[])["basis"]


def test_qui_roule_beaucoup_tous_les_jours_garde_son_rythme(svc):  # noqa: F811
    _semaines(svc, 12, km_jour=110, pct_jour=24)
    assert insights.daily_rate(svc.con, NOW)["pct_day"] == pytest.approx(24, abs=2)


def test_trop_peu_de_releves_l_historique_des_charges_prend_le_relais(svc):  # noqa: F811
    _charges(svc, [(30, 40, 100), (20, 45, 95), (10, 50, 90)])
    _semaines(svc, 3, km_jour=9, pct_jour=2)
    r = insights.daily_rate(svc.con, NOW)
    assert r["charges"] == 3 and "ordinary" not in r


def test_un_releve_sans_kilometrage_ne_cache_pas_un_grand_trajet(svc):  # noqa: F811
    """Vu le 6/12/2026 : 91 km dont le premier relevé d'arrivée n'avait pas le compteur (28 % pris pour ordinaires)."""
    _semaines(svc, 14, km_jour=9, pct_jour=2.5, grand={6: (150, 50)})
    big = svc.con.execute("SELECT b.ts FROM vehicle_state a JOIN vehicle_state b ON b.ts = (SELECT MIN(ts) FROM "
                          "vehicle_state WHERE ts > a.ts) WHERE b.mileage_km - a.mileage_km > 100").fetchone()["ts"]
    svc.con.execute("UPDATE vehicle_state SET mileage_km=NULL WHERE ts=?", (big,))
    assert insights.daily_rate(svc.con, NOW)["pct_day"] == pytest.approx(2.5, abs=0.3)


def test_un_serveur_arrete_ne_fausse_pas_le_rythme(svc):  # noqa: F811
    """Un trou de relevés de plusieurs jours (serveur éteint) ne compte ni en % ni en jours."""
    _semaines(svc, 14, km_jour=9, pct_jour=2.5)
    a = (NOW - timedelta(days=9)).astimezone(timezone.utc).isoformat()
    b = (NOW - timedelta(days=5)).astimezone(timezone.utc).isoformat()
    svc.con.execute("DELETE FROM vehicle_state WHERE ts > ? AND ts < ?", (a, b))
    r = insights.daily_rate(svc.con, NOW)
    assert r["pct_day"] == pytest.approx(2.5, abs=0.3) and r["days"] <= 11


# ---------------------------------------------------------------- conso ramenée au temps doux, hors autoroute
def _trajet(svc, t, km, kwh, km0, dest=(46.0, 2.2)):  # noqa: F811
    _releve(svc, t, 90, km0)
    _releve(svc, t + timedelta(hours=2), 90 - kwh / 87 * 100, km0 + km, lat=dest[0], lon=dest[1])
    _releve(svc, t + timedelta(hours=3), 90 - kwh / 87 * 100, km0 + km, lat=dest[0], lon=dest[1])


def _autoroute(o, d):
    return Route(100.0, 80, [o, d], 0.68)


def test_la_conso_mesuree_l_hiver_sur_autoroute_n_est_pas_majoree_deux_fois(svc):  # noqa: F811
    t = datetime.now(timezone.utc) - timedelta(days=10)
    for i in range(2):
        _trajet(svc, t + timedelta(days=i), 100, 26.8, 10000 + 100 * i)
    stats.extract_drives(svc.con, 87, lambda *_: 5.0, _autoroute)
    base = svc.observed_kwh_100()
    assert 17 < base < 20  # 26,8 mesurés à 5 °C sur 68 % d'autoroute : 18,8 par temps doux en usage mixte
    # le même trajet, dans les mêmes conditions, doit redonner la conso mesurée
    en = trip_energy(svc.profile, 100, 0.68, 5.0, observed_kwh_100=base)
    assert en.kwh_100 == pytest.approx(26.8, abs=0.1)


def test_la_calibration_enleve_aussi_l_effet_de_l_autoroute(svc):  # noqa: F811
    t = datetime.now(timezone.utc) - timedelta(days=20)
    for i in range(4):
        _trajet(svc, t + timedelta(days=i), 100, 17 * (1 + 0.35 * 0.68), 10000 + 100 * i)
    stats.extract_drives(svc.con, 87, lambda *_: 20.0, _autoroute)
    svc.apply_calibration()
    assert svc.calibration.usable and svc.profile.consumption.reference_kwh_100 == pytest.approx(17, abs=0.2)


def test_les_petits_trajets_ne_font_pas_la_conso_de_reference(svc):  # noqa: F811
    """1 % de batterie vaut 0,87 kWh : sur 4 km, l'arrondi fait 22 kWh/100 à lui seul."""
    t = datetime.now(timezone.utc) - timedelta(days=30)
    for i in range(25):
        _trajet(svc, t + timedelta(days=i), 8, 2.6, 10000 + 8 * i)
    stats.extract_drives(svc.con, 87, lambda *_: 5.0)
    assert svc.observed_kwh_100() is None


# ---------------------------------------------------------------- un compteur qui n'avance qu'à l'arrivée
def _route_vue_en_direct(svc, start, km0, soc0=92):  # noqa: F811
    """La voiture envoie son % toutes les 5 min en route, et son kilométrage seulement une fois garée."""
    for m in (-120, -60, 0):
        _releve(svc, start + timedelta(minutes=m), soc0, km0)
    for i in range(1, 7):
        _releve(svc, start + timedelta(minutes=5 * i), soc0 - i, km0)
    _releve(svc, start + timedelta(minutes=45), soc0 - 7, km0 + 28)
    _releve(svc, start + timedelta(minutes=75), soc0 - 7, km0 + 28)


def test_la_batterie_perdue_en_route_compte_meme_si_le_compteur_n_avance_qu_a_l_arrivee(svc):  # noqa: F811
    """28 km et 7 % de batterie : comptés 1 % (3 kWh/100), et tous les trajets à venir annoncés trop faciles."""
    t = datetime.now(timezone.utc) - timedelta(days=2)
    _route_vue_en_direct(svc, t, 10000)
    stats.extract_drives(svc.con, 87, lambda *_: 5.0)
    d = svc.con.execute("SELECT * FROM drive").fetchall()
    assert [(r["km"], r["soc_start"], r["soc_end"]) for r in d] == [(28, 92, 85)]
    assert d[0]["kwh"] == pytest.approx(0.07 * 87) and d[0]["avg_kmh"] == pytest.approx(28 / 0.75, abs=1)


def test_ce_qui_est_perdu_garee_longtemps_avant_n_est_pas_dans_le_trajet(svc):  # noqa: F811
    t = datetime.now(timezone.utc) - timedelta(days=2)
    _releve(svc, t - timedelta(hours=6), 95, 10000)
    _releve(svc, t - timedelta(hours=4), 93, 10000)
    _route_vue_en_direct(svc, t, 10000)
    stats.extract_drives(svc.con, 87, lambda *_: 5.0)
    assert svc.con.execute("SELECT soc_start FROM drive").fetchone()[0] == 92


def test_une_charge_juste_avant_de_partir_ne_brouille_pas_le_trajet(svc):  # noqa: F811
    t = datetime.now(timezone.utc) - timedelta(days=2)
    for m, soc in ((-40, 88), (-20, 90), (-5, 91)):
        store_state(svc.con, VehicleState(ts=(t + timedelta(minutes=m)).isoformat(), soc=soc, plug=1, mileage_km=10000, lat=46.6, lon=1.7))
    for m, soc, km in ((2, 92, 10000), (8, 91, 10000), (14, 90, 10000), (30, 88, 10016)):
        _releve(svc, t + timedelta(minutes=m), soc, km)
    stats.extract_drives(svc.con, 87, lambda *_: 5.0)
    r = svc.con.execute("SELECT soc_start, soc_end FROM drive").fetchone()
    assert (r["soc_start"], r["soc_end"]) == (92, 88)


def test_un_trajet_mal_reconstitue_est_remplace_sans_perdre_sa_temperature(svc):  # noqa: F811
    """Les trajets déjà en base ont été reconstitués avec un mauvais départ : refaits, pas doublés."""
    t = datetime.now(timezone.utc) - timedelta(days=2)
    _route_vue_en_direct(svc, t, 10000)
    a, b = (svc.con.execute("SELECT ts FROM vehicle_state WHERE soc=?", (x,)).fetchone()["ts"] for x in (86, 85))
    svc.con.execute("INSERT INTO drive(start_ts, end_ts, km, kwh, soc_start, soc_end, temp_c, temp_source) VALUES(?,?,28,0.87,86,85,4.9,'météo')", (a, b))
    stats.extract_drives(svc.con, 87)
    d = svc.con.execute("SELECT soc_start, temp_c, temp_source FROM drive").fetchall()
    assert [tuple(r) for r in d] == [(92, 4.9, "météo")]


# ---------------------------------------------------------------- température des trajets
def test_la_temperature_d_un_trajet_n_est_pas_effacee_ni_redemandee(svc):  # noqa: F811
    asked = []
    _trajet(svc, datetime.now(timezone.utc) - timedelta(days=2), 100, 20, 10000)
    stats.extract_drives(svc.con, 87, lambda *a: asked.append(a) or 4.0, _autoroute)
    svc.apply_calibration()  # relit les trajets sans météo : effaçait la température
    stats.extract_drives(svc.con, 87, lambda *a: asked.append(a) or 9.0, _autoroute)
    r = svc.con.execute("SELECT temp_c, temp_source, highway_share FROM drive").fetchone()
    assert (r["temp_c"], r["temp_source"], r["highway_share"]) == (4.0, "météo", 0.68) and len(asked) == 1


def test_un_itineraire_qui_ne_colle_pas_au_compteur_n_est_pas_retenu(svc):  # noqa: F811
    """Aller-retour, détour, position en retard : l'itinéraire direct ne dit rien de la route prise."""
    _trajet(svc, datetime.now(timezone.utc) - timedelta(days=2), 220, 50, 10000)
    stats.extract_drives(svc.con, 87, lambda *_: 4.0, _autoroute)
    assert svc.con.execute("SELECT highway_share FROM drive").fetchone()[0] == 0.5


def test_la_meteo_se_lit_a_l_heure_de_paris():
    temps = [float(h) for h in range(24)]
    seen = {}

    def answer(req):
        seen.update(req.url.params)
        return httpx.Response(200, json={"hourly": {"temperature_2m": temps}})

    client = httpx.Client(transport=httpx.MockTransport(answer))
    when = datetime(2026, 12, 9, 23, 30, tzinfo=timezone.utc)  # 0 h 30 le 10 à Paris
    assert geo.temperature(46.0, 2.2, when, client=client) == 0.0 and seen["start_date"] == "2026-12-10"


# ---------------------------------------------------------------- batterie prévue
def test_le_jour_d_un_trajet_ne_compte_pas_deux_fois(svc):  # noqa: F811
    _semaines(svc, 14, km_jour=9, pct_jour=3)
    svc.con.execute("INSERT INTO planned_trip(title, lat, lon, depart_ts, round_trip) VALUES(?,?,?,?,0)",
                    ("Valmont", 46.0, 2.2, (NOW + timedelta(days=1)).isoformat()))
    fc = insights.forecast(svc, NOW)
    before = next(p for p in fc["points"] if p["kind"] == "trip")["soc"]
    after = next(p for p in fc["points"] if p["kind"] == "after")["soc"]
    used = svc.upcoming_trip_list(hours=48, now=NOW)[0]["plan"].energy.soc_used_pct
    assert before - after == pytest.approx(min(before, used - fc["rate"]["pct_day"]), abs=0.2)


# ---------------------------------------------------------------- la phrase du jour : jamais de % impossible
def _prevoir(svc, monkeypatch, trajets):  # noqa: F811
    """Des trajets prévus, avec le % qu'ils usent et celui qu'il faut au départ."""
    def plan(used, needed):
        return SimpleNamespace(energy=SimpleNamespace(soc_used_pct=used), soc_target=needed, distance_km=300)
    items = [{"title": t, "depart": (NOW + timedelta(days=d)).isoformat(), "plan": plan(used, needed)}
             for t, d, used, needed in trajets]
    monkeypatch.setattr(svc, "upcoming_trip_list", lambda **_: items)
    monkeypatch.setattr(svc, "health", lambda: {"vehicle": "ok", "text": None})
    monkeypatch.setattr(svc, "weather", lambda *_: None)


def test_un_trajet_trop_long_pour_une_charge_demande_un_arret_pas_112_pourcent(svc, monkeypatch):  # noqa: F811
    _semaines(svc, 14, km_jour=9, pct_jour=3)
    _prevoir(svc, monkeypatch, [("Valmont", 2, 60, 75), ("Les Granges", 5, 95, 112)])
    fc = insights.forecast(svc, NOW)
    assert all(p["soc"] >= 0 for p in fc["points"]) and all(0 <= t["soc_before"] <= 100 for t in fc["trips"])
    assert fc["trips"][1]["soc_needed"] == 100 and fc["trips"][1]["stop"]
    svc.con.execute("UPDATE vehicle_state SET soc = 90 WHERE ts = (SELECT max(ts) FROM vehicle_state)")
    b = insights.brief(svc, NOW)
    assert b["title"].startswith("Recharge avant Les Granges")
    assert "112" not in b["detail"] and "-" not in b["detail"] and "un arrêt en route" in b["detail"]


def test_pleine_avant_un_long_trajet_elle_n_a_pas_a_recharger(svc, monkeypatch):  # noqa: F811
    _semaines(svc, 14, km_jour=9, pct_jour=3)
    svc.con.execute("UPDATE vehicle_state SET soc = 100 WHERE ts = (SELECT max(ts) FROM vehicle_state)")
    _prevoir(svc, monkeypatch, [("Les Granges", 0.05, 95, 112)])
    assert insights.forecast(svc, NOW)["trips"][0]["ok"]
