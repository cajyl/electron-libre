"""Les 203 constats de la revue repris un par un le 24/12/2026 : ce qui n'était corrigé qu'en partie. Données inventées."""

import asyncio
import contextlib
import copy
import json
import re
import sqlite3
import typing
from datetime import datetime, timedelta, timezone

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from chargeplan import (agenda, api_v1, backup, comfort, db, doctor, favorites, insights, irve, jobs, money, notify, planner, session,
                        stats)
from chargeplan.api import create_app
from chargeplan.chargers import ChargeRequest, evaluate_station
from chargeplan.config import load_config, wrong_types
from chargeplan.geo import Route
from chargeplan.profiles import load_profile
from chargeplan.vehicle import VehicleState, latest_state, store_state

from . import test_revue_charge as rc
from .conftest import ROOT
from .test_contre_revue import etats
from .test_enchainement import NOW, VALMONT, _agenda, s  # noqa: F401  (fixture réutilisée)
from .test_revue_bornes import MIDI, borne, fichier, ligne
from .test_revue_calculs import P, _jour, _roule
from .test_revue_charge import iso, releve, sessions
from .test_v2 import svc  # noqa: F401  (fixture réutilisée)

VRAI = notify.send


# ---- 3.9 : deux charges fondues en une
def test_une_batterie_plus_basse_demande_un_releve_complet(svc, monkeypatch):  # noqa: F811
    """Débranchée, déplacée, rebranchée pendant un silence : la petite question collait le nouveau % à l'ancienne borne."""
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(rc, "T0", now - timedelta(minutes=300))
    for k in range(6):
        releve(svc, rc.m(7 * k), 30 + k, reste=700 - 9 * k)
    svc.cfg["vehicle"]["provider"] = "renault"

    class P:
        async def peek(self):
            t = iso(now)
            return VehicleState(ts=t, data_ts=t, soc=22, plug=1, charge_state=1.0, charge_remaining_min=600)
    svc.provider = lambda: P()
    assert asyncio.run(svc.peek_vehicle()) is True
    assert latest_state(svc.con).soc == 35 and sessions(svc)[-1]["last_soc"] == 35   # rien d'écrit sur l'ancienne charge


# ---- 1.11 : la phrase et la barre du même trajet
def test_le_retour_dit_le_meme_pourcentage_partout(s, monkeypatch):  # noqa: F811
    onze = NOW.replace(hour=11)
    note = "DESCRIPTION:Trajet ajouté depuis Électron libre\\, aller-retour\n"
    _agenda(s, monkeypatch, ("Valmont", "Valmont", onze, onze + timedelta(hours=3), note))
    _roule(s, 100, onze - timedelta(minutes=20), 1000)
    _roule(s, 90, onze + timedelta(minutes=50), 1030, at=VALMONT)
    t = s.upcoming_trip_list(24, now=onze + timedelta(minutes=55))[0]
    assert f"environ {t['soc_after']:.0f} %" in t["plan"].headline, (t["plan"].headline, t["soc_after"])


# ---- 1.7 : « aucun arrêt rapide fiable », dit à tort
def aires(svc, *lats):  # noqa: F811
    for i, lat in enumerate(lats, 900):
        sid = f"A{i}"
        svc.con.execute("INSERT INTO station(id, id_station, name, lat, lon, max_kw, max_dc_kw, has_dc, has_ccs, n_pdc, hours) "
                        "VALUES(?,?,?,?,1.0,150,150,1,1,4,'24/7')", (i, sid, f"Aire {sid}", lat))
        svc.con.execute("INSERT INTO station_rtree VALUES(?,1,1,?,?)", (i, lat, lat))
        for k in range(4):
            svc.con.execute("INSERT INTO pdc(id_pdc, id_station, power_kw, dc, ccs) VALUES(?,?,150,1,1)", (f"{sid}{k}", sid))
            svc.con.execute("INSERT INTO dyn(id_pdc, etat, occupation, horodatage) VALUES(?,'en_service','libre',?)",
                            (f"{sid}{k}", datetime.now(timezone.utc).isoformat()))
    svc.con.commit()


