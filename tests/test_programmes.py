"""Les programmes (22/12/2026, d'après l'écran « Prépare ton départ » de My Renault) : une heure, des jours, la clim et la
batterie voulues. Le serveur s'en charge, rien n'est écrit dans la voiture."""

import asyncio
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from chargeplan import comfort, db, notify, nudges, programs, session
from chargeplan.api import create_app
from chargeplan.vehicle import VehicleState, store_state

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)
from .test_v3 import car  # noqa: F401

P = ZoneInfo("Europe/Paris")
MAR = datetime(2027, 1, 12, 21, 0, tzinfo=P)          # un mardi soir
SEMAINE = [0, 1, 2, 3, 4]
TRAVAIL = {"time": "07:45", "days": SEMAINE, "title": "Travail", "climate": True, "temperature": 21, "soc": 50}


def releve(svc, t, soc=60.0, plug=0, etat=0.4, lat=None, lon=None):  # noqa: F811
    store_state(svc.con, VehicleState(ts=t.astimezone(timezone.utc).isoformat(timespec="seconds"), soc=soc, plug=plug,
                                      charge_state=etat, lat=lat, lon=lon))


def prevus(svc):  # noqa: F811
    return [a for a in comfort.upcoming(svc) if a["status"] == "pending"]


def froid(svc, c=2.0):  # noqa: F811
    svc.temp_fn = lambda lat, lon, at: c


@pytest.mark.parametrize("jours, dit", [
    (SEMAINE, "du lundi au vendredi"), ([5, 6], "le week-end"), (list(range(7)), "tous les jours"), ([0], "le lundi"),
    ([2, 0, 4], "lundi, mercredi et vendredi"), ([5, 0], "lundi et samedi"), ([1, 2, 3], "du mardi au jeudi")])
def test_les_jours_en_clair(jours, dit):
    assert programs.days_text(jours) == dit


def test_prochain_depart(svc):  # noqa: F811
    pid = programs.save(svc, TRAVAIL)
    p = programs.get(svc.con, pid)
    assert programs.next_time(p, MAR) == datetime(2027, 1, 13, 7, 45, tzinfo=P)
    assert programs.next_time(p, MAR.replace(hour=6)) == datetime(2027, 1, 12, 7, 45, tzinfo=P)
    assert programs.next_time(p, datetime(2027, 1, 15, 9, 0, tzinfo=P)) == datetime(2027, 1, 18, 7, 45, tzinfo=P)
    # changement d'heure (28/3/2027) : toujours 7 h 45 à la montre
    d = programs.next_time(p, datetime(2027, 3, 27, 12, 0, tzinfo=P))
    assert (d.day, d.hour, d.minute, d.utcoffset()) == (29, 7, 45, timedelta(hours=2))


@pytest.mark.parametrize("faux", [{"time": "25:00"}, {"time": "matin"}, {"days": []}, {"days": [7]}, {"soc": 5}, {"soc": 101},
                                  {"temperature": 40}, {"climate": False, "soc": None}])
def test_refuse_ce_qui_n_a_pas_de_sens(svc, faux):  # noqa: F811
    with pytest.raises(ValueError):
        programs.save(svc, {**TRAVAIL, **faux})
    assert programs.every(svc.con) == []


def test_la_clim_part_sans_le_mode_auto(svc, car):  # noqa: F811
    froid(svc)
    releve(svc, MAR)
    comfort.set_auto(svc, False)
    programs.save(svc, TRAVAIL)
    comfort.plan_comfort(svc, MAR)
    a, = prevus(svc)
    assert datetime.fromisoformat(a["due_ts"]) == datetime(2027, 1, 13, 7, 25, tzinfo=P) and a["payload"]["temp"] == 21
    # couper le mode auto ne touche pas à ce qu'il a demandé lui-même
    comfort.set_auto(svc, False)
    assert len(prevus(svc)) == 1
    due = datetime.fromisoformat(a["due_ts"])
    assert asyncio.run(comfort.run_due(svc, due + timedelta(minutes=1))) == [a["key"]] and car.hvac == [21]
    # et le jour d'après, elle est prévue de nouveau
    comfort.plan_comfort(svc, datetime(2027, 1, 13, 12, 0, tzinfo=P))
    assert [x["payload"]["depart"][:10] for x in prevus(svc)] == ["2027-01-14"]


