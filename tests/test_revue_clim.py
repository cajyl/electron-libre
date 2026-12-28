"""Revue du 23/12/2026 : la clim avant un départ. Un départ, un lancement ; jamais pour un trajet déplacé, supprimé ou déjà
commencé ; une panne d'un instant se réessaie ; et rien de Renault (compte, numéro de série) ne part dans un message."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlsplit
from zoneinfo import ZoneInfo

import aiohttp
import pytest
from fastapi.testclient import TestClient

from chargeplan import agenda, comfort, db, notify, programs, push, weekly
from chargeplan.api import create_app
from chargeplan.geo import Route
from chargeplan.vehicle import VehicleState, store_state

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)
from .test_v3 import car  # noqa: F401

P = ZoneInfo("Europe/Paris")
MATIN = datetime(2027, 1, 14, 6, 0, tzinfo=P)
CLE = "cle-inventee-pour-cet-essai-seulement"
SECRET = "https://renault.exemple/accounts/COMPTE-INVENTE/cars/VF1INVENTE/actions/hvac-start?country=FR"


def ics(start, uid="u1"):
    f = lambda d: d.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")  # noqa: E731
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\nBEGIN:VEVENT\r\nUID:%s\r\nDTSTART:%s\r\nDTEND:%s\r\nSUMMARY:Valmont\r\n"
            "LOCATION:Valmont\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n" % (uid, f(start), f(start + timedelta(hours=1))))


def releve(svc, t, soc=80.0, plug=0, lat=46.0400, lon=2.0880, **k):  # noqa: F811
    ts = t.astimezone(timezone.utc).isoformat(timespec="seconds")
    store_state(svc.con, VehicleState(ts=ts, data_ts=ts, soc=soc, plug=plug, charge_state=0.4, lat=lat, lon=lon, **k))


def prevus(svc):  # noqa: F811
    return [a for a in comfort.upcoming(svc) if a["status"] == "pending"]


def tourne(svc, debut, fin):  # noqa: F811
    t = debut
    while t <= fin:
        asyncio.run(comfort.run_due(svc, t.astimezone(timezone.utc)))
        t += timedelta(minutes=1)


@pytest.fixture
def cal(svc, monkeypatch):  # noqa: F811
    box = {"t": None}
    svc.cfg["agenda"].update(ical_url="http://agenda.test/x.ics", dedicated=True)

    def flux(url, max_age_s=300):
        if box["t"] is None:
            raise OSError("injoignable")
        return box["t"]
    monkeypatch.setattr(agenda, "_fetch", flux)
    db.set_meta(svc.con, "comfort:auto", "1")
    releve(svc, MATIN)
    return box


# ---- 3.1 : un trajet déplacé, supprimé ou recalculé
def test_un_evenement_deplace_ne_lance_qu_une_clim(svc, car, cal):  # noqa: F811
    cal["t"] = ics(MATIN.replace(hour=10))
    comfort.plan_comfort(svc, MATIN)
    ancien = prevus(svc)[0]["key"]
    cal["t"] = ics(MATIN.replace(hour=16))
    comfort.plan_comfort(svc, MATIN + timedelta(minutes=5))
    assert len(prevus(svc)) == 1 and not notify.pending(svc.con, ancien)
    tourne(svc, MATIN.replace(hour=8), MATIN.replace(hour=16))
    assert car.hvac == [21]


def test_un_evenement_supprime_ne_lance_rien(svc, car, cal):  # noqa: F811
    cal["t"] = ics(MATIN.replace(hour=10))
    comfort.plan_comfort(svc, MATIN)
    cal["t"] = ics(MATIN + timedelta(days=30))
    comfort.plan_comfort(svc, MATIN + timedelta(minutes=5))
    assert prevus(svc) == [] and notify.pending(svc.con, "hvac:") == []


def test_un_agenda_injoignable_n_annule_rien(svc, car, cal):  # noqa: F811
    cal["t"] = ics(MATIN.replace(hour=10))
    comfort.plan_comfort(svc, MATIN)
    cal["t"] = None
    comfort.plan_comfort(svc, MATIN + timedelta(minutes=5))
    assert len(prevus(svc)) == 1


def test_supprime_dans_la_minute_du_lancement(svc, car, cal):  # noqa: F811
    """Le plan n'est refait que toutes les 5 min : au moment de lancer, on revérifie que le départ existe."""
    cal["t"] = ics(MATIN.replace(hour=10))
    comfort.plan_comfort(svc, MATIN)
    due = datetime.fromisoformat(prevus(svc)[0]["due_ts"])
    cal["t"] = ics(MATIN + timedelta(days=30))
    assert asyncio.run(comfort.run_due(svc, due)) == [] and car.hvac == []


