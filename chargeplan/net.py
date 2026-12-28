"""Les services publics (data.gouv.fr, IGN, OSRM, Open-Meteo) : gratuits et sans garantie. Un même nom pour tous, qui ne dit rien de
l'utilisateur ni de son serveur ; et un service qui ne répond pas n'est attendu qu'une fois, puis laissé tranquille.

Ces appels se font dans la boucle du serveur : le 23/12/2026, un itinéraire et une météo muets figeaient tout (applis, relevés,
clim) pendant 11 minutes, le même service étant attendu 30 s à chaque trajet."""

from __future__ import annotations

import logging
import time
from urllib.parse import urlsplit

import httpx

from . import __version__

log = logging.getLogger(__name__)

USER_AGENT = f"electron-libre/{__version__} (+https://github.com/cajyl/electron-libre)"
TIMEOUT_S = 5.0     # un itinéraire de 600 km répond en une à deux secondes
PAUSE_S = 300       # après une panne : cinq minutes sans lui, avec l'estimation à la place
PAUSED: dict[str, float] = {}
_CLIENTS: dict[str, httpx.Client] = {}
clock = time.monotonic


class Paused(RuntimeError):
    """Ce service vient de ne pas répondre : on ne l'attend pas une seconde fois."""


def client(**kw) -> httpx.Client:
    return httpx.Client(headers={"User-Agent": USER_AGENT}, **kw)


def paused(host: str) -> bool:
    return clock() < PAUSED.get(host, 0)


def pause(host: str, seconds: float = PAUSE_S) -> None:
    PAUSED[host] = clock() + seconds


def get_json(url: str, params: dict | None = None, with_client: httpx.Client | None = None):
    """Le JSON d'un service public. Lève `Paused` tant qu'il est laissé de côté ; une réponse d'erreur du service (400, 404) n'est pas
    une panne : il a répondu."""
    if with_client is not None:
        return with_client.get(url, params=params).raise_for_status().json()
    host = urlsplit(url).netloc
    if paused(host):
        raise Paused(f"{host} laissé de côté")
    if "public" not in _CLIENTS:
        _CLIENTS["public"] = client()
    try:
        r = _CLIENTS["public"].get(url, params=params, timeout=TIMEOUT_S)
        if r.status_code >= 500 or r.status_code == 429:
            r.raise_for_status()
    except httpx.HTTPError:
        pause(host)
        log.warning("%s ne répond pas : laissé de côté %d min", host, PAUSE_S // 60)
        raise
    return r.raise_for_status().json()


__all__ = ["client", "get_json", "pause", "paused", "Paused", "USER_AGENT"]
