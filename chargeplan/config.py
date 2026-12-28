"""Chargement de la configuration (YAML + variables d'environnement)."""

from __future__ import annotations

import copy
import difflib
import logging
import re
import os
from pathlib import Path

import yaml

from .pricing import load_network_rules
from .profiles import load_profile

PKG = Path(__file__).parent
ROOT = PKG.parent

DEFAULTS = {
    "data_dir": "./data",
    "timezone": "Europe/Paris",
    "vehicle": {
        "profile": "auto",   # choisi d'après le modèle et l'historique des charges ; ou un fichier de profiles/
        "provider": "renault",
        "ac_effective_kw": None,
        "renault": {"locale": "fr_FR", "vin": None},
        "poll_minutes": 30,
        "poll_minutes_charging": 10,
        # voiture éveillée (données de moins de 15 min) ou « je prends la voiture » : toutes les 5 min (0 : jamais)
        "poll_minutes_driving": 5,
        # entre deux relevés, une petite question (la batterie seule) pour voir vite un branchement ou une coupure
        "peek_minutes": 5,
    },
    # TVA de la recharge, pour l'affichage hors taxe (Corse et outre-mer : à adapter)
    "prices": {"vat_rate": 20.0},
    # le bilan compare tes kilomètres à ceux d'une voiture à essence ; 0 : pas de comparaison
    "fuel": {"l_100": 6.7},
    "home": {"address": None, "lat": None, "lon": None, "charger_kw": None, "charge_limit_pct": 80,
             "tariff": None},
    "charging": {
        "daily_target_pct": 80,
        "dc_target_pct": 80,
        "max_target_pct": 100,
        "max_marginal_eur_kwh": 0.60,
        "unplug_margin_min": 15,
        "car_limit": "ask",  # ask | auto | off
        "need_horizon_h": 36,
    },
    # mode semaine (dimanche soir, pour les 3 jours qui suivent) et mode week-end (vendredi matin, jusqu'à dimanche) :
    # la question ne part que si la batterie est sous `below_pct` et qu'aucun grand trajet n'est déjà connu (8/12/2026)
    "weekly": {"enabled": True, "ask_day": "dimanche", "ask_time": "19:00", "long_trip_km": 60, "below_pct": 50,
               "week_days": 3, "weekend": {"enabled": True, "day": "vendredi", "time": "08:00"}},
    # rappel du soir : « Voiture à brancher ce soir »
    # surtout loin de la maison : 50 % ou « assez pour rentrer » ; à la maison, seulement sous 25 %
    "evening": {"enabled": True, "time": "20:00", "until": "23:00", "below_pct": 50, "below_pct_home": 25,
                "away_km": 2, "nearby_km": 1.5},
    "comfort": {
        "enabled": True,
        # mode auto (clim avant chaque départ du calendrier et des trajets) : éteint tant qu'on ne l'allume pas dans
        # une appli (revue d'usage du 16/12/2026 : sinon la voiture chauffe avant chaque rendez-vous, sans prévenir)
        "auto": False,
        "target_temp_c": 21,
        "heat_below_c": 12,
        "cool_above_c": 26,
        "default_lead_min": 15,
        "notice_min": 15,
        "dry_run": False,
    },
    "planning": {
        "reserve_pct": 15,
        "min_arrival_at_stop_pct": 8,
        "corridor_km": 3,
        "min_dc_kw": 50,
        "time_value_eur_h": 15,
        "horizon_h": 72,
        "max_charge_pct": 85,
        "eve_time": "18:00",   # rappel la veille de chaque trajet (None : aucun)
        "eve_until": "22:00",
    },
    "agenda": {"ical_url": None, "dedicated": False, "calendar_id": None,
               "ignore_keywords": ["visio", "zoom", "meet.google", "teams", "http"]},
    "notify": {"ntfy_url": "https://ntfy.sh", "topic": None, "token": None, "low_soc_pct": 20},
    "services": {
        "osrm_url": "https://router.project-osrm.org",
        "open_meteo_url": "https://api.open-meteo.com",
        "geocoders": None,
    },
    "irve": {"datasets": None, "urls": {}, "dynamic_minutes": 60, "dynamic_minutes_active": 15, "static_hour": 4},
    "api": {"host": "0.0.0.0", "port": 8080, "token": None, "public_url": None},
    "networks_file": None,
    # notifications d'Apple : pastille, widgets et activités en direct appli fermée (voir chargeplan/apns.py)
    "apns": {"key_id": None, "team_id": None, "key_file": None},
}