def plan(svc, profil, km, soc, lat):  # noqa: F811
    a, b = planner.Place(45.0, 1.0, "ici"), planner.Place(lat, 1.0, "là-bas")
    return planner.plan_trip(svc.con, load_profile(str(ROOT / "profiles" / f"{profil}.yaml")), svc.rules, a, b, datetime.now(P) + timedelta(hours=2),
                             soc, svc.cfg["planning"], lambda o, d: Route(km, km * .6, [o, d], 0.9), lambda *_: 5.0)


def test_une_voiture_sans_charge_rapide_le_dit(svc):  # noqa: F811
    aires(svc, 45.5, 46.0, 46.5)
    p = plan(svc, "renault_zoe_ze40", 300.0, 100.0, 47.5)
    assert p.verdict == "charge_before" and "ne prend pas la charge rapide" in p.headline and "fiable" not in p.headline, p.headline


def test_deux_arrets_sous_cent_pour_cent(svc):  # noqa: F811
    """280 km à 20 % : aucun arrêt ne suffit à lui seul, mais deux y arrivent."""
    aires(svc, 45.1, 45.2)
    p = plan(svc, "renault_scenic_etech_87", 250.0, 30.0, 47.25)
    assert p.soc_target <= 100 and p.verdict == "charge_before"
    assert "au moins deux arrêts" in p.headline and "aucun arrêt" not in p.headline, p.headline


# ---- 1.9 : le rythme de tous les jours, sans les trajets du calendrier
def test_un_trajet_du_calendrier_ne_gonfle_pas_le_rythme(s, monkeypatch):  # noqa: F811
    now, odo = datetime.now(P).replace(hour=8, minute=0, second=0, microsecond=0), 1000
    trajet = (now - timedelta(days=3)).replace(hour=9)
    s.con.execute("DELETE FROM vehicle_state")
    for k in range(10, 0, -1):
        _jour(s, now, k, 15 if k == 3 else 3, 59 if k == 3 else 12, odo)
        odo += 59 if k == 3 else 12
    avant = insights.ordinary_rate(s.con, now)["pct_day"]
    monkeypatch.setattr(s, "upcoming_trip_list", lambda *a, **k: [{"id": "c1", "title": "Valmont", "depart": trajet.isoformat(), "plan": None}])
    s.check_agenda_and_alert(trajet - timedelta(hours=2))
    assert insights.ordinary_rate(s.con, now)["pct_day"] == avant   # pas encore l'heure : il peut être annulé
    s.check_agenda_and_alert(trajet - timedelta(minutes=30))
    assert insights.ordinary_rate(s.con, now)["pct_day"] < avant - 0.7
    s.check_agenda_and_alert(trajet - timedelta(minutes=10))
    assert json.loads(db.get_meta(s.con, "calendar:trip_days")) == [trajet.date().isoformat()]


# ---- 1.4 : la conso moyenne sans les trajets mal mesurés
def test_un_trajet_douteux_compte_ses_km_pas_sa_conso(svc):  # noqa: F811
    svc.con.execute("DELETE FROM drive")
    svc.con.executemany("INSERT INTO drive(start_ts, end_ts, km, kwh, soc_start, soc_end, temp_c, highway_share, doubtful) VALUES(?,'',50,?,80,70,18,0,?)",
                        [("2026-12-01T08:00:00+00:00", 10.0, 0), ("2026-12-02T08:00:00+00:00", 1.0, 1)])
    t = stats.totals(svc.con)
    assert (t["km"], t["kwh_100"]) == (100, 20.0)
    assert [b["kwh_100"] for b in stats.by_temperature(svc.con) if b["km"]] == [20.0]
    assert [b["kwh_100"] for b in stats.by_road(svc.con) if b["km"]] == [20.0]


