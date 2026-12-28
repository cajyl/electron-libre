"""Tout faire dans l'appli iPhone (22/12/2026) : noter, changer et retirer un trajet, préciser un lieu deviné, et les
pages de Plus, par l'API v1 ; les boutons des notifications peuvent ouvrir l'appli plutôt que le navigateur."""
import json
import time as _time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from chargeplan import db, geo, notify, weekly
from chargeplan.api import create_app
from chargeplan.service import km_text

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)

P = ZoneInfo("Europe/Paris")


def _day(n: int) -> str:
    return (datetime.now(P) + timedelta(days=n)).date().isoformat()


@pytest.fixture
def client(svc):  # noqa: F811
    return TestClient(create_app(svc, with_jobs=False))


# ---------------------------------------------------------------- noter, changer, retirer un trajet

def test_trajet_a_l_heure_exacte_et_au_lieu_choisi(svc, client):  # noqa: F811
    asked = []   # le lieu choisi dans la liste a déjà ses coordonnées : son nom ne part jamais au géocodeur
    svc.geocode_fn = lambda q: asked.append(q) or (46.054, 2.120, q)
    r = client.post("/api/v1/planned", json={"where": "Gîte des Granges", "address": "2 rue Haute, Les Granges",
                                             "lat": 46.054, "lon": 2.120, "day": _day(2), "time": "07:45"})
    assert r.status_code == 200, r.text
    dep = datetime.fromisoformat(r.json()["depart_ts"]).astimezone(P)
    assert (dep.hour, dep.minute) == (7, 45) and r.json()["address"] == "2 rue Haute, Les Granges"
    t = client.get("/api/v1/trips").json()["trips"][0]
    assert t["id"] == r.json()["id"] and t["title"] == t["place"] == "Gîte des Granges"
    assert t["address"] == "2 rue Haute, Les Granges" and (t["lat"], t["lon"]) == (46.054, 2.120)
    assert set(asked) <= {"46.054,2.12"}


def test_changer_un_trajet_note(svc, client):  # noqa: F811
    weekly.save_place(svc, "Chalet", "Rue X, Les Granges", 46.054, 2.120)
    pid = client.post("/api/v1/planned", json={"where": "Chalet", "day": _day(2), "slot": "matin"}).json()["id"]
    r = client.put(f"/api/v1/planned/{pid}", json={"where": "Chalet", "day": _day(3), "time": "18:20", "round_trip": True})
    assert r.status_code == 200, r.text
    trips = client.get("/api/v1/trips").json()["trips"]
    assert len(trips) == 1 and trips[0]["id"] == pid and trips[0]["round_trip"]
    dep = datetime.fromisoformat(trips[0]["depart"]).astimezone(P)
    assert dep.date().isoformat() == _day(3) and (dep.hour, dep.minute) == (18, 20)
    # un autre lieu : le titre suit
    client.put(f"/api/v1/planned/{pid}", json={"where": "Valmont", "lat": 46.6, "lon": 1.69, "day": _day(3), "time": "18:20"})
    assert client.get("/api/v1/trips").json()["trips"][0]["title"] == "Valmont"
    assert client.delete(f"/api/v1/planned/{pid}").status_code == 200
    assert client.get("/api/v1/trips").json()["trips"] == []
    assert client.put(f"/api/v1/planned/{pid}", json={"where": "Chalet", "day": _day(3)}).status_code == 404


def test_un_aller_retour_annonce_les_kilometres_a_rouler(svc, client):  # noqa: F811
    # « 140 km aller-retour » pour un lieu à 140 km : le calcul comptait bien le double, la phrase non
    client.post("/api/v1/planned", json={"where": "Les Granges", "lat": 46.054, "lon": 2.12, "day": _day(6),
                                         "time": "08:00", "round_trip": True})
    t = client.get("/api/v1/trips").json()["trips"][0]
    assert f"{t['distance_km'] * 2:.0f} km aller-retour" in t["headline"]
    assert km_text(140) == "140 km" and km_text(140, True) == "280 km aller-retour"


@pytest.mark.parametrize("bad", [
    {"day": _day(-1), "time": "10:00"},          # déjà passé
    {"day": _day(weekly.HORIZON_DAYS + 3)},      # plus loin que ce que la liste montre
    {"day": "demain"}, {"day": _day(2), "time": "25:10"}, {"day": _day(2), "lat": 46.0}, {"day": _day(2), "where": "  "},
])
def test_trajet_refuse_plutot_que_note_de_travers(svc, client, bad):  # noqa: F811
    assert client.post("/api/v1/planned", json={"where": "Valmont", **bad}).status_code == 422
    assert svc.con.execute("SELECT count(*) FROM planned_trip").fetchone()[0] == 0


