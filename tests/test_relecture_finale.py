"""Ce qu'a trouvé la relecture du dernier lot, le 24/12/2026 avant l'aube : la saisie à la main, une base où rien ne s'écrit, des
réglages qui changeaient de sens. Données inventées."""

import asyncio
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from chargeplan import db, drive, notify, nudges, patterns, pricing, session, stats, weekly
from chargeplan.config import wrong_types
from chargeplan.geo import Route
from chargeplan.vehicle import VehicleState, latest_state, store_state

from .test_pointage import plein  # noqa: F401  (fixture réutilisée)
from .test_revue_calculs import P
from .test_revue_charge import iso, sessions
from .test_v2 import svc  # noqa: F401  (fixture réutilisée)

UTC = timezone.utc


def pose(s, t, soc, plug=0, etat=0.0, km=1000, **kw):
    st = VehicleState(**{"ts": iso(t), "data_ts": iso(t), "soc": soc, "plug": plug, "charge_state": etat, "mileage_km": km, "lat": 46.04, "lon": 2.088,
                         **kw})
    store_state(s.con, st)
    session.on_vehicle_state(s, st, t)
    return st


# ---- le % écrit à la main n'est pas un relevé
def test_saisie_apres_une_charge_perdue_de_vue(svc):  # noqa: F811
    """Renault se tait pendant la charge ; il débranche, roule et écrit 45 % : l'appli disait « En charge », sans alerte."""
    now = datetime.now(UTC)
    for k in range(5):
        pose(svc, now - timedelta(minutes=180 - 8 * k), 50 + k, plug=1, etat=1.0, charge_remaining_min=200)
    svc.set_soc(45)
    st = latest_state(svc.con)
    assert (st.soc, st.plugged, st.charging, st.mileage_km, st.lat) == (45, False, False, 1000, 46.04)


def test_la_saisie_ne_fait_pas_un_trajet_sans_conso(svc):  # noqa: F811
    """Arrivé, il écrit 60 % ; Renault revient : 100 km pour 2 % donnaient 1,7 kWh aux 100."""
    now = datetime.now(UTC)
    pose(svc, now - timedelta(hours=8), 80)
    svc.set_soc(60)
    svc.con.execute("UPDATE vehicle_state SET ts=? WHERE soc=60", (iso(now - timedelta(hours=6)),))
    pose(svc, now - timedelta(hours=2), 58, km=1100, lat=46.9)
    stats.extract_drives(svc.con, svc.profile.usable_kwh)
    r = svc.con.execute("SELECT km, soc_start, soc_end FROM drive").fetchall()
    assert [tuple(x) for x in r] == [(100, 80, 58)]


def test_la_saisie_ne_fait_ni_rouler_ni_garer_la_voiture(svc):  # noqa: F811
    now = datetime.now(UTC)
    pose(svc, now - timedelta(minutes=14), 62)
    svc.set_soc(59)
    assert drive.rolling(svc, now) is False   # sa clim sautait
    svc.con.execute("UPDATE vehicle_state SET ts=?, data_ts=? WHERE soc=62", (iso(now - timedelta(hours=5)),) * 2)
    assert patterns.stays(svc.con, None) == []   # cinq heures au même endroit que personne n'a vues


# ---- Renault rend un état d'avant
def test_un_etat_ancien_ne_demande_pas_un_releve_complet(svc):  # noqa: F811
    """Plus bas de 8 points parce qu'il date d'une demi-heure : un relevé complet, ignoré ensuite, et cela à chaque question."""
    now = datetime.now(UTC)
    for k, soc in ((40, 44), (30, 52), (10, 60)):
        pose(svc, now - timedelta(minutes=k), soc, plug=1, etat=1.0, charge_remaining_min=100 - soc)
    svc.cfg["vehicle"]["provider"] = "renault"
    avant = iso(now - timedelta(minutes=30))

    class R:
        async def peek(self):
            return VehicleState(ts=iso(now), data_ts=avant, soc=52, plug=1, charge_state=1.0, charge_remaining_min=48)
    svc.provider = lambda: R()
    assert asyncio.run(svc.peek_vehicle()) is False
    assert latest_state(svc.con).soc == 60 and len(sessions(svc)) == 1


