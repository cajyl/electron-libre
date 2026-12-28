"""Notifications et rappels programmés : par Apple vers l'appli de l'iPhone quand elle les accepte (`push.alert`,
22/12/2026), sinon par ntfy (auto-hébergeable, iOS et Android). Jamais les deux : un message, une notification.

Les boutons des notifications (ntfy "actions") appellent directement l'API :
« Limiter à 80 % », « Rien de prévu », « Dans 3 h »... sans ouvrir d'appli.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

import httpx

from . import net, security
from .garage import titled, with_car

log = logging.getLogger(__name__)

# Familles de notifications, chacune réglable (demande d'Augustin du 7/12/2026 : « ça c'est des choses que je
# veux, ça c'est des choses que je veux pas »). Clé : (titre, ce que ça fait, activée par défaut).
KINDS: dict[str, tuple[str, str, bool]] = {
    "soir_dehors": ("Rappel du soir, hors de chez toi",
                    "À 20 h, voiture pas branchée loin de la maison : sous 50 % ou pas assez pour rentrer.", True),
    "soir_maison": ("Rappel du soir, à la maison",
                    "Seulement si la batterie prévue l'exige : recharge conseillée ce soir, ou sous 25 %.", True),
    "veille": ("Rappel la veille d'un trajet", "À 18 h, la veille de chaque trajet, même si la batterie suffit.", True),
    "trajet": ("Batterie trop basse pour un trajet", "De la veille au départ, si la batterie ne suffit pas.", True),
    "semaine": ("Mode semaine", "Le dimanche à 19 h, si la batterie est sous 50 % et rien de prévu : des déplacements "
                "d'ici mercredi ?", True),
    "weekend": ("Mode week-end", "Le vendredi à 8 h, si la batterie est sous 50 % et rien de prévu : des déplacements "
                "ce week-end ?", True),
    "branchement": ("Question du branchement",
                    "2 min après l'arrivée du courant : le résumé, et « je te rappelle de venir la débrancher ? »", True),
    "heure_limite": ("Heure limite de débranchement",
                     "Avant que l'occupation se paie, ou que la station ferme.", True),
    "fin_charge": ("Fin de charge", "Objectif atteint, charge terminée, récapitulatif au débranchement.", True),
    "anomalie": ("Charge anormale", "Branchée sans charger, charge plus lente que prévu, erreur.", True),
    "batterie_basse": ("Batterie basse", "Sous 20 %, voiture pas branchée.", True),
    "prechauffage": ("Préchauffage", "Annonce, lancement ou refus du préchauffage avant un départ.", True),
    "stationnement": ("Abonnement résident", "Avant la fin de ton abonnement de stationnement, puis chaque jour tant "
                      "que le renouvellement n'est pas noté (réglable).", True),
    "bilan": ("Bilan du mois", "Le 1er du mois : km, kWh, coût, ce qui a marché.", True),
    "systeme": ("Santé de l'outil", "Voiture injoignable, connexion My Renault à refaire, base des bornes.", True),
}
_policy = None  # fonction (famille) -> bool, posée par le service (préférences en base)


def set_policy(fn) -> None:
    global _policy
    _policy = fn


_apple = None  # fonction (titre, texte, priorité, lien, boutons, famille) -> bool, posée par le service
_apple_ready = None


def set_apple(send_fn, ready_fn) -> None:
    global _apple, _apple_ready
    _apple, _apple_ready = send_fn, ready_fn


def ready(cfg_notify: dict) -> bool:
    """Un message a-t-il un chemin vers toi (l'appli de l'iPhone, ou ntfy) ?"""
    try:
        return bool(cfg_notify.get("topic")) or bool(_apple_ready and _apple_ready())
    except Exception:  # noqa: BLE001
        return bool(cfg_notify.get("topic"))


def allowed(kind: str | None) -> bool:
    if not kind or _policy is None:
        return True
    try:
        return bool(_policy(kind))
    except Exception:  # noqa: BLE001  (préférences illisibles : on prévient plutôt que de se taire)
        return True


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# Les boutons des notifications ne portent jamais le jeton de l'API : ntfy (et ntfy.sh s'il sert de relais) verrait
# passer la clé de tout l'outil. Chaque bouton porte une signature propre à son action (méthode, chemin et
# paramètres), valable 36 heures et **une seule fois** : volée, elle ne permet que de refaire ce geste-là, une fois,
# et pas après son expiration. Un lien ouvert dans un navigateur (GET) ne déclenche jamais une action signée.
ACTION_TTL_S = 36 * 3600


def _canonical(method: str, path: str, params: list[tuple[str, str]], exp: str) -> bytes:
    kept = sorted((k, v) for k, v in params if k not in ("sig", "exp", "token"))
    return f"{method.upper()} {path}?{urlencode(kept)}|{exp}".encode()


def _sig(token: str, method: str, path: str, params: list[tuple[str, str]], exp: str) -> str:
    return hmac.new(token.encode(), _canonical(method, path, params, exp), hashlib.sha256).hexdigest()[:32]


def signed_path(api: dict, path: str, ttl_s: int = ACTION_TTL_S, now: float | None = None,
                method: str = "POST") -> str:
    """Ajoute `exp` et `sig` au chemin (rien sans jeton configuré)."""
    path = with_car(path)   # la voiture fait partie de ce qui est signé
    token = api.get("token")
    if not token:
        return path
    parts = urlsplit(path)
    params = parse_qsl(parts.query, keep_blank_values=True)
    exp = str(int((now if now is not None else time.time()) + ttl_s))
    sig = _sig(token, method, parts.path, params, exp)
    return f"{parts.path}?{urlencode(params + [('exp', exp), ('sig', sig)])}"


def check_signed(token: str, path: str, params: list[tuple[str, str]], now: float | None = None,
                 method: str = "POST", con=None) -> bool:
    """Vrai si la requête porte une signature valide, pas expirée, pour cette méthode, ce chemin et ces paramètres.
    Avec `con`, la signature ne sert qu'une fois (table `used_sig`)."""
    d = dict(params)
    exp, sig = d.get("exp", ""), d.get("sig", "")
    now = now if now is not None else time.time()
    if method.upper() != "POST" or not re.fullmatch(r"[0-9]{1,12}", exp) or not sig or int(exp) < now:
        return False
    # en octets : une signature non ASCII faisait lever compare_digest (erreur 500 sans clé, 16/12/2026)
    if not hmac.compare_digest(sig.encode(), _sig(token, method, path, params, exp).encode()):
        return False
    if con is not None:
        con.execute("DELETE FROM used_sig WHERE exp < ?", (int(now),))
        cur = con.execute("INSERT OR IGNORE INTO used_sig(sig, exp) VALUES(?, ?)", (sig, int(exp)))
        con.commit()
        if cur.rowcount == 0:
            log.info("bouton de notification déjà utilisé : refusé")
            return False
    return True


