"""Revue d'usage du 16/12/2026, côté serveur : C3, C4, C6, C9, C11, C15, et le point 9 de la revue de sécurité."""

import asyncio
import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone

import pytest
import yaml

from chargeplan import cli, db, demo, doctor, insights, irve, jobs, notify
from chargeplan.profiles import load_profile
from chargeplan.session import end_priority
from chargeplan.vehicle import RenaultProvider, VehicleAuthError, VehicleNotLinked, VehicleState, pick_vehicle

from .conftest import ROOT, v2_csv
from .test_v2 import svc  # noqa: F401  (fixture réutilisée)

DOCKER = "docker compose exec chargeplan chargeplan renault-login"
SECRET_URL = "https://api-wired-prod-1.example/commerce/v1/accounts/ACC-SECRET/kamereon/vehicles/VF1SECRET99/x"


class _Renault(RenaultProvider):
    """Le fournisseur Renault, sans réseau : `fetch` fait ce que le test lui dit."""

    def __init__(self, path, fn):
        super().__init__(path)
        self.fn = fn

    async def fetch(self):
        return self.fn()


def _renault(svc, fn=lambda: None):  # noqa: F811
    svc.cfg["vehicle"]["provider"] = "renault"
    path = svc.cfg.data_dir / "renault.json"
    svc.provider = lambda: _Renault(path, fn)
    return path


def _link(path, **extra):
    path.write_text(json.dumps({"login_token": "x", "account_id": "a", "vin": "VF1XCB1SE000001",
                                "model_code": "XCB1SE", **extra}))


def _state(soc=64.0):
    return VehicleState(ts=datetime.now(timezone.utc).isoformat(timespec="seconds"), soc=soc, autonomy_km=202)


# ---------------------------------------------------------------- C4 : la santé des relevés

def test_sante_dans_les_cinq_etats(svc):  # noqa: F811
    assert svc.health() == {"vehicle": "ok", "text": None, "checked_min": None}   # saisie à la main
    errors = []
    path = _renault(svc, lambda: (_ for _ in ()).throw(errors[-1]))
    h = svc.health()
    assert h["vehicle"] == "login" and "chargeplan renault-login" in h["text"] and DOCKER in h["text"]

    _link(path)
    assert svc.health()["vehicle"] == "ok"
    errors.append(VehicleAuthError("jeton refusé"))
    with pytest.raises(VehicleAuthError):
        asyncio.run(svc.poll_vehicle())
    h = svc.health()
    assert h["vehicle"] == "auth" and "30 jours" in h["text"] and DOCKER in h["text"]

    errors.append(RuntimeError("quota exceeded"))
    with pytest.raises(RuntimeError):
        asyncio.run(svc.poll_vehicle())
    assert svc.health() == {"vehicle": "quota", "checked_min": None,
                            "text": "Renault limite les demandes : relevés ralentis pendant une heure."}

    errors.append(RuntimeError("Renault en panne " + SECRET_URL))
    with pytest.raises(RuntimeError):
        asyncio.run(svc.poll_vehicle())   # troisième échec d'affilée
    h = svc.health()
    assert h["vehicle"] == "down" and h["text"].startswith("Renault ne répond plus depuis ")
    assert "nouvel essai toutes les 60 min" in h["text"]   # le vrai rythme : ralenti par le quota d'avant
    down = [m for t, m, *_ in svc.sent if t == "La voiture ne répond plus"]
    assert down and "VF1SECRET99" not in down[0] and "ACC-SECRET" not in down[0]   # rien du compte vers ntfy

    svc.provider = lambda: _Renault(path, _state)   # Renault répond de nouveau : tout s'efface
    asyncio.run(svc.poll_vehicle())
    assert svc.health() == {"vehicle": "ok", "text": None, "checked_min": 0}
    assert db.get_meta(svc.con, "vehicle:failures") == "0"


def test_compte_pas_relie_n_est_pas_une_panne(svc):  # noqa: F811
    path = _renault(svc)
    real = RenaultProvider(path)
    svc.provider = lambda: real
    for _ in range(4):
        with pytest.raises(VehicleNotLinked) as e:
            asyncio.run(svc.poll_vehicle())
    assert DOCKER in str(e.value)
    assert db.get_meta(svc.con, "vehicle:failures") in (None, "0") and not svc.sent   # ni compte ni notification


