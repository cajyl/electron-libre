"""L'icône de l'appli (le colibri plié, 28/12/2026) : chaque format annoncé existe, à sa taille, et l'écran d'accueil sait le lire."""
import re
import struct
from pathlib import Path

import chargeplan

ROOT = Path(chargeplan.__file__).parent
APP = ROOT / "static" / "app"


def _png(path: Path) -> tuple[int, int, bool]:
    """Largeur, hauteur, transparence possible."""
    d = path.read_bytes()
    assert d[:8] == b"\x89PNG\r\n\x1a\n", f"{path.name} n'est pas un PNG"
    w, h = struct.unpack(">II", d[16:24])
    return w, h, d[25] in (4, 6) or b"tRNS" in d[:4096]


def _file(url: str) -> Path:
    assert url.startswith("/static/"), url
    return ROOT / url[1:]


def test_le_manifeste_annonce_des_images_qui_existent_a_leur_taille():
    import json
    icons = json.loads((APP / "manifest.webmanifest").read_text())["icons"]
    assert {i.get("purpose", "any") for i in icons} == {"any", "maskable"}
    for i in icons:
        w, h, _ = _png(_file(i["src"]))
        assert f"{w}x{h}" == i["sizes"], i["src"]


def test_ecran_d_accueil_de_l_iphone_un_png_opaque():
    """iOS ne lit pas un SVG ici, et met du noir derrière une image transparente."""
    for page in (APP / "index.html", ROOT / "static" / "rappel.html"):
        url = re.search(r'rel="apple-touch-icon" href="([^"]+)"', page.read_text())[1]
        w, h, see_through = _png(_file(url))
        assert (w, h, see_through) == (180, 180, False), page.name


def test_aucune_page_ne_cite_une_image_absente():
    for page in (APP / "index.html", ROOT / "static" / "rappel.html"):
        for url in re.findall(r'<link rel="[^"]*icon" href="([^"]+)"', page.read_text()):
            assert _file(url).is_file(), f"{page.name} : {url}"
    assert not (APP / "icon.svg").exists()   # l'ancienne icône


def test_aucune_image_publiee_ne_porte_de_note_cachee():
    """Un rendu laisse sa date, sa durée et parfois un chemin du poste dans le fichier (28/12/2026)."""
    repo = ROOT.parent
    images = [*APP.glob("*.png"), *repo.glob("ios/AppIcon.icon/Assets/*.png"),
              *repo.glob("android/automotive/src/main/res/mipmap-*/*.png"), repo / "docs/public/icone.png"]
    assert images
    for f in images:
        d, i, kinds = f.read_bytes(), 8, set()
        while i < len(d):
            n = struct.unpack(">I", d[i:i + 4])[0]
            kinds.add(d[i + 4:i + 8])
            i += n + 12
        assert not kinds & {b"tEXt", b"iTXt", b"zTXt", b"eXIf", b"tIME"}, f.name
