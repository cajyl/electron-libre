"""Garde-fous de l'API : clé principale créée d'office, accès local sans clé (sur demande), limites et en-têtes.

Le code est public : rien ici ne repose sur le secret du code, seulement sur la clé (longue, aléatoire) et sur
des règles simples. Voir SECURITY.md.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import secrets
import time
from collections import OrderedDict, deque
from pathlib import Path
from urllib.parse import urlsplit

from starlette.middleware.gzip import GZipMiddleware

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
            log.warning("clé principale créée dans %s (secours : `chargeplan key` l'affiche) ; pour commencer, ouvre "
                        "l'appli web dans les %d minutes, elle te propose d'en faire la tienne", path, WELCOME_MINUTES)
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


# ------------------------------------------------------------------ accueil d'un serveur neuf (9/12/2026)
# Comme Home Assistant ou Jellyfin, le premier navigateur qui ouvre l'appli en devient le propriétaire : plus de clé
# à aller chercher sur le serveur. Trois verrous : seulement tant que personne ne l'a fait, seulement dans les
# minutes qui suivent le démarrage (comme Portainer), seulement depuis le réseau de la maison ou le tailnet.
WELCOME_MINUTES = 15
FORWARD_HEADERS = ("x-forwarded-for", "x-real-ip", "cf-connecting-ip", "true-client-ip")
# les seuls réseaux acceptés, écrits en clair (le « is_private » de Python compte aussi des plages de documentation)
PRIVATE_NETS = tuple(ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",   # réseaux de la maison (RFC 1918)
    "100.64.0.0/10",                                    # Tailscale
    "127.0.0.0/8", "169.254.0.0/16",                    # la machine elle-même, lien local
    "::1/128", "fc00::/7", "fe80::/10",                 # pareil en IPv6 (fd7a:115c:a1e0::/48 pour Tailscale)
))


def _private_ip(value: str) -> bool:
    """Adresse du réseau local, du tailnet ou de la machine ; tout le reste (Internet, « unknown »...) est refusé."""
    v = (value or "").strip().strip('"')
    if v.startswith("["):
        v = v[1:].split("]", 1)[0]
    elif v.count(":") == 1:         # « 192.168.1.20:51234 »
        v = v.split(":", 1)[0]
    try:
        ip = ipaddress.ip_address(v)
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return any(ip in n for n in PRIVATE_NETS if n.version == ip.version)


def _forwarded_for(headers) -> list[str]:
    """Les adresses d'origine annoncées par les relais (Caddy, Traefik, tunnel Cloudflare, ngrok...)."""
    out = []
    for h in FORWARD_HEADERS:
        out += [x.strip() for x in (headers.get(h) or "").split(",") if x.strip()]
    for part in (headers.get("forwarded") or "").replace(";", ",").split(","):
        k, _, v = part.strip().partition("=")
        if k.strip().lower() == "for":
            out.append(v.strip())
    return out


# noms qu'on ne peut pas acheter, donc qu'une page piégée ne peut pas faire pointer vers ce serveur (rebinding DNS)
SAFE_SUFFIXES = (".local", ".home.arpa", ".internal", ".localhost", ".ts.net")


def is_trusted_host(value: str, names: set[str] = frozenset()) -> bool:
    """Le nom demandé (`Host`) est une adresse IP, un nom d'un seul mot (« nas »), un nom réservé aux réseaux privés,
    un nom Tailscale, ou un nom réglé (`api.public_url`, `api.local_names`). Un autre nom peut appartenir à
    n'importe qui : une page piégée qui le ferait pointer vers ce serveur passerait pour « la même page »."""
    name = _host_name(value).rstrip(".")
    if not name:
        return False
    if name in names:
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    return "." not in name or name.endswith(SAFE_SUFFIXES)


def is_private_request(request, extra_peers: set[str] = frozenset(), names: set[str] = frozenset()) -> bool:
    """Vrai pour une requête venue du réseau de la maison ou du tailnet, sans relais vers Internet, et lancée par la
    page de l'appli elle-même (pas par un autre site ouvert dans le même navigateur).

    Un relais qui annonce une adresse d'Internet (tunnel Cloudflare, Tailscale Funnel, Caddy exposé) est refusé, comme
    un nom demandé qui pourrait appartenir à une page piégée (`is_trusted_host`) ; un relais muet exposé sur Internet
    ne se repère pas : d'où aussi le délai après le démarrage, et l'accueil qui ne sert qu'une fois."""
    peer = request.client.host if request.client else ""
    if peer not in extra_peers and not _private_ip(peer):
        return False
    if "tailscale-funnel-request" in request.headers:   # posé par Tailscale sur ce qui vient d'Internet par Funnel
        return False
    if not all(is_trusted_host(request.headers[h], names) for h in ("host", "x-forwarded-host") if h in request.headers):
        return False
    if not all(_private_ip(x) for x in _forwarded_for(request.headers)):
        return False
    site = request.headers.get("sec-fetch-site")
    if site is not None:
        return site in ("same-origin", "none")
    origin = request.headers.get("origin")
    if origin is not None:   # vieux navigateur sans Sec-Fetch-Site : l'origine doit être l'adresse demandée
        hosts = {_host_name(request.headers.get(h, "")) for h in ("host", "x-forwarded-host")} - {""}
        return (urlsplit(origin).hostname or "") in hosts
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