def test_checked_min_heure_du_releve_pas_des_donnees(svc):  # noqa: F811
    path = _renault(svc)
    _link(path)
    old = (datetime.now(timezone.utc) - timedelta(minutes=95)).isoformat(timespec="seconds")
    db.set_meta(svc.con, "vehicle:last_ok", old)
    assert svc.health()["checked_min"] == 95


def test_accueil_porte_ce_qui_manque_au_reglage(svc):  # noqa: F811
    svc.set_soc(55)
    h = svc.home_summary()
    assert h["health"]["vehicle"] == "ok"
    assert h["notify"] == {"configured": False, "buttons": True}   # pas de sujet ntfy ; public_url réglé
    assert h["stations"] == svc.con.execute("SELECT COUNT(*) FROM station").fetchone()[0] > 0
    assert h["home_set"] is True and h["calendar_connected"] is False
    svc.cfg["notify"]["topic"] = "el-un-sujet-long-et-imprevisible"
    svc.cfg["agenda"]["ical_url"] = "https://exemple.invalid/basic.ics"
    svc.cfg["api"]["public_url"] = None
    svc.invalidate_trips()
    svc._upcoming_trip_list = lambda *a, **k: []   # pas d'appel à l'agenda dans ce test
    h = svc.home_summary()
    assert h["notify"] == {"configured": True, "buttons": False} and h["calendar_connected"] is True


def test_mot_du_jour_quand_la_voiture_n_est_pas_relevee(svc):  # noqa: F811
    svc.set_soc(55)
    _renault(svc)
    b = insights.brief(svc)
    assert b["title"] == "Voiture non relevée." and b["tone"] == "warn" and DOCKER in b["detail"]


# ---------------------------------------------------------------- C4 : la boucle des relevés

def test_releve_des_que_le_compte_est_relie(svc, caplog):  # noqa: F811
    caplog.set_level(logging.INFO, logger="chargeplan.jobs")
    path = _renault(svc)
    polls = []

    async def poll():
        polls.append(1)
        os.utime(path, (2000 + len(polls), 2000 + len(polls)))   # le relevé renouvelle le jeton : pas une reconnexion
        return _state()

    svc.poll_vehicle = poll
    w = jobs.VehicleWatch()
    assert asyncio.run(jobs.vehicle_tick(svc, w, now=1000)) == "attente"
    assert asyncio.run(jobs.vehicle_tick(svc, w, now=1030)) == "attente" and not polls
    assert sum(jobs.NOT_LINKED in r.getMessage() for r in caplog.records) == 1   # dit une fois, sans pile
    assert not any(r.exc_info for r in caplog.records)

    _link(path)                                                   # `renault-login` vient d'écrire le jeton
    assert asyncio.run(jobs.vehicle_tick(svc, w, now=1060)) == "relevé" and len(polls) == 1
    assert asyncio.run(jobs.vehicle_tick(svc, w, now=1090)) == "rien"   # rythme normal ensuite

    db.set_meta(svc.con, "vehicle:last_ok", (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat())
    os.utime(path, (5000, 5000))                                  # reconnexion après un jeton expiré
    assert asyncio.run(jobs.vehicle_tick(svc, w, now=1120)) == "relevé" and len(polls) == 2

    db.set_meta(svc.con, "vehicle:last_ok", datetime.now(timezone.utc).isoformat())
    os.utime(path, (6000, 6000))                                  # reconnexion qui vient de relever elle-même
    assert asyncio.run(jobs.vehicle_tick(svc, w, now=1150)) == "rien" and len(polls) == 2


def test_journal_des_taches_sans_adresses(svc, caplog):  # noqa: F811
    caplog.set_level(logging.INFO, logger="chargeplan.jobs")

    class Stop(BaseException):   # la boucle survit à toute erreur ordinaire, même sur son délai (23/12/2026)
        pass

    def stop():
        raise Stop

    def boom():
        raise RuntimeError("refusé " + SECRET_URL)

    def not_linked():
        raise VehicleNotLinked("pas relié")

    for fn in (boom, not_linked):
        with pytest.raises(Stop):
            asyncio.run(jobs._every("historique des charges", stop, fn))
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "VF1SECRET99" not in text and "ACC-SECRET" not in text and "<adresse>" in text
    assert "historique des charges : compte Renault pas encore relié (renault-login)" in text

    async def poll():
        raise RuntimeError("Renault en panne " + SECRET_URL)

    svc.poll_vehicle = poll
    asyncio.run(jobs.vehicle_tick(svc, jobs.VehicleWatch(), now=0))   # fournisseur manuel : relevé direct
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "tâche voiture : Renault en panne <adresse>" in text and "VF1SECRET99" not in text


def test_premier_contact_apres_la_connexion(svc, monkeypatch):  # noqa: F811
    svc.cfg["vehicle"]["provider"] = "demo"
    monkeypatch.setattr(demo, "_now", lambda: datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc))
    lines = asyncio.run(cli._first_contact(svc))
    assert lines[0] == "Premier relevé : 64 %, 202 km."
    assert lines[1].startswith("Historique des charges : ") and len(lines) == 2


