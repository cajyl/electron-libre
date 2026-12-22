"""API v1 : le contrat passé avec les applis (iPhone et ses widgets, Apple Watch, CarPlay, appli de la voiture).

Promesse : dans /api/v1, un champ ne change jamais de nom ni de sens ; on peut en ajouter, jamais en retirer sans
passer à /api/v2. Tout exige la clé de l'API (en-tête « Authorization: Bearer <clé> »). La description complète est
servie par le serveur lui-même avec `api.docs: true` : /docs (pages) et /openapi.json (machine), section « v1 ».

Les routes sans version (/api/...) restent celles de l'appli web : elles peuvent bouger sans prévenir.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from . import agenda, comfort, db, favorites, insights, monthly, notify, nudges, session, weekly
from .vehicle import VehicleState, latest_state, store_state

log = logging.getLogger(__name__)


# ---------------------------------------------------------------- formes des réponses
class Car(BaseModel):
    soc: float | None = Field(None, description="Batterie en %, telle que la voiture l'affiche")
    range_km: float | None = Field(None, description="Autonomie annoncée par la voiture")
    plugged: bool | None = None
    charging: bool | None = None
    power_kw: float | None = Field(None, description="Puissance de charge, mesurée ou estimée")
    place: str | None = Field(None, description="Où est la voiture, en mots (« à la maison », une adresse)")
    age_min: float | None = Field(None, description="Âge du dernier relevé de la voiture, en minutes")
    mileage_km: float | None = None
    inside_temp: float | None = None
    outside_temp: float | None = None
    hvac: str | None = Field(None, description="Dernier état de la clim remonté par la voiture (« on », « off »), parfois périmé")
    hvac_state: str | None = Field(None, description="Ce qu'on peut affirmer : on (récent), on_stale, starting, stopping, off ; "
                                                     "absent si on ne sait rien (ajouté le 8/12/2026)")
    hvac_label: str | None = Field(None, description="Le même, en clair : « en marche », « arrêt demandé à 11 h 11, pas encore "
                                                     "confirmé par la voiture »...")
    hvac_ts: str | None = Field(None, description="Heure du dernier état de la clim envoyé par la voiture")
    lat: float | None = Field(None, description="Dernière position connue de la voiture")
    lon: float | None = None
    gps_age_min: float | None = Field(None, description="Âge de cette position, en minutes : la voiture l'envoie surtout en "
                                                        "se garant (ajouté le 21/12/2026)")


class Charge(BaseModel):
    station: str | None = None
    dc: bool | None = Field(None, description="Charge rapide (courant continu)")
    started: str | None = None
    start_soc: float | None = None
    target_pct: int | None = Field(None, description="Objectif conseillé")
    eta_target: str | None = Field(None, description="Heure prévue de l'objectif (ISO 8601)")
    eta_full: str | None = Field(None, description="Heure prévue de 100 % (ISO 8601)")
    unplug_by: str | None = Field(None, description="Heure limite de débranchement (ISO 8601)")
    unplug_reason: str | None = None
    # 22/12/2026 : de quoi régler le rappel de débranchement dans l'appli (POST /session/remind?sid=...)
    id: int | None = None
    remind: str | None = Field(None, description="target (à l'objectif), time (à une heure), off, ou rien de choisi")
    remind_at: str | None = Field(None, description="Heure du rappel de débranchement déjà programmé")


class Brief(BaseModel):
    title: str = Field(..., description="La phrase du jour (« Tranquille jusqu'à samedi soir. »)")
    detail: str | None = None
    tone: str = Field(..., description="ok, charge, warn ou bad")


class Trip(BaseModel):
    title: str
    depart: str | None = Field(None, description="Heure de départ (ISO 8601)")
    soc_needed: float | None = Field(None, description="% conseillé au départ")
    verdict: str | None = Field(None, description="ok, charger, arret, prevoir, retour...")
    headline: str | None = None


class Favorite(BaseModel):
    id_station: str
    name: str
    rank: int
    distance_km: float | None = None
    free: int = Field(0, description="Points de charge libres en ce moment")
    total: int = 0
    eur_kwh: float | None = Field(None, description="Prix au kWh pour cette voiture, maintenant")
    lat: float | None = None
    lon: float | None = None


class Station(BaseModel):
    """Une borne pour l'écran d'une voiture ou d'un téléphone : où, combien, libre ou pas, fiable ou pas."""
    id_station: str
    name: str
    address: str | None = None
    operator: str | None = None
    lat: float
    lon: float
    distance_km: float | None = None
    dc: bool = Field(False, description="Charge rapide (courant continu)")
    max_kw: float | None = Field(None, description="Puissance annoncée de la borne")
    free: int | None = Field(None, description="Points libres en ce moment, si la borne publie son état")
    total: int | None = None
    eur_kwh: float | None = Field(None, description="Prix au kWh pour cette voiture, maintenant")
    eur: float | None = Field(None, description="Coût de la charge proposée (jusqu'à 80 %)")
    minutes: int | None = Field(None, description="Durée de la charge proposée")
    reliability: int | None = Field(None, description="Fiabilité de 0 à 100")
    reliability_label: str | None = None
    reasons: list[str] = Field(default_factory=list, description="Pourquoi cette fiabilité, deux raisons au plus")
    favorite_rank: int | None = Field(None, description="1, 2 ou 3 si c'est une borne favorite")
    open: bool | None = Field(None, description="Ouverte maintenant (horaires connus)")
    hours: str | None = None


class Weather(BaseModel):
    """Le temps qu'il fait à la voiture (Open-Meteo) : la voiture ne renvoie pas la température extérieure."""
    temp: float | None = None
    label: str | None = Field(None, description="« couvert », « bruine »...")
    icon: str | None = Field(None, description="clair, lune, nuage-soleil, nuage, brouillard, pluie, neige, orage")
    trend: str | None = Field(None, description="« pluie vers 18 h », « jusqu'à 21 h environ »")
    min: float | None = Field(None, description="Plus basse des 12 prochaines heures")
    max: float | None = Field(None, description="Plus haute des 12 prochaines heures")


