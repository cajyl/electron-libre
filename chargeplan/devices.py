"""Les appareils reliés au serveur, chacun avec sa clé (8/12/2026).

Plus de clé à copier-coller. Le premier navigateur qui ouvre un serveur neuf en devient le propriétaire (accueil,
9/12/2026, voir `security.is_private_request`). Une page de propriétaire (ou `chargeplan pair` sur le serveur) demande un code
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
ASSISTANT_LINK = f"{SCHEME}://ia"   # à part de celui des téléphones : ouvert sur un iPhone, il ne relie rien
OWNER, ASSISTANT = "owner", "assistant"   # le reste (téléphone, voiture, navigateur) n'a pas de rôle écrit


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(d: datetime) -> str:
    return d.isoformat(timespec="seconds")


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def new_pairing(con, minutes: int = CODE_MINUTES, owner: bool = False, role: str | None = None) -> tuple[str, datetime]:
    """Un code d'appairage neuf (le code en clair n'est rendu qu'ici, jamais stocké). `owner` : l'appareil relié sera
    un navigateur principal de plus (il relie et retire les autres), pour ne pas dépendre d'un seul navigateur.
    `role` ASSISTANT : une IA, dont la clé n'ouvre que `assistant.PREFIX`. Le rôle est celui du code, choisi par qui le
    crée : ce que dit l'appareil en l'échangeant n'y change rien."""
    role = OWNER if owner else role
    if role not in (None, OWNER, ASSISTANT):
        raise ValueError(f"rôle inconnu : {role}")
    now = _now()
    con.execute("DELETE FROM pairing WHERE expires_ts < ? OR used_ts IS NOT NULL", (_iso(now - timedelta(days=1)),))
    code = secrets.token_urlsafe(24)
    expires = now + timedelta(minutes=minutes)
    con.execute("INSERT INTO pairing(code_hash, created_ts, expires_ts, role) VALUES(?,?,?,?)",
                (_hash(code), _iso(now), _iso(expires), role))
    con.commit()
    return code, expires


def claim(con, code: str, name: str | None = None, want: str | None = None) -> str | None:
    """Échange un code valide contre la clé d'un nouvel appareil ; None si le code est faux, périmé ou déjà servi.
    `want` : le rôle attendu ; un code d'un autre rôle est refusé et reste bon (une IA ne prend pas la clé d'un iPhone)."""
    if not code or len(code) > 100:
        return None
    now = _now()
    row = con.execute("SELECT * FROM pairing WHERE code_hash=?", (_hash(code),)).fetchone()
    if not row or row["used_ts"] or row["expires_ts"] < _iso(now) or (want and row["role"] != want):
        return None
    cur = con.execute("UPDATE pairing SET used_ts=? WHERE code_hash=? AND used_ts IS NULL", (_iso(now), row["code_hash"]))
    if cur.rowcount != 1:  # servi entre-temps par une autre requête
        con.commit()
        return None
    key = "el_" + secrets.token_urlsafe(32)
    con.execute("INSERT INTO device(name, key_hash, created_ts, last_seen_ts, role) VALUES(?,?,?,?,?)",
                ((name or "Appareil").strip()[:60] or "Appareil", _hash(key), _iso(now), _iso(now),
                 row["role"] if row["role"] in (OWNER, ASSISTANT) else None))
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


def lookup(con, key: str):
    """L'appareil de cette clé (id, rôle) s'il est toujours relié, et note qu'on l'a vu (au plus une fois par minute)."""
    if not key or not key.startswith("el_") or len(key) > 100:
        return None
    row = con.execute("SELECT id, role, last_seen_ts FROM device WHERE key_hash=? AND revoked_ts IS NULL",
                      (_hash(key),)).fetchone()
    if not row:
        return None
    now = _now()
    if not row["last_seen_ts"] or row["last_seen_ts"] < _iso(now - timedelta(minutes=1)):
        con.execute("UPDATE device SET last_seen_ts=? WHERE id=?", (_iso(now), row["id"]))
        con.commit()
    return row


def check(con, key: str) -> int | None:
    row = lookup(con, key)
    return row["id"] if row else None


def has_owner(con) -> bool:
    return con.execute("SELECT 1 FROM device WHERE role='owner' AND revoked_ts IS NULL LIMIT 1").fetchone() is not None


REOPEN_HOURS = 24


def _reopened(con) -> bool:
    """`chargeplan welcome --reopen` demandé il y a moins de 24 h (efface la demande plus ancienne)."""
    r = con.execute("SELECT value FROM meta WHERE key='welcome_reopen'").fetchone()
    if not r:
        return False
    try:
        when = datetime.fromisoformat(r[0])
    except (TypeError, ValueError):
        when = None
    if when and _now() - when < timedelta(hours=REOPEN_HOURS):
        return True
    con.execute("DELETE FROM meta WHERE key='welcome_reopen'")
    con.commit()
    return False


