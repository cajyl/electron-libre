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
from typing import Callable, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from . import agenda, comfort, db, export, favorites, insights, limits, money, monthly, notify, nudges, programs, security, session, weekly
from .energy import heure
from .forms import MONTH, Entry, Line
from .garage import model_name
from .vehicle import VehicleState, explain, latest_state, store_state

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
    # 22/12/2026 au soir : la vérité sur la charge, et sa vitesse
    status: str | None = Field(None, description="charging, waiting (branchée sans courant), planned (charge programmée), "
                                                 "ended, error, silent (elle chargeait, mais plus aucune nouvelle) ; rien si "
                                                 "la voiture ne le dit pas")
    since: str | None = Field(None, description="Depuis quand le courant passe (ISO 8601)")
    seen: str | None = Field(None, description="La dernière nouvelle de la voiture elle-même (ISO 8601)")
    speed_kw: float | None = Field(None, description="Vitesse de charge à la borne, mesurée ou estimée")
    speed_max_kw: float | None = Field(None, description="Le % ne bouge pas : elle ne va pas plus vite que ça")
    expected_kw: float | None = Field(None, description="Ce que cette borne peut donner de mieux à cette voiture")
    speed_label: str | None = Field(None, description="« environ 6,7 kW, normal pour cette borne », prêt à afficher")
    speed_tone: str = Field("ok", description="ok, warn (en dessous de l'attendu, ou sans nouvelle), wait (elle vient d'être "
                                              "branchée) ou bad (très lente, ou rien ne passe)")
    speed_source: str | None = Field(None, description="mesurée, voiture (temps restant annoncé), montée du %, % immobile")
    remind_suggestion: "RemindSuggestion | None" = Field(None, description="L'heure de rappel proposée")
    # 23/12/2026 : l'iPhone peut sonner comme un réveil ; plus rien dans la liste dès que la voiture est débranchée
    alarms: list["UnplugAlarm"] = Field(default_factory=list, description="Les moments où venir la débrancher, à venir")


class UnplugAlarm(BaseModel):
    at: str = Field(..., description="Heure (ISO 8601)")
    why: str = Field(..., description="rappel (choisi) ou limite (juste avant que ça coûte)")


class RemindSuggestion(BaseModel):
    """L'heure de rappel proposée : avant l'heure limite, au matin, ou à l'objectif."""
    at: str
    label: str = Field(..., description="« Demain à 7 h 45, juste avant l'heure limite »")
    query: str = Field(..., description="Ce qu'on envoie : POST /session/remind?sid=<id>&<query>")


class Brief(BaseModel):
    title: str = Field(..., description="La phrase du jour (« Tranquille jusqu'à samedi soir. »)")
    detail: str | None = None
    tone: str = Field(..., description="ok, charge, warn ou bad")


class Trip(BaseModel):
    title: str
    depart: str | None = Field(None, description="Heure de départ (ISO 8601)")
    all_day: bool = Field(False, description="Événement « journée entière » : seul le jour compte, l'heure de `depart` est supposée")
    soc_needed: float | None = Field(None, description="% conseillé au départ")
    verdict: str | None = Field(None, description="ok, charger, arret, prevoir, retour...")
    headline: str | None = None


class Plug(BaseModel):
    """Un type de prise d'une station (22/12/2026) : ce qu'il faut savoir avant d'y aller."""
    dc: bool = Field(..., description="Courant continu (charge rapide) ou alternatif (avec ton câble)")
    kw: float
    text: str = Field(..., description="« 24 kW continu »")
    total: int
    free: int = 0
    busy: int = 0
    doubt: int = Field(0, description="Muettes, ou libres sans avoir servi depuis plus d'une semaine")
    down: int = 0
    state: str = Field(..., description="libre, occupe, douteux, hs, sans_etat (la borne ne publie pas son état)")
    label: str = Field(..., description="« 1 libre sur 2 », « occupée », « muette depuis le 23/11 »")
    note: str | None = Field(None, description="« une autre muette depuis le 23/11 »")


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
    plugs: list[Plug] = Field(default_factory=list, description="L'état par type de prise, la plus rapide d'abord")


class Favorites(BaseModel):
    """« Mes bornes » en une seule vue (22/12/2026) : l'état de chacune, retéléchargé s'il a plus de 5 min."""
    stations: list[Favorite]
    age_min: float | None = Field(None, description="Âge du fichier national des disponibilités, en minutes")
    far: int = Field(0, description="Favorites trop loin de la voiture pour être montrées")


class Offer(BaseModel):
    """Un prix sous condition (appli, abonnement, heures) : dit sur la fiche, jamais compté dans le prix ni dans le classement."""
    label: str
    text: str = Field(..., description="« 0,29 €/kWh de 22 h à 8 h par l'appli..., jusqu'au 31/12/2026 », prêt à afficher")
    now: bool = Field(..., description="Vaut pour une charge qui commence maintenant")
    url: str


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
    plugs: list[Plug] = Field(default_factory=list, description="L'état par type de prise (22/12/2026)")
    offers: list[Offer] = Field(default_factory=list, description="Les prix sous condition de cette borne (24/12/2026)")
    phone: str | None = Field(None, description="Assistance de l'opérateur, prête à appeler (« +33... »)")
    phone_label: str | None = Field(None, description="Le même numéro, comme on le lit")
    reviews_url: str | None = Field(None, description="Les avis sur cette borne, chez Google Maps")
    state_age_min: int | None = Field(None, description="Âge de cet état, en minutes, dans le dernier fichier national lu (rien : aucun état publié)")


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


class Prices(BaseModel):
    """Comment écrire les prix. Tous les montants de l'API restent TTC : l'appli divise par 1 + `vat_rate` / 100 et ajoute
    « HT » quand `ht` est vrai. Les phrases toutes faites du serveur (raisons, messages, bilan) sont déjà converties."""
    ht: bool = False
    vat_rate: float = 20.0


class Glance(BaseModel):
    """Tout ce qu'un widget, une complication de montre ou l'écran CarPlay affiche, en un appel léger."""
    v: int = 1
    updated_at: str
    name: str
    car: Car
    limit_pct: int | None = Field(None, description="Limite de charge réglée dans la voiture")
    limit_advice: LimitAdvice | None = Field(None, description="Limite conseillée en ce moment (ajouté le 22/12/2026)")
    charge: Charge | None = Field(None, description="Présent seulement pendant une charge")
    brief: Brief
    next_trip: Trip | None = Field(None, description="Prochain trajet connu dans les 48 h")
    favorite: Favorite | None = Field(None, description="Meilleure borne favorite à proximité, libre de préférence")
    favorites: Favorites | None = Field(None, description="Toutes tes bornes à proximité, avec leur état (22/12/2026)")
    weather: Weather | None = Field(None, description="Météo à la voiture (ajouté le 8/12/2026)")
    drive: Drive | None = Field(None, description="Présent seulement quand la voiture roule (ajouté le 10/12/2026)")
    health: Health | None = Field(None, description="La voiture est-elle relevée ? Sinon quoi faire (ajouté le 16/12/2026)")
    prices: Prices | None = Field(None, description="Prix TTC ou hors taxe (ajouté le 23/12/2026)")


