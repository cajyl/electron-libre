"""Garde-fous de l'API : clé principale créée d'office, accès local sans clé (sur demande), limites et en-têtes.

Le code est public : rien ici ne repose sur le secret du code, seulement sur la clé (longue, aléatoire) et sur
des règles simples. Voir SECURITY.md.
"""

from __future__ import annotations

import logging
import os
import secrets
import time
from collections import OrderedDict, deque
from pathlib import Path
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

MIN_KEY_LEN = 24          # une clé plus courte se devine : refusée
TOKEN_FILE = "api_token"  # dans le dossier des données, lisible du seul serveur
MAX_BODY = 64 * 1024      # aucune route n'attend plus qu'un petit JSON
LOCAL_NAMES = {"127.0.0.1", "::1", "localhost"}   # noms acceptés dans l'en-tête Host
LOOPBACK = {"127.0.0.1", "::1"}                    # seules adresses d'appel acceptées sans clé
PROXY_HEADERS = ("x-forwarded-for", "forwarded", "tailscale-user-login", "x-real-ip", "x-forwarded-host")


def ensure_api_token(cfg) -> str:
    """La clé principale : celle de la config (ou de CHARGEPLAN_API_TOKEN), sinon celle du fichier `api_token` des
    données, créée au premier lancement. Fermé par défaut : sans rien régler, le serveur exige une clé."""
    api = cfg["api"]
    token = (api.get("token") or "").strip()
    if not token:
        path = Path(cfg.data_dir) / TOKEN_FILE
        if path.exists():
            token = path.read_text(encoding="utf-8").strip()
        if not token:
            path.parent.mkdir(parents=True, exist_ok=True)
            token = secrets.token_urlsafe(32)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(token + "\n")
            log.warning("clé principale créée dans %s : `chargeplan key` l'affiche (à coller une fois dans l'appli web)",
                        path)
    if len(token) < MIN_KEY_LEN:
        raise SystemExit(f"clé de l'API trop courte ({len(token)} caractères, {MIN_KEY_LEN} au moins) : retire-la pour "
                         "qu'une clé soit créée d'office, ou génère-en une avec `chargeplan key --new`")
    api["token"] = token
    return token


def new_api_token(cfg) -> str:
    """Remplace la clé du fichier `api_token` (les appareils reliés par QR code gardent la leur)."""
    path = Path(cfg.data_dir) / TOKEN_FILE
    if path.exists():
        path.unlink()
    cfg["api"]["token"] = None
    return ensure_api_token(cfg)


def _host_name(value: str) -> str:
    """« 127.0.0.1:8080 » -> « 127.0.0.1 » ; « [::1]:8080 » -> « ::1 »."""
    v = (value or "").strip().lower()
    if v.startswith("["):
        return v[1:].split("]", 1)[0]
    return v.rsplit(":", 1)[0] if v.count(":") == 1 else v


def is_local_request(request, names: set[str], peers: set[str] = LOOPBACK) -> bool:
    """Vrai seulement pour une requête de cette machine, pour cette machine, et pas lancée par une autre page :
    - l'appel vient de la machine elle-même, pas au travers d'un relais (tailscale serve, Caddy) ;
    - l'adresse demandée est locale (`Host`) : une page piégée qui ferait pointer son propre nom vers 127.0.0.1
      (rebinding DNS) envoie son nom à elle, refusé ;
    - le navigateur ne signale pas une requête venue d'un autre site (`Sec-Fetch-Site`, `Origin`) : une page
      ouverte ailleurs ne peut ni lancer la clim ni lire la voiture."""
    peer = request.client.host if request.client else ""
    if peer not in peers or any(h in request.headers for h in PROXY_HEADERS):
        return False
    if _host_name(request.headers.get("host", "")) not in names:
        return False
    if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        return False
    origin = request.headers.get("origin")
    if origin is not None and (urlsplit(origin).hostname or "") not in names:
        return False
    return True


