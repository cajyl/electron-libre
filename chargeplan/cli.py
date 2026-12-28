"""Ligne de commande : `chargeplan --help`."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import logging
import os
import sqlite3
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfoNotFoundError

import yaml

from .config import load_config
from .money import eur as euros

log = logging.getLogger("chargeplan")


class _RedactQuery(logging.Filter):
    """Journal des requêtes : le chemin seul. Après le « ? » viennent des clés, des signatures, des adresses cherchées et la
    position ; le nom d'un lieu est masqué aussi (revue du 23/12/2026)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and len(record.args) >= 3 and isinstance(record.args[2], str):
            path, query = record.args[2].partition("?")[::2]
            head, place = path.partition("/api/places/")[1:]
            path = (head + "…" if place else path) + ("?…" if query else "")
            record.args = record.args[:2] + (path,) + record.args[3:]
        return True


def _svc(args):
    """Le service de la voiture demandée (`--voiture 2`), la première sinon."""
    from .garage import CAR, Garage
    from .service import Service
    try:
        garage = Garage(Service(load_config(args.config)))
    except yaml.YAMLError as e:
        raise SystemExit(f"config.yaml ne se lit pas : {' '.join(str(e).split())}") from e
    except ZoneInfoNotFoundError as e:
        raise SystemExit(f"timezone inconnu dans config.yaml : {e}") from e
    except sqlite3.DatabaseError as e:
        if "malformed" not in str(e) and "not a database" not in str(e):
            raise
        raise SystemExit("La base est abîmée. Restaure la dernière sauvegarde (data/backups), comme l'explique le README, "
                         f"section Sauvegarde et restauration. ({e})") from e
    car = garage.get(getattr(args, "voiture", None) or 1)
    if car is None:
        raise SystemExit(f"voiture {args.voiture} inconnue ; la liste : chargeplan voitures")
    CAR.set(car)
    return car


def _voitures(args) -> None:
    """Les voitures suivies ; en ajouter une du compte My Renault, d'un autre compte, ou une fictive ; en retirer une."""
    svc = _svc(args)
    g = svc.garage
    if args.retirer:
        if args.retirer == 1:
            raise SystemExit("la première voiture porte les données du serveur : elle ne se retire pas")
        print("Retirée ; ses données restent dans data/voitures/." if g.remove(args.retirer) else "Voiture inconnue.")
    elif args.ajouter == "demo":
        print(f"Voiture fictive ajoutée : n° {g.add({'provider': 'demo'}).car_id}.")
    elif args.ajouter == "compte":   # une autre voiture d'un compte déjà relié : rien à saisir
        found = asyncio.run(g.available())
        if not found:
            print("Toutes les voitures du compte My Renault sont déjà suivies.")
        else:
            for i, c in enumerate(found, 1):
                print(f"  {i}. {c['model']}, numéro de série …{c['vin_end']}")
            car = asyncio.run(g.add_from_account(found[_ask_number("Voiture à ajouter [1] : ", len(found))]["ref"]))
            print(f"Voiture n° {car.car_id} ajoutée ; le premier relevé arrive dans la minute si le serveur tourne.")
    elif args.ajouter == "autre-compte":
        car = g.add({"provider": "renault"})
        print(f"Voiture n° {car.car_id} créée. Relie son compte : chargeplan renault-login --voiture {car.car_id}")
    for cid, s in g.cars.items():
        st = s.soc_now()[1]
        print(f"{cid}. {g.name(s)}" + (f", {st.soc:g} %" if st and st.soc is not None else ", pas encore de relevé"))


def _ask_number(prompt: str, n: int) -> int:
    """Un numéro de 1 à n (Entrée : 1), redemandé tant qu'il n'est pas valable. Rend l'indice (à partir de 0)."""
    while True:
        k = input(prompt).strip() or "1"
        if k.isdigit() and 1 <= int(k) <= n:
            return int(k) - 1
        print(f"  Un numéro de 1 à {n}, s'il te plaît.")