# réglages lus sans valeur par défaut ci-dessus
OPTIONAL = {"api": {"docs", "local_without_key", "local_names", "local_peers", "welcome_minutes"}, "apns": {"sandbox", "production"},
            "vehicle": {"nickname"}}


ZERO_IS_OFF = {"vehicle.peek_minutes", "vehicle.poll_minutes_driving", "fuel.l_100"}   # laissés vides : éteints, comme à 0


def wrong_types(data: dict, known: dict | None = None, where: str = "") -> tuple[dict, list[str]]:
    """Les réglages lisibles, et ceux qui n'ont pas la forme attendue (la valeur d'origine sert à leur place) : `poll_minutes: trente`
    arrêtait les relevés, `home: 12 rue...` empêchait le serveur de démarrer, sans une phrase claire (revue du 24/12/2026)."""
    known, out, bad = DEFAULTS if known is None else known, {}, []
    for k, v in (data or {}).items():
        d = known.get(k)
        if isinstance(d, dict) and d:
            if isinstance(v, dict):
                out[k], more = wrong_types(v, d, f"{where}{k}.")
                bad += more
            elif v is not None:
                bad.append(f"{where}{k} (un bloc attendu, avec {', '.join(list(d)[:3])}...)")
            continue
        if isinstance(d, bool) and not isinstance(v, bool):
            v = {"oui": True, "true": True, "1": True, "non": False, "false": False, "0": False, "none": False}.get(str(v).lower())
            if v is None:
                bad.append(f"{where}{k} (true ou false attendu)")
                continue
        elif isinstance(d, (int, float)) and not isinstance(d, bool) and (isinstance(v, bool) or not isinstance(v, (int, float))):
            if v is False or v is None and f"{where}{k}" in ZERO_IS_OFF:
                out[k] = 0
                continue
            try:
                v = float(str(v).replace(",", "."))
                v = int(v) if v == int(v) else v
            except (ValueError, OverflowError):
                bad.append(f"{where}{k} (un nombre attendu)")
                continue
        elif isinstance(d, str) and re.fullmatch(r"\d\d:\d\d", d) and type(v) in (int, float) and v:   # 0, comme null : éteint
            if type(v) is float or not 60 <= v < 1440:
                bad.append(f"{where}{k} (une heure attendue, comme \"{d}\")")
                continue
            v = f"{v // 60:02d}:{v % 60:02d}"   # `20:00` sans guillemets, lu 1200 par YAML
        out[k] = v
    return out, bad


def unknown_keys(data: dict, known: dict | None = None, where: str = "") -> list[str]:
    """Les réglages que rien ne lit, avec le nom le plus proche : `notifi:` était ignoré sans un mot (revue du 23/12/2026)."""
    known, out = DEFAULTS if known is None else known, []
    names = set(known) | OPTIONAL.get(where.rstrip("."), set())
    for k, v in (data or {}).items():
        if k not in names:
            near = difflib.get_close_matches(str(k), sorted(map(str, names)), 1, 0.6)
            out.append(f"{where}{k}" + (f" (voulais-tu écrire {where}{near[0]} ?)" if near else ""))
        elif isinstance(known.get(k), dict) and known[k] and isinstance(v, dict):
            out += unknown_keys(v, known[k], f"{where}{k}.")
    return out