class GarageCar(BaseModel):
    id: int = Field(..., description="À renvoyer dans l'en-tête X-Voiture (ou ?voiture=) pour parler de cette voiture")
    name: str
    photo: bool = Field(False, description="Le rendu officiel est là et choisi : /api/vehicle/image/droite")
    paint: str = Field("titane", description="Sinon, la teinte du dessin")
    glance: Glance


class Cars(BaseModel):
    """Les voitures suivies par ce serveur (23/12/2026). Une seule : les applis se comportent comme avant."""
    cars: list[GarageCar]
    max: int


class AccountCar(BaseModel):
    ref: str = Field(..., description="À renvoyer pour l'ajouter ; le numéro de série ne sort pas du serveur")
    model: str
    vin_end: str = Field(..., description="Les 4 derniers caractères du numéro de série, pour la reconnaître")


class AddCarIn(Entry):
    ref: str = Field(..., pattern=r"^[0-9a-f]{16}$")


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


class AutoIn(Entry):
    on: bool


class DepartureIn(Entry):
    at: str = Field(..., description="« 08:10 » (la prochaine fois) ou une date ISO")
    title: Line | None = Field(None, max_length=120)
    temperature: float | None = Field(None, ge=16, le=26)


class DepartureOut(BaseModel):
    ok: bool
    detail: str
    plan: ClimatePlan


class SkipIn(Entry):
    key: str


class ProgramIn(Entry):
    """Un programme (22/12/2026). À la modification, seuls les champs envoyés changent."""
    title: str | None = Field(None, max_length=60, description="Son nom, si on veut (« Travail »)")
    time: str | None = Field(None, description="L'heure du départ, « 07:45 »")
    days: list[int] | None = Field(None, description="Les jours, 0 = lundi, 6 = dimanche")
    climate: bool | None = Field(None, description="Mettre l'habitacle à température avant le départ")
    temperature: float | None = Field(None, description="16 à 26 °C ; rien : celle du serveur")
    soc: float | None = Field(None, description="Batterie voulue au départ, 10 à 100 % ; rien : pas de demande")
    enabled: bool | None = None


class ProgramItem(BaseModel):
    id: int
    title: str
    label: str = Field(..., description="Son nom, sinon « Départ de 7 h 45 »")
    time: str
    days: list[int]
    days_text: str = Field(..., description="« du lundi au vendredi »")
    enabled: bool
    climate: bool
    temperature: float | None = None
    soc: float | None = None
    next: str | None = Field(None, description="Le prochain départ, rien s'il est en pause")
    next_text: str | None = Field(None, description="« demain à 7 h 45 »")
    climate_note: str | None = Field(None, description="Ce qui est prévu pour la clim, en clair")
    climate_key: str | None = Field(None, description="Pour « Pas cette fois » : POST /climate/skip")
    skipped: bool = Field(False, description="Écarté pour le prochain départ seulement")
    soc_then: float | None = Field(None, description="Batterie prévue à ce départ")
    soc_ok: bool | None = None
    soc_note: str | None = None


class Programs(BaseModel):
    items: list[ProgramItem]
    max: int
    climate_available: bool
    target_temp_c: float
    heat_below_c: float
    cool_above_c: float
    limit: float | None = Field(None, description="Limite de charge de la voiture, si on la connaît")
    notice_min: int | None = Field(None, description="Minutes entre l'annonce et le lancement de la clim, rien si coupée")
    evening_at: str | None = Field(None, description="Heure du rappel du soir (HH:MM), rien s'il est coupé")
    detail: str | None = Field(None, description="Après un ajout ou un changement : la confirmation, en une phrase")


class PairingOut(BaseModel):
    url: str = Field(..., description="Ce que contient le QR code : electronlibre://pair?s=<serveur>&c=<code>")
    svg: str = Field(..., description="Le QR code, prêt à afficher")
    web_url: str = Field(..., description="Le même code pour un navigateur : <serveur>/#/relier?c=<code> (le code reste "
                                          "dans le fragment, jamais envoyé au serveur ni aux relais)")
    web_svg: str = Field(..., description="Le QR code du lien pour un navigateur")
    expires: str
    warning: str | None = Field(None, description="L'adresse du QR code ne marchera pas sur un iPhone (pas de https, "
                                                  "ou adresse de cette machine) : le dire sous le QR code")


class PairingIn(Entry):
    origin: str | None = Field(None, max_length=200, description="location.origin du navigateur : l'adresse par "
                                                                 "laquelle il voit le serveur (pour le QR code)")
    owner: bool = Field(False, description="Relier un navigateur principal de plus (il relie et retire les appareils)")
    assistant: bool = Field(False, description="Relier une IA : sa clé n'ouvre que /api/v1/assistant/ (ajouté le 23/12/2026)")


class ClaimIn(Entry):
    code: str = Field(..., max_length=100)
    name: str | None = Field(None, max_length=60, description="« iPhone d'Augustin »...")
    role: str | None = Field(None, pattern="^assistant$", description="assistant : refuse un code qui n'est pas celui d'une IA")


class ClaimOut(BaseModel):
    key: str = Field(..., description="La clé de cet appareil, à ranger dans le trousseau ; montrée une seule fois")


class Device(BaseModel):
    id: int
    name: str
    created_ts: str | None = None
    last_seen_ts: str | None = None
    role: str = Field("device", description="« owner » : navigateur principal (relie et retire les autres) ; « assistant » : "
                                            "une IA (lit et note, ne commande rien) ; « device » : le reste")
    current: bool = Field(False, description="Vrai : l'appareil qui fait la demande (« Cet appareil »)")


class WelcomeIn(Entry):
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


class ReadingIn(Entry):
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
    gps_ts: datetime | None = Field(None, description="Heure de la position, si elle date d'avant le relevé ; au-delà de 10 min, elle est ignorée")
    inside_temp: float | None = Field(None, ge=-60, le=100)
    outside_temp: float | None = Field(None, ge=-60, le=80)
    source: str = Field("voiture", pattern="^(voiture|telephone|montre)$")