# ---- 2.13 : le fichier national ne bouge plus
def test_un_fichier_fige_vieillit(con, tmp_path):
    now = datetime.now(timezone.utc)
    con.execute("DELETE FROM dyn")
    borne(con, "FRFIGE")
    irve.import_dynamic(con, etats(tmp_path, ["FRFIGEE1", "en_service", "libre", iso(now - timedelta(days=3)), "", "", ""]))
    assert favorites.state_age_min(con, "FRFIGE", now) == pytest.approx(3 * 1440, abs=2)
    assert favorites.dyn_age_min(con, now) == pytest.approx(3 * 1440, abs=2)
    irve.import_dynamic(con, etats(tmp_path, ["FRFIGEE1", "en_service", "libre", iso(now - timedelta(minutes=1)), "", "", ""]))
    assert favorites.state_age_min(con, "FRFIGE", now) <= 2


def test_un_fichier_fige_ne_se_retelecharge_pas_sans_fin(svc, monkeypatch):  # noqa: F811
    now = datetime.now(timezone.utc)
    db.set_meta(svc.con, "dyn:last_import", iso(now))
    db.set_meta(svc.con, "dyn:newest", iso(now - timedelta(days=3)))
    monkeypatch.setattr(favorites, "ranks", lambda con: {"X": 1})
    monkeypatch.setattr(svc, "refresh_chargers", lambda *a: pytest.fail("retéléchargé"))
    assert favorites.refresh_if_stale(svc, now) is False


# ---- 2.7 : les frais d'affluence (Tesla)
def test_les_frais_d_affluence_se_disent(con, profile, rules, tmp_path):
    borne(con, "FRAFFL", 250.0)
    els = [{"price_components": [{"type": "ENERGY", "price": 0.4, "step_size": 1}, {"type": "CONGESTION_TIME", "price": 30.0, "step_size": 60}]}]
    irve.import_qualicharge_tariffs(con, fichier(tmp_path, [ligne(["FRAFFLE1"], els)]), MIDI)
    ev = evaluate_station(con, dict(con.execute("SELECT * FROM station WHERE id_station='FRAFFL'").fetchone()), profile, rules,
                          ChargeRequest(20, 80, MIDI))
    assert any("affluence" in n and "0,50 €/min" in n for n in ev["price"]["notes"]), ev["price"]


# ---- 4.25 : trois messages
def test_l_import_rate_ne_cite_pas_l_erreur(svc, monkeypatch):  # noqa: F811
    recu = []
    monkeypatch.setattr(notify, "send", VRAI)
    monkeypatch.setattr(notify, "_apple", lambda t, m, *a: recu.append((t, m)) or True)
    svc._after_chargers({"statique": "erreur : Server error '503 Service Unavailable' for url 'https://donnees.exemple/irve.csv'"})
    assert len(recu) == 1 and "Server error" not in recu[0][1] and "http" not in recu[0][1], recu


def test_une_limite_reglee_a_la_main_ne_fait_pas_de_message(svc):  # noqa: F811
    class P:
        supports_limit = True

        async def set_limit(self, soc):
            return int(soc)
    svc.provider = lambda: P()
    svc.sent.clear()
    asyncio.run(svc.set_limit(80))
    assert svc.sent == []                    # l'appli vient de le dire
    svc.pending_limit = 80
    asyncio.run(svc._read(None, P()))
    assert [x[0] for x in svc.sent] == ["Limite de charge réglée à 80 %"]   # posée toute seule au branchement : là, on le dit


def test_au_dela_de_l_objectif_pas_d_heure_a_venir(svc, monkeypatch):  # noqa: F811
    now = datetime.now(timezone.utc)
    releve(svc, now - timedelta(minutes=3), 86, reste=60)
    svc.reminders_tick(datetime.now(svc.tz))
    corps = next(x[1] for x in svc.sent if x[0] == "Ça charge")
    assert "déjà à 86 %" in corps and "86 % vers" not in corps, corps


