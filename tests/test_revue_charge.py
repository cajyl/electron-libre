"""Revue du 23/12/2026, suivi de la charge : ce que la voiture vise, quand prévenir, et des relevés qui ne se suivent pas bien."""

import asyncio
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from chargeplan import db, drive, garage, session, vehicle
from chargeplan.vehicle import VehicleState, latest_state, store_state

from .test_garage import duo  # noqa: F401  (fixture réutilisée)
from .test_v2 import svc  # noqa: F401  (fixture réutilisée)

P = ZoneInfo("Europe/Paris")
T0 = datetime(2027, 1, 11, 13, 0, tzinfo=P)
AC = (46.0400, 2.0880)


def m(n):
    return T0 + timedelta(minutes=n)


def iso(t):
    return t.astimezone(timezone.utc).isoformat(timespec="seconds")


def releve(svc, t, soc, cs=1.0, plug=1, reste=None, lat=AC[0], lon=AC[1], km=1000, data=None):  # noqa: F811
    st = VehicleState(ts=iso(t), data_ts=iso(data or t), soc=soc, plug=plug, charge_state=cs, lat=lat, lon=lon, mileage_km=km,
                      charge_remaining_min=reste)
    store_state(svc.con, st)
    return session.on_vehicle_state(svc, st, t)


def tours(svc, a, b):  # noqa: F811
    db.set_meta(svc.con, "vehicle:last_ok", iso(b))
    while a <= b:
        svc.reminders_tick(a)
        session.watch(svc, a)
        a += timedelta(minutes=1)


def titres(svc):  # noqa: F811
    return [s[0] for s in svc.sent]


def sessions(svc):  # noqa: F811
    return [dict(r) for r in svc.con.execute("SELECT * FROM charge_session ORDER BY id")]


# ---- 3.4 : l'objectif est passé, la voiture vise sa limite
@pytest.fixture
def vers_cent(svc):  # noqa: F811
    db.set_meta(svc.con, "vehicle:limit", "100")
    for k in range(9):
        releve(svc, m(7 * k), 76 + k, reste=170 - 7 * k)
    return svc


@pytest.mark.parametrize("etat", [0.2, 0.3])
def test_coupure_apres_l_objectif_et_avant_la_limite(vers_cent, etat):
    releve(vers_cent, m(63), 84, etat)
    tours(vers_cent, m(63), m(72))
    releve(vers_cent, m(73), 84, etat)
    tours(vers_cent, m(73), m(90))
    assert titres(vers_cent).count("La charge s'est arrêtée à 84 %") == 1
    assert "terminée" not in session.verdict(vers_cent, m(90))


def test_la_meme_coupure_la_nuit_ne_reveille_personne(vers_cent, monkeypatch):
    nuit = T0.replace(hour=2) + timedelta(days=1)
    releve(vers_cent, nuit - timedelta(minutes=5), 84)
    releve(vers_cent, nuit, 84, 0.3)
    tours(vers_cent, nuit, nuit + timedelta(minutes=9))
    releve(vers_cent, nuit + timedelta(minutes=9), 84, 0.3)
    tours(vers_cent, nuit + timedelta(minutes=9), nuit + timedelta(minutes=12))
    assert [a[0] for t, _, a, _ in vers_cent.sent if "arrêtée" in t] == [2]   # l'objectif du jour était atteint


def test_silence_apres_l_objectif(vers_cent):
    tours(vers_cent, m(57), m(120))
    assert titres(vers_cent).count("Plus de nouvelles de la charge") == 1


def test_branchee_au_dessus_de_l_objectif_elle_vise_la_limite(svc):  # noqa: F811
    db.set_meta(svc.con, "vehicle:limit", "100")
    releve(svc, m(0), 82, reste=160)
    adv = session.current(svc, m(0))["advice"]
    assert adv["target_soc"] == 100 and adv["target_reason"] == "ta limite de charge"
    assert datetime.fromisoformat(adv["eta_target"]) > m(60)
    tours(svc, m(0), m(5))
    assert not any("82 % atteints" in t for t in titres(svc))
    releve(svc, m(8), 83, reste=150)
    releve(svc, m(15), 83, 0.3)
    tours(svc, m(15), m(24))
    releve(svc, m(25), 83, 0.3)
    tours(svc, m(25), m(40))
    assert [a[0] for t, _, a, _ in svc.sent if t == "La charge s'est arrêtée à 83 %"] == [3]   # dit, sans alarmer


def test_sans_limite_connue_l_objectif_reste_la_fin(svc):  # noqa: F811
    for k in range(3):
        releve(svc, m(7 * k), 78 + k, reste=20 - 7 * k)
    releve(svc, m(25), 80, 0.2)
    tours(svc, m(25), m(40))
    assert "80 % atteints" in titres(svc) and not any("arrêtée" in t for t in titres(svc))