def test_une_route_recalculee_ne_lance_pas_deux_fois(svc, car, cal):  # noqa: F811
    cal["t"] = ics(MATIN.replace(hour=10))
    comfort.plan_comfort(svc, MATIN)
    svc.route_fn = lambda o, d: Route(118.0, 84.0, [o, d], 0.8, approximate=True)   # itinéraire injoignable : estimé
    comfort.plan_comfort(svc, MATIN + timedelta(minutes=5))
    assert len(prevus(svc)) == 1
    tourne(svc, MATIN.replace(hour=7), MATIN.replace(hour=10))
    assert car.hvac == [21]


def test_pas_cette_fois_survit_a_une_route_recalculee(svc, car, cal):  # noqa: F811
    cal["t"] = ics(MATIN.replace(hour=10))
    comfort.plan_comfort(svc, MATIN)
    comfort.skip(svc, prevus(svc)[0]["key"])
    svc.route_fn = lambda o, d: Route(118.0, 84.0, [o, d], 0.8, approximate=True)
    comfort.plan_comfort(svc, MATIN + timedelta(minutes=5))
    assert prevus(svc) == []


def test_un_temps_devenu_doux_annule_le_lancement(svc, car, cal):  # noqa: F811
    cal["t"] = ics(MATIN.replace(hour=10))
    comfort.plan_comfort(svc, MATIN)
    svc.temp_fn = lambda *_: 15.0
    comfort.plan_comfort(svc, MATIN + timedelta(minutes=5))
    assert prevus(svc) == []


def test_un_trajet_note_retire_dans_l_appli(svc, car):  # noqa: F811
    now = datetime.now(P)
    db.set_meta(svc.con, "comfort:auto", "1")
    releve(svc, now)
    d = now + timedelta(hours=5)
    t = weekly.add_trip(svc, "Valmont", d.date().isoformat(), at=f"{d:%H:%M}", lat=46.09, lon=2.23)
    comfort.plan_comfort(svc, now)
    assert len(prevus(svc)) == 1
    svc.con.execute("DELETE FROM planned_trip WHERE id=?", (t["id"],))
    comfort.plan_comfort(svc, now)
    assert prevus(svc) == []


# ---- 3.3 : deux chemins vers la même commande
class Lente:
    """Une voiture dont Renault met du temps à répondre."""
    supports_hvac = True

    def __init__(self):
        self.hvac = []

    async def hvac_start(self, temperature=21.0):
        self.hvac.append(temperature)
        await asyncio.sleep(0.02)


def test_le_bouton_et_la_tache_en_meme_temps(svc):  # noqa: F811
    c = Lente()
    svc.provider = lambda: c
    now = datetime.now(P)
    comfort.add_departure(svc, now + timedelta(minutes=20))
    key = prevus(svc)[0]["key"]

    async def deux():
        await asyncio.gather(comfort.run_due(svc, now.astimezone(timezone.utc)), comfort.start_now(svc, key),
                             comfort.run_due(svc, now.astimezone(timezone.utc)))
    asyncio.run(deux())
    assert c.hvac == [21]


def test_je_pars_a_prend_la_place_du_trajet(svc, car, cal):  # noqa: F811
    cal["t"] = ics(MATIN.replace(hour=10))
    comfort.plan_comfort(svc, MATIN)
    depart = datetime.fromisoformat(prevus(svc)[0]["payload"]["depart"])
    svc.con.execute("INSERT INTO departure(depart_ts, title) VALUES(?, 'Départ')", ((depart + timedelta(minutes=10)).isoformat(),))
    comfort.plan_comfort(svc, MATIN)
    assert [a["key"][:8] for a in prevus(svc)] == ["hvac:dep"]


def test_lancee_a_la_main_juste_avant(svc, car, cal):  # noqa: F811
    now = datetime.now(P)
    comfort.add_departure(svc, now + timedelta(minutes=40))   # lancement prévu dans 20 min
    asyncio.run(comfort.start_now(svc))
    assert prevus(svc) == [] and car.hvac == [21]


# ---- 3.5, 3.6, 4.9 : Renault en panne, et ce qui part dans le message
class Capricieuse:
    supports_hvac = True

    def __init__(self, *erreurs):
        self.erreurs, self.essais, self.hvac = list(erreurs), 0, []

    async def hvac_start(self, temperature=21.0):
        self.essais += 1
        if self.erreurs:
            raise self.erreurs.pop(0)
        self.hvac.append(temperature)


