"""`chargeplan doctor` : tout ce qui doit marcher avant de compter sur l'outil, vérifié pour de vrai.

Chaque contrôle renvoie (état, sujet, détail) : « ok », « attention » (ça marche en mode dégradé)
ou « erreur » (une fonction importante est aveugle). Rien n'est modifié, sauf avec `send_test`
(une notification d'essai) et `poll` (un relevé de la voiture, enregistré comme les autres).
"""

from __future__ import annotations

import asyncio
import contextlib
import sqlite3
from datetime import datetime, timedelta, timezone

import yaml

from . import agenda, db, irve, notify, push
from .config import PKG, unknown_keys, wrong_types
from .energy import fr
from .security import safe
from .vehicle import RenaultProvider, commande, store_state

OK, WARN, FAIL = "ok", "attention", "erreur"


def _age(ts: str | None) -> timedelta | None:
    if not ts:
        return None
    try:
        d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - d


def _h(td: timedelta | None) -> str:
    if td is None:
        return "?"
    h = td.total_seconds() / 3600
    return f"{h * 60:.0f} min" if h < 1 else f"{h:.0f} h" if h < 48 else f"{h / 24:.0f} jours"


def stale_prices(today, days: int = 90) -> list[str]:
    """Les prix relevés à la main qu'il est temps de relire : plus de trois mois, ou une offre finie."""
    data = yaml.safe_load((PKG / "data" / "networks.yaml").read_text(encoding="utf-8"))
    out = []
    for r in data.get("networks", []) + data.get("offers", []):
        name = r.get("label") or next(iter((r.get("match") or {}).values()), "?")
        if r.get("until") and r["until"] < today:
            out.append(f"{name} (offre finie le {r['until']:%d/%m/%Y})")
        elif not r.get("verified") or (today - r["verified"]).days > days:
            out.append(f"{name} (lu le {r['verified']:%d/%m/%Y})" if r.get("verified") else f"{name} (sans date)")
    return list(dict.fromkeys(out))


def no_config(cfg) -> str | None:
    """Sans config.yaml, tout a l'air cassé (ni maison, ni voiture, ni notifications) : autant dire d'abord pourquoi."""
    if cfg.given is not None:
        return None
    return ("pas de config.yaml ici : lance cette commande dans le dossier du projet, ou copie config.example.yaml en "
            "config.yaml et écris ton adresse dans home.address")


