"""Revue du 23/12/2026 : le bilan envoyé le 1er et l'écran qu'il ouvre disent la même chose, d'après toutes les recharges."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from chargeplan import api_v1, monthly, session
from chargeplan.vehicle import VehicleState, store_state

from .test_v2 import _state, svc  # noqa: F401  (fixture réutilisée)

P = ZoneInfo("Europe/Paris")


def z(d):
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def recharge(svc, debut, kwh, minutes, station=None, paye=None):  # noqa: F811
    svc.con.execute("INSERT INTO charge_history(start_ts,end_ts,soc_start,soc_end,kwh,minutes,status,source,id_station,paid_eur) "
                    "VALUES (?,?,40,80,?,?,'ok','renault',?,?)",
                    (z(debut), z(debut + timedelta(minutes=minutes)), kwh, minutes, station, paye))
    svc.con.commit()


@pytest.fixture
def novembre(svc):  # noqa: F811
    j = datetime(2026, 11, 3, 19, 0, tzinfo=P)
    recharge(svc, j, 40, 360, "FRLDLPLFR9001", 12.0)
    recharge(svc, j + timedelta(days=5), 30, 300, "FRLDLPLFR9001", 9.0)
    recharge(svc, j + timedelta(days=9), 20, 200)                  # borne inconnue : prix inconnu
    recharge(svc, j + timedelta(days=12), 0.1, 2)                  # avortée
    return svc


def test_le_message_et_l_ecran_disent_pareil(novembre):
    r, ecran = monthly.report(novembre, 2026, 11), api_v1.month(novembre, "2026-11")
    assert (r["sessions"], r["kwh_charged"], r["eur"], r["eur_kwh"], r["unpriced"]) == \
           (ecran.charges_count, ecran.kwh, ecran.eur, ecran.eur_kwh, ecran.unpriced)
    assert r["eur"] == 21.0 and r["kwh_charged"] == 90.1 and r["unpriced"] == 1
    t = monthly.summary_text(r)
    assert "4 recharges, 90,1 kWh" in t and "21,00 €" in t and "sauf 1 au prix inconnu" in t, t
    assert "session" not in t and "?" not in t


def test_sans_aucun_prix_pas_de_zero_euro(svc):  # noqa: F811
    recharge(svc, datetime(2026, 11, 3, 19, 0, tzinfo=P), 40, 360)
    r = monthly.report(svc, 2026, 11)
    assert r["eur"] is None and r["eur_kwh"] is None
    t = monthly.summary_text(r)
    assert "€" not in t and "1 recharge, 40,0 kWh" in t and "prix inconnu" in t, t


def test_un_mois_vide_n_envoie_rien(svc):  # noqa: F811
    assert monthly.maybe_send(svc, datetime(2027, 2, 1, 10, tzinfo=P)) == "mois vide" and svc.sent == []


def test_les_mois_se_comptent_a_l_heure_d_ici(svc):  # noqa: F811
    recharge(svc, datetime(2026, 12, 1, 0, 20, tzinfo=P), 40, 60)     # 30/11 à 23 h 20 en temps universel
    assert api_v1.month(svc, "2026-12").charges_count == 1 and api_v1.month(svc, "2026-11").charges_count == 0


def test_une_voiture_sans_historique_garde_les_charges_suivies(svc):  # noqa: F811
    t = datetime(2026, 12, 6, 22, 0, tzinfo=P)
    session.on_vehicle_state(svc, _state(30, 1), t)
    session.on_vehicle_state(svc, _state(80, 0, cs=0.0), t + timedelta(hours=8))
    r, ecran = monthly.report(svc, 2026, 12), api_v1.month(svc, "2026-12")
    assert r["sessions"] == ecran.charges_count == 1 and r["eur"] == ecran.eur > 0


# ---- 4.18 : l'heure limite
def suivie(svc, plein, debranchee, charge_jusqu_a):  # noqa: F811
    """Limite à 8 h ; la voiture charge jusqu'à `charge_jusqu_a`, débranchée à `debranchee`."""
    t = datetime(2026, 12, 6, 22, 0, tzinfo=P)
    session.on_vehicle_state(svc, _state(30, 1), t)
    adv = '{"unplug_by": "2026-12-07T08:00:00+01:00", "unplug_reason": "au-delà, l\'attente se paie à la minute"}'
    svc.con.execute("UPDATE charge_session SET advice=?", (adv,))
    m = t
    while m < debranchee:
        ts = m.astimezone(timezone.utc).isoformat(timespec="seconds")
        store_state(svc.con, VehicleState(ts=ts, data_ts=ts, soc=60, plug=1, charge_state=1.0 if m < charge_jusqu_a else 0.2))
        m += timedelta(minutes=10)
    svc.con.execute("UPDATE charge_session SET end_ts=?, last_soc=?, kwh=?", (debranchee.astimezone(timezone.utc).isoformat(), plein, 40 if plein > 30 else 0))
    svc.con.commit()
    return monthly.report(svc, 2026, 12)