def welcome_used(con) -> bool:
    """L'accueil ne sert que sur un serveur vierge (revue de sécurité du 16/12/2026) : il est fermé pour toujours dès
    qu'un propriétaire existe, qu'un appareil a été relié (même retiré depuis) ou que la clé principale a servi. Avant,
    un serveur relié par la clé principale ou par `chargeplan pair` rouvrait l'accueil 15 min après chaque
    redémarrage : n'importe quel appareil du réseau privé pouvait le prendre. Seul `chargeplan welcome --reopen`
    le rouvre, pour 24 h au plus."""
    if has_owner(con):
        return True
    if _reopened(con):
        return False
    return (con.execute("SELECT 1 FROM meta WHERE key='welcome_used'").fetchone() is not None
            or con.execute("SELECT 1 FROM device LIMIT 1").fetchone() is not None)


def close_welcome(con) -> None:
    """La clé principale a servi : le serveur n'est plus vierge (sauf réouverture demandée sur le serveur)."""
    if _reopened(con):
        return
    con.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('welcome_used', ?)", (_iso(_now()),))
    con.commit()


def reopen_welcome(con) -> None:
    """Secours, sur le serveur (navigateur principal perdu) : l'ancien navigateur principal est retiré et l'accueil se
    rouvre (15 min après le démarrage) même si des appareils existent ou si la clé principale a servi, pendant 24 h au
    plus ou jusqu'à ce qu'un navigateur le prenne."""
    con.execute("DELETE FROM meta WHERE key='welcome_used'")
    con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('welcome_reopen', ?)", (_iso(_now()),))
    # le navigateur principal perdu est retiré (sinon l'accueil resterait fermé par lui) ; les iPhone restent reliés
    con.execute("UPDATE device SET revoked_ts=? WHERE role='owner' AND revoked_ts IS NULL", (_iso(_now()),))
    con.commit()


def claim_owner(con, name: str | None = None) -> str | None:
    """Accueil d'un serveur neuf : le premier navigateur en devient le propriétaire (il relie et retire les autres
    appareils, comme la clé principale). None si quelqu'un l'a fait entre-temps. Les conditions (délai, réseau) sont
    vérifiées par l'API, voir `security.is_private_request`."""
    if welcome_used(con):
        return None
    key = "el_" + secrets.token_urlsafe(32)
    now = _iso(_now())
    con.execute("INSERT INTO device(name, key_hash, created_ts, last_seen_ts, role) VALUES(?,?,?,?, 'owner')",
                ((name or "Navigateur").strip()[:60] or "Navigateur", _hash(key), now, now))
    con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('welcome_used', ?)", (now,))
    con.execute("DELETE FROM meta WHERE key='welcome_reopen'")
    con.commit()
    return key


def listing(con) -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT id, name, created_ts, last_seen_ts, COALESCE(role, 'device') AS role FROM device "
        "WHERE revoked_ts IS NULL ORDER BY created_ts")]


def is_last_owner(con, device_id: int) -> bool:
    rows = con.execute("SELECT id FROM device WHERE role='owner' AND revoked_ts IS NULL").fetchall()
    return [r["id"] for r in rows] == [device_id]


def revoke(con, device_id: int) -> bool:
    cur = con.execute("UPDATE device SET revoked_ts=? WHERE id=? AND revoked_ts IS NULL", (_iso(_now()), device_id))
    # ses jetons de notification partent avec lui : plus rien n'arrive sur un iPhone retiré
    con.execute("DELETE FROM push_token WHERE device_id=?", (device_id,))
    con.execute("DELETE FROM push_device WHERE device_id=?", (device_id,))
    # et les canaux partagés des activités changent : l'appareil retiré n'en suit plus aucun
    con.execute("DELETE FROM meta WHERE key LIKE 'push:channel:%' OR key LIKE 'push:bc:%'")
    con.commit()
    return cur.rowcount == 1


def pair_url(server: str, code: str) -> str:
    """Ce que contient le QR code : l'appli s'ouvre toute seule depuis l'appareil photo de l'iPhone."""
    return f"{SCHEME}://pair?s={quote(server.rstrip('/'), safe='')}&c={code}"


def assistant_url(server: str, code: str) -> str:
    """Le lien « Relier une IA », à donner à `chargeplan mcp --relier` sur l'ordinateur où elle tourne."""
    return f"{ASSISTANT_LINK}?s={quote(server.rstrip('/'), safe='')}&c={code}"


def web_pair_url(server: str, code: str) -> str:
    """Le même code pour relier un autre navigateur (un second ordinateur, le téléphone d'un proche, le navigateur de la
    voiture) : l'appli web l'échange contre une clé d'appareil à l'ouverture du lien."""
    return f"{server.rstrip('/')}/#/relier?c={code}"


def qr_svg(text: str) -> str:
    """Le QR code en SVG : modules noirs sur fond blanc (les lecteurs n'aiment pas l'inverse), marge réglementaire.
    Toujours avec un viewBox, pour que l'appli le mette à sa taille sans le rogner : jusqu'au 9/12/2026, un SVG à
    taille fixe sans viewBox, réduit par le CSS, perdait sa droite et son bas, et ne se lisait plus."""
    import segno
    qr = segno.make(text, error="m")
    side = qr.symbol_size(scale=6, border=4)[0]
    svg = qr.svg_inline(scale=6, border=4, dark="#000", light="#fff", omitsize=True)
    return svg.replace("<svg ", f'<svg width="{side}" height="{side}" shape-rendering="crispEdges" '
                                'role="img" aria-label="QR code" ', 1)


def qr_terminal(text: str) -> None:
    import segno
    segno.make(text, error="m").terminal(compact=True)
