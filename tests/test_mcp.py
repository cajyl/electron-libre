"""Le programme MCP (23/12/2026), avec un vrai client MCP d'un côté et le vrai serveur de l'autre : rien n'est imité entre les deux."""

import json
import shlex
import stat

import httpx
import pytest

pytest.importorskip("mcp")

from mcp import Client  # noqa: E402

from chargeplan import cli, devices, mcp_server, weekly  # noqa: E402

from .test_ia import _charge, _day, api, bearer, s  # noqa: E402, F401  (fixtures réutilisées)
from .test_v2 import svc  # noqa: E402, F401

SERVEUR = "https://voiture.exemple"
LIRE = {"voitures", "trajets", "simuler_trajet", "bornes", "bornes_favorites", "bilan_du_mois"}
NOTER = {"noter_prix_paye", "noter_tarif", "noter_trajet"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def fichier(tmp_path, monkeypatch):
    f = tmp_path / "ia" / "mcp.json"
    monkeypatch.setenv("ELECTRON_LIBRE_MCP", str(f))
    return f


@pytest.fixture
def reseau(api):  # noqa: F811
    """Le vrai serveur, joint sans réseau."""
    return httpx.ASGITransport(app=api.app)


@pytest.fixture
def relie(s, fichier, reseau):  # noqa: F811
    code, _ = devices.new_pairing(s.con, role=devices.ASSISTANT)
    mcp_server.link(devices.assistant_url(SERVEUR, code), "Claude sur Mac", reseau)
    return mcp_server.build(mcp_server.Remote(transport=reseau))


async def _call(server, name, **args):
    async with Client(server) as c:
        return await c.call_tool(name, args)


@pytest.mark.anyio
async def test_les_outils_et_ce_qu_ils_disent_d_eux(relie):
    async with Client(relie) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    assert set(tools) == LIRE | NOTER
    for n, t in tools.items():
        assert t.description and t.title
        assert t.annotations.read_only_hint is (n in LIRE), n
    assert all(tools[n].annotations.destructive_hint is False for n in NOTER)
    # aucun outil ne parle de commander la voiture
    assert not [n for n in tools if any(w in n for w in ("clim", "limite", "klaxon", "feux", "regl"))]


@pytest.mark.anyio
async def test_la_voiture_telle_que_le_serveur_la_montre(relie):
    r = await _call(relie, "voitures")
    assert not r.is_error
    assert r.structured_content["cars"][0]["battery_pct"] == 62
    assert json.loads(r.content[0].text)["today"] == r.structured_content["today"]


@pytest.mark.anyio
async def test_simuler_puis_noter_un_trajet(s, relie):  # noqa: F811
    q = {"lieu": "Valmont", "jour": _day(1).date().isoformat(), "heure": "10:00", "aller_retour": True}
    r = await _call(relie, "simuler_trajet", **q)
    assert r.structured_content["trip"]["distance_km"] == 30 and r.structured_content["trip"]["round_trip"]
    assert s.con.execute("SELECT count(*) FROM planned_trip").fetchone()[0] == 0
    r = await _call(relie, "noter_trajet", **q, titre="Dîner")
    assert "Dîner" in r.structured_content["detail"]
    assert s.con.execute("SELECT source FROM planned_trip").fetchone()[0] == weekly.BY_AI


@pytest.mark.anyio
async def test_noter_un_prix_et_un_tarif(s, relie):  # noqa: F811
    debut = _charge(s)
    assert not (await _call(relie, "noter_prix_paye", debut=debut, euros_ttc=12.4)).is_error
    again = await _call(relie, "noter_prix_paye", debut=debut, euros_ttc=20)
    assert again.is_error and "12,40" in again.content[0].text and "remplacer" in again.content[0].text
    assert not (await _call(relie, "noter_prix_paye", debut=debut, euros_ttc=20, remplacer=True)).is_error
    r = await _call(relie, "noter_tarif", id_station="FRSWSE9000000001", euros_kwh=0.38, euros_minute=0.1, minute_de="08:00", minute_a="20:00")
    assert not r.is_error, r.content
    rule = json.loads(s.con.execute("SELECT rule FROM my_tariff").fetchone()[0])
    assert rule["windows"] == [{"from": "08:00", "to": "20:00", "eur_min": 0.1}]


@pytest.mark.anyio
async def test_les_bornes_les_trajets_et_le_bilan(relie):
    r = await _call(relie, "bornes", autour_de="Les Granges", type_de_charge="rapide", nombre=3)
    assert r.structured_content["stations"][0]["fast"]
    for n in ("bornes_favorites", "trajets", "bilan_du_mois"):
        assert not (await _call(relie, n)).is_error, n


@pytest.mark.anyio
async def test_les_refus_arrivent_en_clair(s, relie):  # noqa: F811
    r = await _call(relie, "simuler_trajet", lieu="Valmont", jour="2020-01-01", heure="10:00")
    assert r.is_error and "déjà passé" in r.content[0].text
    r = await _call(relie, "simuler_trajet", lieu="Valmont", jour="samedi", heure="10:00")
    assert r.is_error
    r = await _call(relie, "trajets", voiture=9)
    assert r.is_error and "voiture" in r.content[0].text
    s.garage.revoke_device(1)
    r = await _call(relie, "voitures")
    assert r.is_error and "Appareils" in r.content[0].text


@pytest.mark.anyio
async def test_serveur_injoignable_ou_pas_encore_relie(relie, fichier):  # noqa: F811
    def coupe(request):
        raise httpx.ConnectError("adresse interne à ne pas répéter")
    r = await _call(mcp_server.build(mcp_server.Remote(transport=httpx.MockTransport(coupe))), "voitures")
    assert r.is_error and "ne répond pas" in r.content[0].text and "adresse interne" not in r.content[0].text
    fichier.unlink()
    r = await _call(mcp_server.build(mcp_server.Remote()), "voitures")
    assert r.is_error and "--relier" in r.content[0].text


# ---------------------------------------------------------------- relier
def test_relier_garde_la_cle_dans_un_fichier_a_soi(s, fichier, reseau, capsys):  # noqa: F811
    code, _ = devices.new_pairing(s.con, role=devices.ASSISTANT)
    mcp_server.link(devices.assistant_url(SERVEUR, code), "Claude sur Mac", reseau)
    d = json.loads(fichier.read_text())
    assert d["server"] == SERVEUR and d["key"].startswith("el_")
    assert stat.S_IMODE(fichier.stat().st_mode) == 0o600
    assert d["key"] not in capsys.readouterr().out
    assert [(x["name"], x["role"]) for x in devices.listing(s.con)] == [("Claude sur Mac", "assistant")]


def test_la_commande_affichee_par_le_serveur_relie_l_ia(s, fichier, reseau, capsys, monkeypatch):  # noqa: F811
    """`chargeplan pair --ia` : la ligne à recopier, telle qu'affichée, donne une clé qui ne commande rien."""
    monkeypatch.setattr(cli, "_svc", lambda _: s)
    cli.main(["pair", "--ia", "--server", SERVEUR])
    ligne = next(x for x in capsys.readouterr().out.splitlines() if "--relier" in x)
    cmd = shlex.split(ligne)
    assert cmd[:3] == ["chargeplan", "mcp", "--relier"]
    mcp_server.link(cmd[3], "Claude", reseau)
    assert [x["role"] for x in devices.listing(s.con)] == ["assistant"]


def test_le_lien_d_un_iphone_est_refuse_sans_etre_consomme(s, fichier, reseau):  # noqa: F811
    """Une clé de téléphone commande la voiture : elle ne doit jamais finir dans les mains d'une IA."""
    code, _ = devices.new_pairing(s.con)
    for url in (devices.pair_url(SERVEUR, code), devices.assistant_url(SERVEUR, code)):
        with pytest.raises(mcp_server.LinkError):
            mcp_server.link(url, "Claude", reseau)
    assert not fichier.exists() and devices.listing(s.con) == []
    assert devices.claim(s.con, code, "iPhone")   # il sert encore à l'iPhone


def test_un_lien_faux_ou_perime(s, fichier, reseau):  # noqa: F811
    for url in ("bonjour", "https://voiture.exemple/#/relier?c=x", devices.assistant_url(SERVEUR, "faux-code-inconnu")):
        with pytest.raises(mcp_server.LinkError) as e:
            mcp_server.link(url, "Claude", reseau)
        assert "Relier une IA" in str(e.value) and "QR" not in str(e.value)
    assert not fichier.exists()


def test_la_ligne_de_commande_relie_et_dit_la_suite(s, fichier, reseau, capsys, monkeypatch):  # noqa: F811
    code, _ = devices.new_pairing(s.con, role=devices.ASSISTANT)
    monkeypatch.setattr(mcp_server, "TRANSPORT", reseau)
    # le programme qui vient de relier, pas un autre `chargeplan` trouvé dans le PATH (vu sur le Mac le 23/12/2026)
    ici = fichier.with_name("chargeplan")
    ici.parent.mkdir(exist_ok=True)
    ici.touch()
    monkeypatch.setattr("sys.argv", [str(ici)])
    monkeypatch.setattr("shutil.which", lambda name: "/ailleurs/chargeplan")
    cli.main(["mcp", "--relier", devices.assistant_url(SERVEUR, code), "--nom", "Claude sur Mac"])
    out = capsys.readouterr().out
    assert "claude mcp add" in out and fichier.exists()
    assert str(ici) in out and "/ailleurs/" not in out


def test_le_serveur_donne_le_lien_d_une_ia(s, api):  # noqa: F811
    api.headers.update(bearer("cle-principale-de-test-longue-de-quarante-caracteres"))
    p = api.post("/api/v1/pairing", json={"assistant": True, "origin": SERVEUR}).json()
    assert p["url"].startswith("electronlibre://ia?") and p["web_url"] == p["url"]
