"""Les notifications d'Apple (APNs), sans intermédiaire : ton serveur parle directement à Apple (10/12/2026).

Elles tiennent à jour, appli fermée, la pastille de l'icône (le % de la batterie), les widgets (iOS 26) et les
activités en direct (charge et trajet, sur l'écran verrouillé, la Dynamic Island, la montre et CarPlay).

Il faut une clé APNs (fichier .p8) que seul un administrateur du compte développeur Apple peut créer (Certificates,
Identifiers & Profiles, Keys, « Apple Push Notifications service »). On la pose sur le serveur (droits 600, jamais
versionnée ni affichée) et on note son identifiant (10 caractères) et celui de l'équipe dans `config.yaml`.

Une clé par environnement, réservée à l'appli (« Topic Specific », recommandé, 10/12/2026 : Apple limite à deux les
clés « Sandbox & Production » valables pour toute l'équipe) :

    apns:
      team_id: FGHIJ67890
      sandbox: {key_id: ABCDE12345}      # fichier data/apns-sandbox.p8 par défaut (appli installée par Xcode)
      production: {key_id: KLMNO12345}   # fichier data/apns-production.p8 (TestFlight, App Store)

Ou une seule clé pour les deux environnements : `key_id` (et `key_file`, `data/apns.p8` par défaut) au premier niveau.

Sans clé, rien ne part : les applis enregistrent quand même leurs jetons, et tout marche dès que la clé arrive.
Les envois passent en HTTP/2 (exigé par Apple), avec un jeton signé ES256 renouvelé toutes les 40 minutes.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

log = logging.getLogger(__name__)

HOSTS = {"production": "https://api.push.apple.com", "sandbox": "https://api.sandbox.push.apple.com"}
# canaux de diffusion (iOS 18) : création, puis envoi à toutes les activités abonnées (documentation d'Apple lue le
# 10/12/2026 : « Sending channel management requests », « Sending broadcast push notification requests »)
MANAGE = {"production": "https://api-manage-broadcast.push.apple.com:2196",
          "sandbox": "https://api-manage-broadcast.sandbox.push.apple.com:2195"}
BROADCAST = {"production": ["https://api-broadcast.push.apple.com", "https://api.push.apple.com"],
             "sandbox": ["https://api-broadcast.sandbox.push.apple.com", "https://api.sandbox.push.apple.com"]}
APPLE_EPOCH = 978_307_200  # 1er janvier 2001 : ActivityKit lit les dates de son état en secondes depuis ce jour-là
GONE = {"BadDeviceToken", "Unregistered", "DeviceTokenNotForTopic", "ExpiredToken"}


def apple_date(unix: float | None) -> float | None:
    """Une date pour l'état d'une activité en direct (décodée par Swift en secondes depuis 2001)."""
    return None if unix is None else round(unix - APPLE_EPOCH, 3)


class APNs:
    def __init__(self, key_pem: str, key_id: str, team_id: str):
        self.key_pem, self.key_id, self.team_id = key_pem, key_id, team_id
        self._jwt: tuple[float, str] | None = None

    @classmethod
    def load(cls, cfg, entry: dict, team_id: str, default_file: str) -> APNs | None:
        if not entry.get("key_id"):
            return None
        key_file = cfg.path(entry.get("key_file")) if entry.get("key_file") else Path(cfg.data_dir) / default_file
        if not key_file or not key_file.is_file():
            log.info("APNs : clé %s introuvable (%s)", entry["key_id"], key_file)
            return None
        return cls(key_file.read_text(encoding="utf-8"), str(entry["key_id"]), team_id)

    def bearer(self) -> str:
        """Le jeton d'Apple : valable une heure, à ne pas renouveler plus d'une fois toutes les 20 minutes."""
        now = time.time()
        if self._jwt and now - self._jwt[0] < 40 * 60:
            return self._jwt[1]
        import jwt  # PyJWT, avec cryptography pour ES256
        tok = jwt.encode({"iss": self.team_id, "iat": int(now)}, self.key_pem, algorithm="ES256",
                         headers={"kid": self.key_id})
        self._jwt = (now, tok)
        return tok

    async def send(self, client, env: str, device_token: str, topic: str, push_type: str, payload: dict,
                   priority: int = 10, expiration: int | None = None, collapse_id: str | None = None) -> tuple[int, str | None]:
        """Un envoi : (code HTTP, raison d'Apple). 200 : accepté ; 410 ou BadDeviceToken : jeton à oublier."""
        url, headers = self._request(env, device_token, topic, push_type, priority, expiration, collapse_id)
        r = await _post(client, url, headers, payload)
        return (0 if isinstance(r, Exception) else r.status_code), _reason(r)

    def send_alert(self, client, env: str, device_token: str, topic: str, payload: dict, priority: int = 10,
                   expiration: int | None = None, collapse_id: str | None = None) -> tuple[int, str | None]:
        """Un message affiché, envoyé sans attendre la boucle principale (`notify.send` est une fonction simple)."""
        url, headers = self._request(env, device_token, topic, "alert", priority, expiration, collapse_id)
        try:
            r = client.post(url, json=payload, headers=headers)
        except Exception as e:  # noqa: BLE001
            r = e
        return (0 if isinstance(r, Exception) else r.status_code), _reason(r)

    def _request(self, env, device_token, topic, push_type, priority, expiration, collapse_id) -> tuple[str, dict]:
        headers = {"authorization": f"bearer {self.bearer()}", "apns-topic": topic, "apns-push-type": push_type,
                   "apns-priority": str(priority)}
        if expiration is not None:
            headers["apns-expiration"] = str(int(expiration))
        if collapse_id:
            headers["apns-collapse-id"] = collapse_id[:64]
        return f"{HOSTS.get(env, HOSTS['production'])}/3/device/{device_token}", headers


class Keys:
    """Les clés du serveur, une par environnement (ou une pour les deux) : chaque envoi prend celle de l'iPhone visé."""

    def __init__(self, by_env: dict[str, APNs]):
        self.by_env = by_env

    @property
    def envs(self) -> list[str]:
        return sorted(self.by_env)

    async def send(self, client, env: str, device_token: str, topic: str, push_type: str, payload: dict,
                   priority: int = 10, expiration: int | None = None, collapse_id: str | None = None) -> tuple[int, str | None]:
        k = self.by_env.get(env)
        if k is None:
            return 0, f"pas de clé APNs pour l'environnement {env}"
        return await k.send(client, env, device_token, topic, push_type, payload, priority, expiration, collapse_id)


def from_config(cfg) -> Keys | None:
    """Les clés posées sur le serveur ; None s'il n'y en a aucune (rien ne part, les jetons attendent)."""
    a = cfg.raw.get("apns") or {}
    team = str(a.get("team_id") or "")
    if not team:
        return None
    by_env: dict[str, APNs] = {}
    both = APNs.load(cfg, a, team, "apns.p8")
    if both:
        by_env = {"sandbox": both, "production": both}
    for env in ("sandbox", "production"):
        k = APNs.load(cfg, a.get(env) or {}, team, f"apns-{env}.p8")
        if k:
            by_env[env] = k
    return Keys(by_env) if by_env else None


async def _post(client, url: str, headers: dict, payload: dict):
    try:
        return await client.post(url, json=payload, headers=headers)
    except Exception as e:  # noqa: BLE001
        return e


def _reason(r) -> str | None:
    if isinstance(r, Exception):
        return str(r)[:120]
    if r.status_code in (200, 201):
        return None
    try:
        return r.json().get("reason")
    except Exception:  # noqa: BLE001
        return r.text[:120] or None


async def create_channel(keys: Keys, client, env: str, bundle: str) -> tuple[int, str | None, str | None]:
    """Un canal pour les activités en direct (sans message gardé : une activité qui s'abonne plus tard ne reçoit pas
    une vieille fin). (code, identifiant du canal, raison)."""
    k = keys.by_env.get(env)
    if k is None:
        return 0, None, f"pas de clé APNs pour l'environnement {env}"
    from urllib.parse import quote
    r = await _post(client, f"{MANAGE[env]}/1/apps/{quote(bundle, safe='.-')}/channels", {"authorization": f"bearer {k.bearer()}"},
                    {"message-storage-policy": 0, "push-type": "LiveActivity"})
    if isinstance(r, Exception):
        return 0, None, _reason(r)
    return r.status_code, r.headers.get("apns-channel-id"), _reason(r)


async def broadcast(keys: Keys, client, env: str, bundle: str, channel: str, payload: dict,
                    priority: int = 10) -> tuple[int, str | None]:
    """Un envoi à toutes les activités abonnées au canal (expiration 0 : rien n'est gardé)."""
    k = keys.by_env.get(env)
    if k is None:
        return 0, f"pas de clé APNs pour l'environnement {env}"
    headers = {"authorization": f"bearer {k.bearer()}", "apns-channel-id": channel, "apns-push-type": "liveactivity",
               "apns-expiration": "0", "apns-priority": str(priority)}
    last = (0, "aucun serveur joint")
    from urllib.parse import quote
    for host in BROADCAST[env]:
        r = await _post(client, f"{host}/4/broadcasts/apps/{quote(bundle, safe='.-')}", headers, payload)
        if isinstance(r, Exception) or r.status_code == 404:
            last = (0 if isinstance(r, Exception) else 404, _reason(r))
            continue
        return r.status_code, _reason(r)
    return last


def client():
    import httpx
    return httpx.AsyncClient(http2=True, timeout=15)


def sync_client():
    import httpx
    from . import net
    return httpx.Client(http2=True, timeout=net.TIMEOUT_S)


__all__ = ["APNs", "Keys", "from_config", "create_channel", "broadcast", "apple_date", "client", "sync_client", "GONE", "HOSTS"]
