"""« 2 libres sur 2 » alors qu'une voiture charge sur la seule prise qui marche (retour du 28/12/2026).

Deux causes : une prise signalée en panne redevenait libre dès que l'opérateur redatait son état, et l'état montré à
l'ouverture de l'appli pouvait avoir presque une heure. Bornes, dates et lieux inventés."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from chargeplan import chargers, db, favorites, jobs, observatory
from chargeplan.api import create_app
from chargeplan.vehicle import VehicleState, store_state

from .test_bornes_et_alertes import NOW, _groups, _station
from .test_v2 import svc  # noqa: F401

DC = (True, 24)


def _signale(con, pid, status="ko", jours=20, now=NOW, source="moi"):
    con.execute("INSERT INTO checkin(id_station, ts, status, source, id_pdc) VALUES(?,?,?,?,?)",
                (pid[:-1], (now - timedelta(days=jours)).isoformat(timespec="seconds"), status, source, pid))
    con.commit()


def _etat(con, pid, occupation, depuis_min, now, etat="en_service"):
    con.execute("UPDATE dyn SET etat=?, occupation=?, horodatage=?, fetched_at=? WHERE id_pdc=?",
                (etat, occupation, (now - timedelta(minutes=depuis_min)).isoformat(timespec="seconds"), now.isoformat(), pid))
    con.commit()


@pytest.fixture
def paire(svc):  # noqa: F811
    """Deux bornes de 24 kW : la première marche, la seconde a été signalée en panne il y a 20 jours ; l'opérateur la dit
    en service et libre, avec un état daté d'hier."""
    _station(svc.con, "FRPAIRE", [(1, 24, "en_service", "libre", 0.1), (1, 24, "en_service", "libre", 1)])
    _signale(svc.con, "FRPAIRE1")
    return svc


# ---------------------------------------------------------------- une prise signalée en panne le reste
def test_une_prise_signalee_en_panne_n_est_pas_libre_parce_que_l_operateur_le_dit(paire):
    g = _groups(paire.con, "FRPAIRE")[DC]
    assert (g["free"], g["down"], g["label"]) == (1, 1, "1 libre sur 2")
    assert g["note"] == "une signalée en panne le 23/12"


def test_quand_l_autre_est_prise_il_ne_reste_rien(paire):
    _etat(paire.con, "FRPAIRE0", "occupe", 40, NOW)
    g = _groups(paire.con, "FRPAIRE")[DC]
    assert (g["state"], g["free"], g["label"]) == ("occupe", 0, "occupée")
    assert chargers.free_now(paire.con, "FRPAIRE", True, 20, NOW) is False


def test_la_fiche_et_les_raisons_ne_la_comptent_pas(paire):
    row = dict(paire.con.execute("SELECT * FROM station WHERE id_station='FRPAIRE'").fetchone())
    e = chargers.evaluate_station(paire.con, row, paire.profile, paire.rules, chargers.ChargeRequest(40, 80, NOW, "dc"), NOW)
    assert e["realtime"]["free"] == 1
    raisons = e["reliability"]["reasons"]
    assert "1 point rapide sur 2 libre au dernier relevé" in raisons
    assert "1 point rapide sur 2 ne démarre pas, signalé le 23/12" in raisons
    assert e["reliability"]["usable"]


def test_toutes_ses_prises_signalees_la_borne_est_a_eviter(paire):
    _signale(paire.con, "FRPAIRE0", jours=5)
    row = dict(paire.con.execute("SELECT * FROM station WHERE id_station='FRPAIRE'").fetchone())
    e = chargers.evaluate_station(paire.con, row, paire.profile, paire.rules, chargers.ChargeRequest(40, 80, NOW, "dc"), NOW)
    assert not e["reliability"]["usable"]


def test_l_affluence_ne_compte_pas_une_prise_en_panne_comme_libre(paire):
    _etat(paire.con, "FRPAIRE0", "occupe", 40, NOW)
    observatory.note_busy(paire.con, ["FRPAIRE"], NOW)
    assert tuple(paire.con.execute("SELECT seen, free FROM station_busy").fetchone()) == (1, 0)


def test_l_affluence_d_avant_le_signalement_ne_se_dit_plus(paire):
    """Ces passages-là comptaient la prise en panne comme libre : « presque toujours libre » serait faux."""
    paire.con.executemany("INSERT INTO station_busy(id_station, slot, seen, free, last_hour) VALUES('FRPAIRE',?,5,5,'')", [(h,) for h in range(48)])
    assert observatory.busy(paire.con, "FRPAIRE", NOW) is None
    paire.con.execute("DELETE FROM checkin")
    assert observatory.busy(paire.con, "FRPAIRE", NOW)["free_share"] == 1


