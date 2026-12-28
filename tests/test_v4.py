"""v0.4 : ce que les vraies données du 6/12/2026 ont appris (base IRVE réelle, renault-api 0.6.3)."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from chargeplan import db, hours, irve, notify, session
from chargeplan.chargers import ChargeRequest, display_name, evaluate_station, near, pricing_for
from chargeplan.planner import Place, plan_trip
from chargeplan.pricing import load_network_rules, match_rule, parse_structured, parse_tarification, rates_at
from chargeplan.reliability import score_station
from chargeplan.vehicle import RenaultProvider, VehicleState, detect_stall, store_state

from .conftest import ROUTE
from .test_v2 import _state, svc  # noqa: F401  (fixture réutilisée)

P = ZoneInfo("Europe/Paris")
NOW = datetime.now(timezone.utc)


# ---------------------------------------------------------------- sources IRVE

# Ressources réelles du jeu « Base nationale » au 6/12/2026 (titres, schémas, dates)
REAL_RESOURCES = [
    {"title": "Base nationale consolidée IRVE - données statiques", "format": "csv",
     "schema": {"name": "etalab/schema-irve-statique"}, "last_modified": "2026-11-29T11:36:00",
     "url": "https://x/statique"},
    {"title": "Base nationale consolidée IRVE - données dynamiques", "format": "csv",
     "schema": {"name": "etalab/schema-irve-dynamique"}, "last_modified": "2026-12-06T04:59:00",
     "url": "https://x/dynamique"},
    {"title": "Base nationale consolidée IRVE - données statiques non dédoublonnées", "format": "csv",
     "schema": {"name": "etalab/schema-irve-statique"}, "last_modified": "2026-11-12T17:26:00",
     "url": "https://x/doublons"},
    {"title": "Rapport de consolidation - données statique", "format": "csv", "schema": {},
     "last_modified": "2026-11-29T11:48:00", "url": "https://x/rapport"},
    {"title": "Liste des jeux de données statiques prioritaires", "format": "yml", "schema": {},
     "last_modified": "2026-12-06T03:13:00", "url": "https://x/liste"},
]


class _Client:
    def get(self, url):
        class R:
            def raise_for_status(self):
                return self

            def json(self):
                return {"resources": REAL_RESOURCES}
        return R()


def test_le_rapport_de_consolidation_n_est_pas_pris_pour_la_base():
    assert irve.classify_resource(REAL_RESOURCES[3]) is None
    assert irve.classify_resource(REAL_RESOURCES[2]) is None
    src = irve.resolve_sources(["un"], client=_Client())
    assert src == {"statique": "https://x/statique", "dynamique": "https://x/dynamique"}


def test_import_refuse_un_fichier_qui_n_est_pas_la_base(con, tmp_path):
    before = con.execute("SELECT COUNT(*) FROM station").fetchone()[0]
    bad = tmp_path / "rapport.csv"
    bad.write_text("dataset_id,resource_id,resource_status\nabc,def,ok\n", encoding="utf-8")
    with pytest.raises(irve.ImportRefused):
        irve.import_static(con, bad)
    assert con.execute("SELECT COUNT(*) FROM station").fetchone()[0] == before


def test_import_refuse_une_base_qui_fond(tmp_path):
    from .conftest import v2_csv
    c = db.connect(tmp_path / "x.sqlite")
    full = tmp_path / "full.csv"
    full.write_text(v2_csv(), encoding="utf-8")
    irve.import_static(c, full)
    # base simulée de 2 000 stations, puis un fichier qui n'en contient plus qu'une poignée
    c.executemany("INSERT INTO station(id_station, lat, lon) VALUES(?, 46, 5)", [(f"X{i}",) for i in range(2000)])
    c.commit()
    with pytest.raises(irve.ImportRefused, match="conservée"):
        irve.import_static(c, full)
    assert c.execute("SELECT COUNT(*) FROM station").fetchone()[0] > 2000


# ---------------------------------------------------------------- horaires

@pytest.mark.parametrize("text,when,expected", [
    ("24/7", datetime(2026, 12, 6, 3, 0), True),
    ("Mo-Su 00:00-23:57", datetime(2026, 12, 6, 23, 58), True),
    ("Sa  14:00-17:00,We,Tu,Fr,Th  14:00-18:00,Sa,Fr,Th,Tu,We  08:00-12:00", datetime(2026, 12, 6, 9, 30), False),
    ("Sa  14:00-17:00,We,Tu,Fr,Th  14:00-18:00,Sa,Fr,Th,Tu,We  08:00-12:00", datetime(2026, 12, 8, 15, 0), True),
    ("Lun-Ven\xa0: 08:00-18:00", datetime(2026, 12, 7, 7, 59), False),
    ("Lu- Ve 08:30-17:00, Sa- Di 09:00-18:00", datetime(2026, 12, 6, 10, 0), True),
    ("Mo-Fr 08:00–12:00,Mo-Fr 14:00–19:00,Sat 09:00-18:00", datetime(2026, 12, 8, 13, 0), False),
    ("1: 06:00-10:59, 1: 17:00-19:59, 7: 06:00-10:59", datetime(2026, 12, 7, 18, 0), True),
    ("Mo-Fr 22:00-06:00", datetime(2026, 12, 9, 2, 0), True),
    ("Grille horaire sur le site", datetime(2026, 12, 6, 3, 0), None),
    (None, datetime(2026, 12, 6, 3, 0), None),
])
def test_horaires(text, when, expected):
    assert hours.is_open(text, when) is expected


def test_heure_de_fermeture_et_d_ouverture():
    h = "Mo-Fr 08:00-12:00,Mo-Fr 14:00-18:00"
    assert hours.closes_at(h, datetime(2026, 12, 8, 15, 0)) == datetime(2026, 12, 8, 18, 0)
    assert hours.opens_at(h, datetime(2026, 12, 6, 9, 0)) == datetime(2026, 12, 7, 8, 0)
    assert hours.closes_at("24/7", datetime(2026, 12, 8, 15, 0)) is None


# ---------------------------------------------------------------- fiabilité par type de prise

def _mcdo(con, ac_fresh=True):
    """Le McDo de Vallon le 6/12/2026 : 4 points DC muets depuis le 30/10, 2 points AC à jour."""
    con.execute("INSERT INTO station(id_station, name, operator, enseigne, address, lat, lon, max_kw, max_ac_kw, "
                "max_dc_kw, has_ac, has_dc, has_t2, has_ccs, n_pdc, hours, tariff_text) VALUES "
                "('FRMCDO', 'IZIVIA FAST - McDonald''s - Vallon', 'IZIVIA', '1261', '1 rue de l''Exemple, "
                "99120 Vallon', 46.03785, 2.07927, 150, 22, 150, 1, 1, 1, 1, 6, '24/7', NULL)")
    sid = con.execute("SELECT id FROM station WHERE id_station='FRMCDO'").fetchone()[0]
    con.execute("INSERT INTO station_rtree VALUES(?, 2.07927, 2.07927, 46.03785, 46.03785)", (sid,))
    old = "2026-10-30 08:29:41+00:00"
    fresh = (NOW - timedelta(hours=1)).isoformat()
    for i, (dc, etat, ts) in enumerate([(1, "inconnu", old)] * 4 + [(0, "en_service", fresh if ac_fresh else old)] * 2):
        con.execute("INSERT INTO pdc(id_pdc, id_station, power_kw, ac, dc, t2, ccs) VALUES(?,?,?,?,?,?,?)",
                    (f"MC{i}", "FRMCDO", 150 if dc else 22, 1 - dc, dc, 1 - dc, dc))
        con.execute("INSERT INTO dyn(id_pdc, etat, occupation, horodatage) VALUES(?,?,?,?)",
                    (f"MC{i}", etat, "libre" if etat == "en_service" else "inconnu", ts))
    con.commit()


def test_mcdo_points_rapides_muets_alors_que_les_lents_repondent(con, profile, rules):
    _mcdo(con)
    row = con.execute("SELECT * FROM station WHERE id_station='FRMCDO'").fetchone()
    ev = evaluate_station(con, row, profile, rules, ChargeRequest(16, 50, NOW, mode="dc"))
    rel = ev["reliability"]
    assert not rel["usable"] and rel["label"] == "à éviter"
    assert "muets depuis le 30/10" in rel["reasons"][0]
    # en AC, les points lents répondent : la station reste utilisable pour une charge lente
    ev_ac = evaluate_station(con, row, profile, rules, ChargeRequest(16, 50, NOW, mode="ac"))
    assert ev_ac["reliability"]["usable"]


def test_un_retour_terrain_ok_recent_l_emporte_sur_le_silence(con):
    dyn = [{"pdc_dc": 1, "etat": "inconnu", "horodatage": "2026-10-30T08:00:00+00:00"},
           {"pdc_dc": 0, "etat": "en_service", "occupation": "libre", "horodatage": NOW.isoformat()}]
    ok = [{"ts": (NOW - timedelta(days=2)).isoformat(), "status": "ok"}]
    assert not score_station({}, dyn, [], True, NOW, want_dc=True).usable
    assert score_station({}, dyn, ok, True, NOW, want_dc=True).usable


# ---------------------------------------------------------------- tarifs réels

EASYCHARGE = ("entre 08:00 et 20:00 : 0.30916667€ par kwh de charge, 3.75€ par heure d'occupation hors charge, "
              "entre 20:00 et 08:00 : 0.30916667€ par kwh de charge, par défaut : 0.30916667€ par kwh de charge")


def test_l_heure_limite_tombe_pile_sur_le_changement_de_tarif():
    from chargeplan.optimize import _deadline
    from zoneinfo import ZoneInfo
    p = ZoneInfo("Europe/Paris")
    start = datetime(2026, 12, 22, 20, 31, 25, tzinfo=p)
    until, why = _deadline(parse_structured(EASYCHARGE), start, datetime(2026, 12, 23, 2, 33, tzinfo=p))
    assert until == datetime(2026, 12, 23, 8, 0, tzinfo=p)      # 8 h 01 avant le 22/12/2026
    assert "dès 8 h" in why and "8 h 0" not in why


def test_texte_structure_devient_un_tarif_avec_occupation():
    t = parse_structured(EASYCHARGE)
    day, night = rates_at(t, datetime(2026, 12, 7, 9, 0)), rates_at(t, datetime(2026, 12, 7, 22, 0))
    assert day["eur_kwh"] == pytest.approx(0.309, abs=1e-3) and day["eur_h_idle"] == 3.75
    assert night["eur_h_idle"] == 0
    citeos = ("entre 07:00 et 22:00 : 0.3333€ par kwh de charge, entre 07:00 et 22:00 : 5.0€ par heure "
              "d'occupation hors charge, 0.3333€ par kwh de charge, 5.0€ par heure de charge, entre 22:00 et 07:00 : "
              "0.3333€ par kwh de charge, par défaut : 0.3333€ par kwh de charge")
    r = rates_at(parse_structured(citeos), datetime(2026, 12, 7, 12, 0))
    assert r["eur_h_charging"] == 5.0 and r["eur_h_idle"] == 5.0
    assert parse_structured("0,39 €/kWh") is None


@pytest.mark.parametrize("text,eur_kwh,session", [
    ("0,35cts/KWh", 0.35, 0.0),                       # des euros, pas 0,0035 €
    ("0,55€KWH HT", 0.66, 0.0),                       # HT converti, séparateur absent
    ("0.4916", 0.4916, 0.0),                          # nombre seul
    ("0.40\x80 / kwh", 0.40, 0.0),                    # euro mal encodé
    ("Bornes rapides: 2€ + 0.59€ / kWh", 0.59, 2.0),  # forfait de session
    ("6ct from 6am/10pm | 3ct/kwh from 10pm/6am", None, 0.0),  # incohérent : ignoré
])
def test_textes_de_tarif_reels(text, eur_kwh, session):
    p = parse_tarification(text)
    assert (p.energy_eur_kwh if p.energy_eur_kwh is None else round(p.energy_eur_kwh, 4)) == eur_kwh
    assert p.session_eur == session


def test_regle_de_reseau_sur_tous_les_champs():
    rules = load_network_rules({"networks": [{"match": {"any": "izivia fast|mcdonald"}, "dc": {"eur_kwh": 0.35}}]})
    mcdo = {"name": "IZIVIA FAST - McDonald's - Vallon", "enseigne": "1261", "operator": "IZIVIA"}
    assert match_rule(rules, mcdo, dc=True) is not None


def test_prix_du_bon_type_de_point(con, profile, rules):
    _mcdo(con)
    con.execute("UPDATE pdc SET tariff_text='0,25 €/kWh' WHERE id_station='FRMCDO' AND dc=0")
    con.execute("UPDATE pdc SET tariff_text='0,59 €/kWh' WHERE id_station='FRMCDO' AND dc=1")
    con.execute("UPDATE station SET tariff_text='0,25 €/kWh | 0,59 €/kWh' WHERE id_station='FRMCDO'")
    st = dict(con.execute("SELECT * FROM station WHERE id_station='FRMCDO'").fetchone())
    assert pricing_for(con, [], st, True, NOW)[1].energy_eur_kwh == 0.59
    assert pricing_for(con, [], st, False, NOW)[1].energy_eur_kwh == 0.25


# ---------------------------------------------------------------- noms lisibles

@pytest.mark.parametrize("st,expected", [
    ({"name": "LFR3675EVCP05", "enseigne": "Lidl France", "operator": "Lidl France",
      "address": "Avenue des Tilleuls 12, 99500, Bourg-Neuf"}, "Lidl, Avenue des Tilleuls 12 (Bourg-Neuf)"),
    ({"name": "Qwello France SAS/ae185b76-63c3-4d0f-9715-3de82818bd73", "enseigne": "Qwello France SAS",
      "operator": "Qwello GmbH | FR*QWC", "address": "3 rue de la Mairie, Valmont 71999 France"},
     "Qwello, 3 rue de la Mairie (Valmont)"),
    ({"name": "IONITY GmbH IONITY Lyon-Dagneux Sud", "enseigne": "IONITY GmbH IONITY Lyon-Dagneux Sud",
      "operator": "IONITY", "address": "A42"}, "IONITY Lyon-Dagneux Sud"),
    ({"name": "Plaine Supercharger", "enseigne": "Tesla", "operator": "Tesla", "address": ""}, "Plaine Supercharger"),
])
def test_noms_lisibles(st, expected):
    assert display_name(st) == expected


# ---------------------------------------------------------------- bornes fermées

def test_borne_fermee_ecartee_de_near(con, profile, rules):
    con.execute("UPDATE station SET hours='Mo-Fr 08:00-12:00' WHERE id_station='FRSWSE9000000001'")
    con.commit()
    sunday = datetime(2026, 12, 6, 9, 30, tzinfo=P)
    req = ChargeRequest(30, 80, sunday, mode="ac")
    ids = [e["id_station"] for e in near(con, 46.0400, 2.0880, 5, profile, rules, req)]
    assert "FRSWSE9000000001" not in ids
    closed = [e for e in near(con, 46.0400, 2.0880, 5, profile, rules, req, include_closed=True)
              if e["id_station"] == "FRSWSE9000000001"][0]
    assert closed["open"] is False and closed["price"]["notes"][0].startswith("fermée à cette heure, ouvre lun. 8 h")


def test_arret_ferme_a_l_heure_de_passage_ecarte(con, profile, rules):
    from chargeplan.geo import Route
    planning = {"reserve_pct": 15, "min_arrival_at_stop_pct": 8, "corridor_km": 3, "min_dc_kw": 50,
                "time_value_eur_h": 15, "horizon_h": 72, "max_charge_pct": 85}
    depart = datetime(2026, 12, 6, 19, 0, tzinfo=P)
    args = (con, profile, rules, Place(46.054, 2.120, "Les Granges"), Place(46.611, 1.695, "Valmont"), depart, 32.0,
            planning, lambda o, d: Route(110.0, 75.0, ROUTE, 0.8), lambda la, lo, w: 2.0)
    first = plan_trip(*args, now=depart - timedelta(hours=1))
    assert first.verdict == "stop"
    best = first.stops[0]["id_station"]
    con.execute("UPDATE station SET hours='Mo-Fr 08:00-12:00' WHERE id_station=?", (best,))
    con.commit()
    again = plan_trip(*args, now=depart - timedelta(hours=1))
    assert best not in [s["id_station"] for s in again.stops]


# ---------------------------------------------------------------- voiture

def test_charge_bloquee_ignore_les_relevés_sans_donnee_neuve():
    t0 = datetime(2026, 12, 6, 20, 0, tzinfo=timezone.utc)
    stale = [VehicleState(ts=(t0 + timedelta(minutes=10 * i)).isoformat(), soc=40, plug=1, charge_state=1.0,
                          power_kw=0.0, data_ts="2026-12-06T19:55:00+00:00") for i in range(4)]
    assert not detect_stall(stale)  # la voiture n'a rien envoyé depuis 19:55 : rien ne prouve un blocage
    fresh = [VehicleState(ts=s.ts, soc=40, plug=1, charge_state=1.0, power_kw=0.0, data_ts=s.ts) for s in stale]
    assert detect_stall(fresh)


class _Email:
    def __init__(self, i, o):
        self.id, self.obfuscated = i, o


def test_connexion_renault_avec_code_par_email(tmp_path, monkeypatch):
    from renault_api.gigya.exceptions import InvalidVerificationCodeException, PendingTwoFactorAuthenticationException
    calls = []

    class Session:
        login_token = None
        device_ids = {"gmid": "g", "ucid": "u"}

        async def login(self, email, pwd):
            calls.append("login")
            if len(calls) == 1:
                raise PendingTwoFactorAuthenticationException(403101, "tfa", "reg")
            self.login_token = "JETON"

        def set_device_ids(self, d):
            calls.append(("device", d))

        async def get_two_factor_auth_emails(self):
            return [_Email("e1", "a***@x.fr"), _Email("e2", "b***@y.fr")]

        async def request_two_factor_auth_code(self, email_id):
            calls.append(("code-envoye", email_id))

        async def complete_two_factor_auth(self, code, remember_device=True):
            if code != "123456":
                raise InvalidVerificationCodeException(400006, "bad")
            await self.login("e", "p")

    class Details:
        def get_model_label(self):
            return "SCENIC E-TECH"

        def get_model_code(self):
            return "XCB1SE"

    class Link:
        vin, vehicleDetails = "VF1XCB1SE000001", Details()

    class Account:
        account_id = "acc"

        async def get_vehicles(self):
            return type("V", (), {"vehicleLinks": [Link()]})()

    class Client:
        def __init__(self, websession, locale):
            self.session = Session()

        async def get_api_accounts(self):
            return [Account()]

    import renault_api.renault_client as rc
    monkeypatch.setattr(rc, "RenaultClient", Client)
    codes = iter(["000000", "123456"])
    prov = RenaultProvider(tmp_path / "renault.json")
    info = asyncio.run(prov.login("e", "p", ask_code=lambda attempt: next(codes),
                                  choose_email=lambda emails: emails[1].id))
    assert ("code-envoye", "e2") in calls
    saved = json.loads((tmp_path / "renault.json").read_text())
    assert saved["login_token"] == "JETON" and saved["model_code"] == "XCB1SE" and saved["device_ids"]["gmid"] == "g"
    assert "p" not in json.dumps(saved).replace("model", "").replace("acc", "")  # pas de mot de passe
    assert (tmp_path / "renault.json").stat().st_mode & 0o777 == 0o600
    assert info["vin"].startswith("VF1")


def test_jeton_expire_previent_une_fois(svc):  # noqa: F811
    from chargeplan.vehicle import VehicleAuthError

    class Dead:
        async def fetch(self):
            raise VehicleAuthError("jeton refusé")

    svc.provider = lambda: Dead()
    for _ in range(3):
        with pytest.raises(VehicleAuthError):
            asyncio.run(svc.poll_vehicle())
    titles = [t for t, *_ in svc.sent]
    assert titles.count("Reconnecte Électron libre à My Renault") == 1


# ---------------------------------------------------------------- alertes de trajet

def test_pas_d_alarme_si_la_charge_en_cours_suffit(svc):  # noqa: F811
    now = datetime.now(P).replace(second=0, microsecond=0)
    st = _state(30, 1, ts=now.astimezone(timezone.utc).isoformat(timespec="seconds"))
    store_state(svc.con, st)
    session.on_vehicle_state(svc, st, now)
    sess = session.open_session(svc.con)
    adv = json.loads(sess["advice"])
    adv.update(target_soc=80, eta_target=(now + timedelta(hours=2)).isoformat(), unplug_by=None)
    svc.con.execute("UPDATE charge_session SET advice=? WHERE id=?", (json.dumps(adv), sess["id"]))
    svc.con.commit()

    class Plan:
        verdict, soc_target, headline = "charge_before", 60, "Charge avant de partir"
        depart = (now + timedelta(hours=5)).isoformat()

    p = Plan()
    svc._covered_by_charge(p)
    assert p.verdict == "en_charge" and p.headline.startswith("En charge : 80 % prévus vers ")
    p2 = Plan()
    p2.depart = (now + timedelta(minutes=30)).isoformat()  # départ avant la fin : ≈ 42 %, pas assez
    svc._covered_by_charge(p2)
    assert p2.verdict == "charge_before"


def test_plan_signale_un_releve_ancien(svc):  # noqa: F811
    old = (datetime.now(timezone.utc) - timedelta(hours=10)).isoformat(timespec="seconds")
    store_state(svc.con, VehicleState(ts=old, soc=50, data_ts=old))
    p = svc.plan("Valmont", origin="Les Granges")
    assert p.advice[0].startswith("batterie relevée il y a 10 h (50 %)")


def test_premiere_alerte_la_veille_pas_trois_jours_avant(svc, monkeypatch):  # noqa: F811
    store_state(svc.con, VehicleState(ts=datetime.now(timezone.utc).isoformat(timespec="seconds"), soc=20))

    def trip(hours_ahead):
        dep = (datetime.now(P) + timedelta(hours=hours_ahead)).replace(second=0, microsecond=0)
        svc.con.execute("INSERT INTO planned_trip(title, place, address, lat, lon, depart_ts, round_trip) "
                        "VALUES(?,?,?,?,?,?,0)", (f"Visite {hours_ahead}", "x", "x", 46.607, 1.693, dep.isoformat()))
        svc.con.commit()

    # de jour : la nuit, une alerte attend 7 h (revue du 23/12/2026)
    monkeypatch.setattr(notify, "night", lambda now: False)
    trip(60)
    assert svc.check_agenda_and_alert() == []
    trip(20)
    sent = svc.check_agenda_and_alert()
    assert len(sent) == 1 and sent[0].startswith("Visite 20")


def test_doctor_sans_reseau(svc, monkeypatch):  # noqa: F811
    from chargeplan import doctor
    monkeypatch.setattr(irve, "resolve_sources", lambda *a, **k: {"statique": "s", "dynamique": "d"})
    res = {topic: (state, detail) for state, topic, detail in doctor.run(svc)}
    assert res["sources data.gouv.fr"][0] == "ok"
    assert res["notifications"][0] == "erreur"  # pas de sujet ntfy : aucune alerte ne partirait
    assert res["voiture"][0] == "attention" and "manuel" in res["voiture"][1]
    assert res["profil"][1].startswith("Renault Scénic E-Tech 87 kWh, 87 kWh utiles, AC 7,0 kW")


def test_batterie_froide_allonge_l_arret_rapide(con, profile, rules):
    from chargeplan.geo import Route
    planning = {"reserve_pct": 15, "min_arrival_at_stop_pct": 8, "corridor_km": 3, "min_dc_kw": 50,
                "time_value_eur_h": 15, "horizon_h": 72, "max_charge_pct": 85}
    depart = datetime(2026, 12, 6, 19, 0, tzinfo=P)

    def plan(temp):
        return plan_trip(con, profile, rules, Place(46.054, 2.120, "Les Granges"), Place(46.611, 1.695, "Valmont"), depart,
                         32.0, planning, lambda o, d: Route(110.0, 75.0, ROUTE, 0.8), lambda la, lo, w: temp,
                         now=depart - timedelta(hours=1))

    cold, mild = plan(1.0), plan(16.0)
    assert cold.stops[0]["cold_battery"] and not mild.stops[0]["cold_battery"]
    same = [s for s in cold.stops if s["id_station"] == mild.stops[0]["id_station"]]
    assert not same or same[0]["minutes"] > mild.stops[0]["minutes"]
    assert any("batterie froide" in a for a in cold.advice)


# ---------------------------------------------------------------- prix des réseaux (recherche du 6/12/2026)

def _net_rules():
    import yaml

    from chargeplan.config import PKG
    return load_network_rules(yaml.safe_load((PKG / "data" / "networks.yaml").read_text(encoding="utf-8")))


def test_prix_de_repli_seulement_si_la_borne_ne_publie_rien(con):
    rules = _net_rules()
    st = {"id_station": None, "operator": "Sowatt Solutions", "name": "X", "enseigne": "X", "address": "",
          "tariff_text": "0,54 € TTC / kWh", "tarif_ids": "[]", "free": None}
    _, simple, source, _ = pricing_for(con, rules, st, True, NOW)
    assert source == "irve_v2" and simple.energy_eur_kwh == 0.54  # la borne publie : son prix gagne
    st["tariff_text"] = "Grille tarifaire en ligne"
    _, simple, source, disp = pricing_for(con, rules, st, True, NOW)
    assert source == "réseau" and simple.energy_eur_kwh == 0.56 and simple.confidence == 0.4
    assert disp.notes[0].startswith("prix habituel du réseau")


def test_qwello_seulement_en_saone_et_loire(con):
    rules = _net_rules()
    valmont = {"id_station": None, "operator": "Qwello GmbH | FR*QWC", "name": "Qwello", "enseigne": "Qwello",
             "address": "3 rue de la Mairie, Valmont 71999 France", "tariff_text": None, "tarif_ids": "[]", "free": None}
    assert pricing_for(con, rules, valmont, False, NOW)[1].energy_eur_kwh == 0.30
    ailleurs = dict(valmont, address="1 rue X, 75011 Paris")
    assert not pricing_for(con, rules, ailleurs, False, NOW)[1].known


def test_allego_occupation_en_dc_seulement_et_plenitude_apres_une_heure():
    from chargeplan.pricing import rule_tariff
    rules = _net_rules()
    allego = match_rule(rules, {"operator": "Allego"}, dc=True)
    assert rates_at(rule_tariff(allego, True), NOW, 50)["eur_h_idle"] == pytest.approx(0.248 * 60)
    assert rates_at(rule_tariff(allego, False), NOW, 50)["eur_h_idle"] == 0
    pleni = match_rule(rules, {"operator": "Plenitude On The Road"}, dc=True, fallback=True)
    t = rule_tariff(pleni, True)
    assert rates_at(t, NOW, 30)["eur_kwh"] == 0.55 and rates_at(t, NOW, 61)["eur_kwh"] == 0.69


def test_courbe_dc_recalee_sur_les_essais(profile):
    assert 37 <= profile.charge_time_min(10, 80, 150, True) <= 41      # ADAC 39, Automobile Propre 38
    assert 35 <= profile.charge_time_min(15, 80, 150, True) <= 39      # Renault 37
    assert 42 <= profile.charge_time_min(10, 80, 150, True, cold=True) <= 49  # batterie à 5 °C : 45


# ---------------------------------------------------------------- premier vrai relevé (6/12/2026, 09:54)

def test_scenic_sans_puissance_pas_de_fausse_charge_bloquee():
    t0 = datetime(2026, 12, 6, 20, 0, tzinfo=timezone.utc)

    def seq(cs):
        return [VehicleState(ts=(t0 + timedelta(minutes=10 * i)).isoformat(), soc=40, plug=1, charge_state=cs,
                             power_kw=None, data_ts=(t0 + timedelta(minutes=10 * i)).isoformat()) for i in range(4)]

    assert not detect_stall(seq(0.3))  # « en attente de courant » : peut être une charge programmée
    assert detect_stall(seq(1.0))      # « charge en cours » et % immobile pendant 30 min : bloquée


def test_puissance_deduite_de_la_montee_du_pourcentage(svc):  # noqa: F811
    t0 = datetime(2026, 12, 6, 20, 0, tzinfo=timezone.utc)
    sess = {"start_ts": t0.isoformat(), "start_soc": 30.0, "dc": 0}
    st = VehicleState(ts="x", soc=37.0, data_ts=(t0 + timedelta(hours=1)).isoformat())
    kw = session.derived_power_kw(svc, sess, st)
    assert kw == pytest.approx(7 / 100 * 87 / 0.9, rel=1e-3)  # ≈ 6,8 kW côté borne
    assert session.derived_power_kw(svc, sess, VehicleState(ts="x", soc=31.0, data_ts=st.data_ts)) is None


def test_statut_des_actions_du_scenic(tmp_path):
    (tmp_path / "renault.json").write_text(json.dumps({"model_code": "XCB1SE"}))
    prov = RenaultProvider(tmp_path / "renault.json")
    assert prov.endpoint_status("soc-levels") == "ok"
    assert prov.endpoint_status("actions/hvac-start") == "ok"
    assert prov.endpoint_status("actions/charge-stop") == "refusé"
    # la table de renault-api bouge d'une version à l'autre (hvac-stop : absent en 0.6.3, « ok » en 0.6.4) :
    # on n'affirme que des cas stables, et « non documenté » sur un appel inventé
    assert prov.endpoint_status("actions/hvac-stop") in {"ok", "non documenté"}
    assert prov.endpoint_status("actions/appel-invente") == "non documenté"