class ReadingOut(BaseModel):
    stored: bool
    session: str = Field(..., description="Effet sur le suivi de charge : start, update, close ou none")


class PushIn(Entry):
    """Ce qu'une appli iPhone envoie à chaque lancement (10/12/2026). Un champ absent ne change rien."""
    bundle: str = Field(..., max_length=120, description="Identifiant de l'appli (sujet des envois d'Apple)")
    env: str = Field(..., pattern="^(sandbox|production)$", description="sandbox (appli installée par Xcode) ou production")
    device_token: str | None = Field(None, max_length=400, description="Jeton de l'appareil (pastille, réveil discret)")
    widgets_token: str | None = Field(None, max_length=400, description="Jeton des widgets (iOS 26)")
    start_tokens: dict[str, str] | None = Field(None, description="Jetons pour démarrer une activité : charge, trip")
    prefs: dict[str, bool] | None = Field(None, description="badge, live_charge, live_trip, evening_alarm (sonner s'il "
                                                            "faut aller la charger), other_cars (messages des "
                                                            "voitures que cet iPhone ne suit pas), alerts (messages affichés "
                                                            "par l'appli : ntfy se tait alors)")
    activities_enabled: bool | None = Field(None, description="Activités en direct permises par iOS (diagnostic)")
    activities: dict[str, int] | None = Field(None, description="Activités ouvertes en ce moment : trip, charge (diagnostic) ; "
                                                                "`alarmes` : alarmes de débranchement encore posées sur l'iPhone")
    install: str | None = Field(None, max_length=80, description="Change à chaque installation de l'appli : ses activités "
                                                                 "en direct viennent d'être fermées, le serveur les rouvre")


class PushActivityIn(Entry):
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


class SettingsIn(Entry):
    poll_driving: bool | None = Field(None, description="Relevé serré (5 min) quand la voiture est éveillée")
    app_links: bool | None = Field(None, description="Les boutons des notifications ouvrent l'appli de l'iPhone "
                                                     "(electronlibre://open?path=...) plutôt que le navigateur")
    prices_ht: bool | None = Field(None, description="Écrire les prix hors taxe (société qui récupère la TVA), partout")
    evening_time: str | None = Field(None, pattern=r"^\d{2}:\d{2}$", description="Heure du rappel du soir, de 16:00 à 23:00")


class SettingsOut(BaseModel):
    poll_driving: bool
    poll_minutes: dict[str, float] = Field(..., description="Rythmes des relevés : repos, branchée, éveillée, maintenant")
    awake: bool = Field(False, description="La voiture est éveillée (ou annoncée) en ce moment")
    moving: bool = False
    quota_hits: int = Field(0, description="Refus de Renault pour excès de demandes, depuis le début")
    app_links: bool | None = Field(None, description="Voir SettingsIn ; null : jamais choisi (le navigateur)")
    prices: Prices | None = Field(None, description="TTC ou hors taxe (ajouté le 23/12/2026)")
    evening_time: str | None = Field(None, description="Heure du rappel du soir et de l'alarme pour aller charger")


class AwakeIn(Entry):
    minutes: int = Field(30, ge=5, le=120)


class LimitAdvice(BaseModel):
    pct: int
    why: str = Field(..., description="« 80 % au quotidien, ça ménage la batterie », ou le trajet qui en demande plus")


class LimitOption(BaseModel):
    pct: int
    km: int | None = Field(None, description="Autonomie à ce niveau, au rythme annoncé par la voiture")
    at: str | None = Field(None, description="Heure prévue, seulement pendant une charge (ISO 8601)")
    reached: bool = Field(False, description="La batterie y est déjà")
    late: bool = Field(False, description="Après l'heure limite de débranchement")


class Limit(BaseModel):
    """De quoi régler la limite de charge en sachant ce qu'on choisit (22/12/2026)."""
    limit: int | None = Field(None, description="Limite réglée dans la voiture, si on la connaît")
    min: int
    max: int
    step: int
    daily: int = Field(..., description="Jusqu'où va le quotidien ; au-delà, c'est pour un trajet")
    soc: float | None = None
    charging: bool = False
    advised: LimitAdvice
    unplug_by: str | None = None
    options: list[LimitOption]


class LimitIn(Entry):
    pct: int = Field(..., ge=50, le=100)


class ClimateIn(Entry):
    temperature: float | None = Field(None, ge=16, le=28)


class ActionOut(BaseModel):
    ok: bool
    detail: str | None = None


class Gesture(BaseModel):
    key: str = Field(description="vitesse ou chauffage")
    title: str
    detail: str | None = None
    points: float = Field(description="points de batterie gagnés, au plus bas des mesures")
    minutes: int = Field(0, description="minutes de route en plus")


class Tight(BaseModel):
    """« Si tu es juste » : seulement quand le trajet est serré et que des gestes y changent quelque chose."""
    arrival: int = Field(description="% à l'arrivée sans rien changer ni s'arrêter")
    arrival_with: int = Field(description="% à l'arrivée avec tous les gestes")
    enough: bool = Field(description="la marge à l'arrivée est tenue avec ces gestes")
    gestures: list[Gesture] = []
    text: str


class TripItem(BaseModel):
    """Un grand trajet à venir (calendrier « Charge Voiture » ou question de la semaine), avec son verdict."""
    title: str
    depart: str | None = Field(None, description="Heure de départ (ISO 8601)")
    all_day: bool = Field(False, description="Événement « journée entière » : seul le jour compte, l'heure de `depart` est supposée")
    distance_km: float | None = Field(None, description="Distance d'un aller ; un aller-retour en fait deux")
    round_trip: bool = Field(False, description="Aller-retour dans la journée, sans recharge sur place")
    leg: str | None = Field(None, description="aller ou retour pour un séjour, sinon rien")
    nights: int | None = Field(None, description="Nuits sur place pour un séjour")
    source: str | None = Field(None, description="agenda (calendrier) ou semaine (question de la semaine)")
    soc_needed: float | None = Field(None, description="% conseillé au départ")
    verdict: str | None = Field(None, description="ok, charge_home, stop, charge_before, en_charge, retour, prevoir...")
    soc_before: float | None = Field(None, description="% prévu au départ, trajets d'avant et charge en cours compris")
    soc_after: float | None = Field(None, description="% prévu à l'arrivée (au retour, pour un aller-retour) ; absent s'il faut recharger d'abord")
    counted: list[str] = Field([], description="les trajets déjà retirés de la batterie de départ")
    headline: str | None = None
    tight: Tight | None = Field(None, description="« Si tu es juste » : ce que rapporte chaque geste ; absent si le trajet n'est pas serré")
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
    by_ai: bool = Field(False, description="Noté par une IA reliée : la clim ne part pas toute seule pour lui, tant que tu ne l'as pas enregistré toi-même")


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