# ---- réglages : un sens ne change pas à la lecture
@pytest.mark.parametrize("ecrit, lu", [
    ({"evening": {"enabled": 0}}, False), ({"comfort": {"dry_run": 1}}, True), ({"agenda": {"dedicated": "true"}}, True),
    ({"weekly": {"enabled": "false"}}, False), ({"evening": {"enabled": None}}, False),
    ({"vehicle": {"peek_minutes": False}}, 0), ({"fuel": {"l_100": None}}, 0), ({"vehicle": {"peek_minutes": None}}, 0),
    ({"planning": {"eve_time": 0}}, 0), ({"planning": {"eve_time": False}}, False), ({"planning": {"eve_time": None}}, None),
    ({"planning": {"eve_time": 1085}}, "18:05")])
def test_un_reglage_valable_garde_son_sens(ecrit, lu):
    out, bad = wrong_types(ecrit)
    (bloc, d), = out.items()
    (_, v), = d.items()
    assert v == lu and type(v) is type(lu) and bad == []


@pytest.mark.parametrize("ecrit", [{"evening": {"time": 20}}, {"evening": {"time": 72000}}, {"vehicle": {"poll_minutes": None}},
                                   {"evening": {"enabled": 2}}, {"vehicle": {"poll_minutes": True}}])
def test_un_reglage_impossible_se_dit(ecrit):
    out, bad = wrong_types(ecrit)
    assert len(bad) == 1 and list(out.values()) == [{}]


# ---- le fichier public des tarifs est rempli à la main
@pytest.mark.parametrize("seuil", ["80 %", [80], {}, True, -1])
def test_un_seuil_d_affluence_illisible_ne_casse_pas_la_recherche(seuil):
    def note(v):
        return pricing.congestion_note(pricing.tariff_from_rows([{"tarif_id": "essai", "element_index": 0, "restrictions": json.dumps({"min_vehicle_soc": v}),
                                                                  "price_components": json.dumps([{"type": "CONGESTION_TIME", "price": 30.0}])}]))
    assert note(80).startswith("en cas d'affluence et de batterie au-dessus de 80 %")
    assert note(seuil).startswith("en cas d'affluence : jusqu'à")


# ---- une base où rien ne s'écrit
def test_une_alerte_deja_dite_ne_repart_pas_quand_la_base_se_ferme(svc, plein):  # noqa: F811
    assert notify.once(svc.con, "essai:avant") is True
    plein(True)
    assert notify.once(svc.con, "essai:avant") is False


def test_la_memoire_d_une_panne_reste_a_sa_voiture(tmp_path):
    """Rangée par numéro de connexion, que Python réutilise, elle faisait taire l'alerte d'une voiture ajoutée ensuite."""
    a, b = db.connect(tmp_path / "a.sqlite"), db.connect(tmp_path / "b.sqlite")
    for con in (a, b):
        con.execute("PRAGMA query_only=ON")
        assert [notify.once(con, "essai:meme") for _ in range(2)] == [True, False]
        assert con.said == {"essai:meme"}


def test_apres_la_panne_l_alerte_est_notee_et_tue(svc, plein):  # noqa: F811
    plein(True)
    assert notify.once(svc.con, "essai:p") is True
    plein(False)
    assert notify.once(svc.con, "essai:p") is False
    assert svc.con.execute("SELECT COUNT(*) FROM alert_sent WHERE key='essai:p'").fetchone()[0] == 1
    assert notify.once(svc.con, "essai:p") is False


def test_un_doublon_ne_garde_pas_la_base_pour_lui(svc):  # noqa: F811
    notify.once(svc.con, "essai:d")
    notify.once(svc.con, "essai:d")
    assert svc.con.in_transaction is False   # l'import des bornes, à côté, attendait 30 s puis échouait


