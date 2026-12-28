"""Un événement « journée entière » n'a pas d'heure (24/12/2026) : l'appli supposait 9 h, lançait la clim pour un départ que
personne n'avait fixé, et retirait l'aller de la liste à 9 h pile alors que la voiture n'avait pas bougé. Données inventées."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from chargeplan import agenda, api_v1, assistant, comfort, db, nudges
from chargeplan.api import create_app

from .test_enchainement import GRANGES, JEUDI, SEJOUR, _agenda, _car, s  # noqa: F401
from .test_revue_calculs import _retour, _roule
from .test_v2 import svc  # noqa: F401
from .test_v3 import FakeCar


def _journee(s, monkeypatch, jours=4, titre="Séjour Granges", lieu="Les Granges"):  # noqa: F811
    s.cfg["agenda"].update(ical_url="http://agenda.test/x.ics", dedicated=True)
    flux = ("BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:j1\n"
            f"DTSTART;VALUE=DATE:{JEUDI:%Y%m%d}\nDTEND;VALUE=DATE:{JEUDI + timedelta(days=jours):%Y%m%d}\n"
            f"SUMMARY:{titre}\nLOCATION:{lieu}\nEND:VEVENT\nEND:VCALENDAR")
    monkeypatch.setattr(agenda, "_fetch", lambda url, max_age_s=300: flux)


def _aller(s, when):  # noqa: F811
    return next((t for t in s.upcoming_trip_list(24 * 7, now=when) if t.get("leg") == "aller"), None)


@pytest.fixture
def auto(s):  # noqa: F811
    c = FakeCar()
    s.provider = lambda: c
    db.set_meta(s.con, "comfort:auto", "1")
    _car(s, 85)
    return s


def _prevus(s):  # noqa: F811
    return [a for a in comfort.upcoming(s) if a["status"] == "pending"]


# ---- la clim
def test_pas_de_clim_sur_une_heure_supposee(auto, monkeypatch):
    _journee(auto, monkeypatch)
    comfort.plan_comfort(auto, JEUDI - timedelta(hours=10))              # l'aller
    comfort.plan_comfort(auto, JEUDI + timedelta(days=3, hours=-10))     # le retour
    assert _prevus(auto) == []


def test_avec_une_heure_la_clim_part_toujours(auto, monkeypatch):
    _agenda(auto, monkeypatch, SEJOUR)
    comfort.plan_comfort(auto, JEUDI - timedelta(hours=10))
    assert len(_prevus(auto)) == 2   # l'aller, et le retour déjà connu


def test_un_lancement_deja_prevu_sur_une_heure_supposee_s_annule(auto, monkeypatch):
    _agenda(auto, monkeypatch, SEJOUR)
    comfort.plan_comfort(auto, JEUDI - timedelta(hours=10))
    _journee(auto, monkeypatch)
    comfort.plan_comfort(auto, JEUDI - timedelta(hours=9))
    assert _prevus(auto) == []


# ---- l'aller reste à faire tant que la voiture n'est pas partie
def test_l_aller_reste_dans_la_liste_tant_qu_elle_n_est_pas_partie(s, monkeypatch):  # noqa: F811
    _journee(s, monkeypatch)
    _roule(s, 85, JEUDI - timedelta(minutes=30), 1000)
    avant = _retour(s, JEUDI - timedelta(minutes=20))["soc_before"]
    for h in (0.1, 2, 6, 10):
        t = _aller(s, JEUDI + timedelta(hours=h))
        assert t and t["plan"].verdict == "ok" and "En route" not in t["plan"].headline, h
        assert _retour(s, JEUDI + timedelta(hours=h))["soc_before"] == pytest.approx(avant, abs=3)   # dix heures sans rien perdre : un peu plus au retour


def test_partie_l_apres_midi_l_aller_sort_de_la_liste_et_reste_compte(s, monkeypatch):  # noqa: F811
    _journee(s, monkeypatch)
    _roule(s, 85, JEUDI - timedelta(minutes=30), 1000)
    avant = _retour(s, JEUDI - timedelta(minutes=20))["soc_before"]
    parti = JEUDI + timedelta(hours=6)
    _roule(s, 85, parti, 1000)
    _roule(s, 79, parti + timedelta(minutes=15), 1000)      # en route : seul le % avance
    _roule(s, 70, parti + timedelta(minutes=30), 1000)
    vu = parti + timedelta(minutes=31)
    assert _aller(s, vu) is None
    assert _retour(s, vu)["soc_before"] == pytest.approx(avant, abs=3)
    _roule(s, 48, parti + timedelta(hours=2), 1140, at=GRANGES)
    assert _aller(s, parti + timedelta(hours=2, minutes=1)) is None


def test_une_course_le_matin_ne_fait_pas_disparaitre_l_aller(s, monkeypatch):  # noqa: F811
    _journee(s, monkeypatch)
    _roule(s, 85, JEUDI - timedelta(minutes=30), 1000)
    _roule(s, 83, JEUDI + timedelta(hours=1), 1006)
    assert _aller(s, JEUDI + timedelta(hours=2))


def test_le_lendemain_l_aller_n_est_plus_a_faire(s, monkeypatch):  # noqa: F811
    _journee(s, monkeypatch)
    _roule(s, 85, JEUDI - timedelta(minutes=30), 1000)
    assert _aller(s, JEUDI.replace(hour=23, minute=50))
    assert _aller(s, JEUDI + timedelta(hours=15, minutes=10)) is None


def test_un_seul_jour_sans_heure_n_est_pas_en_route_a_dix_heures(s, monkeypatch):  # noqa: F811
    _journee(s, monkeypatch, jours=1, titre="Valmont", lieu="Valmont")
    _roule(s, 85, JEUDI - timedelta(minutes=30), 1000)
    _roule(s, 85, JEUDI + timedelta(minutes=50), 1000)
    t = s.upcoming_trip_list(12, now=JEUDI + timedelta(hours=1))[0]
    assert "En route" not in t["plan"].headline and t["plan"].verdict == "ok"


# ---- ce que disent l'écran et les messages
def test_l_heure_supposee_ne_s_ecrit_nulle_part(s, monkeypatch):  # noqa: F811
    _journee(s, monkeypatch)
    _car(s, 30, when=JEUDI - timedelta(hours=11))
    s.sent.clear()
    s.cfg["planning"]["eve_time"] = None
    s.check_agenda_and_alert(JEUDI - timedelta(hours=11, minutes=30))
    assert s.sent and all("9 h" not in titre for titre, *_ in s.sent), s.sent
    t = _aller(s, JEUDI - timedelta(hours=10))
    assert api_v1._trip(t).all_day is True and assistant._trip(s, t).time_unknown is True


def test_le_rappel_de_la_veille_dit_que_la_clim_ne_partira_pas_seule(auto, monkeypatch):
    _journee(auto, monkeypatch)
    t = _aller(auto, JEUDI - timedelta(hours=14))
    assert "Je pars à" in nudges.eve_message(auto, t)[1]
    db.set_meta(auto.con, "comfort:auto", "0")
    assert "Je pars à" not in nudges.eve_message(auto, t)[1]
    _agenda(auto, monkeypatch, SEJOUR)
    db.set_meta(auto.con, "comfort:auto", "1")
    assert "Je pars à" not in nudges.eve_message(auto, _aller(auto, JEUDI - timedelta(hours=14)))[1]


def test_les_applis_recoivent_l_absence_d_heure(s, monkeypatch):  # noqa: F811
    from datetime import datetime
    demain = datetime.now(s.tz) + timedelta(days=1)
    flux = ("BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:j1\n"
            f"DTSTART;VALUE=DATE:{demain:%Y%m%d}\nDTEND;VALUE=DATE:{demain + timedelta(days=3):%Y%m%d}\n"
            "SUMMARY:Séjour Granges\nLOCATION:Les Granges\nEND:VEVENT\nEND:VCALENDAR")
    s.cfg["agenda"].update(ical_url="http://agenda.test/x.ics", dedicated=True)
    monkeypatch.setattr(agenda, "_fetch", lambda url, max_age_s=300: flux)
    c = TestClient(create_app(s))
    assert [t["all_day"] for t in c.get("/api/v1/trips").json()["trips"]] == [True, True]
    assert c.get("/api/v1/glance").json()["next_trip"]["all_day"] is True