def run(svc, poll: bool = False, send_test: bool = False, push_test: bool = False) -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    cfg = svc.cfg

    def add(state, topic, detail):
        out.append((state, topic, detail))

    if why := no_config(cfg):
        add(FAIL, "réglages", why)
    from . import backup
    if bad := backup.check(svc.con):   # la suite lit la base : elle planterait au lieu de le dire
        add(FAIL, "état de la base", f"abîmée ({bad}) : arrête le serveur et restaure une sauvegarde")
        return out

    # ---- véhicule et maison -------------------------------------------------------
    p = svc.profile
    add(OK, "profil", f"{p.name}, {p.usable_kwh:g} kWh utiles, AC {fr(p.ac_power_kw(22))} kW effectifs, "
                      f"conso de référence {fr(p.consumption.reference_kwh_100)} kWh/100"
        + (f" ({p.consumption.calibrated})" if p.consumption.calibrated else ""))
    home = svc.home_place()
    if home:
        add(OK, "maison", f"{home.label} ({home.lat:.4f}, {home.lon:.4f})"
            + ("" if cfg["home"].get("charger_kw") else ", pas de prise à la maison"))
    else:
        add(FAIL, "maison", "home.address absente ou introuvable : plans, préchauffage et habitudes en pâtissent")

    # ---- bornes -------------------------------------------------------------------
    n = svc.con.execute("SELECT COUNT(*) FROM station").fetchone()[0]
    last_run = svc.con.execute("SELECT MAX(import_run) FROM station").fetchone()[0]
    if n < 1000:
        add(FAIL, "base IRVE", f"{n} stations : le serveur la télécharge seul (nouvel essai toutes les 10 min), ou "
                               f"lance {commande('import all')}")
    else:
        age = _age(last_run)
        add(OK if age and age < timedelta(days=3) else WARN, "base IRVE",
            f"{n} stations, importée il y a {_h(age)}")
    fetched = svc.con.execute("SELECT MAX(fetched_at) FROM dyn").fetchone()[0]
    age = _age(fetched)
    add(OK if age and age < timedelta(hours=2) else WARN, "temps réel", f"dernier relevé il y a {_h(age)}"
        if fetched else "jamais importé")
    try:
        src = irve.resolve_sources(cfg["irve"].get("datasets"))
        add(OK if "statique" in src and "dynamique" in src else FAIL, "sources data.gouv.fr",
            ", ".join(sorted(src)) or "aucune ressource reconnue")
    except Exception as e:  # noqa: BLE001
        add(FAIL, "sources data.gouv.fr", safe(e)[:150])
    mine = svc.con.execute("SELECT COUNT(*) FROM my_tariff").fetchone()[0]
    add(OK if mine else WARN, "tes tarifs", f"{mine} borne(s) avec ton tarif" if mine else
        f"aucun : saisis celui de ta borne habituelle (« Mon tarif » sur la carte, ou {commande('tarif')})")

    if old := stale_prices(datetime.now(svc.tz).date()):
        add(WARN, "prix des réseaux", f"{len(old)} à relire, ou mets l'appli à jour : {', '.join(old[:4])}" + (", etc." if len(old) > 4 else ""))

    # ---- services externes --------------------------------------------------------
    if home:
        try:
            rt = svc.route_fn((home.lat, home.lon), (home.lat + 0.08, home.lon + 0.05))
            add(WARN if rt.approximate else OK, "itinéraires (OSRM)",
                "injoignable, estimation à vol d'oiseau" if rt.approximate else
                f"{cfg['services']['osrm_url']} répond ({rt.distance_km:.1f} km d'essai)")
        except Exception as e:  # noqa: BLE001
            add(WARN, "itinéraires (OSRM)", safe(e)[:150])
        t = svc.temp_fn(home.lat, home.lon, datetime.now(svc.tz))
        add(OK if t is not None else WARN, "météo (Open-Meteo)",
            f"{t:.1f} °C à la maison".replace(".", ",") if t is not None else "injoignable, normales de saison")
    if not cfg["services"]["osrm_url"].startswith(("http://osrm", "http://localhost", "http://127.")):
        add(WARN, "OSRM public", "router.project-osrm.org est une démo sans garantie : prévoir ton OSRM (README)")

    # ---- voiture ------------------------------------------------------------------
    prov = svc.provider()
    if isinstance(prov, RenaultProvider):
        if not prov.cred_path.exists():
            add(FAIL, "My Renault", f"compte pas encore relié : lance {commande('renault-login')} (code par e-mail)")
        else:
            import json
            cred = json.loads(prov.cred_path.read_text())
            add(OK, "My Renault", f"jeton du {cred.get('login_ts', '?')[:10]}, {cred.get('model') or '?'} "
                                  f"({cred.get('model_code') or 'code modèle inconnu'})")
            h = svc.health()
            if h["vehicle"] != "ok":
                add(FAIL if h["vehicle"] == "auth" else WARN, "relevés de la voiture", h["text"])
            if poll:
                try:
                    st = asyncio.run(prov.fetch())
                    store_state(svc.con, st)
                    stale = _age(st.data_ts)
                    add(OK, "relevé", f"{st.soc} %, {st.autonomy_km} km, prise {st.plug}, état {st.charge_state}, "
                                      f"donnée de la voiture vieille de {_h(stale)}")
                    for what, val, without in (
                            ("kilométrage", st.mileage_km, "pas de conso réelle ni de bilan"),
                            ("GPS", st.lat, "pas de reconnaissance de la borne ni d'habitudes"),
                            ("température extérieure", st.outside_temp, "la météo prend le relais pour les stats"),
                            ("puissance de charge", st.power_kw if st.plugged else 0.0,
                             "déduite de la montée du % pendant la charge")):
                        add(OK if val is not None else WARN, f"relevé : {what}", "reçu" if val is not None else
                            f"non renvoyé : {without}")
                    for ep, why in (("soc-levels", "limite de charge"), ("actions/hvac-start", "préchauffage"),
                                    ("actions/hvac-stop", "arrêt du préchauffage")):
                        stt = svc.endpoint_status(ep)
                        add(OK if stt == "ok" else WARN, f"action : {why}",
                            {"ok": "documentée pour ce modèle", "refusé": "refusée par l'API pour ce modèle"}.get(
                                stt, "non documentée pour ce modèle : peut marcher ou non, pas de bouton"))
                except Exception as e:  # noqa: BLE001
                    add(FAIL, "relevé", safe(e)[:200])
    elif getattr(prov, "demo", False):
        add(WARN, "voiture", "voiture de démonstration (vehicle.provider: demo) : pour la tienne, mets "
                             f"vehicle.provider: renault, puis lance {commande('renault-login')}")
    else:
        add(WARN, "voiture", f"fournisseur manuel : saisis le % dans l'appli ou avec {commande('set-soc')}")
    st = svc.soc_now()[1]
    if st:
        age = _age(st.ts)
        add(OK if age is not None and age < timedelta(hours=2) else WARN, "dernier relevé en base",
            f"{fr(st.soc, 0)} % il y a {_h(age)}" if st.soc is not None else f"sans % il y a {_h(age)}")

    # ---- agenda et notifications --------------------------------------------------
    a = cfg["agenda"]
    if a.get("ical_url"):
        try:
            trips = agenda.upcoming_trips(a["ical_url"], 7 * 24, a["ignore_keywords"], cfg["timezone"])
            add(OK, "agenda", f"lisible, {len(trips)} événement(s) avec un lieu dans les 7 jours")
        except Exception as e:  # noqa: BLE001
            add(FAIL, "agenda", f"illisible : {safe(e)[:150]}")
    else:
        add(WARN, "agenda", "pas d'adresse iCal (CHARGEPLAN_ICAL_URL) : seuls les trajets déclarés comptent")
    n_cfg = cfg["notify"]
    phones = len(push.alert_devices(svc))
    if phones:
        add(OK, "messages dans l'appli", f"{phones} iPhone" + ("" if n_cfg.get("topic") else ", pas de secours par ntfy"))
    if not n_cfg.get("topic"):
        if not phones:
            add(FAIL, "notifications", "ni iPhone, ni sujet ntfy (CHARGEPLAN_NTFY_TOPIC) : aucune alerte ne partira")
    else:
        # avec un jeton, le serveur ntfy est fermé : le nom du sujet n'a pas besoin d'être secret
        short = not n_cfg.get("token") and len(n_cfg["topic"]) < 20
        guard = "accès par jeton" if n_cfg.get("token") else (
            f"sujet de {len(n_cfg['topic'])} caractères" + (" (trop court : n'importe qui peut le deviner et lire "
                                                            "tes alertes)" if short else ""))
        add(WARN if short else OK, "notifications", f"ntfy {n_cfg['ntfy_url']}, {guard}"
            + (", en secours" if phones else ""))
    if send_test and notify.ready(n_cfg):
        sent = notify.send(n_cfg, "Électron libre : essai", "Les messages arrivent bien sur cet appareil.", 3,
                           ["white_check_mark"], None, [notify.action_http("Tester le bouton", cfg["api"], "/api/ping"),
                                                        notify.action_view("Ouvrir la carte", cfg["api"], "/#/bornes")])
        add(OK if sent else FAIL, "notification d'essai", "envoyée" if sent else "refusée")
    # ---- notifications d'Apple (pastille, widgets, activités en direct appli fermée)
    ps = push.status(svc)
    if not ps["ready"]:
        add(WARN, "notifications d'Apple", "pas de clé APNs (apns.team_id, apns.sandbox / apns.production) : la pastille et "
            "les widgets ne suivent la voiture qu'à l'ouverture de l'appli")
    else:
        add(OK, "notifications d'Apple", f"clé(s) pour {', '.join(ps['envs'])}, {ps['devices']} iPhone enregistré(s)"
            + (f", dernière erreur : {ps['last_error']}" if ps.get("last_error") else ""))
        if push_test:
            for r in asyncio.run(push.test(svc)):
                add(OK if r.get("code") == 200 else FAIL, "envoi Apple",
                    f"appareil {r.get('device')}, {r.get('what')} : {r.get('code')} {r.get('reason') or ''}".strip()
                    if "code" in r else str(r))
    api = cfg["api"]
    from . import security
    has_key = api.get("token") or (cfg.data_dir / security.TOKEN_FILE).exists()
    add(OK if has_key else WARN, "clé de l'API", f"définie ({commande('key')} l'affiche)" if has_key else
        "aucune : créée au premier lancement du serveur, sauf en mode « cette machine sans clé »")
    add(OK if api.get("public_url") else WARN, "adresse publique", (api.get("public_url") or "").split("?")[0] or
        "api.public_url vide : ouvre l'appli web par son adresse https, le serveur la retiendra ; sinon les boutons "
        "des notifications ne marcheront pas")
    age = backup.last_age_hours(svc)
    add(OK if age is not None and age < 36 else WARN, "sauvegarde de la base",
        f"dernière il y a {age:.0f} h, dans {backup.folder(svc.cfg.data_dir)}".replace(".", ",") if age is not None
        else "aucune encore : la première part la nuit suivant le démarrage")
    add(OK, "état de la base", "se relit en entier")
    free = backup.free_bytes(svc.cfg.data_dir) / 1024 ** 3
    add(OK if free > 1 else WARN, "place sur le disque", f"{fr(free)} Go libres" + ("" if free > 1 else " : sous 0,2 Go, plus de sauvegarde"))
    for name in unknown_keys(cfg.given or {}):
        add(WARN, "réglage inconnu", f"{name} : rien ne le lit")
    for name in wrong_types(cfg.given or {})[1]:
        add(WARN, "réglage illisible", f"{name} : la valeur d'origine sert à sa place")
    with contextlib.suppress(sqlite3.Error):   # base pleine ou abîmée : le contrôle va quand même au bout
        db.set_meta(svc.con, "doctor:last", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return out