# ---------------------------------------------------------------- C6 : les bornes sans geler le serveur

def test_telechargement_puis_import_separes(tmp_path, monkeypatch):
    src = tmp_path / "source.csv"
    src.write_text(v2_csv(), encoding="utf-8")
    got = []

    def fake_download(url, dest, *a, **k):
        got.append((url, threading.get_ident()))
        dest.write_bytes(src.read_bytes())
        return dest

    monkeypatch.setattr(irve, "download", fake_download)
    fetched = irve.fetch(tmp_path, ("statique",), {"statique": "https://exemple.invalid/s.csv"})
    assert fetched == {"statique": {"path": tmp_path / "irve_statique.csv", "loader": "statique"}}
    con = db.connect(tmp_path / "b.sqlite")
    rep = irve.load(con, fetched)
    assert con.execute("SELECT COUNT(*) FROM station").fetchone()[0] > 5 and isinstance(rep["statique"], dict)

    def broken(url, dest, *a, **k):
        raise OSError("réseau pas prêt")

    monkeypatch.setattr(irve, "download", broken)
    fetched = irve.fetch(tmp_path, ("dynamique",), {"dynamique": "https://exemple.invalid/d.csv"})
    assert irve.load(con, fetched) == {"dynamique": "erreur : réseau pas prêt"}


def test_import_async_telecharge_hors_de_la_boucle(svc, monkeypatch, tmp_path):  # noqa: F811
    seen = []

    def fake_fetch(data_dir, kinds, urls, datasets):
        seen.append(threading.get_ident())
        return {"statique": {"error": "erreur : data.gouv.fr injoignable"}}

    monkeypatch.setattr(irve, "fetch", fake_fetch)
    svc.con = db.connect(tmp_path / "vide.sqlite")   # premier démarrage : base vide
    rep = asyncio.run(svc.refresh_chargers_async(("statique",)))
    assert rep == {"statique": "erreur : data.gouv.fr injoignable"}
    assert seen and seen[0] != threading.get_ident()
    title, body = next((t, m) for t, m, *_ in svc.sent if "bornes" in t)
    assert title == "Base des bornes pas encore téléchargée"
    assert body.startswith("La base des bornes n'a pas pu être téléchargée : nouvel essai dans 10 min.")
    assert jobs.static_delay(svc) == 600   # tant qu'elle est vide : toutes les 10 min, pas à 4 h du matin


def test_import_de_la_nuit_quand_la_base_est_pleine(svc):  # noqa: F811
    noon = datetime(2026, 12, 16, 12, 0, tzinfo=svc.tz)
    assert jobs.static_delay(svc, noon) == 16 * 3600


# ---------------------------------------------------------------- C3 : dossier des données en lecture seule

@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root écrit partout")
@pytest.mark.parametrize("sub", ["", "data"])
def test_serve_refuse_un_dossier_en_lecture_seule(tmp_path, sub):
    ro = tmp_path / "ro"
    ro.mkdir()
    cfg = tmp_path / "config.yaml"
    cfg.write_text(yaml.safe_dump({"data_dir": str(ro / sub) if sub else str(ro),
                                   "vehicle": {"provider": "manual"}}), encoding="utf-8")
    ro.chmod(0o500)
    umask = os.umask(0o022)
    os.umask(umask)
    try:
        with pytest.raises(SystemExit) as e:
            cli.main(["-c", str(cfg), "serve"])
    finally:
        os.umask(umask)
        ro.chmod(0o700)
    msg = str(e.value)
    assert "n'est pas accessible en écriture pour l'utilisateur" in msg
    assert f"sudo chown -R {os.getuid()}:{os.getgid()} data" in msg and "PUID et PGID" in msg