def tighten_data_dir(data_dir) -> None:
    """Le dossier des données (base avec l'historique GPS, plaque et numéro de série, jeton Renault, clé) n'est
    lisible que par le serveur, même s'il a été créé avant ce réglage."""
    d = Path(data_dir)
    try:
        os.chmod(d, 0o700)
        for f in d.iterdir():
            if f.is_file():
                os.chmod(f, 0o600)
            elif f.is_dir():
                os.chmod(f, 0o700)
    except OSError as e:  # dossier d'un autre propriétaire (NAS) : on prévient, on ne bloque pas
        log.warning("droits du dossier des données non resserrés : %s", e)


def is_loopback_bind(host: str) -> bool:
    return (host or "").strip("[]") in ("127.0.0.1", "::1", "localhost")


class FailedAuth:
    """Trop d'essais de clé ratés depuis une même source : ses essais suivants reçoivent 429. Une bonne clé passe
    toujours (contrôlée avant) : un inconnu ne peut pas bloquer ton téléphone en ratant des essais à sa place.
    Une clé de 43 caractères ne se devine pas ; ceci arrête surtout le bruit et une clé faible."""

    MAX_SOURCES = 10_000

    def __init__(self, max_failures: int = 30, window_s: int = 600):
        self.max, self.window = max_failures, window_s
        self.fails: OrderedDict[str, deque] = OrderedDict()

    @staticmethod
    def source(request) -> str:
        peer = request.client.host if request.client else "?"
        # derrière un relais de la machine (tailscale serve, Caddy), la vraie source est la **dernière** adresse
        # de X-Forwarded-For, celle que le relais a ajoutée ; les premières viennent du client et se falsifient
        if peer in LOCAL_NAMES:
            fwd = [x.strip() for x in request.headers.get("x-forwarded-for", "").split(",") if x.strip()]
            return fwd[-1] if fwd else peer
        return peer

    def _trim(self, q: deque, now: float) -> None:
        while q and q[0] < now - self.window:
            q.popleft()

    def blocked(self, src: str, now: float | None = None) -> bool:
        q = self.fails.get(src)
        if not q:
            return False
        self._trim(q, now or time.time())
        return len(q) >= self.max

    def failed(self, src: str, now: float | None = None) -> None:
        now = now or time.time()
        q = self.fails.setdefault(src, deque())
        self._trim(q, now)
        q.append(now)
        self.fails.move_to_end(src)
        # mémoire bornée : on oublie les sources les plus anciennes, jamais toutes d'un coup
        while len(self.fails) > self.MAX_SOURCES:
            self.fails.popitem(last=False)


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
    "Permissions-Policy": "camera=(), microphone=(), payment=()",
}


class BodyLimit:
    """Middleware ASGI : refuse un corps de requête de plus de `limit` octets (413), même sans Content-Length."""

    def __init__(self, app, limit: int = MAX_BODY):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        for k, v in scope.get("headers", []):
            if k == b"content-length" and v.isdigit() and int(v) > self.limit:
                return await _too_large(send)
        seen = 0

        async def limited():
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > self.limit:
                    raise _TooLarge()
            return msg

        try:
            await self.app(scope, limited, send)
        except _TooLarge:
            await _too_large(send)


class _TooLarge(Exception):
    pass


async def _too_large(send):
    body = b'{"detail":"requ\\u00eate trop grosse"}'
    await send({"type": "http.response.start", "status": 413,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


class Cooldown:
    """Une commande de la voiture (klaxon, feux, clim) au plus toutes les `seconds` : un bouton touché deux fois,
    ou une clé volée, ne fait pas klaxonner la voiture en boucle."""

    def __init__(self, seconds: int = 20):
        self.seconds = seconds
        self.last: dict[str, float] = {}

    def wait(self, what: str, now: float | None = None, seconds: int | None = None) -> int:
        """Secondes à attendre (0 : vas-y, et le compte repart)."""
        now = now or time.time()
        left = self.last.get(what, 0) + (self.seconds if seconds is None else seconds) - now
        if left > 0:
            return int(left) + 1
        self.last[what] = now
        return 0