def test_note_mais_ni_envoye_ni_garde_se_retente(svc, monkeypatch):  # noqa: F811
    svc.cfg["notify"]["topic"] = "essai"

    def rate(*a, **k):
        raise sqlite3.OperationalError("database or disk is full")
    monkeypatch.setattr(notify, "send", lambda *a, **k: False)
    monkeypatch.setattr(notify, "schedule", rate)
    assert notify.deliver(svc.con, svc.cfg["notify"], "essai:n", "Charge coupée", "") is False
    monkeypatch.setattr(notify, "send", lambda *a, **k: True)
    assert notify.deliver(svc.con, svc.cfg["notify"], "essai:n", "Charge coupée", "") is True


def test_l_alerte_d_un_depart_proche_part_meme_base_muette(svc, plein):  # noqa: F811
    """Le jour du trajet se notait avant les alertes : à moins d'une heure du départ, l'erreur les arrêtait toutes."""
    from chargeplan import chain
    now = datetime.now(P)
    pose(svc, now, 20)
    svc.route_fn = lambda o, d: Route(180.0, 120, [o, d], 0.8)
    svc.temp_fn = lambda *a: 10.0
    trajet = {"id": "c1", "source": "agenda", "uid": "c1", "title": "Valmont", "where": "47.054,2.120", "arrive_by": False, "all_day": False,
              "depart": (now + timedelta(minutes=50)).isoformat(), "round_trip": False, "invited": False, "reminded": True}

    def liste(h, n, w=True):
        out = [dict(trajet)]
        chain.plan_all(svc, out, n)
        return out
    svc._upcoming_trip_list = liste
    svc.sent.clear()
    plein(True)
    assert len(svc.check_agenda_and_alert(now)) == 1 and len(svc.sent) == 1


def test_un_rappel_perime_ne_bloque_pas_les_suivants(svc, plein):  # noqa: F811
    now = datetime.now(P)
    notify.schedule(svc.con, "a:perime", now - timedelta(hours=2), "À débrancher avant 8 h", "", expires=now - timedelta(hours=1))
    notify.schedule(svc.con, "b:utile", now - timedelta(minutes=1), "Débranche maintenant", "")
    svc.sent.clear()
    plein(True)
    assert notify.send_due(svc.con, svc.cfg["notify"], now) == ["b:utile"]


def test_le_rappel_de_la_veille_et_la_question_ne_se_repetent_pas(svc, plein):  # noqa: F811
    now = datetime.now(P).replace(hour=18, minute=5, second=0, microsecond=0)
    pose(svc, now, 40)
    svc.cfg["planning"].update(eve_time="18:00", eve_until="22:00")
    svc.upcoming_trip_list = lambda *a, **k: [{"id": "c1", "source": "agenda", "title": "Valmont", "reminded": True,
                                               "depart": (now + timedelta(days=1)).replace(hour=9, minute=0).isoformat()}]
    svc.sent.clear()
    plein(True)
    for k in range(3):
        nudges.eve_tick(svc, now + timedelta(minutes=5 * k))
    assert len(svc.sent) == 1
    svc.sent.clear()
    for _ in range(3):
        try:
            weekly.ask(svc, now)
        except Exception:  # noqa: BLE001  (la tâche de fond note l'erreur et recommence plus tard)
            pass
    assert len(svc.sent) <= 1


@pytest.mark.parametrize("ecrire", [lambda c: db.set_meta(c, "essai", "1"),
                                    lambda c: c.executemany("INSERT INTO meta VALUES(?, ?)", [("a", "1"), ("b", "2")])])
