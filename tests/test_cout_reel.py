"""Le coût d'une charge se calcule sur la charge telle qu'elle s'est passée : le prix moyen du dernier conseil (68 à 80 %), où le
forfait de nuit pèse tout seul sur 10 kWh, doublait presque la facture (23/12/2026). Dates et montants inventés."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from chargeplan import monthly, session
from chargeplan.pricing import load_network_rules

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)
from .test_vraie_charge import releve

P = ZoneInfo("Europe/Paris")
SOIR = datetime(2026, 11, 10, 20, 15, tzinfo=P)
GRILLE = {"match": {"id_station": "."}, "ac": {"eur_kwh": 0.0}, "dc": {"eur_kwh": 0.0},
          "windows": [{"from": "08:00", "to": "20:00", "eur_min": 0.10},
                      {"from": "20:00", "to": "08:00", "session_eur": 6.0},
                      {"from": "20:00", "to": "08:00", "after_kwh": 20, "eur_kwh": 0.38}],
          "idle": [{"from": "08:00", "to": "20:00", "eur_min": 0.10}]}


@pytest.fixture
def nuit(svc):  # noqa: F811
    svc.rules = load_network_rules({"networks": [GRILLE]})
    return svc


def charge(svc, debut, de, a, minutes=7):  # noqa: F811
    t = debut
    for k in range(a - de + 1):
        t = debut + timedelta(minutes=minutes * k)
        releve(svc, t, de + k, 1.0, remaining=minutes * (100 - de - k))
    return t


def derniere(svc):  # noqa: F811
    return dict(svc.con.execute("SELECT * FROM charge_session ORDER BY id DESC LIMIT 1").fetchone())


def test_le_forfait_de_nuit_compte_une_seule_fois(nuit):
    fin = charge(nuit, SOIR, 53, 100)
    releve(nuit, fin + timedelta(hours=4), 100, 0.0, plug=0)
    s = derniere(nuit)
    # 6 € puis 0,38 € par kWh au-delà de 20 ; quatre heures branchée la nuit sans charger ne coûtent rien
    assert s["cost"] == pytest.approx(6 + 0.38 * (s["kwh"] - 20), abs=0.4)
    assert s["cost"] / s["kwh"] < 0.4


def test_l_attente_apres_huit_heures_se_paie(nuit):
    fin = charge(nuit, SOIR, 53, 100)
    releve(nuit, datetime(2026, 11, 11, 8, 30, tzinfo=P), 100, 0.0, plug=0)
    s = derniere(nuit)
    assert fin < datetime(2026, 11, 11, 8, 0, tzinfo=P)
    assert s["cost"] == pytest.approx(6 + 0.38 * (s["kwh"] - 20) + 3.0, abs=0.5)


def test_le_jour_les_minutes_branchees_comptent(nuit):
    debut = datetime(2026, 11, 10, 10, 0, tzinfo=P)
    fin = charge(nuit, debut, 60, 70)
    releve(nuit, fin + timedelta(minutes=20), 70, 0.0, plug=0)
    assert derniere(nuit)["cost"] == pytest.approx(9.0, abs=0.3)   # 70 min de charge et 20 d'attente à 0,10 €


def test_sans_prix_connu_pas_de_cout(svc):  # noqa: F811
    svc.rules = []
    svc.con.execute("UPDATE station SET tariff_text=NULL, tarif_ids='[]', free=NULL")
    svc.con.execute("DELETE FROM pdc_tariff")
    svc.con.execute("UPDATE pdc SET tariff_text=NULL, tarif_ids='[]'")
    fin = charge(svc, SOIR, 53, 60)
    releve(svc, fin + timedelta(minutes=5), 60, 0.0, plug=0)
    assert derniere(svc)["cost"] is None


def test_le_prix_paye_remplace_l_estimation_dans_le_bilan(nuit):
    fin = charge(nuit, SOIR, 53, 100)
    releve(nuit, fin + timedelta(hours=1), 100, 0.0, plug=0)
    assert session.open_session(nuit.con) is None
    nuit.con.execute("INSERT INTO charge_history(start_ts,end_ts,soc_start,soc_end,kwh,minutes,status,source) VALUES "
                     "('2026-11-10T19:15:00Z','2026-11-11T00:45:00Z',53,100,38.0,330,'ok','renault')")
    nuit.annotate_charge("2026-11-10T19:15:00Z", paid_eur=12.40)
    r = monthly.report(nuit, 2026, 11)
    assert r["eur"] == 12.40 and r["by_station"][0]["eur"] == 12.40