def test_change_coupe_retire(svc, car):  # noqa: F811
    froid(svc)
    pid = programs.save(svc, TRAVAIL)
    comfort.plan_comfort(svc, MAR)
    ancien = notify.pending(svc.con, "hvac:prog")[0]["due_ts"]
    programs.save(svc, {"time": "09:00"}, pid)
    comfort.plan_comfort(svc, MAR)
    a, = prevus(svc)
    annonce, = notify.pending(svc.con, "hvac:prog")     # une seule annonce, à la nouvelle heure
    assert annonce["due_ts"] != ancien and "09:00" in a["payload"]["depart"]
    programs.save(svc, {"enabled": False}, pid)
    comfort.plan_comfort(svc, MAR)
    assert prevus(svc) == [] and not notify.pending(svc.con, "hvac:prog")
    programs.save(svc, {"enabled": True}, pid)
    comfort.plan_comfort(svc, MAR)
    assert len(prevus(svc)) == 1 and len(notify.pending(svc.con, "hvac:prog")) == 1
    programs.delete(svc, pid)
    assert prevus(svc) == [] and programs.every(svc.con) == [] and not notify.pending(svc.con, "hvac:prog")


def test_pas_cette_fois_ne_vaut_que_pour_ce_jour(svc, car):  # noqa: F811
    froid(svc)
    pid = programs.save(svc, TRAVAIL)
    comfort.plan_comfort(svc, MAR)
    comfort.skip(svc, prevus(svc)[0]["key"])
    comfort.plan_comfort(svc, MAR + timedelta(minutes=30))
    assert prevus(svc) == []
    v = programs.view(svc, MAR + timedelta(minutes=30))["items"][0]
    assert v["skipped"] and "pas cette fois" in v["climate_note"].lower() and v["id"] == pid
    comfort.plan_comfort(svc, datetime(2027, 1, 13, 8, 0, tzinfo=P))
    assert len(prevus(svc)) == 1


def test_un_trajet_a_la_meme_heure_ne_lance_pas_deux_fois(svc, car):  # noqa: F811
    froid(svc)
    programs.save(svc, TRAVAIL)
    svc.con.execute("INSERT INTO departure(depart_ts, title, created_ts) VALUES(?,?,?)",
                    (datetime(2027, 1, 13, 8, 0, tzinfo=P).isoformat(), "Départ", "x"))
    comfort.plan_comfort(svc, MAR)
    assert [a["key"][:8] for a in prevus(svc)] == ["hvac:dep"]


def test_ni_batterie_basse_ni_voiture_deja_partie(svc, car):  # noqa: F811
    froid(svc)
    programs.save(svc, TRAVAIL)
    comfort.plan_comfort(svc, MAR)
    due = datetime.fromisoformat(prevus(svc)[0]["due_ts"])
    releve(svc, due - timedelta(minutes=5), soc=22)
    assert asyncio.run(comfort.run_due(svc, due)) == [] and car.hvac == []
    jeudi = datetime(2027, 1, 13, 12, 0, tzinfo=P)
    comfort.plan_comfort(svc, jeudi)
    due = datetime.fromisoformat(prevus(svc)[0]["due_ts"])
    releve(svc, due - timedelta(minutes=5), soc=70)
    for avant, soc in ((12, 70), (8, 68), (2, 66)):   # en route : le % baisse, le kilométrage ne bouge pas encore
        releve(svc, due - timedelta(minutes=avant), soc=soc)
    assert asyncio.run(comfort.run_due(svc, due)) == [] and car.hvac == []


