"""La voiture de démonstration (`vehicle.provider: demo`) : elle vit toute seule, sans rien envoyer nulle part."""

import asyncio
from datetime import datetime, timezone

from chargeplan import demo, profiles
from chargeplan.vehicle import CHARGE_ENDED, VehicleState, store_state

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)


def _at(monkeypatch, iso):
    monkeypatch.setattr(demo, "_now", lambda: datetime.fromisoformat(iso))


def _state(con, iso, soc, plug=0, cs=0.0, power=None, km=5000):
    store_state(con, VehicleState(ts=iso, soc=soc, plug=plug, charge_state=cs, power_kw=power, mileage_km=km))


def test_premier_releve_puis_profil_de_la_r5(svc, monkeypatch):  # noqa: F811
    svc.cfg["vehicle"].update(provider="demo", profile="auto")
    _at(monkeypatch, "2026-12-09T09:00:00+00:00")
    st = asyncio.run(svc.poll_vehicle())
    assert st.soc == 64 and st.plug == 0 and (st.lat, st.lon) == demo.CENTER and st.autonomy_km == 202
    assert asyncio.run(svc.import_charge_history()) >= 20
    cap = profiles.capacity_from_charges(svc.con.execute("SELECT soc_start, soc_end, kwh FROM charge_history").fetchall())
    assert 52 <= cap <= 55
    assert svc.profile.id == "renault_5_etech_52" and svc.profile.chosen["model_code"] == "R5E1VE"
    s = svc.home_summary()
    assert s["can"]["demo"] and s["can"]["limit"] and s["can"]["hvac"] and s["can"]["horn"]


def test_elle_roule_le_jour_et_se_branche_le_soir(svc, monkeypatch):  # noqa: F811
    p = demo.DemoProvider(svc.con)
    _state(svc.con, "2026-12-09T07:00:00+00:00", 40.0)              # 8 h à Paris
    _at(monkeypatch, "2026-12-09T11:00:00+00:00")                   # midi
    st = asyncio.run(p.fetch())
    assert st.soc == 37.0 and st.mileage_km > 5000 and st.plug == 0
    _state(svc.con, "2026-12-09T16:50:00+00:00", 29.5)              # 17 h 50, sous 30 %
    _at(monkeypatch, "2026-12-09T19:00:00+00:00")                   # 20 h : branchée depuis 18 h, en charge AC
    st = asyncio.run(p.fetch())
    assert st.plug == 1 and st.charge_state == demo.CHARGING and st.power_kw == demo.AC_KW and st.soc > 35
    assert st.charge_remaining_min > 0
    store_state(svc.con, st)
    _at(monkeypatch, "2026-12-10T04:00:00+00:00")                   # 5 h : pleine à la limite, encore branchée
    st = asyncio.run(p.fetch())
    assert st.soc == 80 and st.plug == 1 and st.charge_state == CHARGE_ENDED
    store_state(svc.con, st)
    _at(monkeypatch, "2026-12-10T07:30:00+00:00")                   # 8 h 30 : débranchée, repartie
    st = asyncio.run(p.fetch())
    assert st.plug == 0 and st.soc < 80


def test_commandes_sans_rien_envoyer(svc, monkeypatch):  # noqa: F811
    p = demo.DemoProvider(svc.con)
    assert asyncio.run(p.set_limit(83)) == 85 and asyncio.run(p.set_limit(20)) == 55 and asyncio.run(p.get_limit()) == 55
    _at(monkeypatch, datetime.now(timezone.utc).replace(microsecond=0).isoformat())
    asyncio.run(p.hvac_start())
    assert asyncio.run(p.fetch()).hvac_status == "on"
    asyncio.run(p.hvac_stop())
    assert asyncio.run(p.fetch()).hvac_status == "off"
    assert p.endpoint_status("actions/hvac-stop") == "ok" and p.endpoint_status("charge-stop") == "non documenté"


def test_le_bilan_de_la_demonstration_a_des_prix(svc):  # noqa: F811
    """Un curieux ouvre d'abord la démonstration : « prix inconnu » à chaque recharge ne montre rien du bilan."""
    svc.cfg["vehicle"].update(provider="demo")
    asyncio.run(svc.import_charge_history())
    ch = svc.charge_history(180)
    assert len(ch) > 15 and all(5 < c["paid_eur"] < 30 for c in ch)
    svc.annotate_charge(ch[0]["start_ts"], paid_eur=3.5)       # un prix noté à la main reste
    asyncio.run(svc.import_charge_history())
    assert svc.charge_history(180)[0]["paid_eur"] == 3.5