class Drive(BaseModel):
    """La voiture roule (ajouté le 10/12/2026) : la ligne la plus utile pour qui conduit, calculée par le serveur."""
    since: str | None = Field(None, description="Début du trajet (heure des données de la voiture)")
    km: float | None = Field(None, description="Kilomètres faits depuis le départ")
    start_soc: float | None = None
    soc: float | None = None
    range_km: float | None = None
    kwh_100: float | None = Field(None, description="Conso de ce trajet, après 5 km")
    line: str = Field(..., description="« Arrivée à Chamrousse vers 18 h 40 avec 42 % », « Arrêt conseillé : ... »")
    sub: str | None = Field(None, description="« 290 km d'autonomie, 19,4 kWh/100 sur ce trajet »")
    tone: str = Field("ok", description="ok, warn ou bad")
    dest: str | None = None
    arrive_soc: float | None = Field(None, description="% prévu à l'arrivée")
    eta: str | None = Field(None, description="Arrivée prévue (ISO 8601)")
    source: str | None = Field(None, description="voiture (appli de la voiture, en direct) ou cloud (Renault)")


class Health(BaseModel):
    vehicle: str = Field("ok", description="ok, login (compte Renault pas relié), auth (à reconnecter), quota "
                                           "(Renault limite les demandes), down (Renault ne répond plus)")
    text: str | None = Field(None, description="Ce qu'il faut dire et faire, prêt à afficher")
    checked_min: int | None = Field(None, description="Minutes depuis le dernier relevé réussi")


class Glance(BaseModel):
    """Tout ce qu'un widget, une complication de montre ou l'écran CarPlay affiche, en un appel léger."""
    v: int = 1
    updated_at: str
    name: str
    car: Car
    limit_pct: int | None = Field(None, description="Limite de charge réglée dans la voiture")
    charge: Charge | None = Field(None, description="Présent seulement pendant une charge")
    brief: Brief
    next_trip: Trip | None = Field(None, description="Prochain trajet connu dans les 48 h")
    favorite: Favorite | None = Field(None, description="Meilleure borne favorite à proximité, libre de préférence")
    weather: Weather | None = Field(None, description="Météo à la voiture (ajouté le 8/12/2026)")
    drive: Drive | None = Field(None, description="Présent seulement quand la voiture roule (ajouté le 10/12/2026)")
    health: Health | None = Field(None, description="La voiture est-elle relevée ? Sinon quoi faire (ajouté le 16/12/2026)")


class Planned(BaseModel):
    key: str
    title: str
    depart: str | None = None
    start: str = Field(..., description="Heure du lancement prévu")
    why: str | None = Field(None, description="« 2 °C dehors »...")
    temp: float | None = None
    manual: bool = Field(False, description="Départ noté à la main (« Je pars à »), préparé même sans le mode auto")


class ManualDeparture(BaseModel):
    id: int
    title: str
    depart: str


class ClimatePlan(BaseModel):
    """La clim avant les départs (8/12/2026) : le mode auto, ce qui est prévu, les départs notés à la main."""
    auto: bool = Field(..., description="Préparer la voiture avant chaque départ connu (calendrier, trajets)")
    available: bool
    target_temp_c: float
    heat_below_c: float = Field(..., description="Elle ne chauffe que s'il fait moins froid que ça au départ")
    cool_above_c: float = Field(..., description="Elle ne climatise qu'au-dessus")
    planned: list[Planned]
    departures: list[ManualDeparture]


class AutoIn(BaseModel):
    on: bool


class DepartureIn(BaseModel):
    at: str = Field(..., description="« 08:10 » (la prochaine fois) ou une date ISO")
    title: str | None = None
    temperature: float | None = Field(None, ge=16, le=26)


class DepartureOut(BaseModel):
    ok: bool
    detail: str
    plan: ClimatePlan


class SkipIn(BaseModel):
    key: str


class PairingOut(BaseModel):
    url: str = Field(..., description="Ce que contient le QR code : electronlibre://pair?s=<serveur>&c=<code>")
    svg: str = Field(..., description="Le QR code, prêt à afficher")
    web_url: str = Field(..., description="Le même code pour un navigateur : <serveur>/#/relier?c=<code> (le code reste "
                                          "dans le fragment, jamais envoyé au serveur ni aux relais)")
    web_svg: str = Field(..., description="Le QR code du lien pour un navigateur")
    expires: str
    warning: str | None = Field(None, description="L'adresse du QR code ne marchera pas sur un iPhone (pas de https, "
                                                  "ou adresse de cette machine) : le dire sous le QR code")


class PairingIn(BaseModel):
    origin: str | None = Field(None, max_length=200, description="location.origin du navigateur : l'adresse par "
                                                                 "laquelle il voit le serveur (pour le QR code)")
    owner: bool = Field(False, description="Relier un navigateur principal de plus (il relie et retire les appareils)")


class ClaimIn(BaseModel):
    code: str = Field(..., max_length=100)
    name: str | None = Field(None, max_length=60, description="« iPhone d'Augustin »...")


class ClaimOut(BaseModel):
    key: str = Field(..., description="La clé de cet appareil, à ranger dans le trousseau ; montrée une seule fois")


class Device(BaseModel):
    id: int
    name: str
    created_ts: str | None = None
    last_seen_ts: str | None = None
    role: str = Field("device", description="« owner » : navigateur principal (relie et retire les autres) ; « device » : le reste")
    current: bool = Field(False, description="Vrai : l'appareil qui fait la demande (« Cet appareil »)")


class WelcomeIn(BaseModel):
    name: str | None = Field(None, max_length=60, description="« Safari sur Mac »...")
    origin: str | None = Field(None, max_length=200, description="location.origin du navigateur (voir PairingIn)")


def learn_origin(svc, request: Request, origin: str | None) -> str | None:
    """L'adresse vue par le navigateur, si elle est crédible ; en https et sans `api.public_url` réglé, elle devient
    l'adresse publique du serveur (QR code, boutons des notifications), gardée en base (16/12/2026)."""
    from . import security
    o = security.browser_origin(origin, request)
    a = svc.cfg["api"]
    if o and o.startswith("https://") and (not a.get("public_url") or a.get("_public_url_auto")) \
            and a.get("public_url") != o:
        a["public_url"], a["_public_url_auto"] = o, True
        db.set_meta(svc.con, "public_url:auto", o)
        log.info("adresse publique apprise du navigateur principal")
    return o


