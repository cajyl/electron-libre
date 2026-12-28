"""Revue complète de la nuit du 23 au 24/12/2026 : un essai par défaut corrigé, vu échouer avant."""

import pytest
import yaml

from chargeplan.config import load_config


# ---- 10.1 : une config sans dossier de données prenait en silence celui d'une autre installation
def test_les_donnees_restent_a_cote_de_la_config(tmp_path, monkeypatch):
    ailleurs = tmp_path / "autre"
    (ailleurs / "data").mkdir(parents=True)
    monkeypatch.chdir(ailleurs)          # on lance la commande depuis le dossier d'une autre installation
    ici = tmp_path / "neuve"
    ici.mkdir()
    (ici / "config.yaml").write_text(yaml.safe_dump({"data_dir": "./data"}))
    assert load_config(str(ici / "config.yaml")).data_dir == (ici / "data").resolve()


@pytest.mark.parametrize("profil", ["profiles/renault_scenic_etech_87.yaml"])
def test_les_profils_fournis_se_trouvent_toujours(tmp_path, monkeypatch, profil):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text(yaml.safe_dump({"vehicle": {"profile": profil}}))
    assert load_config(str(tmp_path / "config.yaml")).profile().usable_kwh == 87


# ---- 10.4, 10.14 : ce que voient les services publics gratuits
def _espion(reponse):
    import httpx
    vus = []

    def handler(request):
        vus.append(request)
        return httpx.Response(200, json=reponse)
    return vus, httpx.MockTransport(handler)


def test_la_position_exacte_ne_part_pas_a_l_ign():
    """Une commune n'a pas besoin de la place de parking : trois décimales, une centaine de mètres."""
    from chargeplan import geo
    import httpx
    vus, tr = _espion({"features": [{"properties": {"city": "Valmont"}}]})
    assert geo.reverse(45.123456, 5.987654, httpx.Client(transport=tr))["city"] == "Valmont"
    assert dict(vus[0].url.params)["lat"] == "45.123" and dict(vus[0].url.params)["lon"] == "5.988"


def test_la_meteo_ne_recoit_pas_la_position_exacte():
    from chargeplan import geo
    import httpx
    vus, tr = _espion({})
    geo.weather_now(45.123456, 5.987654, client=httpx.Client(transport=tr))
    assert vus and all(len(dict(v.url.params)[k].partition(".")[2]) <= 2 for v in vus for k in ("latitude", "longitude"))


def test_le_serveur_dit_qui_il_est_sans_rien_dire_de_toi():
    from chargeplan import net
    ua = net.client(timeout=5).headers["user-agent"]
    assert ua.startswith("electron-libre/") and "github.com/cajyl/electron-libre" in ua


def test_les_tuiles_de_la_carte_disent_d_ou_elles_viennent():
    """OpenStreetMap demande un Referer ; le reste de l'appli n'en envoie pas."""
    from pathlib import Path

    from chargeplan import security
    js = (Path(security.__file__).parent / "static/app/app.js").read_text()
    tuile = js[js.index("L.tileLayer("):][:260]
    assert "referrerPolicy: 'strict-origin-when-cross-origin'" in tuile
    assert security.SECURITY_HEADERS["Referrer-Policy"] == "no-referrer"
