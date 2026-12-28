#!/usr/bin/env python3
"""Exporte la version publique d'Électron libre vers un autre dossier, et refuse s'il reste une trace personnelle.

    python scripts/export_public.py ../electron-libre-public

- Ne copie que la liste blanche ci-dessous (code, applis, profils, prix publics, documentation publique).
- Cherche dans chaque fichier copié les traces interdites : celles de `data/traces-interdites.txt` (une expression
  régulière par ligne, jamais versionné : adresse, plaque, numéro de série, noms de lieux et de personnes, adresse
  du serveur...) et les formes de secrets ci-dessous. Une seule trace trouvée : rien n'est gardé, et le rapport
  donne le fichier, la ligne et le numéro de la trace, jamais la valeur elle-même.
- Le dossier cible est vidé (sauf son `.git`) puis rempli : on y fait ensuite un commit à part, sans l'historique
  du dépôt privé.
"""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# ce qui part dans le dépôt public (motifs relatifs à la racine)
ALLOW = [
    "chargeplan/**", "ios/**", "android/**", "tests/**", "profiles/**", "scripts/export_public.py", "scripts/copie_base.py",
    "README.md", "README.fr.md", "SECURITY.md", "PRIVACY.md", "CONTRIBUTING.md", "LICENSE", "docs/API.md",
    "docs/public/**", ".github/**",
    "docs/PROFILS-SOURCES.md",
    "Dockerfile", "docker-compose.yml", ".dockerignore", ".gitignore", "pyproject.toml",
    "config.example.yaml", "mes_prix.example.yaml", "requirements.lock", "requirements-build.lock",
]
# jamais, même dans un dossier autorisé (fichiers générés, réglages du poste, données)
DENY = [
    "ios/ElectronLibre.xcodeproj/**", "ios/Config/Generated/**", "ios/Config/Signing.local.xcconfig", "ios/build/**",
    "android/local.properties", "android/electron.properties", "android/.gradle/**", "android/.kotlin/**",
    "android/build/**", "android/automotive/build/**", "**/__pycache__/**", "**/*.pyc", "**/.DS_Store",
    "**/*.sqlite", "**/*.sqlite-*", "**/xcuserdata/**", "**/*.xcuserstate",
    # Dependabot ne suit que le dépôt privé : ses mises à jour arrivent au public par l'export, pas par des
    # demandes de fusion ouvertes là-bas, que personne ne pourrait fusionner sans faire diverger les deux
    ".github/dependabot.yml",
]
# formes de secrets, cherchées partout en plus des traces personnelles
SECRETS = [
    r"CHARGEPLAN_API_TOKEN\s*=\s*\S{8,}", r"CHARGEPLAN_NTFY_TOKEN\s*=\s*\S{8,}", r"Bearer\s+[A-Za-z0-9_\-]{20,}",
    r"calendar\.google\.com/calendar/ical/[^\s\"']*private", r"\btk_[a-z0-9]{20,}\b", r"\bel_[A-Za-z0-9_\-]{30,}\b",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----", r"[a-z0-9-]\.ts\.net\b",  # un vrai nom de tailnet ; « <tailnet>.ts.net » reste permis
]


# les seuls fichiers binaires publiés (relus à l'œil avant d'entrer ici : une image peut montrer une plaque, une
# carte du domicile) ; tout autre binaire refuse l'export (revue de sécurité du 16/12/2026)
BINARIES = {
    "android/gradle/wrapper/gradle-wrapper.jar", "docs/public/accueil.png", "docs/public/apercu.png",
    "docs/public/social.png",
    # l'icône, le colibri plié (28/12/2026), et ses formats tirés par ios/tools/icones.sh
    "docs/public/icone.png", "ios/AppIcon.icon/Assets/animal-jour.png", "ios/AppIcon.icon/Assets/animal-nuit.png",
    "ios/AppIcon.icon/Assets/ombre.png", "chargeplan/static/app/favicon.png", "chargeplan/static/app/icon-180.png",
    "chargeplan/static/app/icon-192.png", "chargeplan/static/app/icon-512.png", "chargeplan/static/app/icon-maskable.png",
    "android/automotive/src/main/res/mipmap-xxxhdpi/ic_launcher_foreground.png",
    "android/automotive/src/main/res/mipmap-xxxhdpi/ic_launcher_monochrome.png",
    "ios/Assets.xcassets/VoitureDessin.imageset/voiture.png",  # la voiture dessinée de l'appli web, sans marque
    "ios/Widgets/Assets.xcassets/VoitureActivite.imageset/voiture.png",  # la même, pour l'écran verrouillé
}