def action_http(label: str, api: dict, path: str, clear: bool = True) -> dict | None:
    """Bouton qui appelle l'API (POST), signé pour cette seule action. Nécessite api.public_url."""
    base = (api.get("public_url") or "").split("?")[0].rstrip("/")
    if not base:
        return None
    return {"action": "http", "label": label, "url": base + signed_path(api, path), "method": "POST", "clear": clear}


def fresh(actions: list[dict], api: dict) -> list[dict]:
    """Les mêmes boutons, signés à l'instant : une signature ne sert qu'une fois et ne vit que 36 h, un rappel reporté repart
    avec les siens (« Dans 1 h » touché une seconde fois ne faisait plus rien, revue du 23/12/2026)."""
    out = []
    for a in actions:
        if a.get("action") == "http" and "/api/" in a.get("url", ""):
            base, _, rest = a["url"].partition("/api/")
            path, _, query = rest.partition("?")
            params = [(k, v) for k, v in parse_qsl(query, keep_blank_values=True) if k not in ("exp", "sig")]
            a = {**a, "url": base + signed_path(api, f"/api/{path}" + (f"?{urlencode(params)}" if params else ""))}
        out.append(a)
    return out


def app_links(con) -> bool | None:
    """Les boutons « voir » ouvrent-ils l'appli de l'iPhone ? None : jamais choisi (donc le navigateur)."""
    from .db import get_meta
    v = get_meta(con, "notify:app_links")
    return json.loads(v) if v else None


def set_app_links(con, api: dict, on: bool) -> None:
    from .db import set_meta
    set_meta(con, "notify:app_links", json.dumps(bool(on)))
    api["_app_links"] = bool(on)


def app_link(path: str) -> str:
    return "electronlibre://open?path=" + quote(path, safe="")