def panne():
    info = aiohttp.RequestInfo(url=SECRET, method="POST", headers={}, real_url=SECRET)
    return aiohttp.ClientResponseError(info, (), status=503, message="Service Unavailable")


def test_une_panne_d_un_instant_se_reessaie(svc):  # noqa: F811
    c = Capricieuse(panne(), TimeoutError())
    svc.provider = lambda: c
    now = datetime.now(P)
    comfort.add_departure(svc, now + timedelta(minutes=20))
    tourne(svc, now, now + timedelta(minutes=5))
    assert c.essais == 3 and c.hvac == [21]
    assert not any("non lanc" in t for t, *_ in svc.sent)


def test_renault_en_panne_jusqu_au_depart_un_seul_message_sans_rien_du_compte(svc):  # noqa: F811
    c = Capricieuse(*[panne() for _ in range(60)])
    svc.provider = lambda: c
    now = datetime.now(P)
    comfort.add_departure(svc, now + timedelta(minutes=20))
    tourne(svc, now, now + timedelta(minutes=30))
    dits = [(t, m) for t, m, *_ in svc.sent if "lanc" in t]
    assert len(dits) == 1 and "Renault ne répond pas" in dits[0][1]
    assert 10 <= c.essais <= 16                       # il s'arrête 5 min avant le départ
    assert "INVENTE" not in json.dumps(svc.sent, default=str) and "http" not in dits[0][1]


def test_un_vrai_refus_ne_se_reessaie_pas(svc):  # noqa: F811
    from renault_api.kamereon.exceptions import InsufficientBatteryLevelException
    c = Capricieuse(InsufficientBatteryLevelException("err.func.1", "low"), *[panne()] * 9)
    svc.provider = lambda: c
    now = datetime.now(P)
    comfort.add_departure(svc, now + timedelta(minutes=20))
    tourne(svc, now, now + timedelta(minutes=5))
    assert c.essais == 1 and any("batterie" in m.lower() for t, m, *_ in svc.sent if "non lanc" in t)


@pytest.mark.parametrize("methode, route, corps", [
    ("hvac_start", "/api/v1/climate/start", {}), ("hvac_stop", "/api/v1/climate/stop", None), ("horn", "/api/v1/vehicle/horn", None),
    ("lights", "/api/v1/vehicle/lights", None), ("set_limit", "/api/v1/charge/limit", {"pct": 80}),
    ("hvac_start", "/api/comfort/start", None), ("hvac_stop", "/api/comfort/stop", None)])
def test_les_reponses_de_l_api_ne_citent_pas_le_compte(svc, methode, route, corps):  # noqa: F811
    class Toute:
        supports_hvac = supports_limit = supports_horn = True

        async def _non(self, *a, **k):
            raise panne()
        hvac_start = hvac_stop = horn = lights = set_limit = _non
    svc.provider = lambda: Toute()
    r = TestClient(create_app(svc, with_jobs=False)).post(route, json=corps)
    assert r.status_code >= 400 and "INVENTE" not in r.text and "http" not in r.text


# ---- 3.11, 3.12 : trop tard, déjà parti
def trajet(svc, due, *points):  # noqa: F811
    """(minutes avant le lancement, %, km) : en route, la voiture envoie son %, son kilométrage n'avance qu'une fois garée."""
    for avant, soc, km in points:
        releve(svc, due - timedelta(minutes=avant), soc=soc, mileage_km=km)


def lancement(svc, cal, heure=10):  # noqa: F811
    cal["t"] = ics(MATIN.replace(hour=heure))
    comfort.plan_comfort(svc, MATIN)
    return datetime.fromisoformat(prevus(svc)[0]["due_ts"])


def test_deja_en_route_pas_de_clim(svc, car, cal):  # noqa: F811
    due = lancement(svc, cal)
    trajet(svc, due, (13, 80, 1000), (8, 78, 1000), (3, 76, 1000))
    tourne(svc, MATIN.replace(hour=8), MATIN.replace(hour=9))
    assert car.hvac == [] and not any("lancé" in t for t, *_ in svc.sent)