class WelcomeOut(BaseModel):
    open: bool = Field(..., description="Vrai : ce navigateur peut devenir le propriétaire du serveur")
    reason: str | None = Field(None, description="Sinon : owner (déjà un propriétaire), late (délai passé), network (pas depuis le réseau de la maison ou le tailnet)")
    seconds_left: int = 0
    minutes: int = Field(..., description="Durée de l'accueil après le démarrage du serveur")


WELCOME_REFUSED = {
    "owner": "ce serveur a déjà un propriétaire : relie cet appareil depuis un appareil déjà relié (Plus, Appareils)",
    "late": "l'accueil n'est proposé que {m} minutes après le démarrage du serveur : redémarre-le, puis recharge cette page",
    "network": "l'accueil n'est proposé que depuis ton réseau (maison ou Tailscale), jamais depuis Internet",
}


class ReadingIn(BaseModel):
    """Un relevé envoyé par une appli : l'appli de la voiture lit le % en direct, sans l'heure de retard du cloud."""
    ts: datetime = Field(..., description="Heure du relevé (ISO 8601, avec fuseau)")
    soc: float = Field(..., ge=0, le=100)
    range_km: float | None = Field(None, ge=0)
    plugged: bool | None = None
    charging: bool | None = None
    power_kw: float | None = Field(None, ge=0)
    mileage_km: float | None = Field(None, ge=0)
    lat: float | None = Field(None, ge=-90, le=90)
    lon: float | None = Field(None, ge=-180, le=180)
    inside_temp: float | None = None
    outside_temp: float | None = None
    source: str = Field("voiture", pattern="^(voiture|telephone|montre)$")


class ReadingOut(BaseModel):
    stored: bool
    session: str = Field(..., description="Effet sur le suivi de charge : start, update, close ou none")


class PushIn(BaseModel):
    """Ce qu'une appli iPhone envoie à chaque lancement (10/12/2026). Un champ absent ne change rien."""
    bundle: str = Field(..., max_length=120, description="Identifiant de l'appli (sujet des envois d'Apple)")
    env: str = Field(..., pattern="^(sandbox|production)$", description="sandbox (appli installée par Xcode) ou production")
    device_token: str | None = Field(None, max_length=400, description="Jeton de l'appareil (pastille, réveil discret)")
    widgets_token: str | None = Field(None, max_length=400, description="Jeton des widgets (iOS 26)")
    start_tokens: dict[str, str] | None = Field(None, description="Jetons pour démarrer une activité : charge, trip")
    prefs: dict[str, bool] | None = Field(None, description="badge, live_charge, live_trip")
    activities_enabled: bool | None = Field(None, description="Activités en direct permises par iOS (diagnostic)")
    activities: dict[str, int] | None = Field(None, description="Activités ouvertes en ce moment : trip, charge (diagnostic)")


class PushActivityIn(BaseModel):
    kind: str = Field(..., pattern="^(charge|trip)$")
    activity_id: str | None = Field(None, max_length=80)
    token: str | None = Field(None, max_length=400, description="Absent : l'activité est terminée sur l'iPhone")


class PushOut(BaseModel):
    ready: bool = Field(..., description="Le serveur a sa clé APNs : il peut envoyer")
    prefs: dict[str, bool] = Field(default_factory=dict, description="Ce que cet appareil reçoit")
    devices: int = 0
    last_ok: str | None = None
    last_error: str | None = None
    channels: dict[str, str] = Field(default_factory=dict,
                                     description="Canaux de diffusion des activités (trip, charge) pour cet appareil")


class SettingsIn(BaseModel):
    poll_driving: bool | None = Field(None, description="Relevé serré (5 min) quand la voiture est éveillée")
    app_links: bool | None = Field(None, description="Les boutons des notifications ouvrent l'appli de l'iPhone "
                                                     "(electronlibre://open?path=...) plutôt que le navigateur")


class SettingsOut(BaseModel):
    poll_driving: bool
    poll_minutes: dict[str, float] = Field(..., description="Rythmes des relevés : repos, branchée, éveillée, maintenant")
    awake: bool = Field(False, description="La voiture est éveillée (ou annoncée) en ce moment")
    moving: bool = False
    quota_hits: int = Field(0, description="Refus de Renault pour excès de demandes, depuis le début")
    app_links: bool | None = Field(None, description="Voir SettingsIn ; null : jamais choisi (le navigateur)")


class AwakeIn(BaseModel):
    minutes: int = Field(30, ge=5, le=120)


class LimitIn(BaseModel):
    pct: int = Field(..., ge=50, le=100)


class ClimateIn(BaseModel):
    temperature: float | None = Field(None, ge=16, le=28)


class ActionOut(BaseModel):
    ok: bool
    detail: str | None = None


class TripItem(BaseModel):
    """Un grand trajet à venir (calendrier « Charge Voiture » ou question de la semaine), avec son verdict."""
    title: str
    depart: str | None = Field(None, description="Heure de départ (ISO 8601)")
    distance_km: float | None = Field(None, description="Distance d'un aller ; un aller-retour en fait deux")
    round_trip: bool = Field(False, description="Aller-retour dans la journée, sans recharge sur place")
    leg: str | None = Field(None, description="aller ou retour pour un séjour, sinon rien")
    nights: int | None = Field(None, description="Nuits sur place pour un séjour")
    source: str | None = Field(None, description="agenda (calendrier) ou semaine (question de la semaine)")
    soc_needed: float | None = Field(None, description="% conseillé au départ")
    verdict: str | None = Field(None, description="ok, charge_home, stop, charge_before, en_charge, retour, prevoir...")
    headline: str | None = None
    needs_place: bool = Field(False, description="Lieu deviné : à préciser (POST /agenda/place avec uid)")
    # 22/12/2026 : de quoi changer un trajet dans l'appli
    id: int | None = Field(None, description="Trajet noté dans l'appli : PUT ou DELETE /planned/{id}")
    uid: str | None = Field(None, description="Événement du calendrier : POST /agenda/place")
    guess: str | None = Field(None, description="Lieu supposé d'après l'événement")
    place: str | None = Field(None, description="Nom du lieu d'un trajet noté")
    address: str | None = None
    lat: float | None = None
    lon: float | None = None
    reminded: bool = Field(False, description="Rappelé la veille (voir alerts.eve_at)")