def _merge(a: dict, b: dict) -> dict:
    out = copy.deepcopy(a)
    for k, v in (b or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class Config:
    def __init__(self, data: dict, base_dir: Path):
        self.raw = data
        self.base_dir = base_dir
        self.given: dict = {}

    def __getitem__(self, k):
        return self.raw[k]

    def path(self, p: str | None) -> Path | None:
        if not p:
            return None
        pp = Path(p)
        if pp.is_absolute():
            return pp
        for base in (self.base_dir, Path.cwd(), ROOT):
            if (base / pp).exists():
                return base / pp
        return self.base_dir / pp

    @property
    def data_dir(self) -> Path:
        # toujours à côté de la config, même s'il n'existe pas encore : le repli de `path` prenait en silence la base
        # d'une autre installation (revue du 23/12/2026) ; il ne sert qu'aux fichiers fournis (profils)
        d = self.base_dir / Path(self.raw["data_dir"]).expanduser()
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def db_path(self) -> Path:
        return self.data_dir / "chargeplan.sqlite"

    def profile(self):
        v = self.raw["vehicle"]
        return load_profile(self.path(v["profile"]), {"ac_effective_kw": v.get("ac_effective_kw")})

    @property
    def auto_profile(self) -> bool:
        return str(self.raw["vehicle"].get("profile") or "auto").lower() == "auto"

    @property
    def profiles_dir(self) -> Path:
        return self.path("profiles") or ROOT / "profiles"

    def network_rules(self):
        rules_data = yaml.safe_load((PKG / "data" / "networks.yaml").read_text(encoding="utf-8"))
        home_tariff = (self.raw.get("home") or {}).get("tariff")
        if home_tariff:
            rules_data["networks"].insert(0, {"match": {"id_station": "^MAISON$"}, "label": "maison",
                                              "ac": {"eur_kwh": home_tariff.get("eur_kwh")},
                                              "windows": home_tariff.get("windows", []),
                                              "note": "tarif de ton contrat d'électricité"})
        extra = self.path(self.raw.get("networks_file"))
        if extra and extra.exists():
            mine = yaml.safe_load(extra.read_text(encoding="utf-8")) or {}
            # tes règles passent devant celles fournies, et devant les prix publiés par les opérateurs
            rules_data = {"networks": [{**r, "personal": True} for r in (mine.get("networks") or [])]
                          + rules_data.get("networks", [])}
        return load_network_rules(rules_data)


def load_config(path: str | None = None) -> Config:
    path = path or os.environ.get("CHARGEPLAN_CONFIG") or "config.yaml"
    p = Path(path)
    data = yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}
    for name in unknown_keys(data or {}):
        logging.getLogger("chargeplan").warning("%s : réglage inconnu, ignoré : %s", p.name, name)
    data = data if isinstance(data, dict) else {}
    read, bad = wrong_types(data)
    for name in bad:
        logging.getLogger("chargeplan").warning("%s : réglage illisible, valeur d'origine gardée : %s", p.name, name)
    cfg = _merge(DEFAULTS, read)
    # secrets par variables d'environnement
    env = {
        ("agenda", "ical_url"): "CHARGEPLAN_ICAL_URL",
        ("notify", "topic"): "CHARGEPLAN_NTFY_TOPIC",
        ("notify", "token"): "CHARGEPLAN_NTFY_TOKEN",
        ("api", "token"): "CHARGEPLAN_API_TOKEN",
        ("apns", "key_id"): "CHARGEPLAN_APNS_KEY_ID",
        ("apns", "team_id"): "CHARGEPLAN_APNS_TEAM_ID",
    }
    for (sect, key), var in env.items():
        if os.environ.get(var):
            cfg[sect][key] = os.environ[var]
    out = Config(cfg, p.parent.resolve() if p.exists() else Path.cwd())
    out.given = (data or {}) if p.exists() else None   # ce qu'a écrit l'utilisateur (`doctor`) ; None : pas de fichier
    return out
