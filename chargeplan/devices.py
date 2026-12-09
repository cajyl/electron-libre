"""Les appareils reliés au serveur, chacun avec sa clé (8/12/2026).

Plus de clé à copier-coller : une page déjà connectée (ou `chargeplan pair` sur le serveur) demande un code
d'appairage à usage unique, valable 10 minutes, montré en QR code. L'iPhone le lit (appareil photo ou appli) et
l'échange contre **sa** clé, rangée dans son trousseau et jamais affichée. Le serveur ne garde que l'empreinte
(SHA-256) des clés et des codes ; un appareil se retire d'un geste (téléphone perdu, prêté, changé).
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

SCHEME = "electronlibre"
CODE_MINUTES = 10


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(d: datetime) -> str:
    return d.isoformat(timespec="seconds")


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def new_pairing(con, minutes: int = CODE_MINUTES) -> tuple[str, datetime]:
    """Un code d'appairage neuf (le code en clair n'est rendu qu'ici, jamais stocké)."""
    now = _now()
    con.execute("DELETE FROM pairing WHERE expires_ts < ? OR used_ts IS NOT NULL", (_iso(now - timedelta(days=1)),))
    code = secrets.token_urlsafe(24)
    expires = now + timedelta(minutes=minutes)
    con.execute("INSERT INTO pairing(code_hash, created_ts, expires_ts) VALUES(?,?,?)",
                (_hash(code), _iso(now), _iso(expires)))
    con.commit()
    return code, expires


def claim(con, code: str, name: str | None = None) -> str | None:
    """Échange un code valide contre la clé d'un nouvel appareil ; None si le code est faux, périmé ou déjà servi."""
    if not code or len(code) > 100:
        return None
    now = _now()
    row = con.execute("SELECT * FROM pairing WHERE code_hash=?", (_hash(code),)).fetchone()
    if not row or row["used_ts"] or row["expires_ts"] < _iso(now):
        return None
    cur = con.execute("UPDATE pairing SET used_ts=? WHERE code_hash=? AND used_ts IS NULL", (_iso(now), row["code_hash"]))
    if cur.rowcount != 1:  # servi entre-temps par une autre requête
        con.commit()
        return None
    key = "el_" + secrets.token_urlsafe(32)
    con.execute("INSERT INTO device(name, key_hash, created_ts, last_seen_ts) VALUES(?,?,?,?)",
                ((name or "Appareil").strip()[:60] or "Appareil", _hash(key), _iso(now), _iso(now)))
    con.commit()
    return key


def add(con, name: str) -> str:
    """Une clé d'appareil donnée directement, pour ce qui n'a pas d'appareil photo (l'appli de la voiture). La clé
    n'est rendue qu'ici ; l'appareil se retire comme les autres."""
    now = _now()
    key = "el_" + secrets.token_urlsafe(32)
    con.execute("INSERT INTO device(name, key_hash, created_ts) VALUES(?,?,?)",
                ((name or "Appareil").strip()[:60] or "Appareil", _hash(key), _iso(now)))
    con.commit()
    return key


def check(con, key: str) -> int | None:
    """L'appareil de cette clé s'il est toujours relié (et note qu'on l'a vu, au plus une fois par minute)."""
    if not key or not key.startswith("el_") or len(key) > 100:
        return None
    row = con.execute("SELECT id, last_seen_ts FROM device WHERE key_hash=? AND revoked_ts IS NULL",
                      (_hash(key),)).fetchone()
    if not row:
        return None
    now = _now()
    if not row["last_seen_ts"] or row["last_seen_ts"] < _iso(now - timedelta(minutes=1)):
        con.execute("UPDATE device SET last_seen_ts=? WHERE id=?", (_iso(now), row["id"]))
        con.commit()
    return row["id"]


def listing(con) -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT id, name, created_ts, last_seen_ts FROM device WHERE revoked_ts IS NULL ORDER BY created_ts")]


def revoke(con, device_id: int) -> bool:
    cur = con.execute("UPDATE device SET revoked_ts=? WHERE id=? AND revoked_ts IS NULL", (_iso(_now()), device_id))
    con.commit()
    return cur.rowcount == 1


def pair_url(server: str, code: str) -> str:
    """Ce que contient le QR code : l'appli s'ouvre toute seule depuis l'appareil photo de l'iPhone."""
    return f"{SCHEME}://pair?s={quote(server.rstrip('/'), safe='')}&c={code}"


def qr_svg(text: str) -> str:
    """Le QR code en SVG : modules noirs sur fond blanc (les lecteurs n'aiment pas l'inverse), marge réglementaire."""
    import segno
    return segno.make(text, error="m").svg_inline(scale=6, border=4, dark="#000", light="#fff")


def qr_terminal(text: str) -> None:
    import segno
    segno.make(text, error="m").terminal(compact=True)