# ---- hors constats : un message de clim ou de fin de charge dont l'envoi rate
def test_un_message_de_clim_rate_est_repris(svc, monkeypatch):  # noqa: F811
    svc.cfg["comfort"].update(enabled=True, dry_run=True)
    svc.cfg["notify"]["topic"] = "essai"
    now = datetime.now(svc.tz)
    comfort.add_departure(svc, now + timedelta(minutes=8))
    comfort.plan_comfort(svc, now)
    monkeypatch.setattr(notify, "send", lambda *a, **k: False)
    assert asyncio.run(comfort.run_due(svc, now + timedelta(seconds=30)))
    assert ["lancé" in r["title"] for r in notify.pending(svc.con, "msg:hvac")] == [True]


def test_un_bilan_de_charge_rate_est_repris(svc, monkeypatch):  # noqa: F811
    svc.cfg["notify"]["topic"] = "essai"
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(rc, "T0", now - timedelta(minutes=60))
    for k in range(6):
        releve(svc, rc.m(7 * k), 40 + k, reste=300)
    monkeypatch.setattr(notify, "send", lambda *a, **k: False)
    session.on_vehicle_state(svc, VehicleState(ts=iso(now), data_ts=iso(now), soc=45, plug=0, charge_state=0.0), now)
    assert [r["title"][:10] for r in notify.pending(svc.con, "msg:sess")] == ["Débranchée"]


# ---- 1.16 : des calculs qu'aucun essai ne nommait
def test_find_stops_ecarte_ce_que_la_batterie_n_atteint_pas(svc):  # noqa: F811
    aires(svc, 45.2, 46.5)
    prof, depart = load_profile(str(ROOT / "profiles" / "renault_scenic_etech_87.yaml")), datetime.now(P) + timedelta(hours=2)
    rt = Route(250.0, 150.0, [(45.0, 1.0), (47.25, 1.0)], 0.9)
    loin: list = []
    vus = planner.find_stops(svc.con, prof, svc.rules, rt, depart, 25.0, 22.0, 10.0, svc.cfg["planning"], beyond=loin)
    assert [x["name"] for x in vus] == ["Aire A900"]
    x = vus[0]
    assert 0 < x["soc_arrival"] < 25 and x["soc_to"] > x["soc_arrival"] and x["minutes"] > 0