@pytest.mark.parametrize("points", [
    [(22, 80, 1000), (17, 78, 1000), (12, 77, 1002)],                  # rentrée d'une course 12 min avant
    [(12, 80, 1000), (7, 78, 1000), (2, 77, 1002)],                    # et 2 min avant
    [(22, 80, 1000), (17, 78, 1000), (12, 77, 1002), (7, 77, 1002)],   # garée, encore éveillée
    [(300, 80, 1000), (2, 79, 1000)],                                  # réveillée sur place, un point perdu dans la nuit
    [(22, 80, 1000), (17, 78, 1000), (12, 77, None), (7, 77, None)],   # garée, compteur refusé par Renault (quota) : on ne sait pas
    [(22, 80, 1000), (17, 78, None), (12, 77, 1002)],                  # compteur refusé en route, revenu une fois garée
])
def test_une_course_rentree_avant_le_lancement_n_enleve_pas_la_clim(svc, car, cal, points):  # noqa: F811
    """« Elle a bougé » n'arrive qu'au moment où elle se gare : rentrée dix minutes avant le lancement, elle perdait sa clim."""
    due = lancement(svc, cal)
    trajet(svc, due, *points)
    tourne(svc, MATIN.replace(hour=8), MATIN.replace(hour=9))
    assert car.hvac == [21]


def test_un_rendez_vous_decale_apres_le_lancement_ne_relance_pas(svc, car, cal):  # noqa: F811
    due = lancement(svc, cal).astimezone(P)
    tourne(svc, due, due + timedelta(minutes=2))
    assert car.hvac == [21]
    cal["t"] = ics(MATIN.replace(hour=10, minute=10))   # l'heure est dans l'identifiant de l'événement : la clé change
    comfort.plan_comfort(svc, due + timedelta(minutes=3))
    tourne(svc, due + timedelta(minutes=3), due + timedelta(minutes=30))
    assert car.hvac == [21]


def test_pas_cette_fois_tient_si_le_rendez_vous_glisse(svc, car, cal):  # noqa: F811
    due = lancement(svc, cal).astimezone(P)
    assert comfort.skip(svc, prevus(svc)[0]["key"])
    cal["t"] = ics(MATIN.replace(hour=10, minute=10))
    comfort.plan_comfort(svc, due - timedelta(minutes=5))
    tourne(svc, due - timedelta(minutes=5), due + timedelta(minutes=30))
    assert car.hvac == []


def test_un_rendez_vous_repousse_de_deux_heures_a_sa_clim(svc, car, cal):  # noqa: F811
    due = lancement(svc, cal).astimezone(P)
    tourne(svc, due, due + timedelta(minutes=2))
    cal["t"] = ics(MATIN.replace(hour=12))
    comfort.plan_comfort(svc, due + timedelta(minutes=3))
    tourne(svc, due + timedelta(minutes=3), due + timedelta(minutes=130))
    assert car.hvac == [21, 21]


def test_serveur_revenu_avant_le_depart_lance_quand_meme(svc, car, cal):  # noqa: F811
    cal["t"] = ics(MATIN.replace(hour=10))
    comfort.plan_comfort(svc, MATIN)
    p = prevus(svc)[0]
    svc.con.execute("UPDATE scheduled_action SET due_ts=? WHERE key=?",
                    ((datetime.fromisoformat(p["payload"]["depart"]) - timedelta(minutes=25)).astimezone(timezone.utc).isoformat(timespec="seconds"), p["key"]))
    asyncio.run(comfort.run_due(svc, (datetime.fromisoformat(p["payload"]["depart"]) - timedelta(minutes=3)).astimezone(timezone.utc)))
    assert car.hvac == [21]


def test_serveur_revenu_apres_le_depart_le_dit_sans_sonner(svc, car, cal):  # noqa: F811
    cal["t"] = ics(MATIN.replace(hour=10))
    comfort.plan_comfort(svc, MATIN)
    dep = datetime.fromisoformat(prevus(svc)[0]["payload"]["depart"])
    comfort.plan_comfort(svc, dep + timedelta(minutes=2))     # le tour « confort » passe avant celui des actions
    asyncio.run(comfort.run_due(svc, (dep + timedelta(minutes=2)).astimezone(timezone.utc)))
    dit = [(t, a) for t, m, a, k in svc.sent if "non lancé" in t]
    assert car.hvac == [] and len(dit) == 1 and dit[0][1][0] <= 2


def test_un_lancement_interrompu_par_un_redemarrage_reprend(svc, car):  # noqa: F811
    now = datetime.now(P)
    comfort.add_departure(svc, now + timedelta(minutes=20))
    svc.con.execute("UPDATE scheduled_action SET status='running'")
    comfort.recover(svc)
    assert len(prevus(svc)) == 1


# ---- 3.13 : mode auto coupé puis remis
def test_mode_auto_coupe_puis_remis(svc, car, cal):  # noqa: F811
    d = datetime.now(P) + timedelta(hours=6)
    cal["t"] = ics(d)
    comfort.plan_comfort(svc, datetime.now(P))
    assert len(prevus(svc)) == 1
    comfort.set_auto(svc, False)
    assert prevus(svc) == []
    comfort.set_auto(svc, True)
    assert len(prevus(svc)) == 1