class Fuel(BaseModel):
    """Les mêmes kilomètres avec une voiture à essence, au prix moyen de l'essence en France ce mois-là."""
    eur: float
    saved_eur: float | None = Field(None, description="Écart avec tes recharges ; rien si une recharge est sans prix")
    text: str = Field(..., description="Prêt à afficher")
    mine: str | None = Field(None, description="La même route avec la tienne, et l'écart : « La tienne : 57 €, soit 39 € de moins »")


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
    eur_100km: float | None = Field(None, description="Coût aux 100 km : l'énergie mesurée en route, au prix moyen payé à la borne")
    fuel: Fuel | None = None
    charges: list[ChargeItem] = Field(default_factory=list)
    by_temperature: list[TempBar] = Field(default_factory=list)
    good: list[str] = Field(default_factory=list)
    bad: list[Fix] = Field(default_factory=list)


class Rechecked(BaseModel):
    refreshed: bool = Field(description="Faux : relu il y a moins d'une minute, rien à refaire")
    age_min: float | None = Field(None, description="L'âge de l'état après coup, en minutes")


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
    return Trip(title=t.get("title") or "Trajet", depart=_iso(t.get("depart")), all_day=bool(t.get("all_day")), soc_needed=t.get("soc_needed"),
                verdict=get("verdict"), headline=get("headline"))


def _plugs(rows) -> list[Plug]:
    return [Plug(**{k: g.get(k) for k in Plug.model_fields if g.get(k) is not None}) for g in rows or []]


def _fav(i: dict) -> Favorite:
    rt = i.get("realtime") or {}
    return Favorite(id_station=i["id_station"], name=i.get("name") or i["id_station"], rank=i.get("rank") or 0,
                    distance_km=i.get("distance_km"), free=int(rt.get("free") or 0), total=int(rt.get("total") or 0),
                    eur_kwh=i.get("eur_kwh"), lat=i.get("lat"), lon=i.get("lon"), plugs=_plugs(i.get("groups")))


def _favorites(f: dict | None) -> Favorites | None:
    if f is None:
        return None
    return Favorites(stations=[_fav(i) for i in f.get("items") or []], age_min=f.get("dyn_age_min"), far=len(f.get("far") or []))


def _near_favorites(svc, lat, lon) -> dict | None:
    try:
        return favorites.items(svc, lat, lon)
    except Exception:  # noqa: BLE001  (pas de base des bornes, pas de position)
        return None


def _favorite(f: dict | None) -> Favorite | None:
    """La meilleure des favorites : la première qui a vraiment une prise libre, sinon la préférée."""
    if f is None:
        return None
    best = None
    for it in f.get("items") or []:
        if (it.get("reliability") or {}).get("usable") is False:
            continue  # dite en panne ou démontée : la suivante de tes favorites, pas celle-là
        cand = _fav(it)
        if best is None or (cand.free > 0 and best.free == 0):
            best = cand
    return best


def station(x: dict, ranks: dict[str, int] | None = None, plugs: list[dict] | None = None, age: int | None = None) -> Station:
    """Une borne évaluée (chargers.evaluate_station) dans la forme stable de la v1."""
    rt, rel = x.get("realtime") or {}, x.get("reliability") or {}
    return Station(id_station=x["id_station"], name=x.get("name") or x["id_station"], address=x.get("address"),
                   operator=x.get("operator"), lat=x["lat"], lon=x["lon"], distance_km=x.get("distance_km"),
                   dc=(x.get("mode") == "DC"), max_kw=x.get("announced_kw"),
                   free=rt.get("free") if rt else None, total=rt.get("total") if rt else None,
                   eur_kwh=x.get("eur_kwh"), eur=x.get("eur"), minutes=x.get("minutes"),
                   reliability=rel.get("score"), reliability_label=rel.get("label"),
                   reasons=list(rel.get("reasons") or [])[:2], favorite_rank=(ranks or {}).get(x["id_station"]),
                   open=x.get("open"), hours=x.get("hours"), plugs=_plugs(plugs), state_age_min=age,
                   offers=x.get("offers") or [], phone=x.get("phone"), phone_label=x.get("phone_label"), reviews_url=x.get("reviews_url"))