class TripAlerts(BaseModel):
    """Ce qui partira vraiment pour un trajet, réglages compris (22/12/2026)."""
    ready: bool = Field(False, description="Les notifications sont configurées sur le serveur")
    eve_at: str | None = Field(None, description="Heure du rappel la veille (HH:MM), rien s'il est coupé")
    battery: bool = Field(False, description="Alerte si la batterie ne suffit pas")


class ForecastPoint(BaseModel):
    t: str
    soc: float


class ForecastTrip(BaseModel):
    t: str
    title: str
    soc_before: float | None = None


class Forecast(BaseModel):
    """La batterie prévue sur sept jours, au rythme réel de la voiture, avec les grands trajets connus."""
    pct_per_day: float | None = Field(None, description="Rythme de consommation constaté, en % par jour")
    floor: float | None = Field(None, description="Seuil à ne pas franchir (%)")
    charge_by: str | None = Field(None, description="Moment où la batterie passe sous le seuil (ISO 8601)")
    advise: str | None = Field(None, description="Moment conseillé pour brancher (ISO 8601)")
    reason: str | None = None
    basis: str | None = Field(None, description="D'où vient le rythme, en mots")
    points: list[ForecastPoint] = Field(default_factory=list)
    trips: list[ForecastTrip] = Field(default_factory=list)


class Trips(BaseModel):
    trips: list[TripItem]
    forecast: Forecast | None = None
    alerts: TripAlerts | None = None
    calendar_connected: bool = False
    calendar_name: str | None = Field(None, description="Nom du calendrier relié : l'appli le retrouve sur le téléphone")


class ChargeItem(BaseModel):
    """Une recharge vue par la voiture (historique Renault et suivi de l'outil)."""
    start: str
    end: str | None = None
    station: str | None = None
    kind: str | None = Field(None, description="rapide, 24 kW, lente, avortée")
    fast: bool = False
    soc_start: float | None = None
    soc_end: float | None = None
    kwh: float | None = None
    minutes: float | None = None
    avg_kw: float | None = None
    eur: float | None = Field(None, description="Prix payé s'il est connu, sinon estimé")
    paid: bool = Field(False, description="eur est le prix réellement payé")
    # 22/12/2026 : de quoi annoter une recharge dans l'appli (POST /charges/annotate, start_ts = start)
    id_station: str | None = None
    station_source: str | None = Field(None, description="« suivie par l'appli » ou « indiquée par toi »")
    est_eur: float | None = Field(None, description="Coût estimé, même quand le prix payé est connu")


class TempBar(BaseModel):
    label: str
    kwh_100: float


class Fix(BaseModel):
    what: str
    eur: float | None = None


class Month(BaseModel):
    """Le bilan d'un mois : coût, conso, recharges, ce qui a bien marché et ce qui a coûté."""
    month: str = Field(..., description="AAAA-MM")
    eur: float | None = Field(None, description="Coût connu des recharges (payé, sinon estimé)")
    eur_kwh: float | None = Field(None, description="Prix moyen du kWh à la borne")
    kwh: float = Field(0, description="Énergie reçue par la batterie")
    charges_count: int = 0
    fast_count: int = 0
    unpriced: int = Field(0, description="Recharges au prix inconnu, hors du coût")
    km: float | None = None
    kwh_100: float | None = None
    charges: list[ChargeItem] = Field(default_factory=list)
    by_temperature: list[TempBar] = Field(default_factory=list)
    good: list[str] = Field(default_factory=list)
    bad: list[Fix] = Field(default_factory=list)


class Notif(BaseModel):
    kind: str
    group: str = Field(..., description="batterie, charge, stationnement ou voiture")
    title: str
    help: str
    on: bool


# ---------------------------------------------------------------- assemblage
def _iso(v) -> str | None:
    if v is None:
        return None
    return v.isoformat() if hasattr(v, "isoformat") else str(v)


def _trip(t: dict) -> Trip:
    p = t.get("plan")
    get = (lambda k: getattr(p, k, None)) if p is not None and not isinstance(p, dict) else (lambda k: (p or {}).get(k))
    return Trip(title=t.get("title") or "Trajet", depart=_iso(t.get("depart")), soc_needed=t.get("soc_needed"),
                verdict=get("verdict"), headline=get("headline"))


def _favorite(svc, car_lat, car_lon) -> Favorite | None:
    try:
        f = favorites.items(svc, car_lat, car_lon)
    except Exception:  # noqa: BLE001  (pas de base des bornes, pas de position)
        return None
    best = None
    for it in f.get("items") or []:
        if (it.get("reliability") or {}).get("usable") is False:
            continue  # dite en panne ou démontée : la suivante de tes favorites, pas celle-là
        rt = it.get("realtime") or {}
        cand = Favorite(id_station=it["id_station"], name=it.get("name") or it["id_station"], rank=it.get("rank") or 0,
                        distance_km=it.get("distance_km"), free=int(rt.get("free") or 0),
                        total=int(rt.get("total") or 0), eur_kwh=it.get("eur_kwh"), lat=it.get("lat"), lon=it.get("lon"))
        if best is None or (cand.free > 0 and best.free == 0):
            best = cand
    return best


def station(x: dict, ranks: dict[str, int] | None = None) -> Station:
    """Une borne évaluée (chargers.evaluate_station) dans la forme stable de la v1."""
    rt, rel = x.get("realtime") or {}, x.get("reliability") or {}
    return Station(id_station=x["id_station"], name=x.get("name") or x["id_station"], address=x.get("address"),
                   operator=x.get("operator"), lat=x["lat"], lon=x["lon"], distance_km=x.get("distance_km"),
                   dc=(x.get("mode") == "DC"), max_kw=x.get("announced_kw"),
                   free=rt.get("free") if rt else None, total=rt.get("total") if rt else None,
                   eur_kwh=x.get("eur_kwh"), eur=x.get("eur"), minutes=x.get("minutes"),
                   reliability=rel.get("score"), reliability_label=rel.get("label"),
                   reasons=list(rel.get("reasons") or [])[:2], favorite_rank=(ranks or {}).get(x["id_station"]),
                   open=x.get("open"), hours=x.get("hours"))