# Leaflet seul, pas tout cdnjs : ce domaine sert aussi des bibliothèques qui contournent une telle politique (23/12/2026)
LEAFLET = "https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/"
CSP = (f"default-src 'self'; script-src 'self' {LEAFLET}; "
       f"style-src 'self' 'unsafe-inline' {LEAFLET}; "
       f"img-src 'self' data: blob: https://tile.openstreetmap.org {LEAFLET}; "
       "connect-src 'self'; font-src 'self'; manifest-src 'self'; object-src 'none'; "
       "frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
CSP_DOCS = "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"   # pages de FastAPI (/docs, autre CDN)

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    # aucun script en ligne ni venu d'ailleurs que du serveur et de Leaflet (revue de sécurité du 16/12/2026) : la clé
    # du navigateur vit dans localStorage, un seul oubli d'échappement ne doit pas suffire à la voler
    "Content-Security-Policy": CSP,
    "Permissions-Policy": "camera=(), microphone=(), payment=()",
}


class Compress:
    """L'appli web et les listes de bornes compressées, rien d'autre : une réponse qui porte un secret et recopie une saisie ne doit
    pas l'être (la taille trahirait le secret). La carte d'une ville passe de 2 Mo à 200 Ko (revue du 23/12/2026)."""
    PATHS = re.compile(r"^/$|^/static/.*\.(?:js|css|html|svg|webmanifest)$|^/api/chargers(?:/near)?$|^/api/v1/chargers/near$")

    def __init__(self, app):
        self.app, self.zipped = app, GZipMiddleware(app, minimum_size=1000, compresslevel=5)

    async def __call__(self, scope, receive, send):
        app = self.zipped if scope["type"] == "http" and self.PATHS.match(scope["path"]) else self.app
        await app(scope, receive, send)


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


_URL = re.compile(r"https?://\S+")


def safe(e: object, limit: int | None = 300) -> str:
    """Un message d'erreur sans les adresses appelées : elles portent la position de la voiture (météo, itinéraire),
    l'identifiant du compte Renault et le numéro de série de la voiture (revue de sécurité du 16/12/2026)."""
    return _URL.sub("<adresse>", str(e))[:limit]


def browser_origin(origin: str | None, request) -> str | None:
    """L'adresse par laquelle le navigateur voit ce serveur (`location.origin`), si elle est crédible : http ou https,
    et le même nom que celui de la requête (`Host`, ou `X-Forwarded-Host` derrière un relais). Sert à l'adresse du QR
    code quand `api.public_url` n'est pas réglé : derrière Docker, le serveur ne sait pas qu'on l'appelle en https."""
    if not origin or len(origin) > 200:
        return None
    try:
        u = urlsplit(origin)
        port = u.port
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or not u.hostname or u.path not in ("", "/") or u.query or u.username:
        return None
    seen = set()
    for h in (request.headers.get("host"), request.headers.get("x-forwarded-host")):
        if h:
            try:
                seen.add((urlsplit("//" + h.split(",")[0].strip()).hostname or "").lower())
            except ValueError:
                pass
    if u.hostname.lower() not in seen:
        return None
    return f"{u.scheme}://{u.hostname.lower()}" + (f":{port}" if port else "")


def address_warning(server: str) -> str | None:
    """Ce que l'iPhone fera de l'adresse du QR code : il n'accepte que le https, sauf sur la machine et Tailscale."""
    try:
        u = urlsplit(server)
        host = (u.hostname or "").lower()
    except ValueError:
        return None
    if host in ("localhost", "127.0.0.1", "::1"):
        return ("Cette adresse ne marche que sur cette machine : ouvre cette page par l'adresse que l'iPhone peut "
                "joindre (celle de Tailscale, en https).")
    if u.scheme == "https":
        return None
    try:
        if ipaddress.ip_address(host) in ipaddress.ip_network("100.64.0.0/10"):
            return None   # adresse Tailscale : acceptée en http
    except ValueError:
        pass
    return ("L'iPhone refusera cette adresse (pas de https). Ouvre cette page par l'adresse https de ton serveur "
            "(tailscale serve), ou écris-la dans api.public_url.")