def check_data_dir(cfg) -> None:
    """Le dossier des données doit être accessible en écriture, sinon SQLite échoue et Docker redémarre le serveur en
    boucle sans rien dire (revue d'usage du 16/12/2026 : `./data` créé par Docker au nom de root)."""
    d = cfg.base_dir / Path(cfg.raw["data_dir"]).expanduser()
    who = f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "?"
    msg = (f"Le dossier des données ({d}) n'est pas accessible en écriture pour l'utilisateur {who}. "
           f"Sur la machine : `sudo chown -R {who} data`, ou règle PUID et PGID dans `.env`.")
    try:
        d.mkdir(parents=True, exist_ok=True)
    except PermissionError:
        raise SystemExit(msg) from None
    db_file = d / "chargeplan.sqlite"
    if not os.access(d, os.W_OK | os.X_OK) or (db_file.exists() and not os.access(db_file, os.W_OK)):
        raise SystemExit(msg)


async def _first_contact(svc) -> list[str]:
    """Juste après la connexion : un relevé, l'historique des charges et la fiche de la voiture, pour savoir tout de
    suite que ça marche (sans attendre le tour suivant du serveur, jusqu'à 30 min, ni 6 h pour l'historique)."""
    from .energy import fr
    from .security import safe
    lines = []
    try:
        st = await svc.poll_vehicle()
        if st and st.soc is not None:
            lines.append(f"Premier relevé : {fr(st.soc, 0)} %"
                         + (f", {fr(st.autonomy_km, 0)} km." if st.autonomy_km is not None else "."))
        else:
            lines.append("Premier relevé : la voiture n'a pas encore donné son %, le serveur réessaiera.")
    except Exception as e:  # noqa: BLE001
        lines.append(f"Premier relevé raté ({safe(e)[:150]}) : le serveur réessaiera tout seul.")
    try:
        n = await svc.import_charge_history()
        lines.append(f"Historique des charges : {n} charge(s) importée(s).")
    except Exception as e:  # noqa: BLE001
        lines.append(f"Historique des charges indisponible pour l'instant ({safe(e)[:150]}).")
    try:
        await svc.refresh_vehicle_details()
    except Exception as e:  # noqa: BLE001
        lines.append(f"Fiche de la voiture indisponible pour l'instant ({safe(e)[:150]}).")
    return lines


def _print_station(e: dict, i: int | None = None) -> None:
    r = e["reliability"]
    head = f"{i}. " if i is not None else ""
    where = f"km {e['along_km']}" if "along_km" in e else f"{e.get('distance_km', '?')} km"
    price = (f"{euros(e['eur'])} ({euros(e['eur_kwh'], 3)}/kWh)"
             if e["eur"] is not None else "prix inconnu")
    kw = f"{e['observed_kw']} kW constatés" if e["observed_kw"] else f"{e['announced_kw']:g} kW"
    print(f"{head}{e['name']} [{e['enseigne'] or e['operator']}] {where}")
    print(f"   {e['mode']} {kw}, {e['minutes']} min de {e['soc_from']:.0f} à {e['soc_to']:.0f} %, {price}")
    print(f"   fiabilité {r['score']}/100 ({r['label']}) : {'; '.join(r['reasons'][:3])}")
    for n in e["price"]["notes"]:
        print(f"   ! {n}")