# ---- 3.17
def test_un_seul_message_a_cent(svc):  # noqa: F811
    db.set_meta(svc.con, "vehicle:limit", "100")
    svc.cfg["charging"]["daily_target_pct"] = 100
    for k in range(6):
        releve(svc, m(7 * k), 94 + k, reste=40 - 7 * k)
    svc.sent.clear()
    releve(svc, m(45), 100, 0.2)
    assert len(svc.sent) == 1


def test_le_conseil_et_la_charge_visent_le_meme_pourcentage(svc):  # noqa: F811
    releve(svc, m(0), 40, reste=300)
    s = session.open_session(svc.con)
    session._save(svc, s, replace_target(session.compute_advice(svc, None, latest_state(svc.con), m(1)), 95))
    ligne = sessions(svc)[0]
    assert ligne["target_soc"] == s["target_soc"] == json.loads(ligne["advice"])["target_soc"] == 95


def replace_target(adv, pct):
    adv.target_soc = pct
    return adv


# ---- 3.9 : débranchée, déplacée, rebranchée pendant que Renault se tait
def test_debranchee_deplacee_rebranchee_font_deux_charges(svc):  # noqa: F811
    for k in range(6):
        releve(svc, m(7 * k), 30 + k, reste=700 - 9 * k)
    assert releve(svc, m(240), 22, lat=46.30, lon=2.50, km=1040, reste=600) == "start"
    a, b = sessions(svc)
    assert a["end_ts"] == iso(m(35)) and a["last_soc"] == 35 and b["start_soc"] == 22 and b["end_ts"] is None
    assert b["station_name"] != a["station_name"]


@pytest.mark.parametrize("soc,km,lat", [(31, 1012, AC[0]), (31, 1000, 46.06), (27, 1000, AC[0])])
def test_un_compteur_en_retard_ou_un_habitacle_chauffe_ne_coupent_pas_la_charge(svc, soc, km, lat):  # noqa: F811
    releve(svc, m(0), 30, 0.3)       # premier relevé branché, compteur et position encore d'avant l'arrivée
    assert releve(svc, m(6), soc, 0.3, km=km, lat=lat) == "update"
    assert len(sessions(svc)) == 1


# ---- 3.14 : un % vide
def test_un_pourcentage_vide_garde_le_dernier_connu(svc):  # noqa: F811
    releve(svc, m(0), 40, reste=300)
    releve(svc, m(8), 41, reste=295)
    releve(svc, m(16), None, 1.0)
    assert sessions(svc)[0]["last_soc"] == 41
    releve(svc, m(24), None, 0.4, plug=0)
    s = sessions(svc)[0]
    assert s["last_soc"] == 41 and s["end_ts"] and s["kwh"] < 2


def test_branchee_avec_un_pourcentage_jamais_connu(svc):  # noqa: F811
    assert releve(svc, m(0), None) == "none"      # rien à dire d'une batterie dont on ne sait rien
    assert releve(svc, m(8), 40, reste=300) == "start"
    assert sessions(svc)[0]["start_soc"] == 40


def test_le_depart_inconnu_ne_vaut_pas_zero(svc):  # noqa: F811
    releve(svc, m(-60), 40, 0.4, plug=0)
    releve(svc, m(0), None)
    assert sessions(svc)[0]["start_soc"] == 40


# ---- 3.15 : un relevé plus vieux que le précédent
def test_un_vieux_releve_est_ignore(svc):  # noqa: F811
    svc.cfg["vehicle"]["provider"] = "renault"
    now = datetime.now(P)
    neuf = VehicleState(ts=iso(now - timedelta(minutes=5)), data_ts=iso(now - timedelta(minutes=5)), soc=41, plug=1, charge_state=1.0)
    prov = SimpleNamespace()
    asyncio.run(svc._read(neuf, prov))
    vieux = replace(neuf, ts=iso(now), data_ts=iso(now - timedelta(minutes=40)), soc=39, plug=0, charge_state=0.4)
    asyncio.run(svc._read(vieux, prov))
    assert latest_state(svc.con).soc == 41 and len(sessions(svc)) == 1 and sessions(svc)[0]["end_ts"] is None


