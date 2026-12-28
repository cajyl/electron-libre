"""Revue du 23/12/2026, accès et entrées : rien d'illisible n'entre dans la base, une requête sans clé ne remplit pas le journal,
une réponse privée ne reste pas dans un cache, et ce que lisent les applis dit son âge."""

import asyncio
import gzip
import json
import logging
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from chargeplan import backup, db, demo, doctor, favorites, forms, notify, push, security
from chargeplan.api import create_app
from chargeplan.vehicle import VehicleState, latest_state, store_state

from .test_garage import duo  # noqa: F401
from .test_v2 import svc  # noqa: F401

CLE = "cle-inventee-pour-cet-essai-seulement"


@pytest.fixture
def web(svc):  # noqa: F811
    now = datetime.now(timezone.utc)
    store_state(svc.con, VehicleState(ts=now.isoformat(timespec="seconds"), data_ts=now.isoformat(timespec="seconds"), soc=60, plug=0,
                                      charge_state=0.4, lat=46.1, lon=2.23, mileage_km=1000))
    return TestClient(create_app(svc, with_jobs=False), raise_server_exceptions=False)


def une_borne(svc):  # noqa: F811
    return svc.con.execute("SELECT id_station FROM station LIMIT 1").fetchone()[0]


# ---- 5a.3
def test_une_signature_illisible_est_un_essai_rate_pas_une_erreur(svc):  # noqa: F811
    svc.cfg.raw["api"].update(token=CLE, local_without_key=False)
    c = TestClient(create_app(svc, with_jobs=False), raise_server_exceptions=False)
    codes = [c.post("/api/ping", params={"exp": e, "sig": "x"}).status_code for e in ("²", "9" * 5000, "1" * 13)]
    assert codes == [401, 401, 401]
    assert 429 in [c.post("/api/ping", params={"exp": "²", "sig": "x"}).status_code for _ in range(60)]


@pytest.mark.parametrize("corps", ['{"code": NaN}', '{"code": "\\ud800"}', '{"code": Infinity}'])
def test_un_refus_ne_recopie_pas_ce_qu_on_a_envoye(web, corps):
    r = web.post("/api/v1/pairing/claim", content=corps, headers={"Content-Type": "application/json"})
    assert r.status_code == 422 and all(set(e) <= {"loc", "msg", "type"} for e in r.json()["detail"])


# ---- 5a.4, 5a.10, 5a.11
INFINIS = [
    ("/api/places", {"name": "Chalet", "lat": 1, "lon": 1}, ("lat", "lon")),
    ("/api/prefs", {}, ("owned_km",)),
    ("/api/parking", {"end": "2026-12-31"}, ("price_eur",)),
    ("/api/checkins", {"id_station": "?", "status": "ok"}, ("observed_kw",)),
    ("/api/charges/annotate", {"start_ts": "2026-12-01T00:00:00Z"}, ("paid_eur",)),
    ("/api/my-tariff/?", {"eur_kwh": 0.3}, ("eur_kwh", "eur_min", "session_eur")),
    ("/api/planned", {"where": "Chalet", "day": "2026-12-31"}, ("lat", "lon")),
    ("/api/v1/vehicle/readings", {"soc": 50}, ("soc", "mileage_km", "range_km", "power_kw", "lat", "lon", "inside_temp", "outside_temp")),
]
CAS = [(p, b, k, v) for p, b, ks in INFINIS for k in ks for v in ("1e999", "NaN", "-1e999")]


@pytest.mark.parametrize("chemin,corps,champ,valeur", CAS, ids=[f"{p}:{k}={v}" for p, _, k, v in CAS])
def test_un_nombre_infini_n_entre_jamais(web, svc, chemin, corps, champ, valeur):  # noqa: F811
    sid = une_borne(svc)
    body = {**corps, **({"ts": datetime.now(timezone.utc).isoformat()} if "readings" in chemin else {})}
    text = json.dumps({**body, champ: "@@"}).replace('"@@"', valeur).replace('"?"', json.dumps(sid))
    r = web.post(chemin.replace("?", sid), content=text, headers={"Content-Type": "application/json"})
    assert r.status_code == 422, r.text
    assert web.get("/api/home").status_code == 200