# ---------------------------------------------------------------- jusqu'à preuve du contraire
def test_une_vraie_charge_vue_dessus_leve_le_signalement(paire):
    _etat(paire.con, "FRPAIRE1", "occupe", 25, NOW)
    assert observatory.lift_reports(paire.con, NOW) == 1
    assert _groups(paire.con, "FRPAIRE")[DC]["busy"] == 1
    plus_tard = NOW + timedelta(hours=2)
    _etat(paire.con, "FRPAIRE1", "libre", 5, plus_tard)
    assert _groups(paire.con, "FRPAIRE", plus_tard)[DC]["label"] == "2 libres sur 2"
    assert observatory.lift_reports(paire.con, plus_tard) == 0


def test_un_essai_rate_de_quelques_minutes_ne_le_leve_pas(paire):
    _etat(paire.con, "FRPAIRE1", "occupe", 4, NOW)
    assert observatory.lift_reports(paire.con, NOW) == 0
    _etat(paire.con, "FRPAIRE1", "libre", 1, NOW)
    assert _groups(paire.con, "FRPAIRE")[DC]["free"] == 1


def test_une_occupation_d_avant_le_signalement_ne_prouve_rien(paire):
    _etat(paire.con, "FRPAIRE1", "occupe", 60 * 24 * 21, NOW)
    assert observatory.lift_reports(paire.con, NOW) == 0


def test_une_reparation_annoncee_par_l_operateur_le_leve(paire):
    paire.con.execute("INSERT INTO pdc_event(id_pdc, at, etat) VALUES('FRPAIRE1', ?, 'en_service')",
                      ((NOW - timedelta(days=2)).isoformat(timespec="seconds"),))
    assert observatory.lift_reports(paire.con, NOW) == 1
    assert _groups(paire.con, "FRPAIRE")[DC]["free"] == 2


def test_un_nouveau_signalement_apres_une_charge_compte_a_nouveau(paire):
    _etat(paire.con, "FRPAIRE1", "occupe", 60 * 24, NOW)
    assert observatory.lift_reports(paire.con, NOW) == 1
    _signale(paire.con, "FRPAIRE1", jours=0)
    _etat(paire.con, "FRPAIRE1", "libre", 0, NOW)
    assert _groups(paire.con, "FRPAIRE")[DC]["free"] == 1


def test_l_import_leve_les_signalements_de_lui_meme(paire):
    now = datetime.now(timezone.utc)
    _signale(paire.con, "FRPAIRE1", now=now)
    _etat(paire.con, "FRPAIRE1", "occupe", 25, now)
    paire._after_chargers({"dynamique": {"pdc": 2}})
    _etat(paire.con, "FRPAIRE1", "libre", 0, now)
    assert _groups(paire.con, "FRPAIRE", now)[DC]["free"] == 2


# ---------------------------------------------------------------- un état du moment à l'ouverture
@pytest.fixture
def vieux(svc):  # noqa: F811
    """Une borne libre, d'après un fichier national importé il y a 47 minutes."""
    now = datetime.now(timezone.utc)
    _station(svc.con, "FRCOIN", [(1, 24, "en_service", "libre", 0.1)], now=now - timedelta(minutes=47))
    db.set_meta(svc.con, "dyn:last_import", (now - timedelta(minutes=47)).isoformat())
    db.set_meta(svc.con, "dyn:newest", (now - timedelta(minutes=47)).isoformat())
    svc.con.commit()
    svc.appels = []
    return svc


def _telechargement(svc, monkeypatch, duree=0.0, erreur=None):  # noqa: F811
    async def refresh(kinds=()):
        svc.appels.append(kinds)
        await asyncio.sleep(duree)
        if erreur:
            raise erreur
        now = datetime.now(timezone.utc)
        _etat(svc.con, "FRCOIN0", "occupe", 30, now)
        db.set_meta(svc.con, "dyn:last_import", now.isoformat())
        db.set_meta(svc.con, "dyn:newest", now.isoformat())
        return {}
    monkeypatch.setattr(svc, "refresh_chargers_async", refresh)


def _autour(svc, route):  # noqa: F811
    r = TestClient(create_app(svc, with_jobs=False)).get(route, params={"lat": 46.611, "lon": 1.700, "radius_km": 5})
    assert r.status_code == 200, r.text
    s = next(x for x in r.json() if x["id_station"] == "FRCOIN")
    return (s.get("plugs") or s.get("groups"))[0]["state"]


@pytest.mark.parametrize("route", ["/api/v1/chargers/near", "/api/chargers/near"])
def test_ouvrir_les_bornes_relit_un_etat_de_plus_de_cinq_minutes(vieux, monkeypatch, route):
    _telechargement(vieux, monkeypatch)
    assert _autour(vieux, route) == "occupe"
    assert _autour(vieux, route) == "occupe" and vieux.appels == [("dynamique",)]   # tout frais : pas deux fois


def test_un_telechargement_lent_ne_bloque_pas_l_ecran(vieux, monkeypatch):
    monkeypatch.setattr(favorites, "FRESH_WAIT_S", 0.05)
    _telechargement(vieux, monkeypatch, duree=5)
    assert _autour(vieux, "/api/v1/chargers/near") == "libre"