def test_lieu_introuvable(svc, client):  # noqa: F811
    svc.geocode_fn = lambda q: None
    r = client.post("/api/v1/planned", json={"where": "nulle part", "day": _day(2)})
    assert r.status_code == 404 and "nulle part" in r.json()["detail"]


def test_lieu_devine_du_calendrier(svc, client, monkeypatch):  # noqa: F811
    from chargeplan import agenda
    svc.cfg["agenda"].update(ical_url="https://exemple.test/a.ics", dedicated=True)
    start = datetime.now(P).replace(microsecond=0) + timedelta(days=3)
    ev = agenda.AgendaTrip(uid="e1:0", base_uid="e1", title="Chez Camille", location="Chez Camille", start=start,
                           end=start + timedelta(hours=2), has_location=False)
    monkeypatch.setattr(agenda, "upcoming_trips", lambda *a, **k: [ev])
    monkeypatch.setattr(agenda, "noted_copies", lambda *a: set())
    t = client.get("/api/v1/trips").json()["trips"][0]
    assert t["needs_place"] and t["uid"] == ev.base_uid and t["guess"] == "Chez Camille" and t["id"] is None
    r = client.post("/api/v1/agenda/place", json={"uid": t["uid"], "where": "46.054,2.120", "address": "2 rue Haute, Les Granges"})
    assert r.status_code == 200
    t = client.get("/api/v1/trips").json()["trips"][0]
    assert not t["needs_place"] and t["address"] == "2 rue Haute, Les Granges"
    client.post("/api/v1/agenda/place", json={"uid": t["uid"], "ignore": True})
    assert client.get("/api/v1/trips").json()["trips"] == []


# ---------------------------------------------------------------- les pages de Plus, promises aux applis

def test_les_pages_de_plus_sont_dans_le_contrat(svc, client):  # noqa: F811
    assert client.post("/api/v1/places", json={"name": "Chalet", "address": "Rue X, Les Granges"}).status_code == 200
    assert [p["name"] for p in client.get("/api/v1/places").json()] == ["Chalet"]
    assert client.delete("/api/v1/places/Chalet").status_code == 200 and client.get("/api/v1/places").json() == []
    assert client.post("/api/v1/my-tariff/FRLDLPLFR9001", json={"eur_kwh": 0.35}).status_code == 200
    assert client.get("/api/v1/my-tariffs").json()[0]["form"]["eur_kwh"] == 0.35
    assert client.get("/api/v1/my-tariff/FRLDLPLFR9001").json()["eur_kwh"] == 0.35
    assert client.delete("/api/v1/my-tariff/FRLDLPLFR9001").status_code == 200
    end = _day(20) + "T20:00"
    assert client.post("/api/v1/parking", json={"end": end}).json()["end"] == end
    assert client.post("/api/v1/parking/pause").json()["paused"] and not client.post("/api/v1/parking/resume").json()["paused"]
    assert client.post("/api/v1/parking/settings", json={"lead_days": 3}).json()["lead_days"] == 3
    assert client.post("/api/v1/prefs", json={"nickname": "Ma belle"}).json()["nickname"] == "Ma belle"
    assert client.get("/api/v1/vehicle/info").status_code == 200
    assert client.post("/api/v1/favorites", json={"id_station": "FRLDLPLFR9001", "rank": 1}).json() == {"FRLDLPLFR9001": 1}
    assert client.delete("/api/v1/favorites/FRLDLPLFR9001").json() == {}
    assert client.post("/api/v1/checkins", json={"id_station": "FRLDLPLFR9001", "status": "ok"}).json() == {"ok": True}
    assert client.get("/api/v1/session/milestones").json() == {}


def test_les_pages_de_plus_demandent_la_cle(svc):  # noqa: F811
    svc.cfg["api"].update(token="secret.de.test.assez.long.pour.les.tests", local_without_key=False)
    c = TestClient(create_app(svc, with_jobs=False))
    for path in ("/api/v1/places", "/api/v1/parking", "/api/v1/vehicle/info", "/api/v1/prefs", "/api/v1/my-tariffs"):
        assert c.get(path).status_code == 401, path
    assert c.post("/api/v1/planned", json={"where": "x", "day": _day(1)}).status_code == 401