# ---------------------------------------------------------------- C9 : puissance AC, maison absente, démo

def test_puissance_ac_du_profil_par_defaut():
    zoe = ROOT / "profiles" / "renault_zoe_ze50.yaml"
    base = load_profile(zoe)
    assert load_profile(zoe, {"ac_effective_kw": None}).ac_power_kw(22) == base.ac_max_kw == 22
    assert load_profile(zoe, {"ac_effective_kw": 0}).ac_effective_kw is None
    assert load_profile(zoe, {"ac_effective_kw": "7.4"}).ac_power_kw(22) == 7.4


def test_sans_maison_rien_ne_casse(svc):  # noqa: F811
    svc.cfg["home"].update(address=None, lat=None, lon=None)
    svc._home = None
    svc.set_soc(35)
    h = svc.home_summary()
    assert h["home_set"] is False and h["car"]["soc"] == 35
    assert insights.brief(svc)["title"]
    for tick in (svc.evening_tick, svc.comfort_tick, svc.parking_tick, svc.weekly_tick, svc.check_agenda_and_alert):
        tick()
    assert svc.home_station() is None


def test_la_demo_sans_maison_vit_chez_elle(svc, monkeypatch):  # noqa: F811
    svc.cfg["vehicle"]["provider"] = "demo"
    svc.cfg["home"].update(address=None, lat=None, lon=None)
    svc._home = None
    monkeypatch.setattr(demo, "_now", lambda: datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc))
    asyncio.run(svc.poll_vehicle())
    h = svc.home_summary()
    assert h["home_set"] and h["car"]["place"] == "à la maison" and h["car"]["home_km"] == 0
    assert (svc.home_place().lat, svc.home_place().lon) == demo.HOME
    assert svc.health()["vehicle"] == "ok"


def test_adresse_introuvable_pas_regeocodee_a_chaque_appel(svc):  # noqa: F811
    svc.cfg["home"].update(address="1 rue qui n'existe pas", lat=None, lon=None)
    svc._home = None
    calls = []
    svc.geocode_fn = lambda q: calls.append(q)
    assert svc.home_place() is None and svc.home_place() is None and len(calls) == 1


# ---------------------------------------------------------------- C11 : plusieurs voitures sur le compte

CARS = [{"account_id": "a", "vin": "VF1THERMIQUE0001", "model": "CLIO", "model_code": "XJA1VP"},
        {"account_id": "a", "vin": "VF1XCB1SE0000001", "model": "SCENIC E-TECH", "model_code": "XCB1SE"},
        {"account_id": "b", "vin": "VF1R5E1VE0000001", "model": "R5", "model_code": "R5E1VE"}]


def test_choix_de_la_voiture():
    known = {"XCB1SE", "R5E1VE"}
    asked = []

    def choose(cars):
        asked.append([c["vin"] for c in cars])
        return cars[1]

    got = pick_vehicle([dict(c) for c in CARS], known_models=known, choose=choose)
    assert asked == [["VF1XCB1SE0000001", "VF1R5E1VE0000001", "VF1THERMIQUE0001"]]   # profils connus d'abord
    assert got["vin"] == "VF1R5E1VE0000001" and got["known"]
    assert pick_vehicle([dict(c) for c in CARS], vin="VF1THERMIQUE0001")["model"] == "CLIO"
    assert pick_vehicle([dict(c) for c in CARS], previous_vin="VF1R5E1VE0000001", choose=choose)["model"] == "R5"
    assert len(asked) == 1   # reconnexion : la même voiture, sans redemander
    assert pick_vehicle([dict(CARS[0])], choose=choose)["vin"] == "VF1THERMIQUE0001" and len(asked) == 1
    with pytest.raises(RuntimeError, match="vehicle.renault.vin"):
        pick_vehicle([dict(c) for c in CARS], vin="VF1AUTRE")
    with pytest.raises(RuntimeError, match="Aucun véhicule"):
        pick_vehicle([])