def test_la_base_nationale_en_panne_laisse_l_etat_d_avant(vieux, monkeypatch):
    _telechargement(vieux, monkeypatch, erreur=OSError("injoignable"))
    assert _autour(vieux, "/api/v1/chargers/near") == "libre"
    assert _autour(vieux, "/api/v1/chargers/near") == "libre" and len(vieux.appels) == 1   # pas un essai par écran


def test_deux_ecrans_ouverts_ensemble_un_seul_telechargement(vieux, monkeypatch):
    _telechargement(vieux, monkeypatch, duree=0.05)

    async def trois():   # la liste, et l'état des favorites, que l'appli web demande au même moment
        await asyncio.gather(favorites.freshen(vieux), favorites.freshen(vieux),
                             favorites.refresh_if_stale_async(vieux, always=True))
    asyncio.run(trois())
    assert len(vieux.appels) == 1


# ---------------------------------------------------------------- le bouton « Vérifier maintenant »
def _vieillit(svc, minutes):  # noqa: F811
    t = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
    db.set_meta(svc.con, "dyn:last_import", t)
    db.set_meta(svc.con, "dyn:newest", t)


@pytest.mark.parametrize("methode, route", [("post", "/api/v1/chargers/refresh"), ("get", "/api/v1/favorites/live")])
def test_verifier_maintenant_relit_un_etat_de_deux_minutes(vieux, monkeypatch, methode, route):
    _telechargement(vieux, monkeypatch)
    favorites.set_rank(vieux.con, "FRCOIN", 1)
    _vieillit(vieux, 2)
    assert _autour(vieux, "/api/v1/chargers/near") == "libre" and not vieux.appels   # ouvrir la liste s'en contente
    r = getattr(TestClient(create_app(vieux, with_jobs=False)), methode)(route)
    assert r.status_code == 200, r.text
    assert vieux.appels == [("dynamique",)] and r.json()["age_min"] < 1
    assert _autour(vieux, "/api/v1/chargers/near") == "occupe"


def test_verifier_sans_borne_favorite(vieux, monkeypatch):
    _telechargement(vieux, monkeypatch)
    r = TestClient(create_app(vieux, with_jobs=False)).post("/api/v1/chargers/refresh")
    assert r.status_code == 200 and r.json()["refreshed"] is True and len(vieux.appels) == 1


def test_insister_ne_retelecharge_pas_dans_la_minute(vieux, monkeypatch):
    _telechargement(vieux, monkeypatch)
    c = TestClient(create_app(vieux, with_jobs=False))
    assert [c.post("/api/v1/chargers/refresh").json()["refreshed"] for _ in range(3)] == [True, False, False]
    assert len(vieux.appels) == 1


def test_verifier_quand_la_base_nationale_est_en_panne_le_dit(vieux, monkeypatch):
    _telechargement(vieux, monkeypatch, erreur=OSError("injoignable"))
    r = TestClient(create_app(vieux, with_jobs=False)).post("/api/v1/chargers/refresh")
    assert r.status_code == 503
    assert r.json()["detail"] == "La base nationale des bornes ne répond pas : l'état affiché date d'il y a 47 min."


def test_verifier_quand_elle_traine_le_dit_aussi(vieux, monkeypatch):
    monkeypatch.setattr(favorites, "ASKED_WAIT_S", 0.05)
    _telechargement(vieux, monkeypatch, duree=5)
    r = TestClient(create_app(vieux, with_jobs=False)).post("/api/v1/chargers/refresh")
    assert r.status_code == 503 and "47 min" in r.json()["detail"]


# ---------------------------------------------------------------- et en route
def _roule(svc, now):  # noqa: F811
    for minutes, soc, km in ((9, 61, 1000), (2, 59, 1008)):
        t = (now - timedelta(minutes=minutes)).isoformat(timespec="seconds")
        store_state(svc.con, VehicleState(ts=t, soc=soc, plug=0, charge_state=0.0, mileage_km=km, lat=46.6, lon=1.7))


def test_en_route_l_etat_des_bornes_se_relit_tous_les_quarts_d_heure(svc):  # noqa: F811
    now = datetime.now(timezone.utc)
    assert jobs.dynamic_minutes([svc], now) == 60
    _roule(svc, now)
    assert jobs.dynamic_minutes([svc], now) == 15


def test_le_depart_n_attend_pas_la_fin_de_l_heure(svc):  # noqa: F811
    now = datetime.now(timezone.utc)
    assert jobs.dynamic_due([svc], None, now)
    assert not jobs.dynamic_due([svc], now - timedelta(minutes=20), now)
    _roule(svc, now)
    assert jobs.dynamic_due([svc], now - timedelta(minutes=20), now)
    assert not jobs.dynamic_due([svc], now - timedelta(minutes=10), now)