@pytest.mark.parametrize("km, sur", [(60, False), (400, True)])
def test_conso_mesuree_provisoire_tant_que_les_km_manquent(con, profile, km, sur):
    c, debut = profile.consumption, datetime.now(timezone.utc) - timedelta(days=20)
    for i in range(km // 20):
        d = debut + timedelta(hours=6 * i)
        con.execute("INSERT INTO drive(start_ts, end_ts, km, soc_start, soc_end, kwh, temp_c, highway_share, doubtful) VALUES(?,?,20,80,75,4.0,18,0,0)",
                    (d.isoformat(), (d + timedelta(minutes=30)).isoformat()))
    con.commit()
    base = stats.observed_base(con, c)
    assert (base == pytest.approx(20.0, abs=0.5)) if sur else base is None


def roule(con, jours, km, kwh, temp, autoroute):
    d = datetime.now(timezone.utc) - timedelta(days=jours)
    con.execute("INSERT INTO drive(start_ts, end_ts, km, soc_start, soc_end, kwh, temp_c, highway_share, doubtful) VALUES(?,?,?,80,50,?,?,?,0)",
                (d.isoformat(), (d + timedelta(hours=1)).isoformat(), km, kwh, temp, autoroute))


def test_la_conso_mesuree_ne_compte_ni_le_froid_ni_l_autoroute(con, profile):
    """Les prévisions les remettent : gardés dans la mesure, ils comptaient deux fois."""
    c = profile.consumption
    froid = min(c.cold_penalty_max, (c.mild_temp_c - 0) * c.cold_penalty_per_deg)
    roule(con, 5, 100, 20 * (1 + froid), 0, 0)             # 20 kWh/100 par temps doux, plus le froid
    roule(con, 4, 100, 20 * c.highway_factor, c.mild_temp_c, 1)   # les mêmes, tout en autoroute
    roule(con, 90, 500, 200, 18, 0)                        # vieux de trois mois : hors de la mesure
    assert froid > 0 and stats.observed_base(con, c) == pytest.approx(20.0)


def test_sans_trajet_par_temps_doux_le_reglage_reste_provisoire(con):
    for k in range(4):
        roule(con, 10 + k, 100, 22, 5, 0)
    assert not stats.calibrate(con).usable
    roule(con, 3, 100, 18, 18, 0)
    cal = stats.calibrate(con)
    assert cal.usable and cal.base_kwh_100 == pytest.approx(18.0)


def test_un_arret_se_choisit_ni_trop_tot_ni_trop_tard(svc):  # noqa: F811
    """300 km à 20 kWh/100, 60 kWh utiles, partie à 70 % : l'aire du km 11 obligerait à un second arrêt, celle du km 278 est
    hors d'atteinte ; restent celles du milieu, atteintes avec au moins 8 % et quittées avec de quoi finir et la réserve."""
    svc.con.execute("DELETE FROM station_rtree")
    aires(svc, 45.1, 46.0, 46.4, 47.5)
    car = load_profile(str(ROOT / "profiles" / "renault_megane_etech_60.yaml"))
    a, b, trop_loin = (45.0, 1.0), (47.7, 1.0), []
    out = planner.find_stops(svc.con, car, svc.rules, Route(300.0, 180, [a, b], 0.9), datetime.now(P) + timedelta(hours=2), 70, 20, 15,
                             svc.cfg["planning"], beyond=trop_loin)
    kms = sorted(e["along_km"] for e in out)
    assert len(kms) == 2 and 105 < kms[0] < 118 and 150 < kms[1] < 162, kms
    assert [round(x[0]) for x in trop_loin] == [pytest.approx(11, abs=1)]
    for e in out:
        part = car.soc_from_kwh(e["along_km"] * 0.2)
        assert e["soc_arrival"] == pytest.approx(70 - part, abs=1) and e["soc_arrival"] >= 8
        assert e["soc_to"] == pytest.approx(car.soc_from_kwh((300 - e["along_km"]) * 0.2) + 15, abs=1)


# ================================================================ lots 5 et 6 : solidité, sécurité, écrans
@pytest.fixture
def client(svc):  # noqa: F811
    return TestClient(create_app(svc, with_jobs=False))


@pytest.fixture
def plein(svc):  # noqa: F811
    """Une base où plus rien ne s'écrit, comme sur un disque plein : lire marche encore."""
    svc.cfg["notify"]["topic"] = "essai"

    def bouche(oui: bool) -> None:
        svc.con.commit()
        svc.con.execute(f"PRAGMA query_only={'ON' if oui else 'OFF'}")
    yield bouche
    bouche(False)


# ---- 5b.5
def test_disque_plein_une_alerte_neuve_part_une_seule_fois(svc, plein):  # noqa: F811
    svc.sent.clear()
    plein(True)
    assert notify.deliver(svc.con, svc.cfg["notify"], "essai:1", "Débranche avant 8 h", "") is True
    assert notify.deliver(svc.con, svc.cfg["notify"], "essai:1", "Débranche avant 8 h", "") is False
    assert len(svc.sent) == 1


def test_disque_plein_un_envoi_rate_se_retente(svc, plein, monkeypatch):  # noqa: F811
    """Ni envoyé ni gardé pour plus tard, faute de place : le prochain passage doit pouvoir réessayer."""
    plein(True)
    monkeypatch.setattr(notify, "send", lambda *a, **k: False)
    assert notify.deliver(svc.con, svc.cfg["notify"], "essai:2", "Charge coupée", "") is False
    monkeypatch.setattr(notify, "send", lambda *a, **k: True)
    assert notify.deliver(svc.con, svc.cfg["notify"], "essai:2", "Charge coupée", "") is True


def test_disque_plein_un_rappel_ne_repart_pas_chaque_minute(svc, plein):  # noqa: F811
    now = datetime.now(svc.tz)
    notify.schedule(svc.con, "essai:3", now - timedelta(seconds=5), "Débranche avant 8 h", "")
    svc.sent.clear()
    plein(True)
    for k in range(3):
        svc.reminders_tick(now + timedelta(minutes=k))
        svc.con.rollback()
    assert [x[0] for x in svc.sent] == ["Débranche avant 8 h"]
    plein(False)
    svc.reminders_tick(now + timedelta(minutes=4))   # la place revient : noté envoyé, sans repartir
    assert len(svc.sent) == 1 and notify.get(svc.con, "essai:3")["sent_ts"]


def test_disque_plein_la_sauvegarde_impossible_se_dit(svc, plein, monkeypatch):  # noqa: F811
    monkeypatch.setattr(backup, "free_bytes", lambda p: 0)
    svc.sent.clear()
    plein(True)
    for _ in range(2):
        with pytest.raises(OSError):
            backup.tick(svc, datetime.now(svc.tz).replace(hour=4))
    assert [x[0] for x in svc.sent] == ["Sauvegarde impossible"]


# ---- 5b.1
def test_un_agenda_muet_n_est_attendu_qu_une_fois_toutes_les_cinq_minutes(monkeypatch):
    appels, t = [], [1_000_000.0]

    def get(url, timeout, **kw):
        appels.append(timeout)
        raise httpx.ConnectTimeout("muet")
    monkeypatch.setattr(agenda.httpx, "get", get)
    monkeypatch.setattr(agenda.time, "time", lambda: t[0])
    url = "https://agenda.exemple/muet.ics"
    agenda._CACHE[url] = (t[0] - 400, "BEGIN:VCALENDAR")
    for _ in range(5):
        assert agenda._fetch(url) == "BEGIN:VCALENDAR"
        t[0] += 59
    assert appels == [5.0]


# ---- 5b.12
def test_un_reglage_du_mauvais_type_garde_sa_valeur_d_origine(tmp_path, caplog):
    p = tmp_path / "config.yaml"
    p.write_text("vehicle: {poll_minutes: trente, peek_minutes: '7'}\nhome: 12 rue des Lilas\n"
                 "evening: {enabled: non}\nplanning: {eve_time: null}\nnotify: {low_soc_pct: }\n", encoding="utf-8")
    cfg = load_config(str(p))
    assert cfg["vehicle"]["poll_minutes"] == 30 and cfg["vehicle"]["peek_minutes"] == 7
    assert cfg["home"]["address"] is None and cfg["evening"]["enabled"] is False
    assert cfg["planning"]["eve_time"] is None and cfg["notify"]["low_soc_pct"] == 20
    assert "vehicle.poll_minutes" in caplog.text and "home" in caplog.text


def test_une_heure_sans_guillemets_reste_une_heure(tmp_path):
    """YAML lit `20:00` sans guillemets comme 1200 : le rappel du soir ne partait plus."""
    p = tmp_path / "config.yaml"
    p.write_text("evening: {time: 20:30, until: 23:00}\nplanning: {eve_time: 18:05}\n", encoding="utf-8")
    cfg = load_config(str(p))
    assert (cfg["evening"]["time"], cfg["evening"]["until"], cfg["planning"]["eve_time"]) == ("20:30", "23:00", "18:05")


def test_la_configuration_d_exemple_ne_change_pas_a_la_lecture():
    donne = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
    assert wrong_types(copy.deepcopy(donne)) == (donne, [])


def test_une_base_vide_se_dit(tmp_path, caplog):
    p = tmp_path / "chargeplan.sqlite"
    p.touch()
    db.connect(p).close()
    assert "vide" in caplog.text and "backups" in caplog.text


# ---- 5b.6
def test_doctor_dit_que_la_base_est_abimee(svc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(backup, "check", lambda con: "*** in database main ***")
    monkeypatch.setattr(doctor, "_age", lambda x: pytest.fail("la suite n'a plus de sens"))
    out = doctor.run(svc)
    assert [(e, t) for e, t, _ in out][-1] == (doctor.FAIL, "état de la base") and "restaure" in out[-1][2]


# ---- 5a.10, 5a.11
@pytest.mark.parametrize("url", ["/api/departure", "/api/planned", "/api/v1/climate/departure", "/api/v1/programs"])
def test_un_numero_impossible_est_refuse_sans_erreur_500(client, url):
    assert client.delete(f"{url}/99999999999999999999").status_code in (404, 422)


def test_un_demi_caractere_ne_fait_pas_d_erreur_500(client):
    r = client.post("/api/v1/climate/departure", content='{"at": "08:10", "title": "Dentiste \\ud800"}', headers={"Content-Type": "application/json"})
    assert r.status_code == 200 and [d["title"] for d in r.json()["plan"]["departures"]] == ["Dentiste"], r.text


@pytest.mark.parametrize("titre, bon", [("x" * 5000, False), ("Dentiste\nà jeun", True)])
def test_le_titre_d_un_depart_tient_sur_une_ligne(client, svc, titre, bon):  # noqa: F811
    for url, kw in (("/api/v1/climate/departure", {"json": {"at": "08:10", "title": titre}}), ("/api/departure", {"params": {"at": "08:20", "title": titre}})):
        r = client.post(url, **kw)
        assert r.status_code == (200 if bon else 422), r.text
    assert not svc.con.execute("SELECT 1 FROM scheduled_action WHERE payload LIKE '%\\n%'").fetchone()


def test_une_date_illisible_se_dit_en_francais(client):
    r = client.post("/api/prefs", json={"owned_since": "hier"})
    assert r.status_code == 422 and "isoformat" not in r.text.lower() and "date" in r.text, r.text


# ---- 5a.12, 5b.11, 5b.14, 6.26
def test_un_montant_nul_n_a_pas_de_signe():
    assert money.eur(-0.001) == "0,00 €" and money.eur(-0.0) == "0,00 €" and money.eur(-1.5) == "-1,50 €"


def test_une_tache_qui_n_a_rien_fait_ne_remplit_pas_le_journal(monkeypatch, caplog):
    tours = iter(["rien", [], None, "3 envoyés"])

    async def dors(_):
        pass

    def fait():
        try:
            return next(tours)
        except StopIteration:
            raise asyncio.CancelledError from None
    monkeypatch.setattr(jobs, "_sleep", dors)
    caplog.set_level("INFO")
    with contextlib.suppress(asyncio.CancelledError):
        asyncio.run(jobs._every("essai", lambda: 0, fait))
    assert [r.message for r in caplog.records if r.message.startswith("essai")] == ["essai : 3 envoyés"]


def test_une_colonne_de_plus_n_empeche_pas_de_revenir_en_arriere(svc):  # noqa: F811
    """5b.7 : une version plus récente a ajouté une colonne aux relevés ; celle-ci lit encore la base."""
    t = iso(datetime.now(timezone.utc))
    store_state(svc.con, VehicleState(ts=t, data_ts=t, soc=42))
    svc.con.execute("ALTER TABLE vehicle_state ADD COLUMN venue_du_futur TEXT")
    assert latest_state(svc.con).soc == 42


def test_une_base_d_une_ancienne_version_se_met_a_niveau(tmp_path):
    """Les premières bases n'avaient aucune des colonnes ajoutées depuis : tout revient, les données restent."""
    p = tmp_path / "vieille.sqlite"
    db.connect(p).close()
    con = sqlite3.connect(p)
    con.execute("INSERT INTO vehicle_state(ts, soc) VALUES('2026-12-06T08:00:00+00:00', 42)")
    retirees = []
    for table, cols in db.MIGRATIONS.items():
        for col in cols:
            with contextlib.suppress(sqlite3.OperationalError):   # clé ou index : déjà là dès la première version
                con.execute(f"ALTER TABLE {table} DROP COLUMN {col}")
                retirees.append((table, col))
    con.commit()
    con.close()
    assert len(retirees) > 10
    neuve = db.connect(p)
    for table, col in retirees:
        assert col in {r["name"] for r in neuve.execute(f"PRAGMA table_info({table})")}, (table, col)
    assert latest_state(neuve).soc == 42


# ================================================================ lots 7 à 10 : applis, exploitation, documents
def test_la_saisie_a_la_main_garde_la_voiture_a_sa_place(svc):  # noqa: F811
    """10.7 : après un % saisi pendant une panne de Renault, plus de position ni de kilométrage, donc plus de bornes autour."""
    t = iso(datetime.now(timezone.utc) - timedelta(hours=5))
    store_state(svc.con, VehicleState(ts=t, data_ts=t, soc=80, autonomy_km=360, plug=0, charge_state=0.0, mileage_km=1000, lat=45.5, lon=5.9,
                                      gps_ts=t, inside_temp=12))
    svc.set_soc(40)
    st = latest_state(svc.con)
    assert (st.soc, st.autonomy_km, st.mileage_km, st.lat, st.lon, st.plug) == (40, 180, 1000, 45.5, 5.9, 0)
    assert st.inside_temp is None   # il a pu faire n'importe quoi depuis : rien d'inventé


def test_une_copie_qui_ne_se_relit_pas_n_est_pas_gardee(svc, monkeypatch, tmp_path):  # noqa: F811
    """9.5 : la base était contrôlée, pas la copie."""
    vraie = backup._copy

    def abime(con, raw):
        vraie(con, raw)
        with open(raw, "r+b") as f:
            f.seek(4096)
            f.write(b"\xff" * 4096)
    monkeypatch.setattr(backup, "_copy", abime)
    with pytest.raises(OSError, match="copie"):
        backup.make(svc.con, tmp_path, datetime.now().date())
    assert not list(backup.folder(tmp_path).glob("*.gz"))


def test_l_appli_de_la_voiture_lit_des_champs_qui_existent():
    """8.10 : rien ne vérifiait que l'appli Android et le serveur parlent des mêmes champs."""
    kt = (ROOT / "android/automotive/src/main/java/com/cajyl/electronlibre/Api.kt").read_text(encoding="utf-8")
    lus = lambda v: set(re.findall(rf'\b{v}\.(?:d|i|b|s|opt\w+|get\w+)\("(\w+)"', kt))  # noqa: E731
    g = api_v1.Glance.model_fields

    def champs(modele):
        return set(modele.model_fields)

    def de(nom):
        return next(a for a in typing.get_args(g[nom].annotation) or [g[nom].annotation] if hasattr(a, "model_fields"))
    glance = kt[kt.index("fun glance()"):kt.index("fun near(")]
    assert lus("j") <= set(g) and lus("car") <= champs(de("car")) and lus("brief") <= champs(de("brief"))
    charge, trip = glance[glance.index("charge = ch"):glance.index("briefTitle")], glance[glance.index("nextTrip = trip"):]
    noms = lambda x: set(re.findall(r'it\.\w+\("(\w+)"', x))  # noqa: E731
    assert len(noms(charge)) > 5 and noms(charge) <= champs(de("charge")) and noms(trip) <= champs(de("next_trip"))
    assert len(lus("x")) > 15 and lus("x") <= champs(api_v1.Station)
