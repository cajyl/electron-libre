"""Crée (ou reprend) les profils App Store de l'appli et les installe pour Xcode.

    EL_ASC_KEY_ID=... EL_ASC_ISSUER=... EL_ASC_KEY=/chemin/AuthKey.p8 python ios/tools/profils_appstore.py

Une clé de l'API App Store Connect au rôle App Manager ne peut pas signer « en nuage » (refus d'Xcode : « Cloud
signing permission error ») : l'export pour l'App Store se fait donc en signature manuelle, avec le certificat de
distribution de l'équipe (dans le trousseau du Mac) et un profil App Store par cible. Ce script les crée par l'API,
sur le certificat du trousseau, puis les pose là où Xcode les cherche. Un profil déjà valable est repris tel quel.
Rien de secret dans ce fichier ; il faut PyJWT et cryptography (`pip install -e ".[dev]"`).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import plistlib
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import jwt

API = "https://api.appstoreconnect.apple.com/v1"
SIGNING = Path(__file__).resolve().parents[1] / "Config/Signing.local.xcconfig"


def base_bundle() -> str:
    """L'identifiant de l'appli : EL_BUNDLE_ID (variable, puis Signing.local.xcconfig), comme le projet Xcode."""
    if os.environ.get("EL_BUNDLE_ID"):
        return os.environ["EL_BUNDLE_ID"]
    if SIGNING.exists():
        for line in SIGNING.read_text().splitlines():
            if line.strip().startswith("EL_BUNDLE_ID") and "=" in line:
                return line.split("=", 1)[1].split("//")[0].strip()
    return "com.cajyl.electronlibre"


BASE = base_bundle()
# Identifiant de chaque cible et nom de son profil (mêmes noms dans ios/tools/testflight.sh).
PROFILES = {
    BASE: "Electron libre App Store",
    BASE + ".widgets": "Electron libre Widgets App Store",
    BASE + ".messages": "Electron libre Messages App Store",
    BASE + ".watchkitapp": "Electron libre Watch App Store",
    BASE + ".watchkitapp.widgets": "Electron libre Watch Widgets App Store",
}
XCODE_DIR = Path.home() / "Library/Developer/Xcode/UserData/Provisioning Profiles"


def token() -> str:
    key = Path(os.environ["EL_ASC_KEY"]).read_text()
    now = int(time.time())
    return jwt.encode({"iss": os.environ["EL_ASC_ISSUER"], "iat": now, "exp": now + 900, "aud": "appstoreconnect-v1"},
                      key, algorithm="ES256", headers={"kid": os.environ["EL_ASC_KEY_ID"], "typ": "JWT"})


def call(method: str, path: str, body: dict | None = None, **query) -> dict:
    url = API + path + ("?" + urllib.parse.urlencode(query) if query else "")
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"Authorization": "Bearer " + token(), "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}  # 204 sans corps sur certaines écritures
    except urllib.error.HTTPError as e:
        detail = json.load(e).get("errors", [{}])[0]
        sys.exit(f"Refus d'Apple ({e.code}) sur {path} : {detail.get('title')} {detail.get('detail', '')}")


def local_distribution_sha1() -> set[str]:
    """Empreintes SHA-1 des identités « Apple Distribution » du trousseau (certificat ET clé privée présents)."""
    out = subprocess.run(["security", "find-identity", "-v", "-p", "codesigning"], capture_output=True, text=True).stdout
    return {line.split()[1].upper() for line in out.splitlines() if "Apple Distribution" in line and ")" in line}


def distribution_certificate() -> str:
    local = local_distribution_sha1()
    certs = call("GET", "/certificates", limit=200, **{"filter[certificateType]": "DISTRIBUTION,IOS_DISTRIBUTION"})
    for c in certs["data"]:
        der = base64.b64decode(c["attributes"]["certificateContent"])
        if hashlib.sha1(der).hexdigest().upper() in local:
            print(f"Certificat : {c['attributes']['name']} ({c['id']}), valable jusqu'au "
                  f"{c['attributes']['expirationDate'][:10]}")
            return c["id"]
    sys.exit("Aucun certificat de distribution de l'équipe n'a sa clé privée dans le trousseau de ce Mac.")


def bundle_ids() -> dict[str, str]:
    found = call("GET", "/bundleIds", limit=200, **{"filter[identifier]": BASE})
    ids = {b["attributes"]["identifier"]: b["id"] for b in found["data"]}
    missing = [b for b in PROFILES if b not in ids]
    if missing:
        sys.exit("Identifiants absents chez Apple (une première compilation signée les crée) : " + ", ".join(missing))
    return ids


def install(content_b64: str) -> str:
    data = base64.b64decode(content_b64)
    # Le profil est signé (CMS) : le plist se lit entre ses balises.
    start, end = data.index(b"<?xml"), data.index(b"</plist>") + len(b"</plist>")
    info = plistlib.loads(data[start:end])
    XCODE_DIR.mkdir(parents=True, exist_ok=True)
    (XCODE_DIR / f"{info['UUID']}.mobileprovision").write_bytes(data)
    return info["ExpirationDate"].strftime("%Y-%m-%d")


def main() -> None:
    cert = distribution_certificate()
    ids = bundle_ids()
    for bundle, name in PROFILES.items():
        existing = call("GET", "/profiles", limit=50, include="certificates",
                        **{"filter[name]": name, "filter[profileType]": "IOS_APP_STORE"})
        live = [p for p in existing["data"] if p["attributes"]["profileState"] == "ACTIVE"
                and any(c["id"] == cert for c in p["relationships"]["certificates"].get("data") or [])]
        if live:
            profile = live[0]
            action = "repris"
        else:
            profile = call("POST", "/profiles", {"data": {
                "type": "profiles",
                "attributes": {"name": name, "profileType": "IOS_APP_STORE"},
                "relationships": {
                    "bundleId": {"data": {"type": "bundleIds", "id": ids[bundle]}},
                    "certificates": {"data": [{"type": "certificates", "id": cert}]},
                },
            }})["data"]
            action = "créé"
        until = install(profile["attributes"]["profileContent"])
        print(f"{name} : {action}, installé, valable jusqu'au {until}")


if __name__ == "__main__":
    main()