def test_recharge_annotee_depuis_l_appli(svc, client):  # noqa: F811
    m = datetime.now(P).strftime("%Y-%m")
    svc.con.execute("INSERT INTO charge_history(start_ts, end_ts, soc_start, soc_end, kwh, minutes) VALUES(?,?,?,?,?,?)",
                    (f"{m}-01T10:00:00Z", f"{m}-01T10:40:00Z", 20, 60, 35.0, 40))
    svc.con.commit()
    c = client.get(f"/api/v1/month?m={m}").json()["charges"][0]
    assert c["id_station"] is None and not c["paid"]
    client.post("/api/v1/charges/annotate", json={"start_ts": c["start"], "id_station": "FRLDLPLFR9001", "paid_eur": 14.2})
    c = client.get(f"/api/v1/month?m={m}").json()["charges"][0]
    assert c["id_station"] == "FRLDLPLFR9001" and c["paid"] and c["eur"] == 14.2 and c["est_eur"] is not None


def test_rappel_de_debranchement_depuis_l_appli(svc, client):  # noqa: F811
    from chargeplan.vehicle import VehicleState, store_state
    now = datetime.now(P)
    store_state(svc.con, VehicleState(ts=now.isoformat(), soc=50, plug=1, charge_state=1.0))
    cur = svc.con.execute("INSERT INTO charge_session(start_ts, start_soc, dc, station_name, advice) VALUES(?,?,?,?,?)",
                          (now.isoformat(), 40, 0, "Rue de la Gare", json.dumps({"target_soc": 80})))
    svc.con.commit()
    c = client.get("/api/v1/glance").json()["charge"]
    assert c["id"] == cur.lastrowid and c["remind_at"] is None
    r = client.post(f"/api/v1/session/remind?sid={c['id']}&minutes=30").json()
    assert r["remind"] == "time"
    c = client.get("/api/v1/glance").json()["charge"]
    assert c["remind"] == "time" and datetime.fromisoformat(c["remind_at"]) > now
    # la même heure des deux côtés, à la seconde : coupée à la minute, l'iPhone y voyait deux alarmes et sonnait deux fois (24/12/2026)
    assert datetime.fromisoformat(r["at"]) == datetime.fromisoformat(c["alarms"][0]["at"])
    client.post(f"/api/v1/session/remind?sid={c['id']}&off=1")
    c = client.get("/api/v1/glance").json()["charge"]
    assert c["remind"] == "off" and c["remind_at"] is None


# ---------------------------------------------------------------- les notifications ouvrent l'appli

def test_les_boutons_ouvrent_l_appli_si_on_le_demande(svc, client):  # noqa: F811
    api = svc.cfg["api"]
    assert client.get("/api/v1/settings").json()["app_links"] is None      # jamais choisi : le navigateur, comme avant
    assert notify.action_view("Répondre", api, "/#/trajets")["url"] == "http://nas:8080/#/trajets"
    assert notify.click_url(api, "/#/trajets") == "http://nas:8080/#/trajets"
    assert client.post("/api/v1/settings", json={"app_links": True}).json()["app_links"] is True
    u = urlsplit(notify.action_view("Autre heure…", api, "/rappel?key=soir:20261222")["url"])
    assert (u.scheme, u.netloc) == ("electronlibre", "open")
    assert parse_qs(u.query)["path"] == ["/rappel?key=soir:20261222"]
    # toucher la notification elle-même ouvre l'appli aussi
    assert notify.click_url(api) == "electronlibre://open?path=%2F"
    # le bouton qui agit reste signé et adressé au serveur
    assert notify.action_http("Dans 1 semaine", api, "/api/parking/snooze?days=7")["url"].startswith("http://nas:8080/")
    # gardé au redémarrage, réversible
    assert json.loads(db.get_meta(svc.con, "notify:app_links")) is True
    api.pop("_app_links")
    create_app(svc, with_jobs=False)
    assert api["_app_links"] is True
    client.post("/api/v1/settings", json={"app_links": False})
    assert notify.action_view("Répondre", api, "/#/trajets")["url"].startswith("http://nas:8080/")


# ---------------------------------------------------------------- la liste revient vite après un ajout