def test_une_heure_dans_le_futur_ne_bloque_pas_les_suivants(svc):  # noqa: F811
    svc.cfg["vehicle"]["provider"] = "renault"
    now = datetime.now(P)
    fou = VehicleState(ts=iso(now - timedelta(minutes=5)), data_ts=iso(now + timedelta(days=30)), soc=41, plug=0, charge_state=0.4)
    asyncio.run(svc._read(fou, SimpleNamespace()))
    asyncio.run(svc._read(replace(fou, ts=iso(now), data_ts=iso(now), soc=39), SimpleNamespace()))
    assert latest_state(svc.con).soc == 39


# ---- 3.19 : les autres états de renault-api
@pytest.mark.parametrize("brut,charge,attend", [(-1.6, True, False), (-1.3, False, True), (1.0, True, False), (-1.1, False, False)])
def test_les_etats_des_bornes_bidirectionnelles(brut, charge, attend):
    b = SimpleNamespace(batteryLevel=50, batteryAutonomy=200, batteryAvailableEnergy=None, plugStatus=1, chargingStatus=brut,
                        chargingInstantaneousPower=None, batteryTemperature=None, timestamp="2027-01-11T12:00:00Z", chargingRemainingTime=None)
    st = vehicle._battery(b)
    assert (st.charging, st.waiting) == (charge, attend)


def test_un_etat_indisponible_en_pleine_charge_finit_par_se_dire(svc):  # noqa: F811
    releve(svc, m(0), 40, reste=300)
    releve(svc, m(8), 41, reste=295)
    for k in range(3, 24):
        releve(svc, m(5 * k), 41, -1.1)
        tours(svc, m(5 * k), m(5 * k + 4))
    assert titres(svc).count("Plus de nouvelles de la charge") == 1
    assert session.speed(svc, now=m(120))["status"] == "silent"


# ---- 3.20, 3.22
def test_le_quota_d_un_meme_compte_freine_toutes_ses_voitures(duo):  # noqa: F811
    drive.quota_hit(duo.cars[2])
    assert drive.quota_active(duo.cars[1])


def test_une_voiture_retiree_ne_se_change_pas_en_la_premiere(duo):  # noqa: F811
    with garage.using(duo.cars[2]):
        duo.cars.pop(2)
        with pytest.raises(LookupError):
            duo.here()
    assert duo.here() is duo.cars[1]


def test_la_limite_automatique_est_reessayee(svc):  # noqa: F811
    svc.cfg["vehicle"]["provider"] = "renault"
    essais, suite = [], []

    async def limite(t, tell=False):
        essais.append(t)
        if len(essais) == 1:
            raise OSError("panne")

    async def apres(st):
        suite.append(1)
    svc.set_limit, svc.after_state, svc.pending_limit = limite, apres, 80
    now = datetime.now(P)
    for k in (10, 5, 0):
        t = iso(now - timedelta(minutes=k))
        asyncio.run(svc._read(VehicleState(ts=t, data_ts=t, soc=40, plug=0, charge_state=0.4), SimpleNamespace(supports_limit=True)))
    assert essais == [80, 80] and svc.pending_limit is None and len(suite) == 3


# ---- contre-relecture du 24/12/2026 : la charge continue après l'objectif, sa vraie fin se dit aussi
def test_la_fin_a_cent_pour_cent_se_dit_apres_l_objectif(vers_cent):
    for k in range(1, 17):   # elle ralentit après 80 % : le conseil se refait, et l'objectif gardé monte à la limite
        releve(vers_cent, m(56 + 14 * k), 84 + k, 0.2 if k == 16 else 1.0)
    assert session.open_session(vers_cent.con)["target_soc"] == 100
    assert titres(vers_cent).count("80 % atteints") == 1
    assert titres(vers_cent).count("Charge terminée (100 %)") == 1
    releve(vers_cent, m(300), 100, 0.2)
    assert titres(vers_cent).count("Charge terminée (100 %)") == 1


def test_cent_pour_cent_vise_un_seul_message(svc):  # noqa: F811
    db.set_meta(svc.con, "vehicle:limit", "100")
    for k in range(6):
        releve(svc, m(8 * k), 95 + k, 0.2 if k == 5 else 1.0)
    assert len([t for t in titres(svc) if "100 %" in t]) == 1, titres(svc)


def test_restee_muette_de_75_a_100_elle_dit_la_fin(svc):  # noqa: F811
    """Renault muet pendant une heure : « 80 % atteints » partait à 100 %, et la fin de charge ne se disait jamais."""
    db.set_meta(svc.con, "vehicle:limit", "100")
    releve(svc, m(0), 60)
    releve(svc, m(60), 75)
    assert session.open_session(svc.con)["target_soc"] < 99
    releve(svc, m(260), 100, 0.2)
    fins = [t for t in titres(svc) if "atteints" in t or "terminée" in t]
    assert fins == ["Charge terminée (100 %)"], titres(svc)