def test_la_batterie_voulue_guide_la_charge_et_le_rappel_du_soir(svc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(svc, "upcoming_trip_list", lambda *a, **k: [])
    maintenant = datetime.now(P)
    demain = (maintenant + timedelta(hours=14)).replace(second=0, microsecond=0)
    programs.save(svc, {**TRAVAIL, "time": f"{demain:%H:%M}", "days": list(range(7)), "soc": 90})
    n = svc.upcoming_need(36)
    assert n.soc == 90 and abs((n.by - demain).total_seconds()) < 60 and "Travail" in n.why
    releve(svc, maintenant, soc=60)
    ok, why, _ = nudges.evening_reason(svc, maintenant)
    assert ok and "90 %" in why and "Travail" in why
    # coupé, il ne demande plus rien
    programs.save(svc, {"enabled": False}, 1)
    assert svc.upcoming_need(36) is None


def test_le_rappel_du_soir_ne_parle_que_du_lendemain(svc, monkeypatch):  # noqa: F811
    """Programme du lundi : rappelé le dimanche soir, pas dès le samedi ; une charge du samedi, elle, en tient compte."""
    monkeypatch.setattr(svc, "upcoming_trip_list", lambda *a, **k: [])
    monkeypatch.setattr(svc, "home_place", lambda: None)
    programs.save(svc, {**TRAVAIL, "days": [0], "soc": 70})
    samedi, dimanche = datetime(2027, 1, 16, 20, 0, tzinfo=P), datetime(2027, 1, 17, 20, 0, tzinfo=P)
    releve(svc, samedi, soc=60)
    assert programs.need(svc, 36, samedi).soc == 70
    assert nudges.evening_reason(svc, samedi)[0] is False
    ok, why, _ = nudges.evening_reason(svc, dimanche)
    assert ok and "70 %" in why and "Travail" in why


def test_sans_batterie_demandee_aucun_besoin(svc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(svc, "upcoming_trip_list", lambda *a, **k: [])
    programs.save(svc, {**TRAVAIL, "days": list(range(7)), "soc": None})
    assert svc.upcoming_need(36) is None


def test_ce_que_l_ecran_montre(svc, car, monkeypatch):  # noqa: F811
    froid(svc)
    monkeypatch.setattr(svc, "upcoming_trip_list", lambda *a, **k: [])
    releve(svc, MAR, soc=42)
    db.set_meta(svc.con, "vehicle:limit", "80")
    programs.save(svc, TRAVAIL)
    programs.save(svc, {"time": "10:00", "days": [5], "climate": False, "soc": 100})
    comfort.plan_comfort(svc, MAR)
    v = programs.view(svc, MAR)
    a, b = v["items"]
    assert a["label"] == "Travail" and a["days_text"] == "du lundi au vendredi" and a["next"].startswith("2027-01-13T07:45")
    assert a["next_text"] == "demain à 7 h 45" and "7 h 25" in a["climate_note"] and "2 °C dehors" in a["climate_note"]
    assert a["soc_ok"] is False and a["soc_then"] <= 42 and "42 %" in a["soc_note"]
    assert b["label"] == "Départ de 10 h" and b["next_text"] == "samedi à 10 h" and b["climate_note"] is None
    assert "limite" in b["soc_note"] and "80 %" in b["soc_note"]


def test_l_ecran_ne_promet_que_ce_qui_partira(svc, car, monkeypatch):  # noqa: F811
    monkeypatch.setattr(notify, "ready", lambda cfg: True)
    v = programs.view(svc, MAR)
    assert v["notice_min"] == 15 and v["evening_at"] == "20:00"
    from chargeplan import insights
    insights.set_notif_prefs(svc.con, {"soir_maison": False, "prechauffage": False})
    v = programs.view(svc, MAR)
    assert v["notice_min"] is None and v["evening_at"] is None
    monkeypatch.setattr(notify, "ready", lambda cfg: False)
    assert programs.view(svc, MAR)["evening_at"] is None


def test_pendant_une_charge_la_prevision_suit_la_charge(svc, monkeypatch):  # noqa: F811
    from .test_certitude import charge
    monkeypatch.setattr(svc, "upcoming_trip_list", lambda *a, **k: [])
    t, soc = charge(svc)
    sess = session.open_session(svc.con)
    assert sess
    t = t.astimezone(P)
    d = t + timedelta(hours=2)
    programs.save(svc, {"time": f"{d:%H:%M}", "days": list(range(7)), "climate": False, "soc": 60})
    v = programs.view(svc, t)["items"][0]
    assert soc < v["soc_then"] < 100


def test_api(svc, car):  # noqa: F811
    froid(svc)
    c = TestClient(create_app(svc, with_jobs=False))
    r = c.post("/api/v1/programs", json=TRAVAIL)
    assert r.status_code == 200 and "du lundi au vendredi" in r.json()["detail"]
    pid = r.json()["items"][0]["id"]
    assert c.get("/api/v1/programs").json()["items"][0]["time"] == "07:45"
    r = c.put(f"/api/v1/programs/{pid}", json={"enabled": False})
    assert r.json()["items"][0]["enabled"] is False and r.json()["items"][0]["time"] == "07:45"
    # un champ mis à rien se retire, un champ absent ne bouge pas
    r = c.put(f"/api/v1/programs/{pid}", json={"soc": None, "title": ""})
    assert r.json()["items"][0]["soc"] is None and r.json()["items"][0]["label"] == "Départ de 7 h 45"
    assert c.put(f"/api/v1/programs/{pid}", json={"days": []}).status_code == 422
    assert c.put("/api/v1/programs/99", json={"enabled": True}).status_code == 404
    assert c.delete(f"/api/v1/programs/{pid}").json()["items"] == []
    assert c.delete(f"/api/v1/programs/{pid}").status_code == 404
    for _ in range(programs.MAX):
        assert c.post("/api/v1/programs", json=TRAVAIL).status_code == 200
    assert c.post("/api/v1/programs", json=TRAVAIL).status_code == 422
    # la page Clim continue de marcher à côté
    assert c.get("/api/v1/climate").status_code == 200