def glance(svc, now: datetime | None = None) -> Glance:
    asked, now = now, now or datetime.now(svc.tz)   # `asked` vide : « maintenant », les listes de trajets peuvent resservir
    h = svc.home_summary(now)
    c = h.get("car") or {}
    car = Car(soc=c.get("soc"), range_km=c.get("range_km"), plugged=c.get("plugged"), charging=c.get("charging"),
              power_kw=c.get("power_kw"), place=c.get("place"), age_min=c.get("age_min"),
              mileage_km=c.get("mileage_km"), inside_temp=c.get("inside_temp"), outside_temp=c.get("outside_temp"),
              hvac=c.get("hvac"), hvac_state=c.get("hvac_state"), hvac_label=c.get("hvac_label"),
              hvac_ts=c.get("hvac_ts"), lat=c.get("lat"), lon=c.get("lon"), gps_age_min=c.get("gps_age_min"))
    charge = None
    sess = session.current(svc, now)
    if sess:
        adv, v = sess.get("advice") or {}, c.get("speed") or {}
        on = v.get("status") in (None, "charging")   # sans courant, aucune heure d'arrivée à annoncer
        sug = nudges.suggestion_view(svc, sess, adv, now) if on else None
        charge = Charge(station=sess.get("station_name"), dc=bool(sess.get("dc")), started=sess.get("start_ts"),
                        start_soc=sess.get("start_soc"), target_pct=adv.get("target_soc"),
                        eta_target=adv.get("eta_target") if on else None, eta_full=adv.get("eta_full") if on else None,
                        since=sess.get("charge_start_ts"), seen=v.get("seen"),
                        status=v.get("status"), speed_kw=v.get("kw"), speed_max_kw=v.get("max_kw"),
                        expected_kw=v.get("expected_kw"), speed_label=v.get("label"), speed_tone=v.get("tone") or "ok",
                        speed_source=v.get("source"), remind_suggestion=RemindSuggestion(**sug) if sug else None,
                        unplug_by=adv.get("unplug_by"), unplug_reason=adv.get("unplug_reason"),
                        id=sess.get("id"), remind=sess.get("remind"),
                        alarms=[UnplugAlarm(at=_iso(a["at"]), why=a["why"]) for a in nudges.alarms(svc, sess)],
                        remind_at=next((_iso(x["due_ts"]) for x in sess.get("reminders") or []
                                        if x["key"] == nudges.unplug_key(sess["id"])), None))
    b = insights.brief(svc, asked)
    trips = svc.upcoming_trip_list(48, now=asked)
    favs = _near_favorites(svc, c.get("lat"), c.get("lon"))
    return Glance(updated_at=now.astimezone(timezone.utc).isoformat(timespec="seconds"), name=car_name(svc, h),
                  car=car, limit_pct=h.get("limit"), charge=charge,
                  limit_advice=LimitAdvice(**limits.advice(svc, now)) if h["can"]["limit"] else None,
                  brief=Brief(title=b.get("title") or "", detail=b.get("detail"), tone=b.get("tone") or "ok"),
                  next_trip=_trip(trips[0]) if trips else None,
                  favorite=_favorite(favs), favorites=_favorites(favs), weather=_weather(svc, now),
                  drive=_drive(svc, now), health=_health(svc), prices=Prices(**money.view()))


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
    return prefs.get("nickname") or model_name((h.get("profile") or {}).get("name"))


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
        out.append(TripItem(title=t.get("title") or "Trajet", depart=_iso(t.get("depart")), all_day=bool(t.get("all_day")), distance_km=t.get("distance_km"),
                            round_trip=bool(t.get("round_trip")), leg=t.get("leg"), nights=(t.get("stay") or {}).get("nights"),
                            source=t.get("source"), soc_needed=t.get("soc_needed"),
                            verdict=getattr(p, "verdict", None), headline=getattr(p, "headline", None),
                            tight=getattr(p, "tight", None),
                            needs_place=bool(t.get("needs_place")), id=t.get("pid"), uid=t.get("uid"),
                            guess=t.get("guess"), place=t.get("place"), address=t.get("address"), lat=t.get("lat"),
                            lon=t.get("lon"), reminded=bool(t.get("reminded")), by_ai=bool(t.get("by_ai")), soc_before=t.get("soc_before"),
                            soc_after=t.get("soc_after"), counted=t.get("counted") or []))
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


_LO = {"licence": "Licence Ouverte 2.0", "licence_url": "https://www.etalab.gouv.fr/licence-ouverte-open-licence/"}
_ODBL = {"licence": "ODbL", "licence_url": "https://www.openstreetmap.org/copyright"}
# (import qui en donne la date, ce que les applis affichent dans « Sources et licences »)
SOURCES = [
    ("statique", {"name": "Base nationale des bornes (IRVE)", "what": "Bornes de recharge, publiées par les opérateurs sur data.gouv.fr",
                  "url": "https://www.data.gouv.fr/datasets/685965d0ab901919e14a4a1b", **_LO}),
    ("dynamique", {"name": "État des bornes en direct", "what": "Prises libres, occupées ou en panne, sur data.gouv.fr",
                   "url": "https://www.data.gouv.fr/datasets/685965d0ab901919e14a4a1b", **_LO}),
    ("tarifs", {"name": "QualiCharge", "what": "Tarifs publiés par les opérateurs, sur data.gouv.fr",
                "url": "https://www.data.gouv.fr/datasets/6818bce2d9af175f6e01a1b2", **_LO}),
    (None, {"name": "Prix des carburants", "what": "Prix moyen de l'essence en France, ministère de l'Économie",
            "url": "https://data.economie.gouv.fr/explore/dataset/prix-des-carburants-en-france-flux-instantane-v2/", **_LO}),
    (None, {"name": "IGN et Base Adresse Nationale", "what": "Recherche d'adresses et nom des communes",
            "url": "https://geoservices.ign.fr", **_LO}),
    (None, {"name": "Open-Meteo", "what": "Météo à la voiture et aux départs", "url": "https://open-meteo.com",
            "licence": "CC BY 4.0", "licence_url": "https://creativecommons.org/licenses/by/4.0/deed.fr"}),
    (None, {"name": "OpenStreetMap", "what": "Carte de l'appli web, et routes des itinéraires",
            "url": "https://www.openstreetmap.org", **_ODBL}),
    (None, {"name": "OSRM", "what": "Calcul des itinéraires", "url": "https://project-osrm.org", "licence": "BSD 2-Clause",
            "licence_url": "https://github.com/Project-OSRM/osrm-backend/blob/master/LICENSE.TXT"}),
    (None, {"name": "renault-api", "what": "Lien avec la voiture, bibliothèque non officielle", "url": "https://github.com/hacf-fr/renault-api",
            "licence": "MIT", "licence_url": "https://github.com/hacf-fr/renault-api/blob/main/LICENSE"}),
    (None, {"name": "Électron libre", "what": "Ce logiciel, libre et sans lien avec Renault", "url": "https://github.com/cajyl/electron-libre",
            "licence": "MIT", "licence_url": "https://github.com/cajyl/electron-libre/blob/main/LICENSE"}),
]