def click_url(api: dict, path: str = "/") -> str | None:
    """Ce que le toucher d'une notification ouvre : l'appli de l'iPhone si on le lui a demandé, sinon la page web."""
    path = with_car(path)
    if api.get("_app_links"):
        return app_link(path)
    base = (api.get("public_url") or "").split("?")[0].rstrip("/")
    return base + path if base else None


def action_view(label: str, api: dict, path: str = "/") -> dict | None:
    base = (api.get("public_url") or "").split("?")[0].rstrip("/")
    if not base:
        return None
    path = with_car(path)
    if api.get("_app_links"):   # l'appli de l'iPhone plutôt que le navigateur (réglage de Plus, 22/12/2026)
        return {"action": "view", "label": label, "url": app_link(path)}
    # pas de jeton dans le lien : l'appli du téléphone l'a déjà (ouverte une fois avec ?token=..., gardé en local)
    return {"action": "view", "label": label, "url": base + path}


def send(cfg_notify: dict, title: str, message: str, priority: int = 3, tags: list[str] | None = None,
         click: str | None = None, actions: list[dict | None] | None = None,
         client: httpx.Client | None = None, kind: str | None = None) -> bool:
    if not allowed(kind):
        log.info("[notif coupée dans tes réglages : %s] %s", kind, title)
        return False
    # une adresse qui viendrait d'un texte d'erreur porterait le compte, la position ou un secret : jamais dans un message
    title, message = titled(security.safe(title, None)), security.safe(message, None)
    topic = cfg_notify.get("topic")
    acts = [a for a in (actions or []) if a][:3]  # ntfy : 3 boutons max
    if _apple is not None and client is None:
        try:
            if _apple(title, message, priority, click, acts, kind):
                return True   # affichée par l'appli : ntfy se tait
        except Exception:  # noqa: BLE001  (Apple injoignable : ntfy prend le relais)
            log.exception("notification d'Apple")
    if not topic:
        log.info("[notif non envoyée, pas de sujet ntfy] %s", title)   # le texte peut citer des lieux
        return False
    host = urlsplit(cfg_notify["ntfy_url"]).netloc
    if client is None and net.paused(f"ntfy {host}"):   # il vient de ne pas répondre : le rappel attend le tour suivant
        return False
    own, client = client is None, client or httpx.Client(timeout=net.TIMEOUT_S)
    headers = {}
    if cfg_notify.get("token"):
        headers["Authorization"] = f"Bearer {cfg_notify['token']}"
    body = {"topic": topic, "title": title, "message": message, "priority": priority, "tags": tags or []}
    if click:
        body["click"] = click
    if acts:
        body["actions"] = acts
    try:
        client.post(cfg_notify["ntfy_url"].rstrip("/"), json=body, headers=headers).raise_for_status()
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("ntfy : %s", security.safe(e))
        if isinstance(e, httpx.TransportError):   # l'attendre à chaque message figeait tout le serveur (45 s mesurées)
            net.pause(f"ntfy {host}", 55)
        return False
    finally:
        if own:
            client.close()


# Ce qui est parti sans pouvoir être noté (disque plein, base en lecture seule) reste en mémoire, dans `con.said` : sans cela, plus
# aucune alerte neuve ne partait, et un rappel échu repartait chaque minute (revue du 24/12/2026).


def seen(con, key: str) -> bool:
    """Cette alerte est-elle déjà partie ? Notée dans la base, ou gardée en mémoire pendant une panne."""
    return key in con.said or con.execute("SELECT 1 FROM alert_sent WHERE key=?", (key,)).fetchone() is not None


def once(con, key: str) -> bool:
    """True la première fois qu'on voit `key` (évite de renvoyer la même alerte)."""
    told = seen(con, key)
    if told and key not in con.said:
        return False
    try:
        con.execute("INSERT OR IGNORE INTO alert_sent(key, ts) VALUES(?, ?)", (key, _now()))
        con.commit()
        con.said.discard(key)
    except sqlite3.OperationalError as e:
        if not told:
            log.warning("alerte impossible à noter (%s) : envoyée quand même", e)
            con.said.add(key)
    return not told


def _write(con, sql: str, *args) -> bool:
    """Une écriture qui peut attendre : base pleine ou fermée, les messages suivants partent quand même."""
    try:
        con.execute(sql, args)
        con.commit()
        return True
    except sqlite3.OperationalError as e:
        log.warning("messages : écriture impossible (%s)", e)
        return False


