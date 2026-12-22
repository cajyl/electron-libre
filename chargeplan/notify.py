"""Notifications push via ntfy (auto-hébergeable, appli iOS/Android) et rappels programmés.

Les boutons des notifications (ntfy "actions") appellent directement l'API :
« Limiter à 80 % », « Rien de prévu », « Dans 3 h »... sans ouvrir d'appli.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

import httpx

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
                    "5 min après le branchement : le résumé, et « je te rappelle de venir la débrancher ? »", True),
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
    if method.upper() != "POST" or not exp.isdigit() or not sig or int(exp) < now:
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
    if api.get("_app_links"):
        return app_link(path)
    base = (api.get("public_url") or "").split("?")[0].rstrip("/")
    return base + path if base else None


def action_view(label: str, api: dict, path: str = "/") -> dict | None:
    base = (api.get("public_url") or "").split("?")[0].rstrip("/")
    if not base:
        return None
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
    topic = cfg_notify.get("topic")
    acts = [a for a in (actions or []) if a][:3]  # ntfy : 3 boutons max
    if not topic:
        log.info("[notif non envoyée, pas de sujet ntfy] %s", title)   # le texte peut citer des lieux
        return False
    client = client or httpx.Client(timeout=15)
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
        log.warning("ntfy : %s", e)
        return False


def once(con, key: str) -> bool:
    """True la première fois qu'on voit `key` (évite de renvoyer la même alerte)."""
    try:
        con.execute("INSERT INTO alert_sent(key, ts) VALUES(?, ?)", (key, _now()))
        con.commit()
        return True
    except Exception:  # noqa: BLE001
        return False


# ---- rappels programmés --------------------------------------------------------


def schedule(con, key: str, due: datetime, title: str, body: str, priority: int = 3,
             tags: list[str] | None = None, actions: list[dict | None] | None = None,
             condition: str | None = None, kind: str | None = None) -> None:
    """Crée ou déplace un rappel (sauf s'il a déjà été envoyé).

    `condition` : revérifiée au moment d'envoyer (« evening », « plugged:12 »...). Si elle ne tient plus
    (la voiture a été branchée entre-temps, la charge est finie), le rappel est abandonné sans bruit.
    """
    con.execute(
        """INSERT INTO reminder(key, due_ts, title, body, priority, tags, actions, condition, kind)
           VALUES(?,?,?,?,?,?,?,?,?)
           ON CONFLICT(key) DO UPDATE SET due_ts=excluded.due_ts, title=excluded.title, body=excluded.body,
             priority=excluded.priority, tags=excluded.tags, actions=excluded.actions, cancelled=0,
             condition=excluded.condition, kind=excluded.kind
           WHERE reminder.sent_ts IS NULL""",
        (key, due.astimezone(timezone.utc).isoformat(timespec="seconds"), title, body, priority,
         json.dumps(tags or []), json.dumps([a for a in (actions or []) if a]), condition, kind),
    )
    con.commit()


def reschedule(con, key: str, due: datetime, priority: int | None = None) -> bool:
    """Reporte un rappel, même déjà envoyé (« rappelle-moi dans 1 h »). False s'il n'existe pas."""
    cur = con.execute(
        "UPDATE reminder SET due_ts=?, sent_ts=NULL, cancelled=0, priority=COALESCE(?, priority) WHERE key=?",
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


def send_due(con, cfg_notify: dict, now: datetime | None = None, click: str | None = None,
             check=None) -> list[str]:
    """Envoie les rappels échus. `check(condition, rappel) -> bool` : False abandonne le rappel."""
    now = now or datetime.now(timezone.utc)
    sent = []
    for r in con.execute("SELECT * FROM reminder WHERE sent_ts IS NULL AND cancelled=0 AND due_ts <= ?",
                         (now.astimezone(timezone.utc).isoformat(timespec="seconds"),)).fetchall():
        title, body = r["title"], r["body"]
        if not allowed(r["kind"] if "kind" in r.keys() else None):  # coupée dans les réglages entre-temps
            con.execute("UPDATE reminder SET cancelled=1 WHERE key=?", (r["key"],))
            continue
        if r["condition"] and check is not None:
            res = check(r["condition"], dict(r))
            if not res:
                con.execute("UPDATE reminder SET cancelled=1 WHERE key=?", (r["key"],))
                continue
            if isinstance(res, dict):  # message rafraîchi (le % a pu changer depuis la programmation)
                title, body = res.get("title", title), res.get("body", body)
        ok = send(cfg_notify, title, body, r["priority"], json.loads(r["tags"] or "[]"), click,
                  json.loads(r["actions"] or "[]"))
        if not ok and cfg_notify.get("topic"):
            # ntfy injoignable un instant : le rappel attend le tour suivant (avant : marqué envoyé et perdu, alors
            # que c'est souvent « Débranche avant 8 h », 16/12/2026) ; abandonné après 30 min de retard
            try:
                late = now - datetime.fromisoformat(r["due_ts"])
            except (TypeError, ValueError):
                late = timedelta(hours=1)
            if late > timedelta(minutes=RETRY_MINUTES):
                con.execute("UPDATE reminder SET cancelled=1 WHERE key=?", (r["key"],))
                log.warning("rappel abandonné après %d min sans pouvoir l'envoyer : %s", RETRY_MINUTES, title)
            continue
        con.execute("UPDATE reminder SET sent_ts=? WHERE key=?", (_now(), r["key"]))
        sent.append(r["key"])
    con.commit()
    return sent