def test_trace_indexe_meme_reponse_que_le_calcul_direct():
    coords = [(46.0 + i * 0.002, 2.0 + 0.3 * ((i % 50) / 50) * (1 if (i // 50) % 2 else -1)) for i in range(900)]
    ix = geo.RouteIndex(coords)
    for lat, lon in [(46.3, 2.05), (46.0, 1.7), (47.7, 2.0), (46.9, 2.3), (47.9, 2.9)]:
        off, along = geo.project_on_route(lat, lon, coords)
        o2, a2 = ix.project(lat, lon)
        # 2 % : l'échelle des longitudes est prise au milieu du tracé, plus à la latitude de chaque borne
        assert o2 == pytest.approx(off, rel=0.02, abs=0.05) and a2 == pytest.approx(along, rel=0.02, abs=1.0)
    assert ix.project(50.0, 9.0, within=5)[0] > 5


def test_itineraire_et_adresse_gardes_en_memoire():
    calls = []
    ok = geo.Route(10, 10, [(46.0, 2.0), (46.1, 2.1)], 0.1)
    f = geo.remember(lambda *a: calls.append(a) or ok, keep=lambda r: not r.approximate)
    assert f((46.0, 2.0), (46.1, 2.1)) is ok and f((46.0, 2.0), (46.1, 2.1)) is ok and len(calls) == 1
    bad = geo.Route(10, 10, [], 0.1, approximate=True)   # service en panne : redemandé la fois suivante
    g = geo.remember(lambda *a: calls.append(a) or bad, keep=lambda r: not r.approximate)
    g(1), g(1)
    assert len(calls) == 3


def test_la_fiche_d_une_borne_cite_d_abord_ton_avis():
    """Les applis montrent deux raisons : « en panne » dit sur place passe avant « état temps réel à jour »."""
    from chargeplan import reliability
    now = datetime(2026, 12, 22, 8, 0, tzinfo=timezone.utc)
    dyn = [{"etat": "en_service", "occupation": o, "horodatage": "2026-12-22T07:50:00+00:00", "pdc_dc": 1}
           for o in ("libre", "occupe")]
    st = {"static_updated": "2026-11-01"}
    r = reliability.score_station(st, dyn, [{"ts": "2026-12-22T07:55:00+00:00", "status": "ko"}], now=now, want_dc=True, price_known=True)
    assert r.label == "à éviter" and "en panne" in r.reasons[0]
    r = reliability.score_station(st, dyn, [], now=now, want_dc=True, price_known=True)
    assert r.reasons[:2] == ["état temps réel à jour", "1 point rapide sur 2 libre au dernier relevé"]
    assert reliability._points(0, 1, "lents", "libre", "libres") == "aucun point lent libre"
    assert reliability._points(3, 4, None, "libre", "libres") == "3 points sur 4 libres"


def test_ma_borne_saute_celle_que_tu_as_dite_en_panne(svc):  # noqa: F811
    """L'accueil montre la favorite suivante, pas celle déclarée en panne sur place (22/12/2026)."""
    from chargeplan import api_v1, favorites
    con = svc.con
    for sid, lon in (("FRFAV1", 1.700), ("FRFAV2", 1.705)):
        con.execute("INSERT INTO station(id_station, name, operator, lat, lon, has_t2, has_dc, has_ccs, max_kw, "
                    "max_ac_kw, max_dc_kw, n_pdc) VALUES(?, ?, 'X', 46.611, ?, 1, 1, 1, 24, 22, 24, 1)", (sid, sid, lon))
        con.execute("INSERT INTO pdc(id_pdc, id_station, power_kw, ac, dc, t2, ccs) VALUES(?, ?, 24, 0, 1, 0, 1)",
                    (sid + "1", sid))
    con.commit()
    favorites.set_rank(con, "FRFAV1", 1)
    favorites.set_rank(con, "FRFAV2", 2)
    assert api_v1._favorite(favorites.items(svc, 46.611, 1.700)).id_station == "FRFAV1"
    ts = datetime.now(timezone.utc).isoformat()
    con.execute("INSERT INTO checkin(id_station, ts, status) VALUES('FRFAV1', ?, 'ko')", (ts,))
    con.commit()
    assert api_v1._favorite(favorites.items(svc, 46.611, 1.700)).id_station == "FRFAV2"
    con.execute("INSERT INTO checkin(id_station, ts, status) VALUES('FRFAV2', ?, 'absent')", (ts,))
    con.commit()
    assert api_v1._favorite(favorites.items(svc, 46.611, 1.700)) is None


# ---------------------------------------------------------------- un an d'avance, et la copie dans le calendrier

def _ics(*events: str) -> str:
    return "BEGIN:VCALENDAR\nVERSION:2.0\n" + "\n".join(f"BEGIN:VEVENT\n{e}\nEND:VEVENT" for e in events) + "\nEND:VCALENDAR"


def _calendar(svc, monkeypatch, *events):  # noqa: F811
    from chargeplan import agenda
    svc.cfg["agenda"].update(ical_url="https://exemple.test/a.ics", dedicated=True)
    monkeypatch.setattr(agenda, "_fetch", lambda url, max_age_s=300: _ics(*events))
    svc.invalidate_trips()


def _local(d: datetime) -> str:
    return "TZID=Europe/Paris:" + d.strftime("%Y%m%dT%H%M%S")


def test_des_vacances_se_notent_des_mois_a_l_avance(svc, client):  # noqa: F811
    svc.temp_fn = lambda *a: None   # comme Open-Meteo au-delà de 15 jours
    body = {"where": "Les Granges", "lat": 46.054, "lon": 2.12, "time": "09:00"}
    assert client.post("/api/v1/planned", json={**body, "day": _day(300)}).status_code == 200
    t = client.get("/api/v1/trips").json()["trips"]
    assert len(t) == 1 and "normale de saison" in t[0]["headline"]
    # la question de la semaine reste posée : elle porte sur les jours qui viennent
    assert weekly.week_view(svc)["status"] == {}
    client.post("/api/v1/planned", json={**body, "day": _day(3)})
    assert weekly.week_view(svc)["status"]["status"] == "answered"


def test_un_evenement_qui_se_repete_ne_remplit_pas_l_annee(svc, client, monkeypatch):  # noqa: F811
    start = (datetime.now(P) + timedelta(days=2)).replace(hour=9, minute=0, second=0, microsecond=0)
    far = start + timedelta(days=200)
    _calendar(svc, monkeypatch,
              f"UID:r1\nDTSTART;{_local(start)}\nDTEND;{_local(start + timedelta(hours=1))}\nRRULE:FREQ=WEEKLY\nSUMMARY:Valmont\nLOCATION:Valmont",
              f"UID:r2\nDTSTART;{_local(far)}\nDTEND;{_local(far + timedelta(hours=1))}\nSUMMARY:Les Granges\nLOCATION:Les Granges",
              f"UID:r3\nDTSTART;{_local(far)}\nDTEND;{_local(far + timedelta(hours=1))}\nRRULE:FREQ=WEEKLY\nSUMMARY:Chalet\nLOCATION:Chalet")
    titles = [t["title"] for t in client.get("/api/v1/trips").json()["trips"]]
    assert titles.count("Valmont") == 7 and titles.count("Les Granges") == 1 and titles.count("Chalet") == 1


def test_un_trajet_copie_dans_le_calendrier_ne_compte_qu_une_fois(svc, client, monkeypatch):  # noqa: F811
    r = client.post("/api/v1/planned", json={"where": "Chalet", "address": "Rue X, Les Granges", "lat": 46.054, "lon": 2.12,
                                             "day": _day(6), "time": "08:00", "round_trip": True}).json()
    # déplacé de deux jours dans l'agenda : c'est lui qui fait foi, au lieu choisi dans l'appli
    moved = datetime.fromisoformat(r["depart_ts"]) + timedelta(days=2)
    ev = (f"UID:c1\nDTSTART;{_local(moved)}\nDTEND;{_local(moved + timedelta(hours=1))}\nSUMMARY:Chalet\n"
          f"LOCATION:Rue X\\, Les Granges\nDESCRIPTION:Trajet ajouté depuis Électron libre (n° {r['id']})\\, aller-retour")
    _calendar(svc, monkeypatch, ev)
    trips = svc.upcoming_trip_list(24 * 20)
    assert len(trips) == 1
    t = trips[0]
    assert t["source"] == "agenda" and t["round_trip"] and not t["arrive_by"] and t["where"] == "46.054,2.12"
    assert datetime.fromisoformat(t["depart"]) == moved and not t["needs_place"] and t["address"] == "Rue X, Les Granges"
    # l'événement retiré, le trajet noté revient ; un numéro effacé ne ressert jamais
    _calendar(svc, monkeypatch)
    assert [x["source"] for x in svc.upcoming_trip_list(24 * 20)] == ["semaine"]
    client.delete(f"/api/v1/planned/{r['id']}")
    again = client.post("/api/v1/planned", json={"where": "Chalet", "lat": 46.054, "lon": 2.12, "day": _day(6)}).json()
    assert again["id"] > r["id"]


def test_un_rendez_vous_ordinaire_donne_l_heure_d_arrivee(svc, monkeypatch):  # noqa: F811
    start = (datetime.now(P) + timedelta(days=5)).replace(hour=14, minute=0, second=0, microsecond=0)
    _calendar(svc, monkeypatch, f"UID:m1\nDTSTART;{_local(start)}\nDTEND;{_local(start + timedelta(hours=1))}\nSUMMARY:Valmont\nLOCATION:Valmont")
    assert svc.upcoming_trip_list(24 * 20)[0]["arrive_by"]


def test_une_invitation_ne_masque_pas_un_trajet_note(svc, client, monkeypatch):  # noqa: F811
    r = client.post("/api/v1/planned", json={"where": "Chalet", "lat": 46.054, "lon": 2.12, "day": _day(6), "time": "08:00"}).json()
    far = datetime.fromisoformat(r["depart_ts"]) + timedelta(days=9)
    _calendar(svc, monkeypatch, f"UID:x1\nDTSTART;{_local(far)}\nDTEND;{_local(far + timedelta(hours=1))}\nSUMMARY:Valmont\nLOCATION:Valmont\n"
              f"ATTENDEE:mailto:toi@exemple.test\nDESCRIPTION:Trajet ajouté depuis Électron libre (n° {r['id']})\\, aller-retour")
    svc.cfg["agenda"]["dedicated"] = False
    trips = {t["title"]: t for t in svc.upcoming_trip_list(24 * 20)}
    assert set(trips) == {"Chalet", "Valmont"}
    assert trips["Valmont"]["invited"] and trips["Valmont"]["arrive_by"] and not trips["Valmont"]["round_trip"]


@pytest.mark.parametrize("title,invited,titles", [
    ("Chalet", True, ["Chalet", "Chalet"]),     # invitation au même nom : les deux restent, le trajet noté est rappelé
    ("a", True, ["Chalet", "a"]),
    ("a", False, ["Chalet", "a"]),              # un titre d'une lettre n'est pas « le même trajet »
    ("Week-end au chalet", False, ["Week-end au chalet"]),   # ton événement : compté une fois, et rappelé
])
def test_un_evenement_proche_ne_fait_jamais_perdre_le_rappel(svc, client, monkeypatch, title, invited, titles):  # noqa: F811
    r = client.post("/api/v1/planned", json={"where": "Chalet", "lat": 46.054, "lon": 2.12, "day": _day(6), "time": "08:00"}).json()
    near = datetime.fromisoformat(r["depart_ts"]) + timedelta(hours=1)
    _calendar(svc, monkeypatch, f"UID:x1\nDTSTART;{_local(near)}\nDTEND;{_local(near + timedelta(hours=1))}\nSUMMARY:{title}\nLOCATION:Valmont"
              + ("\nATTENDEE:mailto:toi@exemple.test" if invited else ""))
    svc.cfg["agenda"]["dedicated"] = False
    trips = svc.upcoming_trip_list(24 * 20)
    assert sorted(t["title"] for t in trips) == titles
    assert [t["reminded"] for t in trips].count(True) == 1
    assert not any(t["reminded"] for t in trips if t.get("invited"))


def test_nom_du_calendrier_relie(svc):  # noqa: F811
    """L'iPhone retrouve le calendrier du serveur par son nom : il vient du flux, déjà lu, sans nouvel appel."""
    from chargeplan import agenda, api_v1
    url = "https://exemple.test/nom.ics"
    assert api_v1.trips(svc).calendar_name is None
    svc.cfg["agenda"].update(ical_url=url, dedicated=True)
    flux = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n{}END:VCALENDAR\r\n"
    for ligne, attendu in (("X-WR-CALNAME:Charge Voiture\r\n", "Charge Voiture"),
                           ("X-WR-CALNAME:Voiture\\, trajets lon\r\n gs\r\n", "Voiture, trajets longs"),
                           ("X-WR-CALNAME:\r\n", None), ("", None)):
        agenda._CACHE[url] = (_time.time(), flux.format(ligne))
        assert agenda.calendar_name(url) == attendu
    agenda._CACHE[url] = (_time.time(), flux.format("X-WR-CALNAME:Charge Voiture\r\n"))
    svc.invalidate_trips()
    t = api_v1.trips(svc)
    assert t.calendar_connected and t.calendar_name == "Charge Voiture"
    del agenda._CACHE[url]
