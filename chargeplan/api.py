"""API HTTP + carte. Les routes sont `async` pour sérialiser l'accès à SQLite avec les tâches de fond."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import math
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from . import (api_v1, assistant, comfort, db, devices, favorites, insights, monthly, notify, nudges, security, session, stats,
               weekly)
from .chargers import ChargeRequest, evaluate_station, free_now, price_window
from .forms import DAY, HHMM, MINUTES_MAX, MONTH, Entry, Line, TariffIn, TripIn, tariff_rule
from .garage import CAR, CarGone, Garage, Selected
from .jobs import _trace, supervise
from .service import Service
from .vehicle import explain

log = logging.getLogger(__name__)

STATIC = Path(__file__).parent / "static"
MAP_MAX = 3000   # bornes sur une carte


class PlaceIn(Entry):
    name: Line = Field(..., min_length=1, max_length=80)
    address: Line | None = Field(None, max_length=200)
    lat: float | None = Field(None, ge=-90, le=90)
    lon: float | None = Field(None, ge=-180, le=180)
    aliases: list[Annotated[Line, Field(max_length=80)]] = Field(default_factory=list, max_length=30)


class AnnotateIn(Entry):
    start_ts: str = Field(..., max_length=40)
    id_station: str | None = Field(None, max_length=120)
    clear_station: bool = False
    paid_eur: float | None = Field(None, ge=0, le=1000)
    note: Line | None = Field(None, max_length=500)


class ParkingSettingsIn(Entry):
    lead_days: int | None = Field(None, ge=0, le=60)
    hour: str | None = Field(None, pattern=HHMM)
    daily: bool | None = None


class ParkingIn(Entry):
    end: str | None = Field(None, pattern=DAY, max_length=40)
    zone: Line | None = Field(None, max_length=80)
    price_eur: float | None = Field(None, ge=0, le=10_000)


class AgendaPlaceIn(Entry):
    uid: str = Field(..., max_length=1000)
    where: Line | None = Field(None, max_length=200)     # une adresse, ou « lat,lon » d'un lieu choisi
    address: Line | None = Field(None, max_length=200)   # ce qu'on affiche quand `where` est un point
    ignore: bool = False


class FavoriteIn(Entry):
    id_station: str = Field(..., max_length=120)
    rank: int = Field(1, ge=1, le=6)


class PrefsIn(Entry):
    nickname: Line | None = Field(None, max_length=200)
    paint: str | None = Field(None, max_length=40)
    visual: str | None = Field(None, max_length=40)
    owned_since: str | None = Field(None, max_length=40)
    owned_km: float | None = Field(None, ge=0, le=3_000_000)


class CheckinIn(Entry):
    id_station: str = Field(..., max_length=120)
    status: str = Field(..., max_length=20)  # ok | ko | degrade | absent
    observed_kw: float | None = Field(None, ge=0, le=1000)
    price_seen: Line | None = Field(None, max_length=120)
    note: Line | None = Field(None, max_length=500)
    id_pdc: str | None = Field(None, max_length=150)  # une seule prise de la station


# ce que dit un refus : le champ et une raison en français, jamais la valeur reçue (elle peut ne pas s'écrire, et n'a rien à y faire)
REFUSALS = {"missing": "manquant", "finite_number": "nombre attendu", "float_parsing": "nombre attendu", "int_parsing": "nombre entier attendu",
            "greater_than_equal": "trop petit", "greater_than": "trop petit", "less_than_equal": "trop grand", "less_than": "trop grand",
            "string_too_long": "trop long", "string_too_short": "trop court", "string_pattern_mismatch": "forme inattendue",
            "too_long": "trop d'éléments", "json_invalid": "envoi illisible", "datetime_from_date_parsing": "date attendue"}


APP_ROUTES = ("/api/planned", "/api/places", "/api/agenda/place", "/api/my-tariff", "/api/parking", "/api/prefs",
              "/api/vehicle/info", "/api/charges/annotate", "/api/favorites", "/api/checkins", "/api/reminders",
              "/api/session/")


def create_app(svc: Service, with_jobs: bool = True) -> FastAPI:
    garage = svc.garage or Garage(svc)
    root = garage.main      # ce qui ne dépend d'aucune voiture : clés, appareils, accueil, réglages du serveur
    svc = Selected(garage)  # la voiture que désigne chaque requête (voir garage.py)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(supervise(root)) if with_jobs else None
        yield
        if task:
            task.cancel()

    a = svc.cfg["api"]
    # /docs et /redoc chargent leur code depuis un CDN : coupés, sauf api.docs: true
    # /openapi.json aussi, sans api.docs : un serveur exposé ne se reconnaît pas d'une requête (16/12/2026)
    app = FastAPI(title="Électron libre", lifespan=lifespan, docs_url="/docs" if a.get("docs") else None,
                  redoc_url=None, openapi_url="/openapi.json" if a.get("docs") else None)
    configured_public = a.get("public_url") if not a.get("_public_url_auto") else None   # écrite par l'utilisateur
    if not a.get("public_url") and db.get_meta(svc.con, "public_url:auto"):
        # l'adresse https apprise du navigateur principal (voir api_v1.learn_origin)
        a["public_url"], a["_public_url_auto"] = db.get_meta(svc.con, "public_url:auto"), True
    a["_app_links"] = notify.app_links(svc.con)   # les boutons des notifications ouvrent-ils l'appli de l'iPhone ?
    app.add_middleware(security.BodyLimit)
    app.add_middleware(security.Compress)

    @app.exception_handler(CarGone)
    async def car_gone(request, exc):
        return JSONResponse({"detail": str(exc)}, 404)

    # un numéro que la base ne sait pas écrire, un demi-caractère : une saisie à refuser, pas une panne du serveur
    @app.exception_handler(OverflowError)
    @app.exception_handler(UnicodeEncodeError)
    async def unusable(request, exc):
        return JSONResponse({"detail": "valeur refusée"}, 422)

    @app.exception_handler(RequestValidationError)
    async def refused(request, exc):
        return JSONResponse({"detail": [{"loc": list(e["loc"]), "type": e["type"], "msg": REFUSALS.get(e["type"], "valeur refusée")}
                                        for e in exc.errors()]}, 422)

    local_ok = bool(a.get("local_without_key"))
    local_names = security.LOCAL_NAMES | {str(x).lower() for x in (a.get("local_names") or [])}
    # « local_peers » ne sert qu'aux tests (le client de test de Starlette s'appelle « testclient »)
    local_peers = security.LOOPBACK | {str(x).lower() for x in (a.get("local_peers") or [])}
    # fermé par défaut : sans clé configurée, une clé est créée (data/api_token), sauf si l'on a choisi le mode
    # « cette machine sans clé » (poste de développement), où rien d'autre que la machine elle-même ne répond
    # une clé configurée passe toujours par le contrôle de longueur
    token = security.ensure_api_token(svc.cfg) if (a.get("token") or not local_ok) else None
    if not token:
        log.warning("pas de clé principale : l'API ne répond qu'à cette machine (api.local_without_key)")
    failures = security.FailedAuth()
    n = svc.cfg["notify"]
    if n.get("topic") and not n.get("token") and len(n["topic"]) < 20:
        log.warning("sujet ntfy de %d caractères sans jeton : n'importe qui peut le deviner et lire tes alertes ; "
                    "prends un nom long et imprévisible, ou ton propre ntfy avec un jeton", len(n["topic"]))

    master_seen: list[bool] = []   # la clé principale a-t-elle servi depuis le démarrage ?

    async def auth(request: Request):
        await _who(request)
        # `scope["path"]`, ce que lit l'aiguillage : `request.url` se construit avec l'en-tête `Host`, écrit par l'appelant,
        # et d'anciens Starlette le laissaient changer de chemin (contrôle de sécurité du 23/12/2026)
        if getattr(request.state, "assistant", False) and not request.scope["path"].startswith(assistant.PREFIX + "/"):
            # fermé par défaut : une route ajoutée demain ne s'ouvre pas à une IA par oubli (voir assistant.py)
            raise HTTPException(403, assistant.REFUSED)
        # la voiture, après la clé : rien ne dit à un inconnu combien il y en a. Celle qu'un bouton signé désigne est dans
        # son adresse signée, un en-tête ajouté n'y change rien
        want = request.query_params.get("voiture") or (
            None if request.state.principal == "signed" else request.headers.get("x-voiture"))
        car = garage.main if not want else garage.get(want)
        if car is None:
            raise HTTPException(404, "cette voiture n'est plus suivie par ce serveur")
        CAR.set(car)

    async def _who(request: Request):
        # async : dans la boucle principale, comme les routes. En fil à part (fonction simple), la vérification
        # touchait la connexion SQLite en même temps qu'elles : « bad parameter or other API misuse » quand l'iPhone
        # envoie plusieurs requêtes à la fois (10/12/2026)
        src = failures.source(request)
        got = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not got and request.method in ("GET", "HEAD"):
            # la clé dans l'adresse : seulement pour lire (photos de la voiture dans une balise <img>, premier
            # lancement de l'appli web) ; jamais pour une commande
            got = request.query_params.get("token") or ""
        # un appareil relié par QR code : sa propre clé, valable même sans clé principale (8/12/2026) ; il ne peut ni
        # relier un autre appareil ni en retirer (sinon une clé volée se fabriquerait une remplaçante)
        if got.startswith("el_"):
            row = devices.lookup(root.con, got)
            if row:
                request.state.principal = f"device:{row['id']}"
                request.state.owner = row["role"] == "owner"   # le navigateur principal relie et retire les autres
                request.state.assistant = row["role"] == devices.ASSISTANT
                return
        if token and got and hmac.compare_digest(got.encode(), token.encode()):
            request.state.principal = "master"
            if not master_seen:
                # la clé principale a servi : le serveur n'est plus vierge, l'accueil se ferme (16/12/2026)
                master_seen.append(True)
                devices.close_welcome(root.con)
            return
        # bouton de notification : signature propre à ce chemin, ces paramètres et cette méthode, à usage unique
        if token and notify.check_signed(token, request.scope["path"], list(request.query_params.multi_items()),
                                         method=request.method, con=root.con):
            request.state.principal = "signed"
            return
        if not token and not got and security.is_local_request(request, local_names, local_peers):
            request.state.principal = "local"
            return
        # une bonne clé est passée plus haut ; seuls les essais ratés comptent, et une source qui en accumule attend
        if failures.blocked(src):
            raise HTTPException(429, "trop d'essais de clé ratés : réessaie dans quelques minutes")
        if got or "sig" in request.query_params:
            failures.failed(src)
        raise HTTPException(401, "clé requise" if not got else "clé refusée")

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        try:
            response = await call_next(request)
        except Exception as e:  # noqa: BLE001  (page d'erreur : les mêmes protections que les autres, et rien de l'erreur dedans)
            log.error("%s %s : %s", request.method, request.scope["path"].split("/places/")[0], _trace(e))
            response = JSONResponse({"detail": "Erreur du serveur : réessaie, le journal du serveur dit pourquoi."}, 500)
        garage.settle()
        for k, v in security.SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        if request.scope["path"].startswith("/api/"):   # position, trajets, clés : rien de tout ça ne reste dans un cache
            response.headers.setdefault("Cache-Control", "no-store")
        if request.scope["path"].startswith(("/docs", "/redoc")):
            response.headers["Content-Security-Policy"] = security.CSP_DOCS
        return response

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    app.include_router(api_v1.router(svc, auth))  # contrat des applis : voir chargeplan/api_v1.py
    app.include_router(assistant.router(svc, auth))  # ce qu'une IA reliée lit et note, et rien d'autre

    # ---- accueil d'un serveur neuf (9/12/2026) : le premier navigateur en devient le propriétaire, sans clé à
    # recopier ; seulement tant que personne ne l'a fait, dans les minutes qui suivent le démarrage, et depuis le
    # réseau de la maison ou le tailnet (voir security.is_private_request et SECURITY.md)
    started = time.monotonic()
    welcome_s = float(a.get("welcome_minutes", security.WELCOME_MINUTES)) * 60   # 0 : pas d'accueil
    # seulement l'adresse écrite dans config.yaml : une adresse apprise du navigateur ne devient jamais un nom de
    # confiance pour l'accueil (revue automatique du 16/12/2026)
    public_host = urlsplit(str(configured_public or "")).hostname
    trusted_names = local_names | ({public_host.lower()} if public_host else set())

    def welcome_state(request: Request) -> tuple[str | None, int]:
        """(raison du refus ou None, secondes restantes)."""
        if devices.welcome_used(root.con):
            return "owner", 0
        left = int(welcome_s - (time.monotonic() - started))
        if left <= 0:
            return "late", 0
        if not security.is_private_request(request, local_peers, trusted_names):
            return "network", 0
        return None, left

    @app.get("/api/v1/welcome", tags=["v1"], response_model=api_v1.WelcomeOut,
             summary="Ce serveur est-il neuf ? (le premier navigateur peut en devenir le propriétaire)")
    async def welcome_get(request: Request):
        why, left = welcome_state(request)
        return api_v1.WelcomeOut(open=why is None, reason=why, seconds_left=left,
                                 minutes=int(welcome_s // 60))

    @app.post("/api/v1/welcome", tags=["v1"], response_model=api_v1.ClaimOut,
              summary="Devenir le propriétaire d'un serveur neuf : la clé de ce navigateur, rendue une seule fois")
    async def welcome_post(body: api_v1.WelcomeIn, request: Request):
        why, _ = welcome_state(request)
        if why:
            raise HTTPException(403, api_v1.WELCOME_REFUSED[why].format(m=int(welcome_s // 60)))
        key = devices.claim_owner(root.con, body.name)
        if not key:
            raise HTTPException(409, api_v1.WELCOME_REFUSED["owner"])
        api_v1.learn_origin(root, request, body.origin)
        name = (body.name or "Navigateur")[:60]
        log.warning("accueil : %s est maintenant le propriétaire de ce serveur", name)
        await asyncio.to_thread(notify.send, svc.cfg["notify"], "Ton serveur a un propriétaire",
                                f"{name} vient d'en prendre la main. Pas toi ? Retire-le dans Plus, Appareils.",
                                4, ["key"])
        return api_v1.ClaimOut(key=key)

    @app.post("/api/v1/pairing/claim", tags=["v1"], response_model=api_v1.ClaimOut,
              summary="Échanger un code d'appairage (QR code) contre la clé de cet appareil ; sans clé, le code suffit")
    async def pairing_claim(body: api_v1.ClaimIn):
        key = devices.claim(root.con, body.code, body.name, want=body.role)
        if not key:
            raise HTTPException(403, "code d'appairage faux, périmé ou déjà utilisé : affiche un nouveau QR code")
        log.info("appareil relié : %s", (body.name or "Appareil")[:60])
        return api_v1.ClaimOut(key=key)

    @app.middleware("http")
    async def revalidate_static(request: Request, call_next):
        # l'appli change souvent : le navigateur revalide (ETag) au lieu de garder une vieille version
        response = await call_next(request)
        if request.scope["path"].startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/")
    async def index():
        return FileResponse(STATIC / "app" / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/manifest.webmanifest")
    async def manifest():
        return FileResponse(STATIC / "app" / "manifest.webmanifest", media_type="application/manifest+json")

    # anciennes adresses (liens des notifications déjà envoyées) : vers les onglets de l'appli
    def _to(tab: str, request: Request):
        q = request.url.query
        return RedirectResponse(f"/{'?' + q if q else ''}#/{tab}", status_code=307)

    @app.get("/semaine")
    async def semaine_page(request: Request):
        return _to("trajets", request)

    @app.get("/bilan")
    async def bilan_page(request: Request):
        return _to("bilan", request)

    @app.get("/carte")
    async def carte_page(request: Request):
        return _to("bornes", request)

    @app.get("/api/home", dependencies=[Depends(auth)])
    async def home():
        return svc.home_summary()

    @app.get("/api/brief", dependencies=[Depends(auth)])
    async def brief():
        return insights.brief(svc)

    @app.get("/api/session/curve", dependencies=[Depends(auth)])
    async def session_curve():
        c = insights.charge_curve(svc)
        if c is None:
            raise HTTPException(404, "pas de charge en cours")
        return c

    @app.get("/api/favorites", dependencies=[Depends(auth)])
    async def favorites_list(lat: float | None = None, lon: float | None = None,
                             radius_km: float = Query(favorites.RADIUS_KM, gt=0, le=200)):
        return favorites.items(svc, lat, lon, radius_km)

    @app.post("/api/favorites/refresh", dependencies=[Depends(auth)])
    async def favorites_refresh(lat: float | None = None, lon: float | None = None):
        done = await favorites.refresh_if_stale_async(svc)
        return {"refreshed": done, **favorites.items(svc, lat, lon)}

    @app.post("/api/favorites", dependencies=[Depends(auth)])
    async def favorites_set(f: FavoriteIn):
        try:
            return favorites.set_rank(svc.con, f.id_station, f.rank)
        except ValueError as e:
            raise HTTPException(409 if isinstance(e, favorites.TooMany) else 404, str(e)) from e

    @app.delete("/api/favorites/{id_station}", dependencies=[Depends(auth)])
    async def favorites_del(id_station: str):
        return favorites.set_rank(svc.con, id_station, None)

    @app.get("/api/parking", dependencies=[Depends(auth)])
    async def parking():
        return svc.parking()

    @app.post("/api/parking", dependencies=[Depends(auth)])
    async def parking_set(p: ParkingIn):
        if p.end:
            try:
                datetime.fromisoformat(p.end).astimezone(timezone.utc)
            except (ValueError, OverflowError) as e:
                raise HTTPException(400, "date invalide") from e
        return svc.set_parking(p.end, p.zone, p.price_eur)

    # rappel du renouvellement (20/12/2026) : « pas payé, rappelle-moi dans X jours », pause, reprise ; paramètres
    # dans l'adresse, pour que le bouton signé de la notification puisse les porter
    @app.post("/api/parking/snooze", dependencies=[Depends(auth)])
    async def parking_snooze(days: int | None = Query(None, ge=1, le=62),
                             until: str | None = Query(None, pattern=DAY, max_length=10)):
        try:
            return svc.snooze_parking(days, until)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/parking/pause", dependencies=[Depends(auth)])
    async def parking_pause():
        return svc.pause_parking(True)

    @app.post("/api/parking/resume", dependencies=[Depends(auth)])
    async def parking_resume():
        return svc.pause_parking(False)

    @app.post("/api/parking/settings", dependencies=[Depends(auth)])
    async def parking_settings(p: ParkingSettingsIn):
        try:
            return svc.set_parking_settings(p.lead_days, p.hour, p.daily)
        except (ValueError, TypeError) as e:
            raise HTTPException(400, "réglage invalide") from e

    @app.post("/api/agenda/place", dependencies=[Depends(auth)])
    async def agenda_place(a: AgendaPlaceIn):
        try:
            return svc.set_agenda_override(a.uid, a.where, a.ignore, a.address)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/weather", dependencies=[Depends(auth)])
    async def weather():
        return svc.weather() or {}

    @app.post("/api/charges/annotate", dependencies=[Depends(auth)])
    async def charges_annotate(a: AnnotateIn):
        try:
            return svc.annotate_charge(a.start_ts, a.id_station, a.paid_eur, a.note, a.clear_station)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/api/vehicle/info", dependencies=[Depends(auth)])
    async def vehicle_info():
        return svc.vehicle_info() or {}

    @app.post("/api/vehicle/info/refresh", dependencies=[Depends(auth)])
    async def vehicle_info_refresh():
        if svc.cooldown.wait("fiche", seconds=600):
            raise HTTPException(429, "fiche déjà relue il y a moins de 10 min")
        try:
            return await svc.refresh_vehicle_details()
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"Fiche du véhicule indisponible. {explain(e)}") from e

    @app.get("/api/vehicle/image/{view}", dependencies=[Depends(auth)])
    async def vehicle_image(view: str):
        if view not in ("droite", "gauche", "avant", "dessus", "trois_quarts"):
            raise HTTPException(404, "vue inconnue")
        f = svc.cfg.data_dir / "voiture" / f"{view}.png"
        if not f.exists():
            raise HTTPException(404, "photo pas encore récupérée")
        return FileResponse(f, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/api/notifications", dependencies=[Depends(auth)])
    async def notif_list():
        on = insights.notif_prefs(svc.con)
        return [{"kind": k, "title": t, "help": h, "on": on[k]} for k, t, h in nudges.notif_kinds(svc)]

    @app.post("/api/notifications", dependencies=[Depends(auth)])
    async def notif_set(changes: dict[str, bool]):
        try:
            return insights.set_notif_prefs(svc.con, changes)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/session/milestones", dependencies=[Depends(auth)])
    async def session_milestones():
        """Les paliers (80 %, 85 %…) et, d'abord, l'heure de rappel qui a du sens (22/12/2026)."""
        sess = session.open_session(svc.con)
        if not sess:
            return {}
        sug = nudges.suggestion_view(svc, dict(sess), json.loads(sess["advice"] or "{}"))
        return {**(insights.milestones(svc) or {}), "suggestion": sug}

    @app.get("/api/prefs", dependencies=[Depends(auth)])
    async def get_prefs():
        return insights.get_prefs(svc.con)

    @app.post("/api/prefs", dependencies=[Depends(auth)])
    async def set_prefs(p: PrefsIn):
        try:
            if p.owned_since:
                _iso_or_422(p.owned_since)
            return insights.set_prefs(svc.con, p.nickname, p.paint, p.visual, p.owned_since, p.owned_km)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/vehicle/limit", dependencies=[Depends(auth)])
    async def get_limit():
        prov = svc.provider()
        if not getattr(prov, "supports_limit", False):
            raise HTTPException(400, "non disponible")
        known = db.get_meta(svc.con, "vehicle:limit")
        if known and svc.cooldown.wait("limite:lue", seconds=60):
            return {"limit": float(known)}  # relue il y a moins d'une minute : pas un appel de plus à Renault
        try:
            t = await prov.get_limit()
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, explain(e)) from e
        if t:
            db.set_meta(svc.con, "vehicle:limit", str(t))
        return {"limit": t}

    @app.post("/api/charges/import", dependencies=[Depends(auth)])
    async def charges_import():
        if svc.cooldown.wait("historique", seconds=600):
            raise HTTPException(429, "historique déjà importé il y a moins de 10 min")
        try:
            return {"imported": await svc.import_charge_history()}
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"Historique indisponible. {explain(e)}") from e

    @app.get("/api/charges/history", dependencies=[Depends(auth)])
    async def charges_history(days: int = Query(180, ge=1, le=4000)):
        return svc.charge_history(days)

    @app.get("/rappel")
    async def rappel_page():
        return FileResponse(STATIC / "rappel.html")

    # ---- rappels : plus tard, pas ce soir, rappel de débranchement --------------------
    def _iso_or_422(v: str) -> datetime:
        try:
            t = datetime.fromisoformat(v)
        except ValueError as e:
            raise HTTPException(422, "date attendue au format ISO (2026-12-16T08:10)") from e
        if not 2000 <= t.year <= 2100:
            raise HTTPException(422, "année attendue entre 2000 et 2100")
        return t

    def _when(minutes: float | None, until: str | None):
        if until:
            w = _iso_or_422(until)
            return None, (w if w.tzinfo else w.replace(tzinfo=svc.tz))
        return minutes or 60, None

    @app.get("/api/reminders", dependencies=[Depends(auth)])
    async def reminder_context(key: str):
        try:
            return nudges.context(svc, key)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/api/reminders/snooze", dependencies=[Depends(auth)])
    async def reminder_snooze(key: str, minutes: float | None = Query(None, gt=0, le=MINUTES_MAX, allow_inf_nan=False),
                              until: str | None = None):
        m, u = _when(minutes, until)
        try:
            due = nudges.snooze(svc, key, m, u)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e
        return {"at": due.astimezone(svc.tz).isoformat(timespec="minutes")}

    @app.post("/api/reminders/off", dependencies=[Depends(auth)])
    async def reminder_off(key: str):
        if not nudges.turn_off(svc, key):
            raise HTTPException(404, "ce rappel n'est plus prévu")
        return {"ok": True}

    @app.post("/api/session/remind", dependencies=[Depends(auth)])
    async def session_remind(sid: int, at: str | None = None,
                             minutes: float | None = Query(None, gt=0, le=MINUTES_MAX, allow_inf_nan=False),
                             until: str | None = None, off: bool = False, done: bool = False,
                             soc: float | None = Query(None, ge=1, le=100)):
        m, u = _when(minutes, until) if (minutes or until) else (None, None)
        try:
            return nudges.remind_unplug(svc, sid, at=at, minutes=m, until=u, off=off, soc=soc, done=done)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/bilan", dependencies=[Depends(auth)])
    async def bilan(m: str | None = Query(None, pattern=MONTH)):
        now = datetime.now(svc.tz)
        y, mo = (map(int, m.split("-")) if m else (now.year, now.month))
        return monthly.report(svc, y, mo)

    @app.get("/api/stats", dependencies=[Depends(auth)])
    async def conso():
        stats.extract_drives(svc.con, svc.profile.usable_kwh, svc.temp_fn)
        return {"totals": stats.totals(svc.con), "by_temperature": stats.by_temperature(svc.con),
                "by_road": stats.by_road(svc.con), "calibration": stats.calibration_dict(svc.apply_calibration())}

    @app.get("/api/comfort", dependencies=[Depends(auth)])
    async def comfort_list():
        now = datetime.now(svc.tz)
        return {"available": bool(getattr(svc.provider(), "supports_hvac", False) or svc.cfg["comfort"]["dry_run"]),
                "enabled": svc.cfg["comfort"]["enabled"],
                "departures": [{**d, "depart": d["depart"].isoformat(timespec="minutes")}
                               for d in comfort.departures(svc, now)],
                "actions": comfort.upcoming(svc)}

    @app.post("/api/departure", dependencies=[Depends(auth)])
    async def departure(at: str, title: Line | None = Query(None, max_length=120)):
        try:
            when = comfort.next_occurrence(svc, at) if len(at) <= 5 else _iso_or_422(at)
        except ValueError as e:
            raise HTTPException(422, "heure attendue sous la forme 08:10 ou une date ISO") from e
        if when.tzinfo is None:
            when = when.replace(tzinfo=svc.tz)
        return comfort.add_departure(svc, when, title)

    @app.delete("/api/departure/{did}", dependencies=[Depends(auth)])
    async def del_departure(did: int):
        comfort.remove_departure(svc, did)
        return {"ok": True}

    @app.post("/api/comfort/skip", dependencies=[Depends(auth)])
    async def comfort_skip(key: str):
        if not comfort.skip(svc, key):
            raise HTTPException(404, "ce lancement n'est plus prévu")
        return {"ok": True}

    @app.post("/api/comfort/start", dependencies=[Depends(auth)])
    async def comfort_start(key: str | None = None, temperature: float | None = Query(None, ge=16, le=26)):
        if svc.cooldown.wait("clim:start"):
            raise HTTPException(429, "déjà demandé à l'instant")
        try:
            return {"status": await comfort.start_now(svc, key, temperature)}
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, explain(e)) from e

    @app.post("/api/comfort/stop", dependencies=[Depends(auth)])
    async def comfort_stop():
        if svc.cooldown.wait("clim:stop"):
            raise HTTPException(429, "déjà demandé à l'instant")
        prov = svc.provider()
        if not getattr(prov, "supports_hvac", False):
            raise HTTPException(400, "non disponible")
        try:
            await prov.hvac_stop()
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, explain(e)) from e
        comfort.note_command(svc, "stop")
        return {"ok": True}

    @app.get("/api/my-tariffs", dependencies=[Depends(auth)])
    async def my_tariffs():
        """Les tarifs relevés à la main (onglet Plus, « Mes tarifs »), avec le nom de la borne."""
        import json
        rows = svc.con.execute("SELECT t.id_station, t.rule, t.updated_ts, s.name, s.address FROM my_tariff t "
                               "LEFT JOIN station s ON s.id_station=t.id_station ORDER BY s.name").fetchall()
        return [{"id_station": r["id_station"], "name": r["name"] or r["id_station"], "address": r["address"],
                 "form": json.loads(r["rule"]).get("form"), "updated_ts": r["updated_ts"]} for r in rows]

    def _known(id_station: str) -> None:
        if not svc.con.execute("SELECT 1 FROM station WHERE id_station=?", (id_station,)).fetchone():
            raise HTTPException(404, "borne inconnue")

    @app.get("/api/my-tariff/{id_station}", dependencies=[Depends(auth)])
    async def get_my_tariff(id_station: str):
        import json
        r = svc.con.execute("SELECT rule FROM my_tariff WHERE id_station=?", (id_station,)).fetchone()
        return json.loads(r["rule"]).get("form") if r else None

    @app.post("/api/my-tariff/{id_station}", dependencies=[Depends(auth)])
    async def set_my_tariff(id_station: str, t: TariffIn):
        if t.eur_kwh is None and t.eur_min is None:
            raise HTTPException(422, "indique au moins un prix au kWh ou à la minute")
        _known(id_station)
        svc.save_my_tariff(id_station, tariff_rule(t))
        return {"ok": True}

    @app.delete("/api/my-tariff/{id_station}", dependencies=[Depends(auth)])
    async def del_my_tariff(id_station: str):
        svc.con.execute("DELETE FROM my_tariff WHERE id_station=?", (id_station,))
        svc.con.commit()
        svc.reload_rules()
        return {"ok": True}

    @app.get("/api/session", dependencies=[Depends(auth)])
    async def current_session():
        return session.current(svc)

    @app.post("/api/vehicle/limit", dependencies=[Depends(auth)])
    async def set_limit(soc: float = Query(..., ge=50, le=100, allow_inf_nan=False)):
        if svc.cooldown.wait("limite"):
            raise HTTPException(429, "déjà demandé à l'instant")
        try:
            return {"limit": await svc.set_limit(soc)}
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except Exception as e:  # noqa: BLE001  (Renault en panne ou compte à reconnecter : le dire, pas une erreur 500)
            raise HTTPException(502, explain(e)) from e

    @app.get("/api/week", dependencies=[Depends(auth)])
    async def week():
        v = weekly.week_view(svc)
        a = svc.cfg["agenda"]
        v["calendar"] = {"id": a.get("calendar_id"), "dedicated": bool(a.get("dedicated")),
                         "connected": bool(a.get("ical_url"))}
        for t in v["trips"]:
            p = t.pop("plan", None)
            if p:
                t["verdict"], t["headline"], t["tight"] = p.verdict, p.headline, p.tight
        return v

    @app.post("/api/week/ask", dependencies=[Depends(auth)])
    async def week_ask():
        return {"ok": weekly.ask(svc, datetime.now(svc.tz))}

    @app.post("/api/ping", dependencies=[Depends(auth)])
    async def ping_post():
        """Bouton d'essai des notifications : prouve que le téléphone joint l'API avec un bouton signé."""
        ts = datetime.now().astimezone().isoformat(timespec="seconds")
        db.set_meta(svc.con, "notify:ping", ts)
        return {"ok": True, "ts": ts}

    @app.get("/api/ping", dependencies=[Depends(auth)])
    async def ping_get():
        return {"last": db.get_meta(svc.con, "notify:ping")}

    @app.post("/api/week/none", dependencies=[Depends(auth)])
    async def week_none(mode: str = "semaine"):
        weekly.answer_none(svc, mode=mode if mode in weekly.MODES else "semaine")
        return {"ok": True}

    @app.post("/api/week/snooze", dependencies=[Depends(auth)])
    async def week_snooze(minutes: int | None = Query(None, ge=1, le=MINUTES_MAX), until: str | None = None, mode: str = "semaine"):
        if until:
            when = _iso_or_422(until)
            when = when if when.tzinfo else when.replace(tzinfo=svc.tz)
        else:
            from datetime import timedelta
            when = datetime.now(svc.tz) + timedelta(minutes=minutes or 180)
        weekly.snooze(svc, when, mode=mode if mode in weekly.MODES else "semaine")
        return {"until": when.isoformat(timespec="minutes")}

    @app.get("/api/places", dependencies=[Depends(auth)])
    async def places():
        return [dict(r) for r in svc.con.execute("SELECT * FROM place ORDER BY name")]

    @app.post("/api/places", dependencies=[Depends(auth)])
    async def add_place(p: PlaceIn):
        svc.invalidate_trips()
        try:
            return weekly.save_place(svc, p.name, p.address, p.lat, p.lon, p.aliases)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e

    @app.delete("/api/places/{name}", dependencies=[Depends(auth)])
    async def del_place(name: str):
        svc.invalidate_trips()
        svc.con.execute("DELETE FROM place WHERE name=?", (name,))
        svc.con.commit()
        return {"ok": True}

    @app.post("/api/planned", dependencies=[Depends(auth)])
    async def add_planned(t: TripIn):
        try:
            return weekly.add_trip(svc, *t.args())
        except weekly.SameTrip as e:
            raise HTTPException(409, str(e)) from e
        except weekly.BadTrip as e:
            raise HTTPException(422, str(e)) from e
        except ValueError as e:
            raise HTTPException(404, str(e)) from e

    @app.put("/api/planned/{pid}", dependencies=[Depends(auth)])
    async def change_planned(pid: int, t: TripIn):
        try:
            r = weekly.update_trip(svc, pid, *t.args())
        except weekly.BadTrip as e:
            raise HTTPException(422, str(e)) from e
        except ValueError as e:
            raise HTTPException(404, str(e)) from e
        if r is None:
            raise HTTPException(404, "ce trajet n'existe plus")
        return r

    @app.delete("/api/planned/{pid}", dependencies=[Depends(auth)])
    async def del_planned(pid: int):
        svc.invalidate_trips()
        svc.con.execute("DELETE FROM planned_trip WHERE id=?", (pid,))
        svc.con.commit()
        return {"ok": True}

    @app.get("/api/vehicle", dependencies=[Depends(auth)])
    async def vehicle():
        soc, st = svc.soc_now()
        return {"state": asdict(st) if st else None, "profile": svc.profile.name,
                "usable_kwh": svc.profile.usable_kwh, "observed_kwh_100": svc.observed_kwh_100(),
                "reference_kwh_100": svc.profile.consumption.reference_kwh_100}

    @app.post("/api/vehicle/poll", dependencies=[Depends(auth)])
    async def poll():
        # un relevé chez Renault au plus toutes les 30 s ; entre-temps, on le dit (avant : l'ancien état, présenté
        # comme « à jour »). Un échec rend un texte qui dit quoi faire (compte à relier, Renault en panne : 16/12/2026)
        if svc.cooldown.wait("releve", seconds=30):
            raise HTTPException(429, "Relevé demandé il y a moins de 30 s : réessaie dans un instant.")
        try:
            st = await svc.poll_vehicle()
        except Exception as e:  # noqa: BLE001
            text = None
            try:
                text = svc.health().get("text")
            except Exception:  # noqa: BLE001
                pass
            log.warning("relevé demandé : %s", security.safe(e))
            raise HTTPException(502, text or f"La voiture ne répond pas : {security.safe(e)}") from e
        return asdict(st) if st else None

    @app.post("/api/vehicle/soc", dependencies=[Depends(auth)])
    async def set_soc(soc: float = Query(..., ge=0, le=100, allow_inf_nan=False)):
        return asdict(svc.set_soc(soc))

    @app.get("/api/chargers", dependencies=[Depends(auth)])
    async def chargers(bbox: str = Query(..., max_length=200), soc_from: float | None = Query(None, ge=0, le=100, allow_inf_nan=False),
                       soc_to: float = Query(80, ge=0, le=100, allow_inf_nan=False), mode: str = "auto",
                       min_kw: float = Query(0, ge=0, le=1000, allow_inf_nan=False), min_score: int = 0, free: bool = False,
                       max_eur_kwh: float | None = Query(None, gt=0, le=5)):
        try:
            min_lon, min_lat, max_lon, max_lat = box = tuple(map(float, bbox.split(",")))
        except ValueError as e:
            raise HTTPException(422, "bbox attendu : ouest,sud,est,nord") from e
        if not all(math.isfinite(x) and abs(x) <= 360 for x in box):
            raise HTTPException(422, "bbox attendu : ouest,sud,est,nord")
        if (max_lon - min_lon) * (max_lat - min_lat) > 1.5:
            return {"type": "FeatureCollection", "features": [], "too_large": True}
        if soc_from is None:
            soc_from = svc.soc_now()[0] or 20
        req = ChargeRequest(*price_window(soc_from, soc_to), datetime.now(svc.tz), mode)
        feats, now = [], datetime.now(timezone.utc)
        rows = db.stations_in_bbox(svc.con, min_lon, min_lat, max_lon, max_lat, limit=MAP_MAX, min_kw=max(min_kw, 1))
        for r in rows:
            ev = evaluate_station(svc.con, r, svc.profile, svc.rules, req)
            if not ev["compatible"] or ev["reliability"]["score"] < min_score or ev["announced_kw"] < min_kw:
                continue
            if max_eur_kwh is not None and (ev["eur_kwh"] is None or ev["eur_kwh"] > max_eur_kwh + 0.005):
                continue
            if free and not free_now(svc.con, r["id_station"], ev["mode"] == "DC", min_kw, req.start):
                continue
            ev["groups"] = favorites.groups(favorites.points(svc.con, r["id_station"], now))
            feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [r["lon"], r["lat"]]},
                          "properties": ev})
        # au-delà, la carte ne montre que les plus proches du centre : elle le dit (l'Île-de-France en compte 6 500)
        return {"type": "FeatureCollection", "features": feats, "truncated": len(rows) >= MAP_MAX}

    @app.get("/api/chargers/near", dependencies=[Depends(auth)])
    async def chargers_near(where: str | None = Query(None, max_length=200),
                            lat: float | None = Query(None, ge=-90, le=90), lon: float | None = Query(None, ge=-180, le=180),
                            radius_km: float = Query(15, gt=0, le=100), soc_from: float | None = Query(None, ge=0, le=100),
                            soc_to: float = Query(80, ge=0, le=100), mode: str = Query("auto", pattern="^(auto|ac|dc)$"),
                            min_kw: float = Query(0, ge=0, le=1000), limit: int = Query(15, ge=1, le=50),
                            free: bool = False, max_eur_kwh: float | None = Query(None, gt=0, le=5),
                            sort: str = Query("mieux", pattern="^(mieux|proche|prix)$"),
                            min_score: int = Query(0, ge=0, le=100)):
        target = (lat, lon) if lat is not None and lon is not None else (where or "voiture")
        if free:  # « libre maintenant » : sur l'état du moment, pas celui d'il y a une heure
            with contextlib.suppress(Exception):
                await favorites.refresh_if_stale_async(svc, always=True)
        else:
            await favorites.freshen(svc)
        try:
            found = svc.nearby(target, radius_km, soc_from, soc_to, mode, min_kw, limit, free=free,
                               max_eur_kwh=max_eur_kwh, sort=sort, min_score=min_score)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e
        now = datetime.now(timezone.utc)
        return [{**e, "groups": favorites.groups(favorites.points(svc.con, e["id_station"], now)),
                 "state_age_min": favorites.state_age_min(svc.con, e["id_station"], now)} for e in found]

    @app.get("/api/plan", dependencies=[Depends(auth)])
    async def plan(to: str = Query(..., max_length=200), origin: str | None = Query(None, max_length=200), depart: str | None = None,
                   soc: float | None = Query(None, ge=0, le=100, allow_inf_nan=False)):
        when = _iso_or_422(depart) if depart else None
        try:
            p = svc.plan(to, when, origin, soc)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e
        return p.to_dict()

    @app.get("/api/trips", dependencies=[Depends(auth)])
    async def trips():
        return [{**{k: v for k, v in t.items() if k != "plan"}, "plan": p.to_dict()} for t, p in svc.agenda_plans()]

    @app.post("/api/checkins", dependencies=[Depends(auth)])
    async def checkin(c: CheckinIn):
        if c.status not in ("ok", "ko", "degrade", "absent"):
            raise HTTPException(422, "status : ok | ko | degrade | absent")
        _known(c.id_station)
        svc.checkin(c.id_station, c.status, c.observed_kw, c.price_seen, c.note, id_pdc=c.id_pdc)
        return {"ok": True}

    @app.get("/api/geocode", dependencies=[Depends(auth)])
    async def geocode(q: str = Query(..., max_length=200)):
        g = svc.geocode_fn(q)
        if not g:
            raise HTTPException(404, "introuvable")
        return {"lat": g[0], "lon": g[1], "label": g[2]}

    @app.post("/api/refresh", dependencies=[Depends(auth)])
    async def refresh(kind: str = Query("dynamique", pattern="^(dynamique|statique|tarifs|all)$")):
        # le fichier national se télécharge (130 Mo pour la base complète) : pas plus souvent qu'il ne change
        heavy = kind != "dynamique"  # statique, tarifs, all : un seul compte, on ne les enchaîne pas
        if svc.root.cooldown.wait("refresh:lourd" if heavy else "refresh:dynamique", seconds=1800 if heavy else 120):
            raise HTTPException(429, "bornes déjà mises à jour à l'instant")
        kinds = ("statique", "dynamique", "tarifs") if kind == "all" else (kind,)
        return await svc.refresh_chargers_async(kinds)

    # ---- le contrat des applis (22/12/2026 : « je veux tout faire dans l'app ») : ces routes de l'appli web sont
    # promises telles quelles sous /api/v1 (docs/API.md), pour que l'iPhone n'ouvre plus le navigateur
    known = {(r.path, m) for r in app.routes for m in getattr(r, "methods", None) or ()}
    for r in [r for r in app.routes if getattr(r, "path", "").startswith(APP_ROUTES)]:
        if any(("/api/v1" + r.path[4:], m) in known for m in r.methods):
            continue   # déjà dans le contrat, sous sa propre forme (GET /api/v1/favorites)
        app.add_api_route("/api/v1" + r.path[4:], r.endpoint, methods=list(r.methods), dependencies=r.dependencies,
                          tags=["v1"], name="v1_" + r.name)
    return app
