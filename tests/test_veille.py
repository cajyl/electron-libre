"""Le rappel la veille de chaque trajet (22/12/2026) : « est-ce que je vais pas rater la date ? » Même quand la batterie
suffit, avec ou sans copie dans le calendrier, une seule fois ; et l'API dit à l'appli ce qui partira vraiment."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from chargeplan import agenda, insights, notify, nudges
from chargeplan.api import create_app
from chargeplan.geo import Route
from chargeplan.vehicle import VehicleState, store_state

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)

P = ZoneInfo("Europe/Paris")
SOIR = (datetime.now(P) + timedelta(days=1)).replace(hour=18, minute=5, second=0, microsecond=0)
DEMAIN = SOIR + timedelta(days=1)


@pytest.fixture
def s(svc):  # noqa: F811
    svc.cfg["notify"]["topic"] = "essai"
    store_state(svc.con, VehicleState(ts=datetime.now(timezone.utc).isoformat(timespec="seconds"), soc=90))
    return svc


def _trip(svc, dep, title="Chalet", created=None, rt=0):  # noqa: F811
    svc.con.execute("INSERT INTO planned_trip(title, place, address, lat, lon, depart_ts, round_trip, created_ts) "
                    "VALUES(?,?,?,?,?,?,?,?)", (title, title, title, 46.054, 2.120, dep.isoformat(), rt,
                                               (created or SOIR - timedelta(days=3)).isoformat()))
    svc.con.commit()
    svc.invalidate_trips()


def _ics(monkeypatch, svc, start, summary="Dentiste", desc="", dedicated=True):  # noqa: F811
    svc.cfg["agenda"].update(ical_url="http://agenda.test/x.ics", dedicated=dedicated)
    flux = ("BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:e1\n"
            f"DTSTART:{start.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}\n"
            f"DTEND:{(start + timedelta(hours=1)).astimezone(timezone.utc):%Y%m%dT%H%M%SZ}\n"
            f"SUMMARY:{summary}\nLOCATION:Les Granges\nDESCRIPTION:{desc}\nEND:VEVENT\nEND:VCALENDAR")
    monkeypatch.setattr(agenda, "_fetch", lambda url, max_age_s=300: flux)


def test_rappel_meme_si_la_batterie_suffit(s):
    _trip(s, DEMAIN.replace(hour=9, minute=0))
    assert nudges.eve_tick(s, SOIR - timedelta(minutes=10)) == []   # 17 h 55 : trop tôt
    assert len(nudges.eve_tick(s, SOIR)) == 1
    title, body, args, kw = s.sent[-1]
    assert title == "Demain, départ à 9 h : Chalet" and body.startswith("Tu as assez de batterie : 90 %, il t'en faut ")
    assert kw["kind"] == "veille" and "trajets" in args[2]           # toucher le rappel ouvre Trajets
    assert nudges.eve_tick(s, SOIR + timedelta(minutes=5)) == []    # une seule fois
    assert nudges.eve_tick(s, SOIR.replace(hour=22)) == []


def test_seulement_les_departs_du_lendemain(s):
    _trip(s, SOIR.replace(hour=21), "Ce soir")
    _trip(s, DEMAIN + timedelta(days=1), "Après-demain")
    assert nudges.eve_tick(s, SOIR) == []
    _trip(s, DEMAIN.replace(hour=23, minute=30), "Tard")
    nudges.eve_tick(s, SOIR)
    assert [x[0] for x in s.sent] == ["Demain, départ à 23 h 30 : Tard"]


def test_note_apres_18_h_pour_demain_pas_de_rappel_dans_la_minute(s):
    _trip(s, DEMAIN.replace(hour=9), created=SOIR + timedelta(minutes=2))
    assert nudges.eve_tick(s, SOIR + timedelta(minutes=5)) == []


def test_un_trajet_deplace_est_rappele_de_nouveau(s):
    _trip(s, DEMAIN.replace(hour=9))
    assert len(nudges.eve_tick(s, SOIR)) == 1
    s.con.execute("UPDATE planned_trip SET depart_ts=?", ((DEMAIN + timedelta(days=1)).replace(hour=9).isoformat(),))
    s.con.commit()
    assert len(nudges.eve_tick(s, SOIR + timedelta(days=1))) == 1


def test_batterie_trop_basse_dite_dans_le_rappel_sans_doublon(s):
    store_state(s.con, VehicleState(ts=datetime.now(timezone.utc).isoformat(timespec="seconds"), soc=12))
    dep = (datetime.now(P) + timedelta(hours=20)).replace(second=0, microsecond=0)
    _trip(s, dep)
    s.cfg["planning"].update(eve_time="00:00", eve_until="23:59")
    now = datetime.now(P)
    if dep.date() != now.date() + timedelta(days=1):
        pytest.skip("entre minuit et 4 h, un départ dans 20 h est encore aujourd'hui")
    s.con.execute("UPDATE planned_trip SET created_ts=?", ((now - timedelta(days=2)).isoformat(),))
    s.con.commit()
    assert len(nudges.eve_tick(s, now)) == 1
    assert "assez de batterie" not in s.sent[-1][1] and s.sent[-1][2][0] == 4
    assert s.check_agenda_and_alert() == []   # la même chose vient d'être dite


def test_evenement_du_calendrier_rappele_a_l_heure_de_partir(s, monkeypatch):
    _ics(monkeypatch, s, DEMAIN.replace(hour=9, minute=0))
    assert len(nudges.eve_tick(s, SOIR)) == 1
    assert s.sent[-1][0] == "Demain, départ à 7 h 35 : Dentiste"   # rendez-vous à 9 h, 75 min de route, 10 de marge
    s.route_fn = lambda o, d: Route(110.0, 80.0, [o, d], 0.8)       # la route change un peu : pas un second rappel
    s.invalidate_trips()
    assert nudges.eve_tick(s, SOIR + timedelta(minutes=5)) == []


def test_route_introuvable_la_date_est_rappelee_quand_meme(s, monkeypatch):
    def rate(*a, **k):
        raise RuntimeError("OSRM ne répond pas")
    _trip(s, DEMAIN.replace(hour=9, minute=0))
    monkeypatch.setattr(s, "plan", rate)
    assert len(nudges.eve_tick(s, SOIR)) == 1
    assert s.sent[-1][0] == "Demain à 9 h : Chalet" and "pas pu calculer la route" in s.sent[-1][1]


def test_la_copie_dans_le_calendrier_n_est_rappelee_qu_une_fois(s, monkeypatch):
    dep = DEMAIN.replace(hour=9, minute=0)
    _trip(s, dep)
    pid = s.con.execute("SELECT id FROM planned_trip").fetchone()[0]
    _ics(monkeypatch, s, dep, "Chalet", f"Trajet ajouté depuis Électron libre (n° {pid})")
    assert len(nudges.eve_tick(s, SOIR)) == 1
    assert [x[0] for x in s.sent] == ["Demain, départ à 9 h : Chalet"]


def test_agenda_de_tous_les_jours_pas_de_rappel_pour_chaque_rendez_vous(s, monkeypatch):
    _ics(monkeypatch, s, DEMAIN.replace(hour=9, minute=0), dedicated=False)
    assert nudges.eve_tick(s, SOIR) == []
    _trip(s, DEMAIN.replace(hour=15, minute=0))
    assert len(nudges.eve_tick(s, SOIR)) == 1


def test_coupe_ou_injoignable(s, monkeypatch):
    _trip(s, DEMAIN.replace(hour=9))
    insights.set_notif_prefs(s.con, {"veille": False})
    notify.set_policy(lambda k: insights.notif_prefs(s.con)[k])
    try:
        assert nudges.eve_tick(s, SOIR) == []
        insights.set_notif_prefs(s.con, {"veille": True})
        monkeypatch.setattr(notify, "send", lambda *a, **k: False)   # ntfy en panne : on réessaie au tour suivant
        assert nudges.eve_tick(s, SOIR) == []
        monkeypatch.setattr(notify, "send", lambda *a, **k: True)
        assert len(nudges.eve_tick(s, SOIR + timedelta(minutes=5))) == 1
    finally:
        notify.set_policy(None)


def test_l_api_dit_ce_qui_partira_vraiment(s):
    client = TestClient(create_app(s, with_jobs=False))
    _trip(s, DEMAIN.replace(hour=9))
    r = client.get("/api/v1/trips").json()
    assert r["alerts"] == {"ready": True, "eve_at": "18:00", "battery": True} and r["trips"][0]["reminded"]
    client.post("/api/v1/notifications", json={"veille": False})
    assert client.get("/api/v1/trips").json()["alerts"] == {"ready": True, "eve_at": None, "battery": True}
    s.cfg["notify"]["topic"] = None   # rien n'est configuré : rien n'est promis
    assert client.get("/api/v1/trips").json()["alerts"] == {"ready": False, "eve_at": None, "battery": False}
    assert client.get("/api/week").json()["alerts"]["ready"] is False
    assert nudges.eve_tick(s, SOIR) == []