def deliver(con, cfg_notify: dict, key: str, title: str, body: str, priority: int = 3, tags: list[str] | None = None,
            click: str | None = None, actions: list[dict | None] | None = None, kind: str | None = None,
            condition: str | None = None) -> bool:
    """Un message, une seule fois (`key`). L'envoi rate (réseau, Apple, ntfy) : il rejoint les rappels, qui réessaient chaque
    minute pendant 30 min. Avant, il était noté envoyé et perdu, « 80 % atteints » compris (revue du 23/12/2026).
    `condition` : revérifiée à la reprise (« plugged:12 »). False si ce message a déjà été dit."""
    if not once(con, key):
        return False
    if not send(cfg_notify, title, body, priority, tags, click, actions, kind=kind) and allowed(kind) and ready(cfg_notify):
        try:
            schedule(con, f"msg:{key}", datetime.now(timezone.utc), title, body, priority, tags, actions, condition, kind)
        except sqlite3.OperationalError:   # ni envoyée ni gardée : le prochain passage recommence
            con.said.discard(key)
            _write(con, "DELETE FROM alert_sent WHERE key=?", key)
            return False
    return True


def night(now: datetime) -> bool:
    """De 22 h à 7 h (heure locale déjà dans `now`), seul sonne ce qui ne peut pas attendre le matin."""
    return now.hour >= 22 or now.hour < 7


# ---- rappels programmés --------------------------------------------------------


def schedule(con, key: str, due: datetime, title: str, body: str, priority: int = 3,
             tags: list[str] | None = None, actions: list[dict | None] | None = None,
             condition: str | None = None, kind: str | None = None, expires: datetime | None = None) -> None:
    """Crée ou déplace un rappel (sauf s'il a déjà été envoyé). `expires` : passé cette heure, il ne dit plus rien de vrai
    (« À débrancher avant 8 h » reçu à 10 h, le serveur revenu d'une panne) et ne part pas.

    `condition` : revérifiée au moment d'envoyer (« evening », « plugged:12 »...). Si elle ne tient plus
    (la voiture a été branchée entre-temps, la charge est finie), le rappel est abandonné sans bruit.
    """
    con.execute(
        """INSERT INTO reminder(key, due_ts, title, body, priority, tags, actions, condition, kind, expires_ts)
           VALUES(?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(key) DO UPDATE SET due_ts=excluded.due_ts, title=excluded.title, body=excluded.body,
             priority=excluded.priority, tags=excluded.tags, actions=excluded.actions, cancelled=0,
             condition=excluded.condition, kind=excluded.kind, expires_ts=excluded.expires_ts
           WHERE reminder.sent_ts IS NULL""",
        (key, due.astimezone(timezone.utc).isoformat(timespec="seconds"), title, body, priority,
         json.dumps(tags or []), json.dumps([a for a in (actions or []) if a]), condition, kind,
         expires.astimezone(timezone.utc).isoformat(timespec="seconds") if expires else None),
    )
    con.commit()


def reschedule(con, key: str, due: datetime, priority: int | None = None) -> bool:
    """Reporte un rappel, même déjà envoyé (« rappelle-moi dans 1 h »). False s'il n'existe pas."""
    cur = con.execute(
        "UPDATE reminder SET due_ts=?, sent_ts=NULL, cancelled=0, expires_ts=NULL, priority=COALESCE(?, priority) WHERE key=?",
        (due.astimezone(timezone.utc).isoformat(timespec="seconds"), priority, key))
    con.commit()
    return cur.rowcount > 0


def get(con, key: str) -> dict | None:
    r = con.execute("SELECT * FROM reminder WHERE key=?", (key,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["actions"] = json.loads(d["actions"] or "[]")
    d["tags"] = json.loads(d["tags"] or "[]")
    return d


def _like(prefix: str) -> str:
    """Le préfixe tel quel : un « % » ou un « _ » venu d'une requête n'annule pas tous les rappels."""
    return prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def cancel(con, prefix: str) -> None:
    con.execute("UPDATE reminder SET cancelled=1 WHERE key LIKE ? ESCAPE '\\' AND sent_ts IS NULL", (_like(prefix),))
    con.commit()


def pending(con, prefix: str = "") -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT * FROM reminder WHERE key LIKE ? ESCAPE '\\' AND sent_ts IS NULL AND cancelled=0 ORDER BY due_ts",
        (_like(prefix),))]