def glance(svc, now: datetime | None = None) -> Glance:
    now = now or datetime.now(svc.tz)
    h = svc.home_summary(now)
    c = h.get("car") or {}
    car = Car(soc=c.get("soc"), range_km=c.get("range_km"), plugged=c.get("plugged"), charging=c.get("charging"),
              power_kw=c.get("power_kw"), place=c.get("place"), age_min=c.get("age_min"),
              mileage_km=c.get("mileage_km"), inside_temp=c.get("inside_temp"), outside_temp=c.get("outside_temp"),
              hvac=c.get("hvac"), hvac_state=c.get("hvac_state"), hvac_label=c.get("hvac_label"),
              hvac_ts=c.get("hvac_ts"), lat=c.get("lat"), lon=c.get("lon"), gps_age_min=c.get("gps_age_min"))
    charge = None
    sess = session.current(svc)
    if sess:
        adv = sess.get("advice") or {}
        charge = Charge(station=sess.get("station_name"), dc=bool(sess.get("dc")), started=sess.get("start_ts"),
                        start_soc=sess.get("start_soc"), target_pct=adv.get("target_soc"),
                        eta_target=adv.get("eta_target"), eta_full=adv.get("eta_full"),
                        unplug_by=adv.get("unplug_by"), unplug_reason=adv.get("unplug_reason"),
                        id=sess.get("id"), remind=sess.get("remind"),
                        remind_at=next((_iso(x["due_ts"]) for x in sess.get("reminders") or []
                                        if x["key"] == nudges.unplug_key(sess["id"])), None))
    b = insights.brief(svc, now)
    trips = svc.upcoming_trip_list(48, now=now)
    return Glance(updated_at=now.astimezone(timezone.utc).isoformat(timespec="seconds"), name=car_name(svc, h),
                  car=car, limit_pct=h.get("limit"), charge=charge,
                  brief=Brief(title=b.get("title") or "", detail=b.get("detail"), tone=b.get("tone") or "ok"),
                  next_trip=_trip(trips[0]) if trips else None,
                  favorite=_favorite(svc, c.get("lat"), c.get("lon")), weather=_weather(svc, now),
                  drive=_drive(svc, now), health=_health(svc))


def _health(svc) -> "Health | None":
    try:
        h = svc.health()
    except Exception:  # noqa: BLE001  (serveur plus ancien ou état illisible : on n'en dit rien)
        return None
    return Health(vehicle=h.get("vehicle") or "ok", text=h.get("text"), checked_min=h.get("checked_min"))


def car_name(svc, h: dict | None = None) -> str:
    """Même nom que l'appli web : le petit nom, sinon le modèle sans la marque ni la batterie (« Scénic E-Tech »)."""
    h = h or svc.home_summary()
    prefs = h.get("prefs") or {}
    model = re.sub(r"\s+\d+\s*kWh$", "", re.sub(r"^Renault\s+", "", (h.get("profile") or {}).get("name") or "Ma voiture",
                                                    flags=re.I), flags=re.I)
    return prefs.get("nickname") or model


def _drive(svc, now) -> Drive | None:
    from . import drive
    try:
        ds = drive.state(svc, now.astimezone(timezone.utc))
        live = drive.live(svc, now, ds)
    except Exception:  # noqa: BLE001  (le trajet ne doit jamais faire tomber le résumé)
        log.exception("trajet en direct")
        return None
    if not live:
        return None
    return Drive(**{k: live.get(k) for k in Drive.model_fields if k != "source"}, source=ds.get("source"))


def _weather(svc, now) -> Weather | None:
    try:
        w = svc.weather(now)
    except Exception:  # noqa: BLE001  (la météo ne doit jamais faire tomber le résumé)
        return None
    return Weather(**{k: w.get(k) for k in Weather.model_fields}) if w else None


def trips(svc, now: datetime | None = None) -> Trips:
    w = weekly.week_view(svc)
    out = []
    for t in w.get("trips") or []:
        p = t.get("plan")
        out.append(TripItem(title=t.get("title") or "Trajet", depart=_iso(t.get("depart")), distance_km=t.get("distance_km"),
                            round_trip=bool(t.get("round_trip")), leg=t.get("leg"), nights=(t.get("stay") or {}).get("nights"),
                            source=t.get("source"), soc_needed=t.get("soc_needed"),
                            verdict=getattr(p, "verdict", None), headline=getattr(p, "headline", None),
                            needs_place=bool(t.get("needs_place")), id=t.get("pid"), uid=t.get("uid"),
                            guess=t.get("guess"), place=t.get("place"), address=t.get("address"), lat=t.get("lat"),
                            lon=t.get("lon"), reminded=bool(t.get("reminded"))))
    fc = None
    f = (insights.brief(svc, now) or {}).get("forecast")
    if f and f.get("points"):
        cb = f.get("charge_by") or {}
        fc = Forecast(pct_per_day=(f.get("rate") or {}).get("pct_day"), floor=f.get("floor"), charge_by=cb.get("t"),
                      advise=cb.get("advise"), reason=cb.get("reason"), basis=f.get("basis"),
                      points=[ForecastPoint(t=x["t"], soc=x["soc"]) for x in f["points"]],
                      trips=[ForecastTrip(t=x["t"], title=x.get("title") or "", soc_before=x.get("soc_before"))
                             for x in f.get("trips") or []])
    ical = svc.cfg["agenda"].get("ical_url")
    return Trips(trips=out, forecast=fc, alerts=TripAlerts(**w["alerts"]), calendar_connected=bool(ical), calendar_name=agenda.calendar_name(ical) if ical else None)