@pytest.mark.parametrize("methode,chemin,params,corps", [
    ("GET", "/api/bilan", {"m": "0000-01"}, None), ("GET", "/api/bilan", {"m": "9999-12"}, None), ("GET", "/api/v1/month", {"m": "0001-01"}, None),
    ("GET", "/api/v1/month", {"m": "9999-12"}, None), ("GET", "/api/v1/month", {"m": "bonjour"}, None),
    ("POST", "/api/week/snooze", {"minutes": "99999999999"}, None), ("POST", "/api/week/snooze", {"until": "9999-12-31T23:59"}, None),
    ("POST", "/api/reminders/snooze", {"key": "evening", "minutes": "1e300"}, None), ("POST", "/api/reminders/snooze", {"key": "evening", "minutes": "nan"}, None),
    ("GET", "/api/charges/history", {"days": "99999999999"}, None), ("GET", "/api/plan", {"to": "46.2,2.3", "depart": "9999-12-31T23:59"}, None),
    ("GET", "/api/plan", {"to": "46.2,2.3", "depart": "demain"}, None), ("GET", "/api/chargers", {"bbox": "nan,nan,nan,nan"}, None),
    ("POST", "/api/vehicle/soc", {"soc": "nan"}, None), ("POST", "/api/parking", {}, {"end": "0001-01-01"}),
    ("POST", "/api/places", {}, {"name": "x" * 500, "lat": 46, "lon": 2}), ("POST", "/api/places", {}, {"name": "Loin", "lat": 999, "lon": 999}),
    ("POST", "/api/places", {}, {"name": "  ", "lat": 46, "lon": 2}), ("POST", "/api/checkins", {}, {"id_station": "?", "status": "ok", "note": "x" * 5000}),
    ("POST", "/api/v1/vehicle/readings", {}, {"ts": "0001-01-01T00:00:00Z", "soc": 50}),
])
def test_une_valeur_extreme_est_refusee_en_francais(web, svc, methode, chemin, params, corps):  # noqa: F811
    if corps and corps.get("id_station"):
        corps = {**corps, "id_station": une_borne(svc)}
    r = web.request(methode, chemin, params=params, json=corps)
    assert 400 <= r.status_code < 500, (r.status_code, r.text)
    assert "isoformat" not in r.text and "convert" not in r.text


def test_un_avis_ou_un_tarif_sur_une_borne_inconnue_est_refuse(web):
    assert web.post("/api/checkins", json={"id_station": "INVENTEE", "status": "ok"}).status_code == 404
    assert web.post("/api/my-tariff/INVENTEE", json={"eur_kwh": 0.3}).status_code == 404


# ---- 5a.6
def test_le_journal_ne_garde_ni_adresse_ni_position():
    from chargeplan.cli import _RedactQuery
    for path in ("/api/chargers/near?where=7+rue+des+Granges", "/api/chargers/near?lat=46.123&lon=2.5", "/api/places/Chez%20Granges",
                 "/api/geocode?q=Granges", "/api/ping?exp=1&sig=abc", "/static/x.png?token=secret"):
        rec = logging.LogRecord("uvicorn.access", 20, "", 0, "%s %s %s", ("1.2.3.4", "GET", path, "1.1", 200), None)
        assert _RedactQuery().filter(rec)
        assert rec.args[2].startswith(path.split("?")[0].split("/Chez")[0])
        assert not any(x in rec.args[2] for x in ("Granges", "46.123", "abc", "secret")), rec.args[2]


# ---- 5a.8, 5a.13, réponses privées
def test_la_politique_de_contenu_n_autorise_que_leaflet():
    assert "https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/" in security.CSP
    assert "cdnjs.cloudflare.com;" not in security.CSP and "cdnjs.cloudflare.com " not in security.CSP


def test_une_page_d_erreur_porte_les_memes_protections(svc, monkeypatch):  # noqa: F811
    app = create_app(svc, with_jobs=False)

    @app.get("/essai-erreur")
    async def tombe():
        raise RuntimeError("compte 12345 introuvable")
    r = TestClient(app, raise_server_exceptions=False).get("/essai-erreur")
    assert r.status_code == 500 and r.headers["X-Content-Type-Options"] == "nosniff" and "12345" not in r.text


def test_une_reponse_privee_ne_reste_dans_aucun_cache(web):
    assert web.get("/api/home").headers["Cache-Control"] == "no-store"
    assert web.get("/api/v1/glance").headers["Cache-Control"] == "no-store"
    assert "no-store" not in web.get("/static/app/app.js").headers.get("Cache-Control", "")


