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
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# ce qui part dans le dépôt public (motifs relatifs à la racine)
ALLOW = [
    "chargeplan/**", "ios/**", "android/**", "tests/**", "profiles/**", "scripts/export_public.py",
    "README.md", "README.fr.md", "SECURITY.md", "PRIVACY.md", "CONTRIBUTING.md", "LICENSE", "docs/API.md",
    "docs/public/**", ".github/**",
    "docs/PROFILS-SOURCES.md",
    "Dockerfile", "docker-compose.yml", ".dockerignore", ".gitignore", "pyproject.toml",
    "config.example.yaml", "mes_prix.example.yaml", "requirements.lock",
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
    "docs/public/social.png", "ios/Assets.xcassets/AppIcon.appiconset/icon-1024.png",
    "ios/Assets.xcassets/VoitureDessin.imageset/voiture.png",  # la voiture dessinée de l'appli web, sans marque
}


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


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    target = Path(sys.argv[1]).resolve()
    if target == ROOT or ROOT in target.parents:
        sys.exit("le dossier cible doit être hors du dépôt privé")
    pats = traces()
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