def main(argv=None):
    os.umask(0o077)  # tout ce que le serveur crée (base, clés, sauvegardes, photos) n'est lisible que par lui
    ap = argparse.ArgumentParser(prog="chargeplan", description="Anticiper la recharge de ta voiture électrique.")
    ap.add_argument("-c", "--config", default=None, help="fichier de config (défaut : config.yaml ou $CHARGEPLAN_CONFIG)")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--voiture", type=int, default=None, help="à plusieurs voitures : son numéro (`chargeplan voitures`)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("voitures", help="les voitures suivies : liste, ajouter, retirer")
    p.add_argument("--ajouter", choices=["compte", "autre-compte", "demo"],
                   help="compte : une autre voiture du compte My Renault déjà relié ; autre-compte : d'un autre compte ; "
                        "demo : une voiture fictive, pour essayer")
    p.add_argument("--retirer", type=int, metavar="N", help="ne plus suivre la voiture N (ses données restent)")

    p = sub.add_parser("renault-login", help="connexion My Renault (code par e-mail ; le mot de passe n'est pas stocké)")
    p.add_argument("--voiture", type=int, default=argparse.SUPPRESS, help="à plusieurs voitures : son numéro")
    p = sub.add_parser("doctor", help="vérifie tout pour de vrai : base, services, voiture, agenda, notifications")
    p.add_argument("--poll", action="store_true", help="interroge aussi la voiture (relevé réel)")
    p.add_argument("--notif", action="store_true", help="envoie une notification d'essai")
    p.add_argument("--push", action="store_true", help="pousse la pastille et les widgets vers les iPhone reliés")
    p.add_argument("--alarme", action="store_true", help="contrôle, sans bruit, que l'alarme du soir peut être posée sur les iPhone reliés")
    p.add_argument("--trajet", action="store_true",
                   help="ouvre un trajet en direct « Essai » sur les iPhone reliés, le met à jour, puis le ferme (2 min)")
    sub.add_parser("poll", help="relève l'état de la voiture maintenant")
    p = sub.add_parser("set-soc", help="saisie manuelle du %% de batterie")
    p.add_argument("soc", type=float)
    sub.add_parser("status", help="état de la voiture et conso mesurée")

    sub.add_parser("sources", help="affiche les URLs IRVE résolues via data.gouv.fr")
    p = sub.add_parser("import", help="importe la base IRVE (téléchargement ou fichier local)")
    p.add_argument("kind", choices=["statique", "dynamique", "tarifs", "all"])
    p.add_argument("--file", type=Path, help="fichier CSV local au lieu du téléchargement")

    p = sub.add_parser("near", help="bornes classées autour d'un lieu, pour ta voiture")
    p.add_argument("where", nargs="?", default="voiture", help="adresse, 'lat,lon', 'voiture' ou 'maison'")
    p.add_argument("--radius", type=float, default=15)
    p.add_argument("--from", dest="soc_from", type=float)
    p.add_argument("--to", dest="soc_to", type=float, default=80)
    p.add_argument("--mode", choices=["auto", "dc", "ac"], default="auto")
    p.add_argument("--min-kw", type=float, default=0)
    p.add_argument("-n", type=int, default=8)

    p = sub.add_parser("plan", help="planifie un trajet")
    p.add_argument("to")
    p.add_argument("--origin", help="adresse de départ (défaut : position de la voiture, sinon maison)")
    p.add_argument("--depart", help="date/heure de départ, ex. 2026-12-05T19:00")
    p.add_argument("--soc", type=float, help="forcer le %% de batterie au départ")
    p.add_argument("--json", action="store_true")

    sub.add_parser("trips", help="trajets à venir lus dans l'agenda, avec leur plan")
    sub.add_parser("check", help="contrôle agenda + envoi des alertes (ce que fait le service en continu)")

    p = sub.add_parser("checkin", help="retour terrain sur une station")
    p.add_argument("id_station")
    p.add_argument("status", choices=["ok", "ko", "degrade", "absent"])
    p.add_argument("--kw", type=float)
    p.add_argument("--note")

    sub.add_parser("session", help="session de charge en cours : objectif, heure limite, rappels")
    p = sub.add_parser("limit", help="règle la limite de charge de la voiture (Renault)")
    p.add_argument("soc", type=float)
    p = sub.add_parser("advise", help="conseil de charge pour une borne, sans session (simulation)")
    p.add_argument("id_station", help="identifiant IRVE de la station, ou MAISON")
    p.add_argument("--soc", type=float, required=True)
    p.add_argument("--at", help="heure de branchement, ex. 2026-12-06T22:00")
    p.add_argument("--kw", type=float, help="puissance constatée")

    p = sub.add_parser("place", help="enregistre un lieu nommé (« le chalet », « chez Camille »)")
    p.add_argument("name")
    p.add_argument("address")
    p.add_argument("--alias", action="append", default=[])
    p = sub.add_parser("trip", help="déclare un trajet hors agenda")
    p.add_argument("where", help="lieu nommé, adresse ou lat,lon")
    p.add_argument("day", help="AAAA-MM-JJ")
    p.add_argument("--slot", choices=["matin", "midi", "après-midi", "soir"], default="matin")
    p.add_argument("--aller-retour", dest="round_trip", action="store_true")
    p = sub.add_parser("week", help="question de la semaine")
    p.add_argument("action", choices=["ask", "show", "none"], nargs="?", default="show")

    p = sub.add_parser("depart", help="« je pars à 8h10 » : programme le préchauffage")
    p.add_argument("at", help="HH:MM ou date ISO")
    p.add_argument("--title")
    sub.add_parser("preheat", help="lance le chauffage / la clim maintenant")
    p = sub.add_parser("pair", help="relie un iPhone : affiche un QR code à usage unique (10 min)")
    p.add_argument("--server", help="adresse du serveur vue par l'iPhone (par défaut api.public_url)")
    p.add_argument("--ia", action="store_true", help="relie une IA (MCP) : affiche un lien pour `chargeplan mcp --relier`")
    p = sub.add_parser("mcp", help="serveur MCP : une IA de cet ordinateur lit la voiture, les trajets et les bornes")
    p.add_argument("--relier", metavar="LIEN", help="relie cet ordinateur avec le lien de Plus, Appareils, « Relier une IA »")
    p.add_argument("--nom", help="le nom montré dans Appareils (par défaut « IA sur » et le nom de cet ordinateur)")
    sub.add_parser("devices", help="les appareils reliés")
    p = sub.add_parser("device-key", help="crée la clé d'un appareil sans appareil photo (l'appli de la voiture)")
    p.add_argument("name", help="son nom, ex. « Voiture »")
    p = sub.add_parser("key", help="affiche la clé principale du serveur (à coller une fois dans l'appli web)")
    p.add_argument("--new", action="store_true", help="en crée une nouvelle (l'ancienne ne marche plus)")
    p = sub.add_parser("unpair", help="retire un appareil (sa clé ne marche plus)")
    p.add_argument("id", type=int)
    p = sub.add_parser("welcome", help="l'accueil d'un serveur neuf : où il en est ; --reopen le rouvre (secours)")
    p.add_argument("--reopen", action="store_true",
                   help="rouvre l'accueil au prochain démarrage : le premier navigateur deviendra propriétaire")
    sub.add_parser("stats", help="conso réelle par température et type de route")
    p = sub.add_parser("bilan", help="bilan mensuel")
    p.add_argument("month", nargs="?", help="AAAA-MM (défaut : mois en cours)")
    p = sub.add_parser("tarif", help="ton tarif pour une borne (prioritaire sur tout)")
    p.add_argument("id_station")
    p.add_argument("--kwh", type=float)
    p.add_argument("--min", dest="eur_min", type=float, help="prix à la minute")
    p.add_argument("--de", dest="time_from", help="minute facturée à partir de HH:MM")
    p.add_argument("--a", dest="time_to", help="jusqu'à HH:MM")
    p.add_argument("--occupation", type=float, help="frais d'occupation €/min après la charge")
    p.add_argument("--occ-de", dest="idle_from")
    p.add_argument("--occ-a", dest="idle_to")

    p = sub.add_parser("serve", help="API + carte + tâches de fond")
    p.add_argument("--no-jobs", action="store_true")

    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # les requêtes sortantes ne vont pas au journal : leurs adresses portent des secrets (adresse iCal privée)
    # et des positions (météo à la voiture) ; seules les erreurs restent
    for noisy in ("httpx", "httpcore", "aiohttp.client"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").addFilter(_RedactQuery())

    if args.cmd == "voitures":
        _voitures(args)
    elif args.cmd == "renault-login":
        svc = _svc(args)
        prov = svc.provider()
        if not hasattr(prov, "login"):
            raise SystemExit("vehicle.provider n'est pas « renault » dans la config")
        email = input("Email My Renault : ")
        pwd = getpass.getpass("Mot de passe (non stocké) : ")

        def choose(emails):
            for i, e in enumerate(emails, 1):
                print(f"  {i}. {e.obfuscated}")
            return emails[_ask_number("Adresse qui doit recevoir le code [1] : ", len(emails))].id

        def choose_car(cars):
            # une seule ici ; les autres du même compte s'ajoutent ensuite sans se reconnecter (`chargeplan voitures`)
            print("Plusieurs voitures sur ce compte My Renault (celles qu'Électron libre connaît en premier) :")
            for i, c in enumerate(cars, 1):
                vin = c.get("vin") or ""
                print(f"  {i}. {c.get('model') or c.get('model_code') or 'modèle inconnu'}, {vin[:6]}…{vin[-4:]}"
                      + (" (profil connu)" if c.get("known") else ""))
            return cars[_ask_number("Voiture à suivre [1] : ", len(cars))]

        def ask(attempt):
            if attempt == 0:
                print("My Renault envoie un code de vérification par e-mail.")
            return input("Code reçu : " if attempt == 0 else "Code refusé, réessaie : ")

        from . import profiles
        known = {m for p in profiles.catalog(svc.cfg.profiles_dir) for m in p["models"]}
        info = asyncio.run(prov.login(email, pwd, ask_code=ask, choose_email=choose, choose_vehicle=choose_car,
                                      known_models=known))
        print(f"OK : {info.get('model') or 'véhicule'} ({info.get('model_code') or '?'}), VIN {info['vin'][:6]}…, "
              "jeton enregistré. Appareil mémorisé : pas de nouveau code avant ~30 jours.")
        svc = _svc(args)
        for line in asyncio.run(_first_contact(svc)):
            print(line)
        prof = svc.profile
        if svc.cfg.auto_profile:
            print(f"Profil de la voiture : {prof.name}" + (
                " (aucun profil pour ce modèle : le générique, sa capacité se mesurera sur l'historique des charges ;"
                " ajoute le tien dans profiles/)" if prof.chosen.get("generic") else "."))
        else:
            mine = next((p for p in profiles.catalog(svc.cfg.profiles_dir) if p["id"] == prof.id), None)
            code = (info.get("model_code") or "").upper()
            if code and mine and mine["models"] and code not in mine["models"]:
                print(f"Attention : le profil réglé ({prof.name}) n'est pas celui de ce modèle ; "
                      "mets vehicle.profile: auto.")
    elif args.cmd == "doctor":
        from . import doctor
        marks = {"ok": "✔", "attention": "!", "erreur": "✘"}
        if args.alarme:
            from . import push
            print("accepté par Apple" if push.alarm_test(_svc(args), quiet=True) else "aucun iPhone n'a accepté le message")
            return 0
        if args.trajet:
            from . import push
            asyncio.run(push.trip_test(_svc(args)))
            raise SystemExit(0)
        res = doctor.run(_svc(args), poll=args.poll, send_test=args.notif, push_test=args.push)
        for state, topic, detail in res:
            print(f"{marks[state]} {topic} : {detail}")
        bad = sum(1 for r in res if r[0] == "erreur")
        print(f"\n{bad} erreur(s), {sum(1 for r in res if r[0] == 'attention')} point(s) d'attention.")
        raise SystemExit(1 if bad else 0)
    elif args.cmd == "poll":
        svc = _svc(args)
        st = asyncio.run(svc.poll_vehicle())
        print(json.dumps(asdict(st), indent=2, ensure_ascii=False) if st else "aucune donnée")
    elif args.cmd == "set-soc":
        print(asdict(_svc(args).set_soc(args.soc)))
    elif args.cmd == "status":
        svc = _svc(args)
        soc, st = svc.soc_now()
        obs = svc.observed_kwh_100()
        from .energy import fr, quand
        when = quand(datetime.fromisoformat(st.ts).astimezone(svc.tz), date=True) if st else "jamais"
        print(f"{svc.profile.name} : {fr(soc, 0) if soc is not None else '?'} % (relevé {when})")
        print(f"conso de référence {fr(svc.profile.consumption.reference_kwh_100)} kWh/100, mesurée (ramenée au temps doux, usage mixte) : "
              f"{fr(obs) if obs else 'pas encore assez de données'}")
    elif args.cmd == "sources":
        from .irve import resolve_sources
        cfg = load_config(args.config)
        print(json.dumps(resolve_sources(cfg["irve"].get("datasets")), indent=2))
    elif args.cmd == "import":
        svc = _svc(args)
        kinds = ("statique", "dynamique", "tarifs") if args.kind == "all" else (args.kind,)
        if args.file:
            from . import irve
            fn = {"statique": irve.import_static, "dynamique": irve.import_dynamic, "tarifs": irve.import_tariffs}
            print(fn[kinds[0]](svc.con, args.file))
        else:
            print(json.dumps(svc.refresh_chargers(kinds), indent=2, ensure_ascii=False, default=str))
    elif args.cmd == "near":
        svc = _svc(args)
        where = args.where
        if "," in where:
            try:
                where = tuple(map(float, where.split(",")))
            except ValueError:
                pass
        res = svc.nearby(where, args.radius, args.soc_from, args.soc_to, args.mode, args.min_kw, args.n)
        for i, e in enumerate(res, 1):
            _print_station(e, i)
        if not res:
            print("Aucune borne compatible et fiable dans ce rayon.")
    elif args.cmd == "plan":
        svc = _svc(args)
        p = svc.plan(args.to, datetime.fromisoformat(args.depart) if args.depart else None, args.origin, args.soc)
        if args.json:
            print(json.dumps(p.to_dict(), indent=2, ensure_ascii=False, default=str))
        else:
            print(p.headline)
            print(f"{p.origin} -> {p.destination} : {p.distance_km} km, {p.duration_min:.0f} min, départ {p.depart}")
            for line in p.energy.explanation + p.advice:
                print("  - " + line)
            for i, e in enumerate(p.stops or p.nearby_now, 1):
                _print_station(e, i)
    elif args.cmd == "trips":
        svc = _svc(args)
        from .energy import quand
        trips = svc.agenda_plans()
        for t, p in trips:
            print(f"{quand(datetime.fromisoformat(p.depart), date=True)} {t['title']} ({t.get('address') or t['where']}) : "
                  f"{p.headline}")
        if not trips:
            print("aucun trajet avec un lieu dans l'agenda ni dans les trajets déclarés")
    elif args.cmd == "check":
        print(_svc(args).check_agenda_and_alert() or "rien à signaler")
    elif args.cmd == "checkin":
        _svc(args).checkin(args.id_station, args.status, args.kw, None, args.note)
        print("noté")
    elif args.cmd == "session":
        from . import session as sess_mod
        cur = sess_mod.current(_svc(args))
        print(json.dumps(cur, indent=2, ensure_ascii=False, default=str) if cur else "aucune session en cours")
    elif args.cmd == "limit":
        print(f"limite réglée à {asyncio.run(_svc(args).set_limit(args.soc))} %")
    elif args.cmd == "advise":
        from .optimize import summary_fr
        from .session import _station_row, compute_advice
        from .vehicle import VehicleState
        svc = _svc(args)
        st_row = _station_row(svc, args.id_station)
        if not st_row:
            raise SystemExit("station inconnue")
        at = datetime.fromisoformat(args.at).replace(tzinfo=svc.tz) if args.at else datetime.now(svc.tz)
        adv = compute_advice(svc, st_row, VehicleState(ts=at.isoformat(), soc=args.soc), at, args.kw)
        print(*summary_fr(adv, st_row["name"]), sep="\n")
    elif args.cmd == "place":
        from . import weekly
        print(weekly.save_place(_svc(args), args.name, args.address, aliases=args.alias))
    elif args.cmd == "trip":
        from . import weekly
        print(weekly.add_trip(_svc(args), args.where, args.day, args.slot, args.round_trip))
    elif args.cmd == "week":
        from . import weekly
        svc = _svc(args)
        if args.action == "ask":
            weekly.ask(svc, datetime.now(svc.tz))
        elif args.action == "none":
            weekly.answer_none(svc)
        v = weekly.week_view(svc)
        for t in v["trips"]:
            p = t.get("plan")
            print(f"{t['depart'][:16]} {t['title']} ({t['source']}) : {p.headline if p else '?'}")
        for h in v["habits"]:
            print(f"habitude : le {h['day']}, {h['place']} ({h['times']} fois)")
    elif args.cmd == "depart":
        from . import comfort
        svc = _svc(args)
        when = comfort.next_occurrence(svc, args.at) if len(args.at) <= 5 else datetime.fromisoformat(args.at)
        if when.tzinfo is None:
            when = when.replace(tzinfo=svc.tz)
        print(comfort.add_departure(svc, when, args.title))
        for a in comfort.upcoming(svc)[:3]:
            print(f"  {a['status']} {a['due_ts']} {a['payload'].get('why', '')}")
    elif args.cmd == "pair":
        from . import devices
        svc = _svc(args)
        server = args.server or (svc.cfg["api"].get("public_url") or "").split("?")[0]
        if not server:
            print("Indique l'adresse du serveur vue par l'iPhone : chargeplan pair --server https://...")
            return
        code, expires = devices.new_pairing(svc.con, role=devices.ASSISTANT if args.ia else None)
        if args.ia:
            print(f"Sur l'ordinateur où tourne ton IA, avant {expires.astimezone():%H:%M} :\n\n"
                  f"  chargeplan mcp --relier \"{devices.assistant_url(server, code)}\"\n\n"
                  "Cette clé lit et note, elle ne commande jamais la voiture ; elle se retire dans Plus, Appareils.")
            return
        url = devices.pair_url(server, code)
        devices.qr_terminal(url)
        print(f"Vise ce code avec l'appareil photo de l'iPhone (valable jusqu'à {expires.astimezone():%H:%M}).")
    elif args.cmd == "mcp":
        try:
            from . import mcp_server
            import mcp  # noqa: F401
        except ImportError as e:
            raise SystemExit("il manque le kit MCP : pip install \"chargeplan[mcp]\"") from e
        if not args.relier:
            return mcp_server.run()
        import platform
        import shlex
        try:
            mcp_server.link(args.relier, args.nom or f"IA sur {platform.node().removesuffix('.local') or 'un ordinateur'}")
        except mcp_server.LinkError as e:
            raise SystemExit(str(e)) from e
        here = Path(sys.argv[0]).absolute()   # ce programme-ci : un autre `chargeplan` du PATH peut être sans le kit MCP
        me = str(here if here.stem == "chargeplan" and here.is_file() else Path(sys.executable).with_name("chargeplan"))
        print("Relié. Il reste à le déclarer à ton IA. Claude Code :\n\n"
              f"  claude mcp add --transport stdio --scope user electron-libre -- {shlex.quote(me)} mcp\n\n"
              "Claude sur ordinateur : Réglages, Développeur, Modifier la configuration, et y mettre :\n\n"
              + json.dumps({"mcpServers": {"electron-libre": {"command": me, "args": ["mcp"]}}}, indent=2))
    elif args.cmd == "devices":
        from . import devices
        for d in devices.listing(_svc(args).con):
            print(f"{d['id']:3d}  {d['name']}  relié le {d['created_ts'][:10]}, vu le {(d['last_seen_ts'] or '')[:16]}")
    elif args.cmd == "device-key":
        from . import devices
        key = devices.add(_svc(args).con, args.name)
        print(key)
        print("Clé affichée une seule fois : mets-la dans l'appli de cet appareil. Elle se retire avec "
              "`chargeplan unpair`.", file=sys.stderr)
    elif args.cmd == "key":
        from . import security
        cfg = _svc(args).cfg
        if args.new and cfg["api"].get("token") and not (cfg.data_dir / security.TOKEN_FILE).exists():
            raise SystemExit("ta clé vient de CHARGEPLAN_API_TOKEN ou de config.yaml : change-la là-bas")
        key = security.new_api_token(cfg) if args.new else security.ensure_api_token(cfg)
        print(key)
        print("Clé principale : ne la donne à aucun appareil (relie-les par QR code). "
              + ("Redémarre le serveur pour qu'il la prenne." if args.new else ""), file=sys.stderr)
    elif args.cmd == "welcome":
        from . import devices, security
        svc = _svc(args)
        m = svc.cfg["api"].get("welcome_minutes", security.WELCOME_MINUTES)
        if args.reopen:
            devices.reopen_welcome(svc.con)
            print(f"Accueil rouvert pour 24 h, l'ancien navigateur principal est retiré (les iPhone restent reliés) : "
                  f"redémarre le serveur, puis ouvre l'appli web dans les {m} minutes.")
        else:
            print("fermé (un navigateur, un appareil ou la clé principale a déjà servi ; --reopen pour le rouvrir)"
                  if devices.welcome_used(svc.con) else f"ouvert {m} minutes après chaque démarrage, tant que "
                  "personne ne s'est relié")
    elif args.cmd == "unpair":
        print("retiré" if _svc(args).garage.revoke_device(args.id) else "inconnu ou déjà retiré")
    elif args.cmd == "preheat":
        from . import comfort
        print(asyncio.run(comfort.start_now(_svc(args))))
    elif args.cmd == "stats":
        from . import stats
        svc = _svc(args)
        stats.extract_drives(svc.con, svc.profile.usable_kwh, svc.temp_fn)
        t = stats.totals(svc.con)
        from .energy import fr
        print(f"{t['km']} km, {fr(t['kwh_100']) if t['kwh_100'] else '?'} kWh/100 km sur {t['drives']} trajets")
        for b in stats.by_temperature(svc.con):
            if b["km"]:
                print(f"  {b['label']:>12} : {b['kwh_100'] or '?'} kWh/100 ({b['km']} km)")
        for b in stats.by_road(svc.con):
            if b["km"]:
                print(f"  {b['label']:>12} : {b['kwh_100'] or '?'} kWh/100 ({b['km']} km)")
        print(svc.apply_calibration().note)
    elif args.cmd == "bilan":
        from . import monthly
        svc = _svc(args)
        now = datetime.now(svc.tz)
        y, m = map(int, args.month.split("-")) if args.month else (now.year, now.month)
        r = monthly.report(svc, y, m)
        print(f"Bilan de {r['label']}\n" + monthly.summary_text(r))
        for b in r["bad"]:
            print("  - " + b["what"])
        for g in r["good"]:
            print("  + " + g)
    elif args.cmd == "tarif":
        from .api import TariffIn, tariff_rule
        svc = _svc(args)
        t = TariffIn(eur_kwh=args.kwh, eur_min=args.eur_min, time_from=args.time_from, time_to=args.time_to,
                     idle_eur_min=args.occupation, idle_from=args.idle_from, idle_to=args.idle_to)
        svc.save_my_tariff(args.id_station, tariff_rule(t))
        print("tarif enregistré")
    elif args.cmd == "serve":
        import uvicorn

        from .api import create_app
        from . import security
        from .service import Service
        cfg = load_config(args.config)
        check_data_dir(cfg)
        svc = Service(cfg)
        a = svc.cfg["api"]
        security.tighten_data_dir(svc.cfg.data_dir)
        host = a["host"]
        if a.get("local_without_key") and not a.get("token") and not security.is_loopback_bind(host):
            # sans clé, le serveur ne doit pas écouter le réseau : seulement cette machine
            log.warning("mode « cette machine sans clé » : écoute sur 127.0.0.1 au lieu de %s", host)
            host = "127.0.0.1"
        # connexions simultanées bornées : un client qui ouvre des centaines de connexions n'écroule pas le serveur
        uvicorn.run(create_app(svc, with_jobs=not args.no_jobs), host=host, port=int(a["port"]),
                    limit_concurrency=100, timeout_keep_alive=10, server_header=False)


if __name__ == "__main__":
    main()