def test_les_listes_et_l_appli_web_sont_compressees_pas_les_reponses_a_secret(web, svc):  # noqa: F811
    h = {"Accept-Encoding": "gzip"}
    assert web.get("/static/app/app.js", headers=h).headers.get("Content-Encoding") == "gzip"
    assert web.get("/api/chargers/near", params={"lat": 46.1, "lon": 2.23, "radius_km": 50}, headers=h).headers.get("Content-Encoding") == "gzip"
    assert web.get("/api/home", headers=h).headers.get("Content-Encoding") is None


# ---- 5a.12
def test_un_titre_tient_sur_une_ligne_sans_caractere_de_commande():
    t = forms.TripIn(where="Chalet\n", day="2026-12-31", title="Chalet\r\n\x07Va voir \u202eici   vite")
    assert t.title == "Chalet Va voir ici vite" and t.where == "Chalet"


# ---- trajet en double
def test_le_meme_trajet_note_deux_fois_est_refuse(web):
    body = {"where": "46.2,2.3", "day": (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%d"), "time": "09:00", "title": "Chalet"}
    assert web.post("/api/planned", json=body).status_code == 200
    r = web.post("/api/planned", json=body)
    assert r.status_code == 409 and "déjà" in r.json()["detail"]
    assert web.post("/api/planned", json={**body, "time": "10:00"}).status_code == 200
    assert len(web.get("/api/week").json()["trips"]) == 2


# ---- 8.3, 8.4
def test_debranchee_d_apres_la_voiture_elle_n_est_plus_en_charge(web, svc):  # noqa: F811
    now = datetime.now(timezone.utc)
    store_state(svc.con, VehicleState(ts=(now - timedelta(minutes=9)).isoformat(timespec="seconds"),
                                      data_ts=(now - timedelta(minutes=9)).isoformat(timespec="seconds"), soc=62, plug=1, charge_state=1.0))
    assert web.post("/api/v1/vehicle/readings", json={"ts": now.isoformat(), "soc": 62, "plugged": False}).json()["stored"]
    st = latest_state(svc.con)
    assert not st.plugged and not st.charging and st.charge_state == 0.4


@pytest.mark.parametrize("age_min,gardee", [(2, True), (45, False)])
def test_une_position_ancienne_ne_passe_pas_pour_celle_de_maintenant(web, svc, age_min, gardee):  # noqa: F811
    now = datetime.now(timezone.utc) + timedelta(seconds=5)
    at = now - timedelta(minutes=age_min)
    web.post("/api/v1/vehicle/readings", json={"ts": now.isoformat(), "soc": 55, "lat": 47.5, "lon": 3.5, "gps_ts": at.isoformat()})
    st = latest_state(svc.con)
    assert (st.lat == 47.5) is gardee
    if gardee:
        assert datetime.fromisoformat(st.gps_ts) == at.replace(microsecond=0)


# ---- ce qu'attendent les applis
def test_chaque_borne_dit_l_age_de_son_etat(web, svc):  # noqa: F811
    r = web.get("/api/v1/chargers/near", params={"lat": 46.1, "lon": 2.23, "radius_km": 50}).json()
    ages = [s["state_age_min"] for s in (r if isinstance(r, list) else r["stations"])]
    assert ages and all(a is None or a >= 0 for a in ages) and any(a is not None for a in ages)


def test_le_trajet_en_direct_dit_l_heure_du_releve(svc, monkeypatch):  # noqa: F811
    from chargeplan import apns, drive
    at = datetime.now(timezone.utc) - timedelta(minutes=12)
    store_state(svc.con, VehicleState(ts=at.isoformat(timespec="seconds"), data_ts=at.isoformat(timespec="seconds"), soc=60, plug=0))
    monkeypatch.setattr(drive, "live", lambda s, now=None, ds=None: {"soc": 60, "since": "x", "line": "En route"})
    state = push.trip_view(svc)[1]
    assert state["measured"] == pytest.approx(apns.apple_date(at.timestamp()), abs=2) and state["updated"] > state["measured"] + 600


# ---- 5b.3
def test_les_favorites_de_la_deuxieme_voiture_sont_les_memes(duo):  # noqa: F811
    a, b = duo.cars[1], duo.cars[2]
    a.con.execute("INSERT INTO station(id_station, name, lat, lon) VALUES('S1', 'Une', 46, 2)")
    a.con.execute("INSERT INTO favorite(id_station, rank) VALUES('S1', 1)")
    a.con.commit()
    assert favorites.ranks(b.con) == favorites.ranks(b.con) == {"S1": 1}


def test_une_table_de_favorites_restee_dans_la_base_d_une_voiture_est_reprise(tmp_path):
    db.connect(tmp_path / "un.sqlite").close()
    c = sqlite3.connect(tmp_path / "deux.sqlite")
    c.execute("CREATE TABLE favorite(id_station TEXT PRIMARY KEY, rank INTEGER NOT NULL, added_ts TEXT)")
    c.execute("INSERT INTO favorite VALUES('S9', 1, NULL)")
    c.commit()
    c.close()
    con = db.connect(tmp_path / "deux.sqlite", tmp_path / "un.sqlite")
    assert favorites.ranks(con) == {"S9": 1}
    assert favorites.ranks(db.connect(tmp_path / "un.sqlite")) == {"S9": 1}


# ---- 5b.5, 5b.6, 9.10
def nuit(svc, monkeypatch):  # noqa: F811
    dits = []
    monkeypatch.setattr(notify, "send", lambda cfg, t, m, *a, **k: dits.append((t, m)) or True)
    return dits, datetime(2026, 12, 20, 3, 30, tzinfo=svc.tz)


def test_la_sauvegarde_laisse_de_cote_les_bornes_qui_se_retelechargent(svc, monkeypatch, tmp_path):  # noqa: F811
    _, now = nuit(svc, monkeypatch)
    svc.con.execute("INSERT INTO favorite(id_station, rank) VALUES(?, 1)", (une_borne(svc),))
    svc.con.commit()
    assert "Ko" in backup.tick(svc, now)
    p = next(backup.folder(svc.cfg.data_dir).glob("*.gz"))
    (tmp_path / "r.sqlite").write_bytes(gzip.decompress(p.read_bytes()))
    r = db.connect(tmp_path / "r.sqlite")
    assert r.execute("SELECT COUNT(*) FROM pdc").fetchone()[0] == 0 and r.execute("SELECT COUNT(*) FROM favorite").fetchone()[0] == 1
    assert svc.con.execute("SELECT COUNT(*) FROM pdc").fetchone()[0] > 0   # la vraie base n'est pas touchée
    assert r.execute("SELECT name FROM station").fetchone()   # les bornes favorites gardent leur nom


def test_une_base_abimee_ne_remplace_jamais_les_bonnes_sauvegardes(svc, monkeypatch):  # noqa: F811
    dits, now = nuit(svc, monkeypatch)
    out = backup.folder(svc.cfg.data_dir)
    out.mkdir(parents=True, exist_ok=True)
    vieille = out / f"{backup.PREFIX}2026-11-02.sqlite.gz"
    vieille.write_bytes(b"x")
    monkeypatch.setattr(backup, "check", lambda con: "page 12 illisible")
    with pytest.raises(backup.Damaged):
        backup.tick(svc, now)
    assert vieille.exists() and not list(out.glob("*2026-12-20*"))
    with pytest.raises(backup.Damaged):
        backup.tick(svc, now + timedelta(minutes=30))
    assert len(dits) == 1 and "restaure" in dits[0][1]


def test_sans_place_la_sauvegarde_renonce_et_ne_laisse_rien(svc, monkeypatch):  # noqa: F811
    dits, now = nuit(svc, monkeypatch)
    monkeypatch.setattr(backup, "free_bytes", lambda p: 1000)
    with pytest.raises(OSError):
        backup.tick(svc, now)
    assert not [p for p in backup.folder(svc.cfg.data_dir).glob("*")] and len(dits) == 1


def test_une_sauvegarde_interrompue_ne_laisse_pas_de_copie_brute(svc, monkeypatch):  # noqa: F811
    _, now = nuit(svc, monkeypatch)
    monkeypatch.setattr(backup.shutil, "copyfileobj", lambda *a: (_ for _ in ()).throw(OSError("disque plein")))
    with pytest.raises(OSError):
        backup.tick(svc, now)
    assert not [p for p in backup.folder(svc.cfg.data_dir).glob("*")]


# ---- 5b.8
def test_l_iphone_qui_s_ouvre_ne_refait_pas_deux_fois_le_plan(web, svc, monkeypatch):  # noqa: F811
    vrai, appels = svc._upcoming_trip_list, []
    monkeypatch.setattr(svc, "_upcoming_trip_list", lambda *a, **k: appels.append(a[0]) or vrai(*a, **k))
    svc.invalidate_trips()
    web.get("/api/v1/glance")
    n = len(appels)
    web.get("/api/v1/glance")
    assert n == len(set(appels)) and len(appels) == n


# ---- 5b.10
def test_la_voiture_fictive_n_invente_pas_de_nouvelles_charges(monkeypatch):
    p, t0 = demo.DemoProvider.__new__(demo.DemoProvider), datetime(2026, 12, 1, 9, tzinfo=timezone.utc)
    vus = []
    for h in (0, 6, 24):
        monkeypatch.setattr(demo, "_now", lambda h=h: t0 + timedelta(hours=h))
        vus.append({c["chargeStartDate"] for c in asyncio.run(p.charges())})
    assert len(vus[0]) > 15 and len(vus[0] | vus[1] | vus[2]) <= len(vus[0]) + 1


# ---- 5b.11
def test_la_vieille_meteo_est_oubliee(svc):  # noqa: F811
    hier = [f"{datetime.now(svc.tz) - timedelta(days=d):%Y%m%d%H}" for d in (5, 0)]
    for k in (f"meteo:46.10,2.20:{hier[0]}", f"meteo-now:46.10,2.20:{hier[0]}1", f"meteo:46.10,2.20:{hier[1]}"):
        db.set_meta(svc.con, k, "3")
    svc.daily_tick()
    assert [r[0] for r in svc.con.execute("SELECT key FROM meta WHERE key LIKE 'meteo%'")] == [f"meteo:46.10,2.20:{hier[1]}"]


# ---- 5b.12
def test_un_reglage_mal_ecrit_est_signale():
    from chargeplan.config import unknown_keys
    assert unknown_keys({"notifi": {}, "notify": {"topik": "x"}, "vehicle": {"poll_minutes": 30}}) == [
        "notifi (voulais-tu écrire notify ?)", "notify.topik (voulais-tu écrire notify.topic ?)"]


def test_l_exemple_de_configuration_ne_porte_que_des_reglages_connus():
    from pathlib import Path

    import yaml

    from chargeplan.config import unknown_keys
    assert unknown_keys(yaml.safe_load((Path(__file__).parents[1] / "config.example.yaml").read_text())) == []


# ---- 5b.13
def test_le_controle_va_au_bout_meme_si_la_base_refuse_d_ecrire(svc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(db, "set_meta", lambda *a: (_ for _ in ()).throw(sqlite3.OperationalError("disque plein")))
    assert any("base" in name for _, name, _ in doctor.run(svc))


# ---- 9.2
def test_l_export_refuse_d_effacer_un_dossier_qui_n_est_pas_un_export(tmp_path):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("export_public", Path(__file__).parents[1] / "scripts/export_public.py")
    ex = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ex)
    ailleurs = tmp_path / "travail"
    ailleurs.mkdir()
    (ailleurs / "important.txt").write_text("x")
    assert ex.refusal(ailleurs) and ex.refusal(ex.ROOT.parent) and ex.refusal(ex.ROOT / "x") and ex.refusal(ex.ROOT)
    assert ex.refusal(tmp_path / "neuf") is None
    ex.mark(ailleurs).touch()
    assert ex.refusal(ailleurs) is None


@pytest.mark.parametrize("quoi,dit", [("base", "abîmée"), ("yaml", "config.yaml"), ("fuseau", "timezone")])
def test_un_serveur_qui_ne_peut_pas_demarrer_dit_quoi_faire(tmp_path, quoi, dit):
    import argparse

    from chargeplan import cli
    (tmp_path / "data").mkdir()
    if quoi == "base":
        (tmp_path / "data/chargeplan.sqlite").write_bytes(b"pas une base" * 500)
    text = {"base": "vehicle: {provider: demo}", "yaml": "vehicle: [", "fuseau": "timezone: Europe/Granges\nvehicle: {provider: demo}"}[quoi]
    (tmp_path / "config.yaml").write_text(text)
    with pytest.raises(SystemExit) as e:
        cli._svc(argparse.Namespace(config=str(tmp_path / "config.yaml")))
    assert dit in str(e.value)