RETRY_MINUTES = 30
SICK_MINUTES = 5       # le contrôle d'un rappel plante : réessayé ce temps-là, puis envoyé tel quel


def send_due(con, cfg_notify: dict, now: datetime | None = None, click: str | None = None,
             check=None, api: dict | None = None) -> list[str]:
    """Envoie les rappels échus. `check(condition, rappel)` : False abandonne le rappel, « attends » le garde. `click` : ce
    qu'ouvre un rappel sans bouton d'écran ; les autres ouvrent le leur."""
    now = now or datetime.now(timezone.utc)
    sent = []
    for r in con.execute("SELECT * FROM reminder WHERE sent_ts IS NULL AND cancelled=0 AND due_ts <= ?",
                         (now.astimezone(timezone.utc).isoformat(timespec="seconds"),)).fetchall():
        title, body, told = r["title"], r["body"], ("rappel", r["key"], r["due_ts"])
        if told in con.said:   # parti pendant une panne de la base : il ne reste qu'à le noter
            _note_sent(con, told, title, body)
            continue
        if not allowed(r["kind"] if "kind" in r.keys() else None):  # coupée dans les réglages entre-temps
            _write(con, "UPDATE reminder SET cancelled=1 WHERE key=?", r["key"])
            continue
        if r["expires_ts"] and datetime.fromisoformat(r["expires_ts"]) < now:
            _write(con, "UPDATE reminder SET cancelled=1 WHERE key=?", r["key"])
            log.info("rappel périmé, non envoyé : %s", r["key"])
            continue
        if r["condition"] and check is not None:
            try:
                res = check(r["condition"], dict(r))
            except Exception:  # noqa: BLE001  (un rappel malade n'arrête pas les suivants)
                log.exception("contrôle du rappel %s", r["key"])
                if now - datetime.fromisoformat(r["due_ts"]) < timedelta(minutes=SICK_MINUTES):
                    continue
                res = True     # toujours en panne : son texte d'origine vaut mieux que rien
            if not res:
                _write(con, "UPDATE reminder SET cancelled=1 WHERE key=?", r["key"])
                continue
            if res == "attends":   # pas encore de quoi conclure : au prochain tour
                continue
            if isinstance(res, dict):  # message rafraîchi (le % a pu changer depuis la programmation)
                title, body = res.get("title", title), res.get("body", body)
        else:
            res = None
        acts = [a for a in res["actions"] if a] if isinstance(res, dict) and "actions" in res else json.loads(r["actions"] or "[]")
        acts = fresh(acts, api or {})
        screen = next((a["url"] for a in acts if a.get("action") == "view"), None)
        ok = send(cfg_notify, title, body, r["priority"], json.loads(r["tags"] or "[]"), screen or click, acts, kind=r["kind"])
        if not ok and ready(cfg_notify):
            # ntfy injoignable un instant : le rappel attend le tour suivant (avant : marqué envoyé et perdu, alors
            # que c'est souvent « Débranche avant 8 h », 16/12/2026) ; abandonné après 30 min de retard
            try:
                late = now - datetime.fromisoformat(r["due_ts"])
            except (TypeError, ValueError):
                late = timedelta(hours=1)
            if late > timedelta(minutes=RETRY_MINUTES):
                _write(con, "UPDATE reminder SET cancelled=1 WHERE key=?", r["key"])
                if r["key"].startswith("msg:trip:"):   # cette alerte n'est arrivée nulle part : la suivante ne se tait pas pour elle
                    _write(con, "DELETE FROM alert_sent WHERE key=?", r["key"][4:])
                log.warning("rappel abandonné après %d min sans pouvoir l'envoyer : %s", RETRY_MINUTES, title)
            continue
        _note_sent(con, told, title, body)   # le texte parti, pas celui d'avant : la page « Autre heure… » le relit
        sent.append(r["key"])
    return sent


def _note_sent(con, told: tuple, title: str, body: str) -> None:
    """Noté tout de suite, un par un : un disque plein ne fait pas repartir les autres."""
    con.said.add(told)
    if _write(con, "UPDATE reminder SET sent_ts=?, title=?, body=? WHERE key=?", _now(), title, body, told[1]):
        con.said.discard(told)