# ---- 4.2 : les boutons d'un message
def test_les_boutons_du_message_agissent(svc, car, cal):  # noqa: F811
    svc.cfg["api"]["token"] = CLE
    d = datetime.now(P) + timedelta(hours=6)
    cal["t"] = ics(d)
    comfort.plan_comfort(svc, datetime.now(P))
    key = prevus(svc)[0]["key"]
    assert "+" in key        # l'heure du trajet, avec son décalage
    bouton = json.loads(notify.pending(svc.con, key)[0]["actions"])[0]
    app = TestClient(create_app(svc, with_jobs=False))
    for adresse in (urlsplit(bouton["url"])._replace(scheme="", netloc="").geturl(), push._path(bouton)):
        svc.con.execute("UPDATE scheduled_action SET status='pending' WHERE key=?", (key,))
        r = app.post(adresse, headers={"Authorization": f"Bearer {CLE}"})
        assert r.status_code == 200, r.text
        assert prevus(svc) == [], adresse
    assert dict(parse_qsl(urlsplit(push._path(bouton)).query))["key"] == key


@pytest.mark.parametrize("cle", ["", "h", "hvac:inconnu:20270114"])
def test_une_cle_inconnue_est_refusee_et_n_annule_rien(svc, car, cle):  # noqa: F811
    now = datetime.now(P)
    comfort.add_departure(svc, now + timedelta(hours=2))
    notify.schedule(svc.con, "sess1:deadline", now, "Débranche", "avant 8 h")
    app = TestClient(create_app(svc, with_jobs=False))
    assert app.post("/api/v1/climate/skip", json={"key": cle}).status_code == 404
    assert app.post("/api/comfort/skip", params={"key": cle}).status_code == 404
    assert app.post("/api/reminders/off", params={"key": cle}).status_code == 404
    assert len(prevus(svc)) == 1 and len(notify.pending(svc.con)) == 2


# ---- 3.18, 3.21 : l'heure du départ
def test_depart_dit_en_heure_universelle(svc, car):  # noqa: F811
    at = (datetime.now(timezone.utc) + timedelta(minutes=50))
    r = TestClient(create_app(svc, with_jobs=False)).post("/api/departure", params={"at": at.isoformat()})
    assert r.json()["planned"], r.json()


def test_la_nuit_du_changement_d_heure(svc, car):  # noqa: F811
    """3 h 10 le 28 mars 2027 : une heure n'existe pas cette nuit-là ; la clim part 20 min avant, pas 40 min après."""
    dep = datetime(2027, 3, 28, 3, 10, tzinfo=P)
    svc.con.execute("INSERT INTO departure(depart_ts, title) VALUES(?, 'Départ')", (dep.isoformat(),))
    comfort.plan_comfort(svc, datetime(2027, 3, 27, 22, 0, tzinfo=P))
    assert datetime.fromisoformat(prevus(svc)[0]["due_ts"]) == dep.astimezone(timezone.utc) - timedelta(minutes=20)


def test_un_programme_change_apres_un_pas_cette_fois_repart(svc, car):  # noqa: F811
    now = datetime.now(P)
    d = now + timedelta(hours=3)
    pid = programs.save(svc, {"time": f"{d:%H:%M}", "days": list(range(7)), "climate": True})
    comfort.plan_comfort(svc, now)
    comfort.skip(svc, prevus(svc)[0]["key"])
    d2 = now + timedelta(hours=4)
    programs.save(svc, {"time": f"{d2:%H:%M}"}, pid)
    comfort.plan_comfort(svc, now)
    assert len(prevus(svc)) == 1


def test_le_kilometrage_arrive_apres_la_batterie(svc, car, cal):  # noqa: F811
    """Contre-relecture de 3 h : le relevé qui dit « garée » porte la même heure de batterie que le précédent ; il était écarté."""
    due = lancement(svc, cal)
    trajet(svc, due, (20, 80, 1000), (15, 78, 1000), (11, 77, 1000))
    releve(svc, due - timedelta(minutes=8), soc=77, mileage_km=1008)
    svc.con.execute("UPDATE vehicle_state SET data_ts=(SELECT data_ts FROM vehicle_state WHERE soc=77 AND mileage_km=1000) WHERE mileage_km=1008")
    svc.con.commit()
    tourne(svc, MATIN.replace(hour=8), MATIN.replace(hour=9))
    assert car.hvac == [21]