def month(svc, m: str) -> Month:
    """Le même calcul que le message du 1er et que l'onglet Bilan de l'appli web (`monthly.report`)."""
    r = monthly.report(svc, *map(int, m.split("-")))
    inm = r["charges"]
    return Month(month=m, eur=r["eur"], eur_kwh=r["eur_kwh"], kwh=r["kwh_charged"], charges_count=r["sessions"],
                 fast_count=sum(1 for c in inm if c.get("fast")), unpriced=r["unpriced"],
                 fuel=r["fuel"], km=r.get("km") or None, kwh_100=r.get("kwh_100"), eur_100km=r["eur_100km"],
                 charges=[ChargeItem(start=c["start_ts"], end=c.get("end_ts"), station=c.get("station_name"), kind=c.get("kind"),
                                     fast=bool(c.get("fast")), soc_start=c.get("soc_start"), soc_end=c.get("soc_end"),
                                     kwh=c.get("kwh"), minutes=c.get("minutes"), avg_kw=c.get("avg_kw"),
                                     eur=monthly.price(c),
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
    return [Notif(kind=k, group=NOTIF_GROUPS.get(k, "voiture"), title=t, help=h, on=on[k]) for k, t, h in nudges.notif_kinds(svc)]


def ingest(svc, r: ReadingIn) -> ReadingOut:
    """Enregistre un relevé envoyé par une appli et fait avancer le suivi de charge comme un relevé du cloud."""
    utc = lambda t: t if t.tzinfo else t.replace(tzinfo=timezone.utc)  # noqa: E731
    if min(t.year for t in (r.ts, r.gps_ts) if t) < 2020:
        raise HTTPException(422, "relevé daté d'avant 2020 : vérifie l'heure de l'appareil")
    ts = utc(r.ts)
    if ts > datetime.now(timezone.utc) + timedelta(minutes=10):
        # un relevé daté du futur bloquerait tous les vrais relevés suivants (« plus ancien que ce qu'on a »)
        raise HTTPException(422, "relevé daté du futur : vérifie l'heure de l'appareil")
    ts_utc = ts.astimezone(timezone.utc).isoformat(timespec="seconds")
    last = latest_state(svc.con)
    plug = None if r.plugged is None else int(r.plugged)
    # la dernière position connue du système peut dater de la veille (parking couvert) : trop vieille, on garde la nôtre
    at = utc(r.gps_ts) if r.gps_ts else ts
    lat, lon = (r.lat, r.lon) if r.lat is not None and r.lon is not None and ts - at <= timedelta(minutes=10) else (None, None)
    st = VehicleState(ts=ts_utc, soc=r.soc, autonomy_km=r.range_km, plug=plug,
                      # débranchée : le « en charge » du relevé d'avant ne vaut plus
                      charge_state=(0.4 if plug == 0 else None) if r.charging is None else (1.0 if r.charging else 0.4),
                      power_kw=r.power_kw, mileage_km=r.mileage_km, lat=lat, lon=lon, data_ts=ts_utc,
                      outside_temp=r.outside_temp, inside_temp=r.inside_temp,
                      gps_ts=min(at, ts).astimezone(timezone.utc).isoformat(timespec="seconds") if lat is not None else None,
                      source=r.source)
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
        return [_fav(i) for i in f.get("items") or []]

    @r.get("/favorites/live", response_model=Favorites,
           summary="« Mes bornes » en une vue : l'état de chaque type de prise, à jour à une minute près")
    async def get_favorites_live(radius_km: float = Query(favorites.RADIUS_KM, gt=0, le=200)):
        try:
            await favorites.refresh_if_stale_async(svc, older_than=favorites.ASKED_MIN)
        except Exception:  # noqa: BLE001  (data.gouv.fr en panne : l'état d'avant, avec son âge)
            log.warning("disponibilités des bornes : téléchargement raté", exc_info=True)
        st = latest_state(svc.con)
        return _favorites(favorites.items(svc, st.lat if st else None, st.lon if st else None, radius_km))

    @r.post("/chargers/refresh", response_model=Rechecked, summary="« Vérifier maintenant » : relire l'état de toutes les bornes")
    async def post_chargers_refresh():
        try:
            return await favorites.recheck(svc)
        except favorites.NotRefreshed as e:
            raise HTTPException(503, str(e)) from e

    @r.get("/chargers/near", response_model=list[Station],
           summary="Bornes autour d'un point (la voiture par défaut), classées pour cette voiture")
    async def get_chargers_near(lat: float | None = None, lon: float | None = None, radius_km: float = 15,
                                limit: int = 12, min_kw: float = 3,
                                kind: str = Query("auto", pattern="^(auto|dc|ac)$"), free: bool = False,
                                max_eur_kwh: float | None = Query(None, gt=0, le=5),
                                sort: str = Query("mieux", pattern="^(mieux|proche|prix)$")):
        """Les favorites à portée d'abord (dans leur ordre), puis les meilleures autres. Les bornes qui annoncent
        moins de `min_kw` (3 kW par défaut : souvent des fiches incomplètes ou privées) sont écartées. Avec un filtre
        (22/12/2026 : `kind` continu ou alternatif, `free` libre maintenant, `max_eur_kwh`, `sort`), la liste ne garde que
        ce qui y répond, favorites comprises, dans l'ordre demandé."""
        if (lat is None) != (lon is None):
            raise HTTPException(422, "lat et lon vont ensemble")
        radius_km, limit = min(max(radius_km, 1), 50), min(max(limit, 1), 30)
        if lat is not None and not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise HTTPException(422, "coordonnées impossibles")
        where = (lat, lon) if lat is not None else "voiture"
        filtered = kind != "auto" or free or max_eur_kwh is not None or sort != "mieux" or min_kw > 3
        if free:
            try:
                await favorites.refresh_if_stale_async(svc, always=True)
            except Exception:  # noqa: BLE001
                log.warning("disponibilités des bornes : téléchargement raté", exc_info=True)
        else:
            await favorites.freshen(svc)
        try:
            found = svc.nearby(where, radius_km, None, 80, kind, min_kw, limit, free=free, max_eur_kwh=max_eur_kwh, sort=sort)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e
        ranks = favorites.ranks(svc.con)
        now = datetime.now(timezone.utc)
        plugs = lambda i: favorites.groups(favorites.points(svc.con, i, now))  # noqa: E731
        age = lambda i: favorites.state_age_min(svc.con, i, now)  # noqa: E731
        if filtered:
            return [station(x, ranks, plugs(x["id_station"]), age(x["id_station"])) for x in found]
        try:
            favs = favorites.items(svc, lat, lon, radius_km=radius_km).get("items") or []
        except Exception:  # noqa: BLE001  (pas de position connue)
            favs = []
        out, seen = [], set()
        for x in sorted(favs, key=lambda f: f.get("rank") or 9) + list(found):
            if x["id_station"] in seen or x.get("lat") is None:
                continue
            seen.add(x["id_station"])
            out.append(station(x, ranks, plugs(x["id_station"]), age(x["id_station"])))
            if len(out) >= limit:
                break
        return out

    def _cool(what: str) -> None:
        """Une même commande au plus toutes les 20 s (un double toucher, ou une clé volée, ne fait pas klaxonner la
        voiture en boucle)."""
        wait = svc.cooldown.wait(what)
        if wait:
            raise HTTPException(429, f"déjà demandé à l'instant : réessaie dans {wait} s")

    @r.get("/charge/limit", response_model=Limit, summary="La limite de charge, le conseil et ce que donne chaque palier")
    async def get_limit(fresh: bool = Query(False, description="La relire dans la voiture (une fois par minute au plus)")):
        if not getattr(svc.provider(), "supports_limit", False):
            raise HTTPException(409, "la limite de charge ne se règle pas à distance sur cette voiture")
        if fresh:
            await svc.refresh_limit()
        return Limit(**limits.view(svc))

    @r.post("/charge/limit", response_model=ActionOut, summary="Régler la limite de charge de la voiture")
    async def post_limit(body: LimitIn):
        _cool("limite")
        try:
            got = await svc.set_limit(body.pct)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, explain(e)) from e
        return ActionOut(ok=True, detail=f"limite à {got} %")

    @r.post("/climate/start", response_model=ActionOut, summary="Lancer le chauffage ou la clim")
    async def post_climate(body: ClimateIn | None = None):
        _cool("clim:start")
        try:
            res = await comfort.start_now(svc, temperature=body.temperature if body else None)
        except ValueError as e:
            raise HTTPException(409, str(e)) from e
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, explain(e)) from e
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
            raise HTTPException(502, explain(e)) from e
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
            raise HTTPException(502, explain(e)) from e
        log.info("retrouver la voiture : %s demandé", "klaxon" if kind == "horn" else "feux")
        return ActionOut(ok=True, detail="klaxon demandé" if kind == "horn" else "feux demandés")

    @r.post("/vehicle/lights", response_model=ActionOut, summary="Faire clignoter les feux (retrouver la voiture, 8/12/2026)")
    async def post_lights():
        return await _find("lights")

    @r.post("/vehicle/horn", response_model=ActionOut, summary="Klaxonner (retrouver la voiture, 8/12/2026)")
    async def post_horn():
        return await _find("horn")

    def _owner(request: Request, what: str = "relie ou retire un appareil") -> None:
        """Relier ou retirer un appareil, ajouter ou retirer une voiture (tout appareil relié la voit et la commande) : la clé principale du serveur ou le navigateur propriétaire (accueil d'un
        serveur neuf) ; jamais une clé de téléphone ou de voiture (une clé volée ne doit pas pouvoir se fabriquer une
        remplaçante), ni le mode « cette machine sans clé » (un tunnel vers ce port le rendrait joignable d'ailleurs).
        Sans eux : `chargeplan pair` sur le serveur."""
        st = request.state
        if getattr(st, "principal", None) != "master" and not getattr(st, "owner", False):
            raise HTTPException(403, f"seul le navigateur principal (ou la clé principale) {what}")

    @r.post("/pairing", response_model=PairingOut, summary="Un QR code pour relier un appareil (valable 10 min, usage unique)")
    async def post_pairing(request: Request, body: PairingIn | None = None):
        from . import devices, security
        _owner(request)
        body = body or PairingIn()
        seen = learn_origin(svc, request, body.origin)
        if body.owner and body.assistant:
            raise HTTPException(422, "une IA ne peut pas être un navigateur principal")
        code, expires = devices.new_pairing(svc.root.con, owner=body.owner,
                                            role=devices.ASSISTANT if body.assistant else None)
        # l'adresse du QR code : api.public_url, sinon celle du navigateur, sinon celle de la requête
        server = ((svc.cfg["api"].get("public_url") or "").split("?")[0].rstrip("/") or seen
                  or str(request.base_url).rstrip("/"))
        url, web = devices.pair_url(server, code), devices.web_pair_url(server, code)
        if body.assistant:
            url = web = devices.assistant_url(server, code)
        return PairingOut(url=url, svg=devices.qr_svg(url), web_url=web, web_svg=devices.qr_svg(web),
                          expires=expires.isoformat(timespec="seconds"), warning=security.address_warning(server))

    def _devices(request: Request) -> list[Device]:
        from . import devices
        me = getattr(request.state, "principal", None)
        return [Device(**d, current=me == f"device:{d['id']}") for d in devices.listing(svc.root.con)]

    @r.get("/devices", response_model=list[Device], summary="Les appareils reliés")
    async def get_devices(request: Request):
        return _devices(request)

    @r.delete("/devices/{did}", response_model=list[Device], summary="Retirer un appareil (sa clé ne marche plus)")
    async def delete_device(did: int, request: Request):
        from . import devices
        _owner(request)
        if getattr(request.state, "principal", None) != "master" and devices.is_last_owner(svc.root.con, did):
            raise HTTPException(409, "c'est le seul navigateur principal : sans lui, plus rien ne relie d'appareil "
                                     "(secours : `chargeplan unpair` sur le serveur)")
        if not svc.garage.revoke_device(did):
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
            if not 2000 <= at.year <= 2100:
                raise ValueError("année hors limites")
        except (ValueError, OverflowError) as e:
            raise HTTPException(422, "heure attendue sous la forme 08:10 ou une date ISO") from e
        res = comfort.add_departure(svc, at, body.title, body.temperature)
        return DepartureOut(ok=True, detail=res["detail"], plan=ClimatePlan(**comfort.plan_view(svc)))

    @r.delete("/climate/departure/{did}", response_model=ClimatePlan, summary="Retirer un départ noté")
    async def delete_departure(did: int):
        comfort.remove_departure(svc, did)
        return ClimatePlan(**comfort.plan_view(svc))

    @r.post("/climate/skip", response_model=ClimatePlan, summary="« Pas cette fois » pour un lancement prévu")
    async def post_skip(body: SkipIn):
        if not comfort.skip(svc, body.key):
            raise HTTPException(404, "ce lancement n'est plus prévu")
        return ClimatePlan(**comfort.plan_view(svc))

    # ---- les programmes : une heure, des jours, la clim et la batterie voulues ; rien n'est écrit dans la voiture
    def _programs(pid: int | None = None) -> Programs:
        if pid is not None:
            comfort.plan_comfort(svc, datetime.now(svc.tz))
        return Programs(**programs.view(svc), detail=programs.saved_text(svc, pid) if pid is not None else None)

    def _save_program(body: ProgramIn, pid: int | None = None) -> Programs:
        try:
            return _programs(programs.save(svc, body.model_dump(exclude_unset=True), pid))
        except KeyError as e:
            raise HTTPException(404, "programme déjà retiré") from e
        except ValueError as e:
            raise HTTPException(422, str(e)) from e

    @r.get("/programs", response_model=Programs, summary="Les programmes : départs réguliers, clim et batterie voulues")
    async def get_programs():
        return _programs()

    @r.post("/programs", response_model=Programs, summary="Ajouter un programme")
    async def post_program(body: ProgramIn):
        return _save_program(body)

    @r.put("/programs/{pid}", response_model=Programs, summary="Changer un programme, ou le mettre en pause (`enabled`)")
    async def put_program(pid: int, body: ProgramIn):
        return _save_program(body, pid)

    @r.delete("/programs/{pid}", response_model=Programs, summary="Retirer un programme")
    async def delete_program(pid: int):
        if not programs.delete(svc, pid):
            raise HTTPException(404, "programme déjà retiré")
        return _programs()

    @r.get("/trips", response_model=Trips, summary="Les grands trajets à venir et la batterie prévue sur sept jours")
    async def get_trips():
        return trips(svc)

    @r.get("/month", response_model=Month, summary="Le bilan d'un mois (le mois en cours par défaut)")
    async def get_month(m: str | None = None):
        if m is None:
            now = datetime.now(svc.tz)
            m = f"{now.year}-{now.month:02d}"
        if not re.fullmatch(MONTH, m):
            raise HTTPException(422, "mois attendu sous la forme AAAA-MM")
        return month(svc, m)

    @r.get("/sources", summary="D'où viennent les données, et leurs licences")
    async def get_sources():
        return {"sources": [{**s, "updated": db.get_meta(svc.con, f"imported:{k}") if k else None} for k, s in SOURCES]}

    @r.get("/export/{what}.csv", summary="Tes recharges ou tes trajets, pour un tableur", response_class=Response)
    async def get_export(what: Literal["recharges", "trajets"]):
        text = export.charges(svc) if what == "recharges" else export.drives(svc)
        return Response(text, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="electron-libre-{what}.csv"'})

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

    # ---- plusieurs voitures (23/12/2026)
    CARS_OWNER = "ajoute ou retire une voiture"

    def _cars() -> Cars:
        from .garage import MAX, using
        out = []
        for c in svc.all_cars():
            with using(c):
                look = insights.get_prefs(c.con)
                photo = look["visual"] != "dessin" and (c.cfg.data_dir / "voiture" / "droite.png").exists()
                out.append(GarageCar(id=c.car_id, name=svc.garage.name(c), photo=photo, paint=look["paint"], glance=glance(c)))
        return Cars(cars=out, max=MAX)

    @r.get("/cars", response_model=Cars, summary="Les voitures du serveur, avec le résumé de chacune")
    async def get_cars():
        svc.garage.sync()
        return _cars()

    @r.get("/cars/available", response_model=list[AccountCar], summary="Les autres voitures du compte My Renault, à ajouter")
    async def get_available_cars(request: Request):
        _owner(request, CARS_OWNER)
        if svc.root.cooldown.wait("voitures:liste", seconds=5):
            raise HTTPException(429, "liste demandée à l'instant : réessaie dans quelques secondes")
        try:
            return [AccountCar(ref=c["ref"], model=c["model"], vin_end=c["vin_end"]) for c in await svc.garage.available()]
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"My Renault n'a pas répondu ({type(e).__name__})") from None

    @r.post("/cars", response_model=Cars, summary="Suivre une voiture de plus du compte My Renault")
    async def post_car(body: AddCarIn, request: Request):
        _owner(request, CARS_OWNER)
        if svc.root.cooldown.wait("voitures:ajout", seconds=5):   # chaque essai interroge My Renault
            raise HTTPException(429, "voiture demandée à l'instant : réessaie dans quelques secondes")
        try:
            await svc.garage.add_from_account(body.ref)
        except ValueError as e:
            raise HTTPException(409, str(e)) from e
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"My Renault n'a pas répondu ({type(e).__name__})") from None
        return _cars()

    @r.delete("/cars/{cid}", response_model=Cars, summary="Ne plus suivre une voiture (ses données restent sur le serveur)")
    async def delete_car(cid: int, request: Request):
        _owner(request, CARS_OWNER)
        if cid == 1:
            raise HTTPException(409, "la première voiture porte les données du serveur : elle ne se retire pas")
        if not svc.garage.remove(cid):
            raise HTTPException(404, "voiture inconnue ou déjà retirée")
        return _cars()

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
                                  body.widgets_token, body.start_tokens, body.prefs, car_id=svc.car_id)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        for other in svc.all_cars():   # il suivait peut-être une autre voiture : ce qu'il en disait ne vaut plus
            if other.car_id != svc.car_id and db.get_meta(other.con, f"push:diag:{_device_id(request)}"):
                db.set_meta(other.con, f"push:diag:{_device_id(request)}", "")
        if body.activities_enabled is not None or body.activities is not None:
            push.note_diag(svc.con, _device_id(request), body.activities_enabled, body.activities)
            push.note_lost(svc.con, _device_id(request), body.install, body.activities_enabled, body.activities)
        # les canaux des activités, pour que l'appli y abonne aussi celles qu'elle ouvre elle-même
        keys = push.sender(svc)
        from . import apns
        if isinstance(keys, apns.Keys) and keys.by_env.get(body.env):
            async with apns.client() as c:
                for kind in ("trip", "charge"):
                    await push.ensure_channel(svc, keys, c, body.env, body.bundle, kind)
        return _push_out(request, prefs)

    @r.post("/push/alarm-test", summary="Faire sonner cet iPhone, par le même chemin que l'alarme du soir")
    async def post_alarm_test(request: Request):
        from . import push
        if not push.alarm_test(svc, _device_id(request)):
            raise HTTPException(409, "Apple n'a pas pris le message : vérifie que les notifications d'Électron libre sont autorisées.")
        return {"ok": True}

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
                           app_links=notify.app_links(svc.con), prices=Prices(**money.view()),
                           evening_time=nudges.evening_time(svc))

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
        if body.prices_ht is not None:
            svc.set_prices_ht(body.prices_ht)
        if body.evening_time is not None:
            try:
                nudges.set_evening_time(svc, body.evening_time)
            except ValueError as e:
                raise HTTPException(422, str(e)) from e
        return _settings()

    @r.post("/vehicle/check", response_model=ActionOut,
            summary="« Est-ce que ça charge ? » : question à Renault tout de suite, et la réponse en une phrase (22/12/2026)")
    async def post_check():
        if not svc.cooldown.wait("releve", seconds=30) and await svc.peek_vehicle() is True:
            try:
                await svc.poll_vehicle()
            except Exception as e:  # noqa: BLE001  (la réponse dit alors ce qu'on sait déjà)
                log.info("question : %s", security.safe(e))
        return ActionOut(ok=True, detail=session.verdict(svc))

    @r.post("/vehicle/awake", response_model=ActionOut,
            summary="« Je prends la voiture » : relevés serrés pendant 30 min (raccourci, automatisation CarPlay)")
    async def post_awake(body: AwakeIn | None = None):
        from . import drive
        until = drive.hint(svc, body.minutes if body else 30)
        return ActionOut(ok=True, detail=f"relevés serrés jusqu'à {heure(datetime.fromisoformat(until).astimezone(svc.tz))}")

    return r


__all__ = ["router", "glance", "ingest", "car_name", "Glance", "ReadingIn"]