def month(svc, m: str) -> Month:
    """Même calcul que l'onglet Bilan de l'appli web : le coût vient de toutes les recharges vues par la voiture."""
    y, mo = map(int, m.split("-"))
    r = monthly.report(svc, y, mo)
    inm = [c for c in svc.charge_history(400) if str(c.get("start_ts", "")).startswith(m)]
    priced = [c for c in inm if (c.get("paid_eur") if c.get("paid_eur") is not None else c.get("est_eur")) is not None]
    eur = sum((c["paid_eur"] if c.get("paid_eur") is not None else c["est_eur"]) for c in priced)
    grid = sum((c.get("kwh_grid") or c.get("kwh") or 0) for c in priced)
    return Month(month=m, eur=round(eur, 2) if priced else None, eur_kwh=round(eur / grid, 3) if priced and grid else None,
                 kwh=round(sum(c.get("kwh") or 0 for c in inm), 1), charges_count=len(inm),
                 fast_count=sum(1 for c in inm if c.get("fast")), unpriced=len(inm) - len(priced),
                 km=r.get("km") or None, kwh_100=r.get("kwh_100"),
                 charges=[ChargeItem(start=c["start_ts"], end=c.get("end_ts"), station=c.get("station_name"), kind=c.get("kind"),
                                     fast=bool(c.get("fast")), soc_start=c.get("soc_start"), soc_end=c.get("soc_end"),
                                     kwh=c.get("kwh"), minutes=c.get("minutes"), avg_kw=c.get("avg_kw"),
                                     eur=c["paid_eur"] if c.get("paid_eur") is not None else c.get("est_eur"),
                                     paid=c.get("paid_eur") is not None, id_station=c.get("id_station"),
                                     station_source=c.get("station_source"), est_eur=c.get("est_eur")) for c in inm],
                 by_temperature=[TempBar(label=b["label"], kwh_100=b["kwh_100"]) for b in r.get("by_temperature") or []
                                 if b.get("kwh_100") is not None],
                 good=list(r.get("good") or []), bad=[Fix(what=b["what"], eur=b.get("eur")) for b in r.get("bad") or []])


# les notifications rangées par thème, comme l'onglet Plus de l'appli web
NOTIF_GROUPS = {"soir_dehors": "batterie", "soir_maison": "batterie", "veille": "batterie", "trajet": "batterie", "semaine": "batterie", "weekend": "batterie",
                "batterie_basse": "batterie", "branchement": "charge", "heure_limite": "charge", "fin_charge": "charge",
                "anomalie": "charge", "stationnement": "stationnement"}


def notifs(svc) -> list[Notif]:
    on = insights.notif_prefs(svc.con)
    return [Notif(kind=k, group=NOTIF_GROUPS.get(k, "voiture"), title=t, help=h, on=on[k]) for k, (t, h, _) in notify.KINDS.items()]


def ingest(svc, r: ReadingIn) -> ReadingOut:
    """Enregistre un relevé envoyé par une appli et fait avancer le suivi de charge comme un relevé du cloud."""
    ts = r.ts if r.ts.tzinfo else r.ts.replace(tzinfo=timezone.utc)
    if ts > datetime.now(timezone.utc) + timedelta(minutes=10):
        # un relevé daté du futur bloquerait tous les vrais relevés suivants (« plus ancien que ce qu'on a »)
        raise HTTPException(422, "relevé daté du futur : vérifie l'heure de l'appareil")
    ts_utc = ts.astimezone(timezone.utc).isoformat(timespec="seconds")
    last = latest_state(svc.con)
    plug = None if r.plugged is None else int(r.plugged)
    st = VehicleState(ts=ts_utc, soc=r.soc, autonomy_km=r.range_km, plug=plug,
                      charge_state=None if r.charging is None else (1.0 if r.charging else 0.4),
                      power_kw=r.power_kw, mileage_km=r.mileage_km, lat=r.lat, lon=r.lon, data_ts=ts_utc,
                      outside_temp=r.outside_temp, inside_temp=r.inside_temp,
                      gps_ts=ts_utc if r.lat is not None else None, source=r.source)
    if last is not None:  # ce que l'appli ne sait pas, on le reprend du dernier relevé
        for k in ("plug", "charge_state", "autonomy_km", "mileage_km", "lat", "lon", "gps_ts"):
            if getattr(st, k) is None:
                setattr(st, k, getattr(last, k))
        if (last.data_ts or last.ts) > ts_utc:
            return ReadingOut(stored=False, session="none")  # plus ancien que ce qu'on a : ignoré
    store_state(svc.con, st)
    return ReadingOut(stored=True, session=session.on_vehicle_state(svc, st))


