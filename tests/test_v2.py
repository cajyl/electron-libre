"""v2 : tarifs à créneaux, optimiseur, sessions, rappels, question de la semaine, habitudes."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
import yaml
from fastapi.testclient import TestClient

from chargeplan import notify, patterns, session, weekly
from chargeplan.api import create_app
from chargeplan.config import DEFAULTS, Config, _merge
from chargeplan.geo import Route
from chargeplan.optimize import Need, advise
from chargeplan.pricing import evaluate_tariff, load_network_rules, parse_tarification, rule_tariff
from chargeplan.service import Service
from chargeplan.vehicle import VehicleState, store_state

from .conftest import ROOT

P = ZoneInfo("Europe/Paris")

# Une borne "jour/nuit" typique : kWh fixe, temps facturé et occupation seulement de 8 h à 20 h
NIGHT_RULE = {"match": {"id_station": "FRSWSE9000000001"}, "label": "Intermarché test",
              "ac": {"eur_kwh": 0.30},
              "windows": [{"from": "08:00", "to": "20:00", "eur_min": 0.0167}],
              "idle": [{"from": "08:00", "to": "20:00", "eur_min": 0.10}]}


@pytest.fixture
def night_tariff():
    return rule_tariff(load_network_rules({"networks": [NIGHT_RULE]})[0], dc=False)


# ---------------------------------------------------------------- tarifs à créneaux

def test_tarif_nuit_gratuit_en_temps_payant_le_jour(night_tariff):
    hour_7kw = [(60.0, 7.0, 7.0)]
    night, _ = evaluate_tariff(night_tariff, datetime(2026, 12, 6, 23, 0, tzinfo=P), hour_7kw)
    day, _ = evaluate_tariff(night_tariff, datetime(2026, 12, 7, 10, 0, tzinfo=P), hour_7kw)
    assert night == pytest.approx(2.10, abs=0.01)
    assert day == pytest.approx(2.10 + 1.0, abs=0.02)
    # 1 h d'occupation après la charge, de 8 h à 9 h : 6 €
    _, detail = evaluate_tariff(night_tariff, datetime(2026, 12, 7, 7, 0, tzinfo=P), hour_7kw, idle_minutes=60)
    assert "occupation 6,00 €" in detail


# ---------------------------------------------------------------- optimiseur

def test_nuit_objectif_80_et_debrancher_avant_8h(profile, night_tariff):
    a = advise(profile, 22, False, 30, datetime(2026, 12, 6, 22, 0, tzinfo=P), tariff=night_tariff)
    assert a.target_soc == 80
    assert a.unplug_by.strftime("%H:%M") == "08:00"
    assert a.eta_target < a.unplug_by and not a.warnings


def test_besoin_du_lendemain_pousse_a_95(profile, night_tariff):
    need = Need(93, datetime(2026, 12, 7, 7, 30, tzinfo=P), "Chalet (240 km)")
    a = advise(profile, 22, False, 30, datetime(2026, 12, 6, 22, 0, tzinfo=P), tariff=night_tariff, need=need)
    assert a.target_soc == 95 and "Chalet" in a.target_reason


def test_branchee_trop_tard_pour_finir_avant_8h(profile, night_tariff):
    a = advise(profile, 22, False, 30, datetime(2026, 12, 7, 5, 0, tzinfo=P), tariff=night_tariff)
    assert a.unplug_by.strftime("%H:%M") == "08:00"
    assert a.soc_at_deadline and a.soc_at_deadline < 80
    assert any("avant 8 h" in w for w in a.warnings)


def test_dc_80_et_tarif_au_temps_coupe_au_besoin(profile):
    a = advise(profile, 150, True, 15, datetime(2026, 12, 6, 14, 0, tzinfo=P), simple=parse_tarification("45 cts/kWh"))
    assert a.target_soc == 80
    b = advise(profile, 22, False, 20, datetime(2026, 12, 6, 10, 0, tzinfo=P), simple=parse_tarification("6€/h"),
               need=Need(40, None, "courses"))
    assert b.target_soc == 40 and "0,8" in b.target_reason


# ---------------------------------------------------------------- service de test

@pytest.fixture
def svc(tmp_path, con, monkeypatch):
    rules = tmp_path / "mes_prix.yaml"
    rules.write_text(yaml.safe_dump({"networks": [NIGHT_RULE]}, allow_unicode=True), encoding="utf-8")
    cfg = Config(_merge(DEFAULTS, {
        "data_dir": str(tmp_path),
        "vehicle": {"provider": "manual", "profile": str(ROOT / "profiles" / "renault_scenic_etech_87.yaml"),
                    "ac_effective_kw": 7.0},
        "home": {"lat": 46.611, "lon": 1.695, "address": "Valmont", "charger_kw": None},
        "networks_file": str(rules),
        # poste de développement : la machine elle-même sans clé ; « testclient » et « testserver » sont le client
        # et le serveur de test de Starlette
        "api": {"public_url": "http://nas:8080", "local_without_key": True, "local_names": ["testserver"],
                "local_peers": ["testclient"]},
    }), tmp_path)
    s = Service(cfg)
    s.con = con
    s.route_fn = lambda o, d: Route(110.0, 75.0, [o, d], 0.8)
    s.temp_fn = lambda lat, lon, when: 2.0
    s.weather_fn = lambda lat, lon: {"temp": 3.0, "code": 3, "label": "couvert", "icon": "nuage", "trend": None,
                                     "min": 1.0, "max": 5.0}
    s.geocode_fn = lambda q: (46.054, 2.120, q)
    sent = []
    monkeypatch.setattr(notify, "send", lambda cfg, title, msg, *a, **k: sent.append((title, msg, a, k)) or True)
    s.sent = sent
    return s


def _state(soc, plug, cs=1.0, kw=7.0, lat=46.0400, lon=2.0880, ts=None):
    return VehicleState(ts=ts or datetime.now(timezone.utc).isoformat(timespec="seconds"), soc=soc, plug=plug,
                        charge_state=cs, power_kw=kw, lat=lat, lon=lon)


def test_session_complete_branchement_objectif_debranchement(svc):
    now = datetime(2026, 12, 6, 22, 0, tzinfo=P)
    assert session.on_vehicle_state(svc, _state(30, 1), now) == "start"
    cur = session.current(svc)
    assert cur["id_station"] == "FRSWSE9000000001" and cur["target_soc"] == 80
    assert cur["advice"]["unplug_by"].endswith("08:00+01:00")
    keys = {r["key"].split(":")[1] for r in cur["reminders"]}
    # 2 min après le branchement : la question « je te rappelle de venir la débrancher ? » ; heures limites d'office
    assert keys == {"ask", "deadline-early", "deadline"}
    ask = next(r for r in cur["reminders"] if r["key"].endswith(":ask"))
    assert ask["title"] == "Ça charge" and "INTERMARCHE" in ask["body"] and "À débrancher avant 8 h" in ask["body"]
    assert datetime.fromisoformat(ask["due_ts"]) == now + timedelta(minutes=2)
    assert session.on_vehicle_state(svc, _state(80, 1, cs=0.2), now + timedelta(hours=7)) == "update"
    assert any("80 % atteints" in t for t, *_ in svc.sent)
    assert "target" not in {r["key"].split(":")[1] for r in session.current(svc)["reminders"]}
    assert session.on_vehicle_state(svc, _state(80, 0, cs=0.0), now + timedelta(hours=8)) == "close"
    row = svc.con.execute("SELECT * FROM charge_session").fetchone()
    assert row["end_ts"] and row["kwh"] == pytest.approx(50 / 100 * 87 / 0.9, rel=0.01)
    assert notify.pending(svc.con, "sess") == []


def test_charge_lente_recalcule_et_previent(svc):
    now = datetime(2026, 12, 7, 4, 0, tzinfo=P)
    session.on_vehicle_state(svc, _state(30, 1), now)
    session.on_vehicle_state(svc, _state(31, 1, kw=2.0), now + timedelta(minutes=10))
    assert any("très lente" in t for t, *_ in svc.sent)


def test_rappels_envoyes_une_seule_fois(svc):
    notify.schedule(svc.con, "x:1", datetime.now(timezone.utc) - timedelta(minutes=1), "T", "B")
    notify.schedule(svc.con, "x:2", datetime.now(timezone.utc) + timedelta(hours=1), "T", "B")
    assert notify.send_due(svc.con, {}) == ["x:1"]
    assert notify.send_due(svc.con, {}) == []


# ---------------------------------------------------------------- question de la semaine

def _soc(svc, soc, at):
    store_state(svc.con, VehicleState(ts=at.astimezone(timezone.utc).isoformat(timespec="seconds"), soc=soc,
                                      autonomy_km=soc * 4))


def test_question_dimanche_report_puis_reponse(svc):
    sunday = datetime(2026, 12, 6, 19, 5, tzinfo=P)
    _soc(svc, 42, sunday - timedelta(minutes=10))
    assert weekly.maybe_ask(svc, sunday) == "posée"
    assert "Batterie à 42 %" in svc.sent[-1][1] and "d'ici mercredi" in svc.sent[-1][1]
    title, body, _, kw = svc.sent[-1]
    actions = kw.get("actions") or (_[3] if len(_) > 3 else [])
    labels = [a["label"] for a in actions if a]
    assert labels == ["Répondre", "Rien de prévu", "Dans 3 h"]
    assert weekly.maybe_ask(svc, sunday + timedelta(minutes=30)) == "rien"
    weekly.snooze(svc, sunday + timedelta(hours=3))
    assert weekly.maybe_ask(svc, sunday + timedelta(hours=1)) == "reporté"
    assert weekly.maybe_ask(svc, sunday + timedelta(hours=3, minutes=1)) == "relance après report"
    weekly.answer_none(svc, sunday + timedelta(hours=4))
    assert weekly.maybe_ask(svc, sunday + timedelta(hours=20)) == "déjà répondu"


def test_relance_unique_le_lendemain(svc):
    sunday = datetime(2026, 12, 6, 19, 5, tzinfo=P)
    _soc(svc, 42, sunday - timedelta(minutes=10))
    weekly.maybe_ask(svc, sunday)
    assert weekly.maybe_ask(svc, sunday + timedelta(hours=14)) == "relancée"
    assert weekly.maybe_ask(svc, sunday + timedelta(hours=26)) == "rien"


def test_mode_week_end_et_seuil_de_batterie(svc):
    """Vendredi 8 h : la question du week-end, seulement sous 50 % (8/12/2026)."""
    friday = datetime(2026, 12, 11, 8, 5, tzinfo=P)
    _soc(svc, 80, friday - timedelta(minutes=10))
    assert weekly.maybe_ask(svc, friday, "weekend").startswith("pas de question : batterie à 80 %")
    assert weekly.maybe_ask(svc, friday + timedelta(hours=1), "weekend") == "déjà répondu"
    saturday_next = datetime(2026, 12, 18, 8, 5, tzinfo=P)  # vendredi suivant, batterie basse
    _soc(svc, 35, saturday_next - timedelta(minutes=10))
    assert weekly.maybe_ask(svc, saturday_next, "weekend") == "posée"
    title, body = svc.sent[-1][0], svc.sent[-1][1]
    assert title == "Ton week-end en voiture" and "ce week-end" in body
    # chargée entre-temps : pas de relance
    _soc(svc, 70, saturday_next + timedelta(hours=9))
    assert weekly.maybe_ask(svc, saturday_next + timedelta(hours=10), "weekend") == "plus besoin"
    # le dimanche, le mode semaine regarde la batterie lui aussi
    assert weekly.tick(svc, datetime(2026, 12, 20, 19, 5, tzinfo=P))["semaine"].startswith("pas de question")


def test_lieu_nomme_et_trajet_declare_alimentent_le_besoin(svc):
    weekly.save_place(svc, "Chalet", "Rue X, Les Granges", 46.054, 2.120, aliases=["papy"])
    assert weekly.find_place(svc, "chez papy")["name"] == "Chalet"
    day = (datetime.now(P) + timedelta(days=1)).date().isoformat()
    weekly.add_trip(svc, "chez papy", day, "matin", round_trip=True)
    trips = svc.upcoming_trip_list(hours=48)
    assert trips and trips[0]["title"] == "Chalet" and trips[0]["round_trip"]
    # aller-retour 220 km à 2 °C : bien plus de 80 %
    need = svc.upcoming_need(48)
    assert need and need.soc > 70 and "Chalet" in need.why


# ---------------------------------------------------------------- habitudes

def test_lieu_frequent_et_habitude_du_samedi(svc):
    auj = datetime.now(timezone.utc).replace(hour=10, minute=0, second=0, microsecond=0)   # les habitudes se lisent sur 8 semaines
    base = auj - timedelta(days=28 + (auj.weekday() - 5) % 7)   # un samedi
    for w in range(3):
        for k in range(6):  # 2 h 30 sur place
            t = base + timedelta(weeks=w, minutes=30 * k)
            store_state(svc.con, VehicleState(ts=t.isoformat(), soc=60, lat=46.0541, lon=2.1202))
    spots = patterns.frequent_spots(svc.con, (46.611, 1.695))
    assert spots and spots[0]["visits"] == 3 and spots[0]["usual_day"] == "samedi"
    weekly.save_place(svc, "Camille", None, spots[0]["lat"], spots[0]["lon"])
    habits = patterns.weekday_habits(svc.con, (46.611, 1.695))
    assert habits and habits[0]["place"] == "Camille" and habits[0]["day"] == "samedi"


# ---------------------------------------------------------------- API

def test_la_liste_des_trajets_dit_ce_que_chaque_geste_rapporte(svc, monkeypatch):
    """« Si tu es juste » était calculé pour chaque trajet, mais la semaine du web le jetait avec le plan : il ne se voyait
    qu'après « Calculer »."""
    juste = {"arrival": 12, "arrival_with": 19, "enough": True, "gestures": [{"key": "vitesse", "title": "Rouler à 110 km/h",
             "points": 7.0, "minutes": 5, "detail": "60 km d'autoroute"}], "text": "Avec ces gestes, 19 %."}
    plan = SimpleNamespace(verdict="ok", headline="Batterie suffisante.", tight=juste)
    monkeypatch.setattr(svc, "upcoming_trip_list", lambda **k: [{"title": "Chalet", "plan": plan}, {"title": "Large", "plan": None}])
    serre, large = TestClient(create_app(svc, with_jobs=False)).get("/api/week").json()["trips"]
    assert serre["tight"] == juste and serre["verdict"] == "ok" and "plan" not in serre
    assert not large.get("tight")


def test_api_semaine_et_session(svc):
    c = TestClient(create_app(svc, with_jobs=False))
    assert c.get("/semaine").status_code == 200
    v = c.get("/api/week").json()
    assert len(v["days"]) == 8 and v["snooze_options"]
    r = c.post("/api/week/snooze", params={"minutes": 60}).json()
    assert "until" in r
    assert c.get("/api/session").json() is None
    session.on_vehicle_state(svc, _state(30, 1), datetime(2026, 12, 6, 22, 0, tzinfo=P))
    assert c.get("/api/session").json()["target_soc"] == 80
