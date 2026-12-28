"""Retour du 22/12/2026, 21 h : « le nombre de fois où tu branches, que tu te casses et que la borne ne fonctionne pas, je ne
peux pas me permettre, le lendemain, de me dire que ça n'a pas chargé ». Rien n'est dit « en charge » sans une nouvelle
récente de la voiture, et tout arrêt se dit au moment où il arrive."""

import asyncio
from datetime import datetime, timedelta, timezone

from chargeplan import api_v1, db, drive, insights, jobs, notify, nudges, push, session
from chargeplan.vehicle import VehicleState, latest_state, store_state

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)
from .test_vraie_charge import AC, T0, releve


def capture(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send", lambda cfg, title, body, prio=3, *a, **k: sent.append((title, body, prio)) or True)
    return sent


def charge(svc, n=4, soc=54):  # noqa: F811
    """Une charge normale à 7 kW : un point toutes les 7 min. Rend l'heure et le % du dernier relevé."""
    db.set_meta(svc.con, "vehicle:limit", "100")
    for k in range(n):
        t = T0 + timedelta(minutes=7 * k)
        releve(svc, t, soc + k, 1.0, remaining=395 - 9 * k)
    return t, soc + n - 1


def test_sans_nouvelle_ce_n_est_plus_en_charge(svc, monkeypatch):  # noqa: F811
    sent = capture(monkeypatch)
    t, soc = charge(svc)
    assert session.speed(svc, now=t + timedelta(minutes=15))["status"] == "charging"
    late = t + timedelta(minutes=40)
    v = session.speed(svc, now=late)
    assert v["status"] == "silent" and v["kw"] is None and "depuis" in v["label"] and v["tone"] == "warn"
    g = api_v1.glance(svc, late)
    assert g.charge.status == "silent" and g.charge.eta_target is None and g.charge.seen
    assert "nouvelle" in insights.brief(svc, late)["title"] and insights.brief(svc, late)["tone"] != "charge"
    # le serveur le dit une seule fois par silence, et fort
    db.set_meta(svc.con, "vehicle:last_ok", late.astimezone(timezone.utc).isoformat(timespec="seconds"))
    session.watch(svc, late)
    session.watch(svc, late + timedelta(minutes=5))
    told = [x for x in sent if "nouvelle" in x[0]]
    assert len(told) == 1 and told[0][2] == 5 and f"{soc} %" in told[0][1]
    # la voiture reparle : la charge est de nouveau sûre
    releve(svc, late + timedelta(minutes=6), soc + 3, 1.0, remaining=300)
    assert session.speed(svc, now=late + timedelta(minutes=7))["status"] == "charging"


def test_renault_en_panne_ne_reveille_pas(svc, monkeypatch):  # noqa: F811
    """Renault muet n'est pas une charge arrêtée : c'est dit, sans sonner."""
    sent = capture(monkeypatch)
    t, _ = charge(svc)
    db.set_meta(svc.con, "vehicle:last_ok", t.astimezone(timezone.utc).isoformat(timespec="seconds"))
    session.watch(svc, t + timedelta(minutes=40))
    told = [x for x in sent if "nouvelle" in x[0]]
    assert len(told) == 1 and "Renault ne répond plus" in told[0][1] and told[0][2] == 2


def test_pas_d_alarme_de_silence_en_fin_de_charge(svc, monkeypatch):  # noqa: F811
    sent = capture(monkeypatch)
    t, _ = charge(svc, soc=80)            # l'objectif est déjà passé
    session.watch(svc, t + timedelta(minutes=60))
    assert not [x for x in sent if "nouvelle" in x[0]]


def test_une_charge_tres_lente_n_est_pas_un_silence(svc):  # noqa: F811
    """À 2 kW, un point prend 27 min : le silence d'une charge lente dont on connaît la vitesse est normal."""
    db.set_meta(svc.con, "vehicle:limit", "100")
    for k in range(4):
        t = T0 + timedelta(minutes=27 * k)
        releve(svc, t, 53 + k, 1.0, remaining=1400 - 27 * k)
    assert session.speed(svc, now=t + timedelta(minutes=30))["status"] == "charging"


def test_une_voiture_qui_parle_peu_n_alarme_pas_a_chaque_fois(svc, monkeypatch):  # noqa: F811
    """Une autre Renault peut n'envoyer qu'une nouvelle par demi-heure : une alerte au pire, pas une par silence."""
    db.set_meta(svc.con, "vehicle:limit", "100")
    sent = capture(monkeypatch)
    for k in range(5):
        t = T0 + timedelta(minutes=30 * k)
        releve(svc, t, 40 + 5 * k, 1.0, remaining=300 - 30 * k)
        db.set_meta(svc.con, "vehicle:last_ok", (t + timedelta(minutes=29)).astimezone(timezone.utc).isoformat())
        session.watch(svc, t + timedelta(minutes=29))
    assert len([x for x in sent if "nouvelle" in x[0]]) == 1


def test_viens_la_debrancher_part_meme_sans_nouvelle(svc, monkeypatch):  # noqa: F811
    t, _ = charge(svc)
    sid = session.open_session(svc.con)["id"]
    nudges.remind_unplug(svc, sid, minutes=90, now=t)
    sent = capture(monkeypatch)
    svc.reminders_tick(t + timedelta(minutes=91))
    assert any("ébranche" in x[0] or "ébranche" in x[1] for x in sent)


def test_la_borne_coupe_en_pleine_nuit(svc, monkeypatch):  # noqa: F811
    t, soc = charge(svc)
    sent = capture(monkeypatch)
    t1 = t + timedelta(minutes=5)
    releve(svc, t1, soc, 0.3, remaining=300)
    svc.reminders_tick(t1 + timedelta(minutes=1))
    assert not sent                       # une coupure d'une minute ne réveille personne
    releve(svc, t1 + timedelta(minutes=2), soc, 0.3, remaining=300)
    svc.reminders_tick(t1 + timedelta(minutes=4))
    assert len(sent) == 1 and f"arrêtée à {soc} %" in sent[0][0] and sent[0][2] == 5
    # le courant revient, puis coupe encore : on le redit
    releve(svc, t1 + timedelta(minutes=10), soc, 1.0, remaining=290)
    t2 = t1 + timedelta(minutes=20)
    releve(svc, t2, soc + 1, 0.3, remaining=280)
    releve(svc, t2 + timedelta(minutes=2), soc + 1, 0.3, remaining=280)
    svc.reminders_tick(t2 + timedelta(minutes=4))
    assert len(sent) == 2 and f"arrêtée à {soc + 1} %" in sent[1][0]


def test_coupure_qui_se_repare_seule(svc, monkeypatch):  # noqa: F811
    t, soc = charge(svc)
    sent = capture(monkeypatch)
    releve(svc, t + timedelta(minutes=5), soc, 0.3, remaining=300)
    releve(svc, t + timedelta(minutes=7), soc, 1.0, remaining=300)
    svc.reminders_tick(t + timedelta(minutes=12))
    assert not [x for x in sent if "arrêtée" in x[0]]


def test_terminee_loin_de_l_objectif_est_un_arret(svc, monkeypatch):  # noqa: F811
    """La borne met fin à la charge à 57 % : la voiture dit « terminée », et c'est montré comme un arrêt, pas une fin."""
    t, soc = charge(svc)
    sent = capture(monkeypatch)
    t1 = t + timedelta(minutes=5)
    releve(svc, t1, soc, 0.2, remaining=300)
    v = session.speed(svc, now=t1)
    assert v["status"] == "waiting" and v["tone"] == "bad"
    releve(svc, t1 + timedelta(minutes=2), soc, 0.2, remaining=300)
    svc.reminders_tick(t1 + timedelta(minutes=4))
    assert [x[0] for x in sent] == [f"La charge s'est arrêtée à {soc} %"]
    # la limite réglée dans la voiture atteinte : une vraie fin
    db.set_meta(svc.con, "vehicle:limit", str(soc))
    assert session.speed(svc, now=t1 + timedelta(minutes=5))["status"] == "ended"


def test_les_premieres_minutes_on_attend_le_courant(svc):  # noqa: F811
    db.set_meta(svc.con, "vehicle:limit", "100")
    releve(svc, T0, 53, 0.3)
    v = session.speed(svc, now=T0 + timedelta(minutes=1))
    assert v["status"] == "waiting" and v["tone"] == "wait" and "attend" in v["label"]
    assert "attend" in insights.brief(svc, T0 + timedelta(minutes=1))["title"]
    assert session.speed(svc, now=T0 + timedelta(minutes=5))["tone"] == "bad"


def test_le_message_de_charge_ne_part_que_si_ca_charge(svc, monkeypatch):  # noqa: F811
    db.set_meta(svc.con, "vehicle:limit", "100")
    sent = capture(monkeypatch)
    releve(svc, T0, 53, 1.0, remaining=395)
    releve(svc, T0 + timedelta(minutes=1), 53, 0.3, remaining=395)
    svc.reminders_tick(T0 + timedelta(minutes=2))
    assert not [x for x in sent if x[0].startswith("Ça charge")]
    releve(svc, T0 + timedelta(minutes=6), 53, 1.0, remaining=395)
    releve(svc, T0 + timedelta(minutes=8), 53, 1.0, remaining=393)
    svc.reminders_tick(T0 + timedelta(minutes=9))
    ok = [x for x in sent if x[0].startswith("Ça charge")]
    assert len(ok) == 1 and "kW" in ok[0][0]


# ---------------------------------------------------------------- voir vite : la petite question à Renault
def renault(svc, monkeypatch, batterie):  # noqa: F811
    """Un faux compte Renault : `batterie` est ce que rend la petite question ; les relevés complets sont comptés."""
    calls = {"peek": 0, "full": 0}

    class P:
        async def peek(self):
            calls["peek"] += 1
            if isinstance(batterie["st"], Exception):
                raise batterie["st"]
            return batterie["st"]

        async def fetch(self):
            calls["full"] += 1
            return batterie["st"]

        supports_limit = False
    monkeypatch.setattr(svc, "provider", lambda: P())
    svc.cfg["vehicle"]["provider"] = "renault"
    return calls


def etat(t, soc, plug, state):
    ts = t.astimezone(timezone.utc).isoformat(timespec="seconds")
    return VehicleState(ts=ts, data_ts=ts, soc=soc, plug=plug, charge_state=state, lat=AC[0], lon=AC[1], mileage_km=1000)


def test_un_branchement_se_voit_en_cinq_minutes(svc, monkeypatch):  # noqa: F811
    now = datetime.now(timezone.utc)
    old = etat(now - timedelta(hours=2), 53, 0, 0.4)
    store_state(svc.con, old)
    b = {"st": old}
    calls = renault(svc, monkeypatch, b)
    w = jobs.VehicleWatch(last=1000, peek=1000)
    assert drive.peek_minutes(svc, now) == 5
    assert asyncio.run(jobs.vehicle_tick(svc, w, now=1000 + 299)) == "rien" and calls == {"peek": 0, "full": 0}
    assert asyncio.run(jobs.vehicle_tick(svc, w, now=1000 + 301)) == "rien" and calls == {"peek": 1, "full": 0}
    b["st"] = etat(now, 53, 1, 0.3)       # elle vient d'être branchée, sans courant
    assert asyncio.run(jobs.vehicle_tick(svc, w, now=1000 + 602)) == "relevé" and calls == {"peek": 2, "full": 1}
    assert session.open_session(svc.con) and latest_state(svc.con).waiting
    assert drive.peek_minutes(svc, datetime.now(timezone.utc)) == 2   # et on regarde de près


def test_pendant_la_charge_une_seule_demande_suffit(svc, monkeypatch):  # noqa: F811
    now = datetime.now(timezone.utc)
    store_state(svc.con, etat(now - timedelta(minutes=40), 60, 1, 1.0))
    b = {"st": etat(now, 61, 1, 1.0)}
    b["st"].lat = b["st"].lon = b["st"].mileage_km = None
    calls = renault(svc, monkeypatch, b)
    assert asyncio.run(svc.peek_vehicle()) == "léger" and calls["full"] == 0
    st = latest_state(svc.con)
    assert st.soc == 61 and st.lat == AC[0] and st.mileage_km == 1000   # garée : la position et le compteur sont gardés


def test_une_petite_question_ratee_ne_fait_pas_de_bruit(svc, monkeypatch):  # noqa: F811
    store_state(svc.con, etat(datetime.now(timezone.utc), 60, 0, 0.4))
    renault(svc, monkeypatch, {"st": RuntimeError("panne")})
    assert asyncio.run(svc.peek_vehicle()) is None
    assert db.get_meta(svc.con, "vehicle:failures", "0") == "0"


def test_petites_questions_coupees(svc):  # noqa: F811
    svc.cfg["vehicle"]["peek_minutes"] = 0
    assert drive.peek_minutes(svc) is None


# ---------------------------------------------------------------- ce que l'écran verrouillé reçoit
def test_l_activite_dit_branchee_puis_en_charge(svc):  # noqa: F811
    db.set_meta(svc.con, "vehicle:limit", "100")
    st = releve(svc, T0, 53, 0.3)
    _, a, _ = push.charge_view(svc, st, T0 + timedelta(minutes=1))
    assert a["status"] == "waiting" and a["tone"] == "wait" and a["speed"] is None
    t = T0 + timedelta(minutes=2)
    for k in range(3):
        st = releve(svc, t + timedelta(minutes=7 * k), 53 + k, 1.0, remaining=395 - 9 * k)
    _, a, _ = push.charge_view(svc, st, t + timedelta(minutes=15))
    assert a["speed"].endswith(" kW") and len(a["speed"]) <= 8   # la Dynamic Island n'a la place que pour ça
    assert a["status"] == "charging" and a["startSOC"] == 53 and a["seen"] and a["since"]
    _, a, _ = push.charge_view(svc, st, t + timedelta(minutes=60))
    assert a["status"] == "silent" and a["etaTarget"] is None


def test_le_verdict_se_lit_a_voix_haute(svc):  # noqa: F811
    db.set_meta(svc.con, "vehicle:limit", "100")
    releve(svc, T0, 53, 0.3)
    assert "aucun courant" in session.verdict(svc, T0 + timedelta(minutes=6)).lower()
    releve(svc, T0 + timedelta(minutes=8), 53, 1.0, remaining=395)
    said = session.verdict(svc, T0 + timedelta(minutes=9))
    assert said.startswith("Oui, ça charge") and "kW" in said and "borne" not in said   # aucun lieu, lisible verrouillé
    assert session.verdict(svc, T0 + timedelta(minutes=70)).startswith("Je ne peux pas")


def test_quand_renault_freine_personne_ne_le_questionne(svc, monkeypatch):  # noqa: F811
    """« Est-ce que ça charge ? » répété (Siri, une automatisation) ne contourne pas la pause demandée par Renault."""
    from fastapi.testclient import TestClient

    from chargeplan.api import create_app
    now = datetime.now(timezone.utc)
    store_state(svc.con, etat(now - timedelta(minutes=3), 60, 1, 1.0))
    calls = renault(svc, monkeypatch, {"st": etat(now, 61, 0, 0.4)})
    c = TestClient(create_app(svc, with_jobs=False))
    drive.quota_hit(svc)
    r = c.post("/api/v1/vehicle/check")
    assert r.status_code == 200 and r.json()["detail"] and calls == {"peek": 0, "full": 0}
    assert asyncio.run(svc.peek_vehicle()) is None and calls["peek"] == 0
    # la pause finie, la question repart, une seule fois en 30 s, bouton « relever » compris
    db.set_meta(svc.con, "vehicle:quota_until", (now - timedelta(minutes=1)).isoformat(timespec="seconds"))
    svc.cooldown.last.clear()
    assert c.post("/api/v1/vehicle/check").status_code == 200 and calls == {"peek": 1, "full": 1}
    assert c.post("/api/v1/vehicle/check").status_code == 200 and calls == {"peek": 1, "full": 1}
    assert c.post("/api/vehicle/poll").status_code == 429 and calls == {"peek": 1, "full": 1}


def test_l_ilot_perdu_est_rouvert(svc, monkeypatch):  # noqa: F811
    """Une mise à jour de l'appli ferme les activités, iOS les retire au bout de 8 h : la charge ne reste pas sans signe.
    Fermée à la main, elle ne revient pas."""
    from fastapi.testclient import TestClient

    from chargeplan.api import create_app

    from .test_direct import _ready, _st
    c = TestClient(create_app(svc, with_jobs=False))

    def reveil(install, n):
        r = c.post("/api/v1/push", json={"bundle": "com.exemple.el", "env": "production", "start_tokens": {"charge": "11" * 32},
                                         "install": install, "activities_enabled": True, "activities": {"charge": n, "trip": 0}})
        assert r.status_code == 200

    def ouvertures(soc):
        fake.sent.clear()
        asyncio.run(push.after_state(svc, _st(svc, 0, soc, plug=1)))
        return len([s for s in fake.sent if s["payload"]["aps"].get("event") == "start"])
    reveil("A", 0)
    fake = _ready(svc, monkeypatch)
    st = _st(svc, 1, 40, plug=1)
    session.on_vehicle_state(svc, st)
    asyncio.run(push.after_state(svc, st))
    assert len([s for s in fake.sent if s["payload"]["aps"].get("event") == "start"]) == 1
    reveil("A", 1)
    reveil("A", 0)                                   # balayée par toi : elle ne revient pas
    assert ouvertures(41) == 0
    reveil("B", 0)                                   # nouvelle version installée : rouverte, une seule fois
    assert ouvertures(42) == 1 and ouvertures(43) == 0
    reveil("C", 0)
    reveil("C", 1)                                   # l'appli vient de la rouvrir elle-même : pas de doublon
    assert ouvertures(44) == 0
    did = push.devices(svc.con)[0]["device_id"]
    db.set_meta(svc.con, f"push:started_ts:{did}:charge", (datetime.now(timezone.utc) - timedelta(hours=8, minutes=5)).isoformat())
    assert ouvertures(45) == 0                       # toujours là, pour ce qu'on en sait
    reveil("C", 0)                                   # iOS l'a retirée au bout de 8 h
    assert ouvertures(46) == 1 and ouvertures(47) == 0


def _iphone(svc, monkeypatch):  # noqa: F811
    """Un iPhone relié, avec tous ses jetons ; rend (client, faux Apple, réveil de l'appli)."""
    from fastapi.testclient import TestClient

    from chargeplan.api import create_app

    from .test_direct import _ready
    c = TestClient(create_app(svc, with_jobs=False))

    def reveil(n):
        assert c.post("/api/v1/push", json={
            "bundle": "com.exemple.el", "env": "production", "device_token": "aa" * 32, "widgets_token": "bb" * 32,
            "start_tokens": {"charge": "11" * 32}, "install": "A", "activities_enabled": True,
            "activities": {"charge": n, "trip": 0}}).status_code == 200
    reveil(0)
    return c, _ready(svc, monkeypatch), reveil


def test_l_iphone_est_reveille_des_que_l_etat_change(svc, monkeypatch):  # noqa: F811
    """22/12/2026 : débranchée puis rebranchée en 5 min au même %, l'écran verrouillé gardait la charge d'avant et le widget
    son vieux chiffre. Une fin perdue en route ne se répète pas : le réveil, lui, attend l'iPhone."""
    from .test_direct import _st
    _, fake, _ = _iphone(svc, monkeypatch)

    def passe(soc, plug, minutes=0):
        fake.sent.clear()
        st = _st(svc, minutes, soc, plug=plug)
        session.on_vehicle_state(svc, st)
        asyncio.run(push.after_state(svc, st))
        kinds = [s["type"] for s in fake.sent]
        return kinds.count("background"), kinds.count("widgets")
    assert passe(53, 1, 6) == (1, 1)
    assert passe(53, 1, 5) == (0, 0)        # rien de neuf : on ne dérange pas l'iPhone
    assert passe(53, 0, 4) == (1, 1)        # débranchée, même %, moins d'un quart d'heure après
    assert passe(53, 1, 3) == (1, 1)        # rebranchée
    assert passe(54, 1, 2) == (0, 1)        # le % seul : le widget tout de suite, l'appli au plus tous les quarts d'heure


def test_une_ouverture_jamais_arrivee_est_refaite_une_fois(svc, monkeypatch):  # noqa: F811
    from .test_direct import _st
    _, fake, reveil = _iphone(svc, monkeypatch)
    did = push.devices(svc.con)[0]["device_id"]

    def ouvertures(soc):
        fake.sent.clear()
        asyncio.run(push.after_state(svc, _st(svc, 0, soc, plug=1)))
        return len([s for s in fake.sent if s["payload"]["aps"].get("event") == "start"])

    def vieillir():
        db.set_meta(svc.con, f"push:started_ts:{did}:charge", (datetime.now(timezone.utc) - timedelta(minutes=4)).isoformat())
    session.on_vehicle_state(svc, _st(svc, 1, 40, plug=1))
    assert ouvertures(40) == 1
    reveil(0)                               # à l'instant : elle est peut-être encore en route
    assert ouvertures(41) == 0
    vieillir()
    reveil(0)                               # 4 min après, l'iPhone n'en a toujours aucune : on recommence
    assert ouvertures(42) == 1
    vieillir()
    reveil(0)                               # une seule fois : au-delà, c'est qu'elle a été balayée
    assert ouvertures(43) == 0