def router(svc, auth: Callable) -> APIRouter:
    r = APIRouter(prefix="/api/v1", tags=["v1"], dependencies=[Depends(auth)])

    @r.get("/glance", response_model=Glance, summary="L'essentiel en un coup d'œil (widget, montre, CarPlay)")
    async def get_glance():
        return glance(svc)

    @r.get("/vehicle", response_model=Car, summary="Dernier état connu de la voiture")
    async def get_vehicle():
        return glance(svc).car

    @r.post("/vehicle/readings", response_model=ReadingOut, summary="Envoyer un relevé depuis une appli")
    async def post_reading(reading: ReadingIn):
        out = ingest(svc, reading)
        if out.stored:
            await svc.after_state(latest_state(svc.con))
        return out

    @r.get("/charge", response_model=Charge | None, summary="La charge en cours, ou rien")
    async def get_charge():
        return glance(svc).charge

    @r.get("/favorites", response_model=list[Favorite], summary="Bornes favorites à proximité de la voiture")
    async def get_favorites(radius_km: float = Query(favorites.RADIUS_KM, gt=0, le=2000)):
        st = latest_state(svc.con)
        f = favorites.items(svc, st.lat if st else None, st.lon if st else None, radius_km)
        return [Favorite(id_station=i["id_station"], name=i.get("name") or i["id_station"], rank=i.get("rank") or 0,
                         distance_km=i.get("distance_km"), free=int((i.get("realtime") or {}).get("free") or 0),
                         total=int((i.get("realtime") or {}).get("total") or 0), eur_kwh=i.get("eur_kwh"),
                         lat=i.get("lat"), lon=i.get("lon"))
                for i in f.get("items") or []]

    @r.get("/chargers/near", response_model=list[Station],
           summary="Bornes autour d'un point (la voiture par défaut), classées pour cette voiture")
    async def get_chargers_near(lat: float | None = None, lon: float | None = None, radius_km: float = 15,
                                limit: int = 12, min_kw: float = 3):
        """Les favorites à portée d'abord (dans leur ordre), puis les meilleures autres. Les bornes qui annoncent
        moins de `min_kw` (3 kW par défaut : souvent des fiches incomplètes ou privées) sont écartées."""
        if (lat is None) != (lon is None):
            raise HTTPException(422, "lat et lon vont ensemble")
        radius_km, limit = min(max(radius_km, 1), 50), min(max(limit, 1), 30)
        if lat is not None and not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise HTTPException(422, "coordonnées impossibles")
        where = (lat, lon) if lat is not None else "voiture"
        try:
            found = svc.nearby(where, radius_km, None, 80, "auto", min_kw, limit)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e
        ranks = favorites.ranks(svc.con)
        try:
            favs = favorites.items(svc, lat, lon, radius_km=radius_km).get("items") or []
        except Exception:  # noqa: BLE001  (pas de position connue)
            favs = []
        out, seen = [], set()
        for x in sorted(favs, key=lambda f: f.get("rank") or 9) + list(found):
            if x["id_station"] in seen or x.get("lat") is None:
                continue
            seen.add(x["id_station"])
            out.append(station(x, ranks))
        return out[:limit]

    def _cool(what: str) -> None:
        """Une même commande au plus toutes les 20 s (un double toucher, ou une clé volée, ne fait pas klaxonner la
        voiture en boucle)."""
        wait = svc.cooldown.wait(what)
        if wait:
            raise HTTPException(429, f"déjà demandé à l'instant : réessaie dans {wait} s")

    @r.post("/charge/limit", response_model=ActionOut, summary="Régler la limite de charge de la voiture")
    async def post_limit(body: LimitIn):
        _cool("limite")
        try:
            got = await svc.set_limit(body.pct)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"la voiture n'a pas accepté : {e}") from e
        return ActionOut(ok=True, detail=f"limite à {got} %")

    @r.post("/climate/start", response_model=ActionOut, summary="Lancer le chauffage ou la clim")
    async def post_climate(body: ClimateIn | None = None):
        _cool("clim:start")
        try:
            res = await comfort.start_now(svc, temperature=body.temperature if body else None)
        except ValueError as e:
            raise HTTPException(409, str(e)) from e
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"la voiture n'a pas accepté : {e}") from e
        return ActionOut(ok=True, detail=res)

    @r.post("/climate/stop", response_model=ActionOut, summary="Arrêter la clim (ajouté le 8/12/2026)")
    async def post_climate_stop():
        _cool("clim:stop")
        prov = svc.provider()
        if not getattr(prov, "supports_hvac", False):
            raise HTTPException(409, "ce fournisseur ne sait pas arrêter la clim")
        try:
            await prov.hvac_stop()
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"la voiture n'a pas accepté l'arrêt : {e}") from e
        comfort.note_command(svc, "stop")
        return ActionOut(ok=True, detail="arrêt demandé")

    async def _find(kind: str) -> ActionOut:
        _cool(kind)
        prov = svc.provider()
        if not getattr(prov, "supports_horn", False):
            raise HTTPException(409, "ce fournisseur ne sait pas faire klaxonner ni clignoter la voiture")
        try:
            await (prov.horn() if kind == "horn" else prov.lights())
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"la voiture n'a pas accepté : {e}") from e
        log.info("retrouver la voiture : %s demandé", "klaxon" if kind == "horn" else "feux")
        return ActionOut(ok=True, detail="klaxon demandé" if kind == "horn" else "feux demandés")

    @r.post("/vehicle/lights", response_model=ActionOut, summary="Faire clignoter les feux (retrouver la voiture, 8/12/2026)")
    async def post_lights():
        return await _find("lights")

    @r.post("/vehicle/horn", response_model=ActionOut, summary="Klaxonner (retrouver la voiture, 8/12/2026)")
    async def post_horn():
        return await _find("horn")

    def _owner(request: Request) -> None:
        """Relier ou retirer un appareil : la clé principale du serveur ou le navigateur propriétaire (accueil d'un
        serveur neuf) ; jamais une clé de téléphone ou de voiture (une clé volée ne doit pas pouvoir se fabriquer une
        remplaçante), ni le mode « cette machine sans clé » (un tunnel vers ce port le rendrait joignable d'ailleurs).
        Sans eux : `chargeplan pair` sur le serveur."""
        st = request.state
        if getattr(st, "principal", None) != "master" and not getattr(st, "owner", False):
            raise HTTPException(403, "seul le navigateur principal (ou la clé principale) relie ou retire un appareil")

    @r.post("/pairing", response_model=PairingOut, summary="Un QR code pour relier un appareil (valable 10 min, usage unique)")
    async def post_pairing(request: Request, body: PairingIn | None = None):
        from . import devices, security
        _owner(request)
        body = body or PairingIn()
        seen = learn_origin(svc, request, body.origin)
        code, expires = devices.new_pairing(svc.con, owner=body.owner)
        # l'adresse du QR code : api.public_url, sinon celle du navigateur, sinon celle de la requête
        server = ((svc.cfg["api"].get("public_url") or "").split("?")[0].rstrip("/") or seen
                  or str(request.base_url).rstrip("/"))
        url, web = devices.pair_url(server, code), devices.web_pair_url(server, code)
        return PairingOut(url=url, svg=devices.qr_svg(url), web_url=web, web_svg=devices.qr_svg(web),
                          expires=expires.isoformat(timespec="seconds"), warning=security.address_warning(server))

    def _devices(request: Request) -> list[Device]:
        from . import devices
        me = getattr(request.state, "principal", None)
        return [Device(**d, current=me == f"device:{d['id']}") for d in devices.listing(svc.con)]

    @r.get("/devices", response_model=list[Device], summary="Les appareils reliés")
    async def get_devices(request: Request):
        return _devices(request)

    @r.delete("/devices/{did}", response_model=list[Device], summary="Retirer un appareil (sa clé ne marche plus)")
    async def delete_device(did: int, request: Request):
        from . import devices
        _owner(request)
        if getattr(request.state, "principal", None) != "master" and devices.is_last_owner(svc.con, did):
            raise HTTPException(409, "c'est le seul navigateur principal : sans lui, plus rien ne relie d'appareil "
                                     "(secours : `chargeplan unpair` sur le serveur)")
        if not devices.revoke(svc.con, did):
            raise HTTPException(404, "appareil inconnu ou déjà retiré")
        return _devices(request)

    @r.get("/climate", response_model=ClimatePlan, summary="La clim avant les départs : mode auto, prévu, départs notés")
    async def get_climate():
        return ClimatePlan(**comfort.plan_view(svc))

    @r.post("/climate/auto", response_model=ClimatePlan, summary="Mode auto : préparer la voiture avant chaque départ connu")
    async def post_climate_auto(body: AutoIn):
        comfort.set_auto(svc, body.on)
        return ClimatePlan(**comfort.plan_view(svc))

    @r.post("/climate/departure", response_model=DepartureOut, summary="« Je pars à 8 h 10 » : la voiture sera prête")
    async def post_departure(body: DepartureIn):
        try:
            at = (comfort.next_occurrence(svc, body.at) if len(body.at) <= 5
                  else datetime.fromisoformat(body.at).astimezone(svc.tz))
        except ValueError as e:
            raise HTTPException(422, "heure attendue sous la forme 08:10 ou une date ISO") from e
        res = comfort.add_departure(svc, at, body.title, body.temperature)
        return DepartureOut(ok=True, detail=res["detail"], plan=ClimatePlan(**comfort.plan_view(svc)))

    @r.delete("/climate/departure/{did}", response_model=ClimatePlan, summary="Retirer un départ noté")
    async def delete_departure(did: int):
        svc.con.execute("DELETE FROM departure WHERE id=?", (did,))
        for k in svc.con.execute("SELECT key FROM scheduled_action WHERE key LIKE ? AND status='pending'",
                                 (f"hvac:dep{did}:%",)).fetchall():
            comfort.skip(svc, k["key"])
        svc.con.commit()
        return ClimatePlan(**comfort.plan_view(svc))

    @r.post("/climate/skip", response_model=ClimatePlan, summary="« Pas cette fois » pour un lancement prévu")
    async def post_skip(body: SkipIn):
        comfort.skip(svc, body.key)
        return ClimatePlan(**comfort.plan_view(svc))

    @r.get("/trips", response_model=Trips, summary="Les grands trajets à venir et la batterie prévue sur sept jours")
    async def get_trips():
        return trips(svc)

    @r.get("/month", response_model=Month, summary="Le bilan d'un mois (le mois en cours par défaut)")
    async def get_month(m: str | None = None):
        if m is None:
            now = datetime.now(svc.tz)
            m = f"{now.year}-{now.month:02d}"
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", m):
            raise HTTPException(422, "mois attendu sous la forme AAAA-MM")
        return month(svc, m)

    @r.get("/notifications", response_model=list[Notif], summary="Les notifications, rangées par thème, et leur état")
    async def get_notifs():
        return notifs(svc)

    @r.post("/notifications", response_model=list[Notif], summary="Activer ou couper des notifications ({kind: true|false})")
    async def post_notifs(changes: dict[str, bool]):
        try:
            insights.set_notif_prefs(svc.con, changes)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return notifs(svc)

    # ---- notifications d'Apple, rythme des relevés (10/12/2026)
    def _device_id(request: Request) -> int:
        p = getattr(request.state, "principal", "") or ""
        return int(p.split(":", 1)[1]) if p.startswith("device:") else 0

    def _push_out(request: Request, prefs: dict | None = None) -> PushOut:
        from . import push
        st = push.status(svc)
        mine = [d for d in push.devices(svc.con) if d["device_id"] == _device_id(request)]
        if prefs is None:
            prefs = mine[0]["prefs"] if mine else dict(push.PREFS)
        chans = push.channels(svc.con, mine[0]["env"], mine[0]["bundle"]) if mine else {}
        return PushOut(ready=st["ready"], prefs=prefs, devices=st["devices"], last_ok=st["last_ok"],
                       last_error=st["last_error"], channels=chans)

    @r.get("/push", response_model=PushOut, summary="Les notifications d'Apple : prêtes ou pas, ce que reçoit cet appareil")
    async def get_push(request: Request):
        return _push_out(request)

    @r.post("/push", response_model=PushOut, summary="Enregistrer les jetons et les envies d'un iPhone (à chaque lancement)")
    async def post_push(body: PushIn, request: Request):
        from . import push
        try:
            prefs = push.register(svc.con, _device_id(request), body.bundle, body.env, body.device_token,
                                  body.widgets_token, body.start_tokens, body.prefs)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        if body.activities_enabled is not None or body.activities is not None:
            push.note_diag(svc.con, _device_id(request), body.activities_enabled, body.activities)
        # les canaux des activités, pour que l'appli y abonne aussi celles qu'elle ouvre elle-même
        keys = push.sender(svc)
        from . import apns
        if isinstance(keys, apns.Keys) and keys.by_env.get(body.env):
            async with apns.client() as c:
                for kind in ("trip", "charge"):
                    await push.ensure_channel(svc, keys, c, body.env, body.bundle, kind)
        return _push_out(request, prefs)

    @r.post("/push/activity", response_model=PushOut, summary="Le jeton d'une activité en direct en cours (ou sa fin)")
    async def post_push_activity(body: PushActivityIn, request: Request):
        from . import push
        try:
            push.activity(svc.con, _device_id(request), body.kind, body.activity_id, body.token)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        return _push_out(request)

    def _settings() -> SettingsOut:
        from . import db, drive
        v = svc.cfg["vehicle"]
        ds = drive.state(svc)
        return SettingsOut(poll_driving=drive.tight_enabled(svc),
                           poll_minutes={"repos": v["poll_minutes"], "branchee": v["poll_minutes_charging"],
                                         "eveillee": v.get("poll_minutes_driving") or 0,
                                         "maintenant": drive.poll_minutes(svc)},
                           awake=ds["awake"], moving=ds["moving"],
                           quota_hits=int(db.get_meta(svc.con, "vehicle:quota_hits", "0") or 0),
                           app_links=notify.app_links(svc.con))

    @r.get("/settings", response_model=SettingsOut, summary="Réglages du serveur qui concernent les relevés")
    async def get_settings():
        return _settings()

    @r.post("/settings", response_model=SettingsOut, summary="Changer un réglage du serveur")
    async def post_settings(body: SettingsIn):
        from . import drive
        if body.poll_driving is not None:
            drive.set_tight(svc, body.poll_driving)
        if body.app_links is not None:
            notify.set_app_links(svc.con, svc.cfg["api"], body.app_links)
        return _settings()

    @r.post("/vehicle/awake", response_model=ActionOut,
            summary="« Je prends la voiture » : relevés serrés pendant 30 min (raccourci, automatisation CarPlay)")
    async def post_awake(body: AwakeIn | None = None):
        from . import drive
        until = drive.hint(svc, body.minutes if body else 30)
        return ActionOut(ok=True, detail=f"relevés serrés jusqu'à {datetime.fromisoformat(until).astimezone(svc.tz):%H:%M}")

    return r


__all__ = ["router", "glance", "ingest", "car_name", "Glance", "ReadingIn"]