# des mots du calendrier qui ne disent rien de personne
AGENDA_COMMON = {"Trajet", "Séjour", "Aller", "Retour", "Abonnement", "Stationnement", "France", "Voiture", "Charge", "Chez",
                 "Place", "Avenue", "Chemin", "Route", "Impasse", "Gare", "Parking", "Fin", "Rue", "Les", "Des", "Aux", "Une", "Mon", "Ski",
                 "Départ", "Arrivée", "Électron", "Libre"}   # « Trajet ajouté depuis Électron libre », écrit par l'appli


def tracked() -> list[str]:
    """Les fichiers versionnés seulement : un fichier oublié dans un dossier publié (capture, export, note) ne part
    pas sans avoir été commité, donc relu."""
    out = subprocess.run(["git", "ls-files", "--cached", "-z"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    return sorted({p for p in out.split("\0") if p})


def wanted(path: str) -> bool:
    return any(fnmatch.fnmatch(path, p) for p in ALLOW) and not any(fnmatch.fnmatch(path, p) for p in DENY)


def traces() -> list[re.Pattern]:
    f = ROOT / "data" / "traces-interdites.txt"
    if not f.exists():
        sys.exit("data/traces-interdites.txt manquant : sans lui, l'export ne peut rien garantir. Voir le README.")
    lines = [ln.strip() for ln in f.read_text(encoding="utf-8").splitlines()]
    return [re.compile(ln, re.I) for ln in lines if ln and not ln.startswith("#")] + [re.compile(s) for s in SECRETS]


def agenda_words() -> list[re.Pattern]:
    """Les noms propres du calendrier de la voiture (lieux, personnes), relus à chaque export : une liste écrite à la main
    avait laissé partir un vrai séjour dans un test (vu le 23/12/2026). Sans calendrier lu, l'export s'arrête : il ne
    peut rien garantir. L'adresse du calendrier est un secret, elle n'apparaît dans aucune erreur."""
    from chargeplan import agenda
    from chargeplan.config import load_config
    url = load_config(os.environ.get("CHARGEPLAN_CONFIG") or str(ROOT / "config.yaml"))["agenda"]["ical_url"]
    if not url:
        sys.exit("Export arrêté : pas d'adresse de calendrier dans config.yaml, impossible de chercher ses noms propres.")
    raw, why = "", ""
    try:
        raw = re.sub(r"\r?\n[ \t]", "", agenda._fetch(url))
    except Exception as e:  # noqa: BLE001
        why = type(e).__name__
    if "BEGIN:VCALENDAR" not in raw:
        sys.exit(f"Export arrêté : le calendrier n'a pas pu être lu ({why or 'réponse inattendue'}).")
    pats = words_of(raw)
    if not pats:
        sys.exit("Export arrêté : aucun nom propre trouvé dans le calendrier, ce n'est pas normal.")
    return pats


def words_of(raw: str) -> list[re.Pattern]:
    """Tout mot à majuscule des titres, lieux et descriptions, dès trois lettres (« Zoé ») ; les mots ordinaires se rangent à la main dans
    AGENDA_COMMON : mieux vaut un export refusé pour rien qu'un nom qui passe."""
    text = " ".join(re.sub(r"\\[nN]", " ", m.group(1)) for m in re.finditer(r"(?m)^(?:SUMMARY|LOCATION|DESCRIPTION)[^:\r\n]*:([^\r\n]*)", raw))
    words = set(re.findall(r"(?<![A-Za-zÀ-ÿ])[A-ZÀ-Ý][A-Za-zÀ-ÿ]{2,}", text)) - AGENDA_COMMON
    return [re.compile(rf"(?<![A-Za-zÀ-ÿ]){re.escape(w)}(?![A-Za-zÀ-ÿ])") for w in sorted(words)]


class Near:
    """Un nombre à une centaine de mètres d'une latitude ou d'une longitude à toi, quel que soit l'arrondi et quel que soit le signe
    (« 5.123 W » vaut « -5.123 ») : un refus pour rien vaut mieux qu'une adresse qui passe."""

    NUMBER = re.compile(r"(?<![\d.])\d{1,3}\.\d{3,}")
    TOLERANCE = 0.0016     # un millième de degré, plus l'arrondi du nombre écrit

    def __init__(self, value: float):
        self.value = abs(value)

    def search(self, line: str) -> bool:
        return any(abs(float(n) - self.value) <= self.TOLERANCE for n in self.NUMBER.findall(line))


def around(points) -> list[Near]:
    return [Near(v) for v in sorted({v for p in points for v in p if v is not None})]


def my_places(cfg=None) -> list[Near]:
    """La maison, les lieux enregistrés, les destinations, les recharges et les endroits où la voiture s'est garée, d'après les bases de
    ce Mac (celle de chaque voiture). Rien n'est affiché."""
    from chargeplan import db
    from chargeplan.config import load_config
    from chargeplan.service import Service
    cfg = cfg or load_config(os.environ.get("CHARGEPLAN_CONFIG") or str(ROOT / "config.yaml"))
    if not Path(cfg.db_path).is_file():
        sys.exit("Export arrêté : pas de base sur ce Mac, impossible de chercher tes lieux.")
    svc = Service(cfg)
    home = svc.home_place()
    if not home:
        sys.exit("Export arrêté : la position de la maison est inconnue, impossible de la chercher.")
    points = [(home.lat, home.lon)]
    for path in [cfg.db_path, *sorted(Path(cfg.data_dir).glob("voitures/*/chargeplan.sqlite"))]:
        con = svc.con if path == cfg.db_path else db.connect(path, cfg.db_path)     # illisible : l'erreur arrête l'export
        for table in ("place", "planned_trip", "charge_session", "vehicle_state"):
            # au dix-millième (une dizaine de mètres) : une voiture garée envoie cent fois la même position
            points += con.execute(f"SELECT DISTINCT round(lat, 4), round(lon, 4) FROM {table} WHERE lat IS NOT NULL").fetchall()
    return around(points)


def mark(target: Path) -> Path:
    """Posé à côté d'un export réussi : la preuve qu'on peut vider ce dossier-là. À côté, pour ne pas partir dans la copie publique."""
    return target.parent / f".{target.name}.export-electron-libre"


def refusal(target: Path) -> str | None:
    """L'export vide le dossier cible : seulement s'il n'existe pas, s'il est vide, ou s'il vient d'un export."""
    if target == ROOT or ROOT in target.parents or target in ROOT.parents:
        return "le dossier cible doit être hors du dépôt privé, et ne pas le contenir"
    if target.exists() and (not target.is_dir() or any(target.iterdir())) and not mark(target).exists():
        return f"{target} existe et ne vient pas d'un export : donne un dossier neuf"
    return None


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    target = Path(sys.argv[1]).resolve()
    if why := refusal(target):
        sys.exit(f"Export arrêté : {why}.")
    pats = traces() + agenda_words() + my_places()
    files = [p for p in tracked() if wanted(p) and (ROOT / p).is_file()]
    found = []
    for p in files:
        data = (ROOT / p).read_bytes()
        if b"\0" in data[:4096] or p.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".jar", ".pdf", ".zip")):
            if p not in BINARIES:   # binaire inconnu : il faut le regarder, puis l'ajouter à BINARIES
                found.append(f"{p}: fichier binaire hors de la liste BINARIES")
                continue
            text = p   # binaire connu : on ne lit pas, on regarde seulement le nom
        else:
            text = data.decode("utf-8", errors="replace")
        for n, line in enumerate(text.splitlines(), 1):
            for k, pat in enumerate(pats, 1):
                if pat.search(line):
                    found.append(f"{p}:{n}: trace n° {k}")
    if found:
        print(f"Export refusé : {len(found)} trace(s) personnelle(s) ou secrète(s) :")
        print("\n".join(found[:200]))
        sys.exit(1)
    target.mkdir(parents=True, exist_ok=True)
    mark(target).touch()
    for child in target.iterdir():
        if child.name != ".git":
            shutil.rmtree(child) if child.is_dir() else child.unlink()
    for p in files:
        dst = target / p
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / p, dst)
    print(f"{len(files)} fichiers exportés vers {target}, aucune trace trouvée ({len(pats)} motifs).")


if __name__ == "__main__":
    main()