def test_poussee_volontairement_a_cent_pour_cent_rien_a_corriger(svc):  # noqa: F811
    r = suivie(svc, 100, datetime(2026, 12, 7, 8, 32, tzinfo=P), datetime(2026, 12, 7, 8, 31, tzinfo=P))
    assert not r["bad"] and r["overstay_eur"] == 0


def test_seules_les_minutes_sans_charger_sont_perdues(svc):  # noqa: F811
    r = suivie(svc, 100, datetime(2026, 12, 7, 9, 0, tzinfo=P), datetime(2026, 12, 7, 8, 21, tzinfo=P))
    assert [b["what"] for b in r["bad"]] and "40 min" in r["bad"][0]["what"], r["bad"]


def test_une_charge_restee_a_zero_n_est_pas_un_bon_point(svc):  # noqa: F811
    r = suivie(svc, 30, datetime(2026, 12, 7, 7, 0, tzinfo=P), datetime(2026, 12, 6, 22, 0, tzinfo=P))
    assert not [g for g in r["good"] if "débranchée à temps" in g]


# ---- 4.21 : les kilomètres viennent du compteur
def test_les_km_du_mois_viennent_du_compteur(svc):  # noqa: F811
    for jour, km in ((1, 10000), (2, 10002), (3, 10004), (9, 10100), (28, 10285)):
        ts = datetime(2026, 11, jour, 12, tzinfo=timezone.utc).isoformat()
        store_state(svc.con, VehicleState(ts=ts, data_ts=ts, soc=60, mileage_km=km, plug=0))
    ts = datetime(2026, 10, 31, 12, tzinfo=timezone.utc).isoformat()
    store_state(svc.con, VehicleState(ts=ts, data_ts=ts, soc=60, mileage_km=9990, plug=0))
    assert monthly.report(svc, 2026, 11)["km"] == 295


# ---- 4.25 : les mots
def test_les_points_se_lisent(svc):  # noqa: F811
    r = {"km": 1, "kwh_100": None, "sessions": 1, "kwh_charged": 8.0, "eur": 2.0, "eur_kwh": 0.25, "unpriced": 0, "overstay_eur": 0,
         "bad": [{"what": "1 charge bloquée", "eur": None}], "good": ["2 préchauffages automatiques", "12/11, Valmont : débranchée à temps"]}
    t = monthly.summary_text(r)
    assert "Bien joué" not in t and "1 recharge," in t and "1 charge bloquée" in t and "?" not in t, t
    for n, mot in ((1, "1 préchauffage automatique"), (3, "3 préchauffages automatiques")):
        svc.con.execute("DELETE FROM scheduled_action")
        for i in range(n):
            svc.con.execute("INSERT INTO scheduled_action(key,due_ts,kind,status) VALUES(?,?,'hvac_start','done')", (f"h{i}", f"2026-11-1{i}T07:00:00+00:00"))
        assert mot in monthly.report(svc, 2026, 11)["good"]