def test_un_verrou_trop_long_ne_condamne_pas_la_base(tmp_path, ecrire):
    """L'écriture refusée laissait sa transaction ouverte ; la lecture suivante la figeait sur un état dépassé, et plus rien ne
    s'écrivait jusqu'au redémarrage du serveur."""
    con = db.connect(tmp_path / "a.sqlite")
    con.execute("PRAGMA busy_timeout=50")
    autre = sqlite3.connect(tmp_path / "a.sqlite", isolation_level=None)
    autre.execute("BEGIN IMMEDIATE")
    autre.execute("INSERT INTO meta VALUES('x', '1')")
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        ecrire(con)
    con.execute("SELECT * FROM meta").fetchall()
    autre.execute("COMMIT")
    db.set_meta(con, "apres", "oui")
    assert db.get_meta(con, "apres") == "oui" and db.get_meta(con, "x") == "1"


def test_une_erreur_ne_defait_pas_ce_qui_etait_deja_ecrit(tmp_path):
    con = db.connect(tmp_path / "a.sqlite")
    con.execute("INSERT INTO meta VALUES('avant', '1')")
    with pytest.raises(sqlite3.OperationalError):
        con.execute("INSERT INTO table_absente VALUES(1)")
    con.commit()
    assert db.get_meta(con, "avant") == "1"


@pytest.mark.parametrize("ecrire, erreur", [
    (lambda c: c.execute("DELETE FROM departure WHERE id=?", (99999999999999999999,)), OverflowError),
    (lambda c: c.execute("INSERT INTO meta VALUES('deja', '2')"), sqlite3.IntegrityError)])
def test_aucune_ecriture_refusee_ne_laisse_sa_transaction_ouverte(tmp_path, ecrire, erreur):
    """Un numéro démesuré dans une adresse : 422 pour l'appelant, et une transaction ouverte pour tous les autres."""
    con = db.connect(tmp_path / "a.sqlite")
    db.set_meta(con, "deja", "1")
    with pytest.raises(erreur):
        ecrire(con)
    assert con.in_transaction is False


def test_un_numero_demesure_ne_bloque_pas_la_base(svc):  # noqa: F811
    from fastapi.testclient import TestClient

    from chargeplan.api import create_app
    client = TestClient(create_app(svc, with_jobs=False))
    for route in ("/api/departure/", "/api/v1/climate/departure/", "/api/v1/programs/"):
        assert client.delete(route + "9" * 20).status_code == 422, route
        assert svc.con.in_transaction is False, route


# ---- la suite d'une saisie
def test_renault_revenu_apres_une_saisie_n_annonce_pas_un_trajet(svc):  # noqa: F811
    """Garé, il écrit 60 % ; dix minutes après, Renault rend l'arrivée : 100 km « en route » en dix minutes."""
    now = datetime.now(UTC)
    pose(svc, now - timedelta(hours=2), 80)
    svc.set_soc(60)
    svc.con.execute("UPDATE vehicle_state SET ts=? WHERE soc=60", (iso(now - timedelta(minutes=10)),))
    pose(svc, now, 58, km=1100, lat=47.3)
    assert drive.state(svc, now + timedelta(seconds=20))["moving"] is False


@pytest.mark.parametrize("prise, part", [(None, True), (1, True), (0, False)])
def test_le_rappel_accepte_survit_a_une_saisie(svc, prise, part):  # noqa: F811
    """Il écrit le % pendant une panne de Renault : « viens la débrancher » était annulé sans un mot. Prise inconnue, il sonne."""
    now = datetime.now(UTC)
    for k in range(5):
        pose(svc, now - timedelta(minutes=60 - 8 * k), 50 + k, plug=1, etat=1.0, charge_remaining_min=200)
    sid = session.open_session(svc.con)["id"]
    nudges.remind_unplug(svc, sid, until=now + timedelta(minutes=30), now=now)
    svc.set_soc(60)
    svc.con.execute("UPDATE vehicle_state SET plug=? WHERE soc=60", (prise,))
    svc.sent.clear()
    tard = now + timedelta(minutes=31)
    notify.send_due(svc.con, svc.cfg["notify"], tard, None, lambda c, r: nudges.check(svc, c, r, tard))
    assert bool(svc.sent) is part
