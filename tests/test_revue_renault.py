"""Revue du 23/12/2026 : ce que le serveur demande à Renault, et ce qu'il comprend de ses erreurs. Contre un faux serveur
Renault (connexion et voiture) sur cette machine ; aucune adresse extérieure n'est jamais appelée."""

import asyncio
import base64
import json
import time
from collections import Counter

import aiohttp
import pytest
from aiohttp import web

from chargeplan import drive, vehicle
from chargeplan.vehicle import RenaultProvider, VehicleAuthError, passing_error

QUOTA = (429, {"errors": [{"errorCode": "err.func.wired.overloaded", "errorMessage": "You have reached your quota limit"}]})


def _jwt():
    b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")  # noqa: E731
    now = int(time.time())
    return b({"alg": "none", "typ": "JWT"}) + "." + b({"exp": now + 900, "iat": now, "data.personId": "p"}) + "."


class Faux:
    def __init__(self):
        self.calls, self.mode, self.posts = Counter(), {}, []

    async def handle(self, req):
        p = req.path
        name = "jeton" if p.endswith("getJWT") else "fiche" if p.endswith("/details") else p.rsplit("/", 1)[-1]
        self.calls[name] += 1
        m = self.mode.get(name)
        if m == "muet":
            await asyncio.sleep(30)
        if isinstance(m, tuple):
            return web.json_response(m[1], status=m[0])
        if name == "jeton":
            return web.json_response({"errorCode": 0, "statusCode": 200, "id_token": _jwt()})
        if name == "fiche":
            return web.json_response({"vin": "VF1FAUX", "model": {"code": "XCB1SE", "label": "SCENIC"}, "energy": {"code": "ELEC"}})
        if req.method == "POST":
            self.posts.append(name)
            return web.json_response({"data": {"type": "x", "id": "g", "attributes": {}}})
        a = {"battery-status": {"timestamp": "2027-01-05T20:00:00Z", "batteryLevel": 60, "plugStatus": 0, "chargingStatus": 0.4},
             "cockpit": {"totalMileage": 1000}, "location": {"gpsLatitude": 45.0, "gpsLongitude": 5.0},
             "hvac-status": {"hvacStatus": "off", "internalTemperature": 10}}.get(name)
        return web.json_response({"data": {"id": "V", "attributes": a}} if a else {"socMin": 15, "socTarget": 80})


@pytest.fixture
def renault(tmp_path, monkeypatch):
    """`renault(scenario)` : joue un scénario (une coroutine qui reçoit le faux serveur et le fournisseur)."""
    import renault_api.const as C
    vehicle._KEPT.clear()
    (tmp_path / "renault.json").write_text(json.dumps(
        {"login_token": "faux", "account_id": "acc", "vin": "VF1FAUX", "model_code": "XCB1SE", "locale": "fr_FR"}))
    vrai, sommeil = aiohttp.ClientSession._request, asyncio.sleep

    async def garde(self, method, url, **k):
        assert "127.0.0.1" in str(url), "adresse extérieure refusée"
        return await vrai(self, method, url, **k)
    monkeypatch.setattr(aiohttp.ClientSession, "_request", garde)
    monkeypatch.setattr(vehicle.asyncio, "sleep", lambda s: sommeil(min(s, 0.01) if s < 10 else s))

    def play(scenario):
        async def tout():
            faux = Faux()
            app = web.Application()
            app.router.add_route("*", "/{t:.*}", faux.handle)
            runner = web.AppRunner(app, shutdown_timeout=0.1)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
            monkeypatch.setitem(C.AVAILABLE_LOCALES, "fr_FR", {
                C.CONF_GIGYA_URL: url + "/gigya", C.CONF_GIGYA_APIKEY: "k", C.CONF_KAMEREON_URL: url + "/kam",
                C.CONF_KAMEREON_APIKEY: "k"})
            try:
                return await scenario(faux, lambda: RenaultProvider(tmp_path / "renault.json"))
            finally:
                await runner.cleanup()
        return asyncio.run(tout())
    return play


def test_le_jeton_et_la_fiche_servent_plusieurs_fois(renault):
    async def s(f, prov):
        await prov().fetch()
        f.calls.clear()
        await prov().peek()
        assert dict(f.calls) == {"battery-status": 1}
        f.calls.clear()
        await prov().fetch()
        assert sum(f.calls.values()) == 4
        f.calls.clear()
        await prov().hvac_start(21)
        assert dict(f.calls) == {"hvac-start": 1}
    renault(s)


def test_un_nouveau_jeton_de_connexion_est_pris_tout_de_suite(renault, tmp_path):
    async def s(f, prov):
        await prov().peek()
        d = json.loads((tmp_path / "renault.json").read_text())
        (tmp_path / "renault.json").write_text(json.dumps({**d, "login_token": "autre"}))
        f.calls.clear()
        await prov().peek()
        assert f.calls["jeton"] == 1
    renault(s)


@pytest.mark.parametrize("code, sorte", [(403013, "auth"), (403005, "auth"), (403048, "quota"), (500001, "panne")])
def test_les_erreurs_du_service_de_connexion(renault, code, sorte):
    async def s(f, prov):
        f.mode["jeton"] = (200, {"errorCode": code, "errorDetails": "détail", "statusCode": code // 1000})
        for appel in (prov().fetch, prov().peek, lambda: prov().hvac_start(21)):
            with pytest.raises(Exception) as x:
                await appel()
            e = x.value
            assert isinstance(e, VehicleAuthError) == (sorte == "auth"), repr(e)
            assert drive.is_quota_error(e) == (sorte == "quota"), repr(e)
            assert passing_error(e) == (sorte != "auth"), repr(e)
    renault(s)


def test_un_acces_revoque_se_refait_a_l_essai_suivant(renault):
    async def s(f, prov):
        await prov().peek()
        f.mode["battery-status"] = (401, {"errors": [{"errorCode": "err.func.wired.unauthorized", "errorMessage": "non"}]})
        with pytest.raises(Exception) as x:
            await prov().peek()
        assert passing_error(x.value) and not isinstance(x.value, VehicleAuthError)
        f.mode.clear()
        f.calls.clear()
        assert (await prov().peek()).soc == 60 and f.calls["jeton"] == 1
    renault(s)


def test_renault_muet_ne_bloque_pas_cinq_minutes(renault, monkeypatch):
    monkeypatch.setattr(vehicle, "TIMEOUT_S", 0.3)

    async def s(f, prov):
        f.mode["hvac-start"] = "muet"
        t = time.monotonic()
        with pytest.raises(Exception) as x:
            await prov().hvac_start(21)
        assert time.monotonic() - t < 3 and passing_error(x.value)
    renault(s)


def test_un_quota_sur_le_kilometrage_se_voit(renault):
    async def s(f, prov):
        f.mode["cockpit"] = QUOTA
        p = prov()
        st = await p.fetch()
        assert st.soc == 60 and p.slowed
        assert f.calls["cockpit"] == 1 and f.calls["location"] == 0   # on n'insiste pas
    renault(s)


def test_panne_ou_refus():
    from renault_api.kamereon import exceptions as k
    info = aiohttp.RequestInfo(url="http://x", method="GET", headers={}, real_url="http://x")
    assert passing_error(aiohttp.ClientResponseError(info, (), status=503)) and passing_error(asyncio.TimeoutError())
    assert passing_error(k.InvalidUpstreamException("err.tech.500", "x")) and passing_error(ConnectionResetError())
    assert not passing_error(k.ForbiddenException("err.func.wired.forbidden", "x")) and not passing_error(ValueError("x"))