def test_connexion_avec_deux_voitures(tmp_path, monkeypatch):
    class Session:
        login_token, device_ids = "JETON", {"gmid": "g"}

        async def login(self, email, pwd):
            return None

        def set_device_ids(self, d):
            return None

    class Details:
        def __init__(self, label, code):
            self.label, self.code = label, code

        def get_model_label(self):
            return self.label

        def get_model_code(self):
            return self.code

    def link(c):
        return type("L", (), {"vin": c["vin"], "vehicleDetails": Details(c["model"], c["model_code"])})()

    class Account:
        account_id = "acc"

        async def get_vehicles(self):
            return type("V", (), {"vehicleLinks": [link(CARS[0]), link(CARS[1])]})()

    class Client:
        def __init__(self, websession, locale):
            self.session = Session()

        async def get_api_accounts(self):
            return [Account()]

    import renault_api.renault_client as rc
    monkeypatch.setattr(rc, "RenaultClient", Client)
    seen = []

    def choose(cars):
        seen.append([(c["model"], c["known"]) for c in cars])
        return cars[0]

    info = asyncio.run(RenaultProvider(tmp_path / "renault.json").login(
        "e", "p", choose_vehicle=choose, known_models={"XCB1SE"}))
    assert seen == [[("SCENIC E-TECH", True), ("CLIO", False)]]
    assert info["vin"] == "VF1XCB1SE0000001" and info["model_code"] == "XCB1SE"
    assert json.loads((tmp_path / "renault.json").read_text())["vin"] == "VF1XCB1SE0000001"


# ---------------------------------------------------------------- C15 et point 9 de la revue de sécurité

def test_fin_de_charge_discrete_la_nuit_sans_heure_limite(svc):  # noqa: F811
    night = datetime(2026, 12, 16, 3, 0, tzinfo=svc.tz)
    day = datetime(2026, 12, 16, 15, 0, tzinfo=svc.tz)
    assert end_priority(svc, {}, night) == 2
    assert end_priority(svc, {}, night.replace(hour=22, minute=30)) == 2
    assert end_priority(svc, {"unplug_by": "2026-12-16T03:45:00+01:00"}, night) == 4   # frais dans l'heure : ça sonne
    assert end_priority(svc, {}, day) == 4 and end_priority(svc, {}, night.replace(hour=7)) == 4


def test_rappel_de_stationnement_sans_easypark(svc, monkeypatch):  # noqa: F811
    got = []
    monkeypatch.setattr(notify, "schedule", lambda con, key, due, title, body, *a, **k: got.append(body))
    db.set_meta(svc.con, "parking:resident", json.dumps({"end": "2026-12-17T12:00:00+01:00"}))
    assert svc.parking_tick(datetime(2026, 12, 16, 18, 58, tzinfo=svc.tz)) == "programmé"
    assert got and "EasyPark" not in got[0] and "Renouvelle-le, puis note la nouvelle date" in got[0]


def test_doctor_donne_les_deux_formes_de_commande(svc, monkeypatch):  # noqa: F811
    _renault(svc)
    monkeypatch.setattr(irve, "resolve_sources", lambda *a, **k: {"statique": "s", "dynamique": "d"})
    res = {topic: detail for _, topic, detail in doctor.run(svc)}
    assert DOCKER in res["My Renault"]
    svc.cfg["vehicle"]["provider"] = "demo"
    svc.provider = lambda: demo.DemoProvider(svc.con)
    res = {topic: detail for _, topic, detail in doctor.run(svc)}
    assert "voiture de démonstration" in res["voiture"]


def test_trajet_ignore_sans_titre_ni_position_dans_le_journal(svc, caplog):  # noqa: F811
    caplog.set_level(logging.WARNING, logger="chargeplan.service")
    now = datetime(2026, 12, 16, 9, 0, tzinfo=svc.tz)
    svc.con.execute("INSERT INTO planned_trip(title, lat, lon, depart_ts) VALUES(?,?,?,?)",
                    ("Rendez-vous chez le cardiologue", 46.31, 2.17, (now + timedelta(hours=5)).isoformat()))
    svc.con.commit()

    def plan(*a, **k):
        raise RuntimeError("itinéraire https://router.example/route/v1/driving/2.17,46.31;2.12,46.05")

    svc.plan = plan
    assert svc.upcoming_trip_list(24, now=now)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "ignoré" in text and "cardiologue" not in text and "46.31" not in text
