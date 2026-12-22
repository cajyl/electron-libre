# Électron libre

[![Tests](https://github.com/cajyl/electron-libre/actions/workflows/tests.yml/badge.svg)](https://github.com/cajyl/electron-libre/actions/workflows/tests.yml)

**Your electric car, your server, your rules.** A self-hosted companion that plans your charging instead of making
you suffer it: battery and range, trips ahead, chargers you can actually trust (with the real price for *your* car),
charging sessions, climate before you leave, monthly report. Web app, iPhone, Apple Watch and an in-car app
(experimental) included.

*[Version française](README.fr.md)*

![The iPhone app: the car while charging, chargers around it with the real price, trips ahead with the battery forecast, the monthly report](docs/public/apercu.png)

> **Beta.** It runs every day on one car, a Scénic E-Tech 87 kWh, and nowhere else yet: expect rough edges, and
> [tell us](https://github.com/cajyl/electron-libre/issues) what breaks on yours. Renault and Dacia first. Interested in
> another brand? See the [roadmap](#roadmap): let's build it together. The iPhone app is on
> [TestFlight](https://testflight.apple.com/join/ByDgMtbc).

## How it started

A Saturday night in December. 16 % battery, at family's in the countryside, 100 km from home. The national
charger database says there are fast chargers at the fast-food place down the road: they were removed months ago.
The slow charger next door starts, then delivers... 0 kW. The official app knew the battery level. Nobody knew
the rest.

So we built the rest. In 48 hours: a full server that watches the car, reads the calendar, scores every charger in
France, converts per-minute tariffs into the real price per kWh for your car, warns you the day before and tells
you when to unplug. Then a web app, an iPhone app with widgets and Live Activity, an Apple Watch app, and an
Android Automotive app for the car's own screen (experimental). Built with an AI pair programmer (Claude Code), on
purpose: it's also a showcase of what a small team can ship.

## What it does

- **Battery, range, where the car is**, read every 30 minutes (10 while charging), with the weather at the car. If
  the car is no longer being read (Renault account not linked yet, sign-in to renew about every 30 days, Renault not
  answering), the app says so, and what to do.
- **Trips ahead**: a [dedicated calendar](#calendar-optional) ("Charge Voiture") plus two gentle questions, *weekend
  mode* on Friday morning and *week mode* on Sunday evening, only when the battery is under 50 % and nothing is
  planned. Or note a trip in the app, up to a year ahead, and copy it to your calendar if you like. Energy per trip is
  corrected for cold, heat and the motorway share. You're reminded of every trip at 6 pm the day before, even when the
  battery is sufficient; when it isn't, you're warned with the fix.
- **Chargers you can trust**: the national open database (IRVE) with live status, a 0-100 reliability score with
  its reasons, opening hours, and **the price for your car** (a 6 €/hour tariff at 7.4 kW is 0.81 €/kWh, and
  that's what is shown). Your favorite chargers, live. Which pass to use where (study of public tariffs).
- **Charging sessions**: the charger is recognized, the target is set (80 % or more if a trip needs it), and you
  get the **unplug-by time** before idle fees or pricier hours kick in.
- **Climate before you leave**: "I leave at 8:10", or *auto mode*, off until you turn it on in the app, which
  prepares the car before every known departure (only when it's cold or hot enough). An invitation received in your
  everyday calendar never starts it, and a cancelled event is no longer a trip. Never launched by a single tap.
- **Find my car**: its position on Google Maps, walking directions, lights and horn (not yet tried on a real car). Charge limit from your wrist.
- **Monthly report**: what charging really cost, kWh/100 km by temperature, what went right and what to fix.
- **Apps**: web app (installable), iPhone (widgets, Live Activity, Face ID), Apple Watch (complications),
  Android Automotive (experimental: the car's screen, reads the battery from the car itself). Pair a phone by
  scanning a QR code.
- **Live, with the app closed**: polling tightens while the car is awake or driving (every 5 min, back to 30 min
  parked); a live trip activity on the lock screen, Dynamic Island, Watch and CarPlay with the one line that matters
  (arrival with how much %, advised stop, nearest reliable charger, enough to get home). With your own APNs key
  (optional, `apns` in `config.example.yaml`): battery badge on the icon, widgets and live activities pushed by the
  server. Control Center controls and Siri shortcuts too. Each one can be turned off in the app (Plus).

## How it works

```
 your car ──(Renault cloud, unofficial API)──▶ your server ◀──(API v1)── web app, iPhone, Watch, car app
                                                   │
          open data: charger database (data.gouv.fr), live status, tariffs (QualiCharge),
          weather (Open-Meteo), addresses and routes (IGN, OSRM), notifications (ntfy)
```

One small server (Python, FastAPI, SQLite) runs at home, in Docker: it's the brain. The apps only display and
send commands through its API (`docs/API.md`). There is no cloud of ours: your data stays on your server.

## Quick start

You need:

- a small always-on machine with Docker (a NAS, a mini PC, a Raspberry Pi);
- [Tailscale](https://tailscale.com) on that machine and on your phone: it gives the server an https address, which
  the iPhone app requires (it only accepts https; your own HTTPS reverse proxy works too);
- for the iPhone app, an iPhone on iOS 26: join the public beta on [TestFlight](https://testflight.apple.com/join/ByDgMtbc), or build it yourself
  with a Mac and Xcode 26 ([ios/README.md](ios/README.md)).

```bash
git clone https://github.com/cajyl/electron-libre && cd electron-libre
cp config.example.yaml config.yaml        # write your address in home.address (required)
mkdir -m 700 data                         # before Docker: otherwise it creates data as root and the server won't start
printf 'PUID=%s\nPGID=%s\n' "$(id -u)" "$(id -g)" > .env && chmod 600 .env   # the server runs as your user
docker compose up -d --build
tailscale serve --bg 8080                 # https://<your-machine>.<your-tailnet>.ts.net, for your devices only
```

Rather not build it? An image for amd64 and arm64 (Raspberry Pi, most NAS) is published with each release: in
`docker-compose.yml`, replace `build: .` with `image: ghcr.io/cajyl/electron-libre:latest`, then run
`docker compose up -d` without `--build` (later, `docker compose pull && docker compose up -d` to update).

<img src="docs/public/accueil.png" width="240" align="right" alt="First launch of the iPhone app: scan the server's QR code, or try it with sample data">

Then, in this order:

1. **Claim your server.** Open `https://<your-machine>.<your-tailnet>.ts.net` within 15 minutes of the start and
   tap **C'est mon serveur** ("it's my server"): this browser becomes the owner browser, no key to copy, like Home
   Assistant's first run. The first start downloads the national charger database (about 130 MB) in the background:
   the Bornes (chargers) tab fills up a few minutes later. Missed the 15 minutes, and nothing paired yet?
   `docker compose restart`, then reload the page. Do it before opening a port or putting a proxy in front: behind
   them, as on Docker Desktop or a Synology, the server can't tell the Internet from your home network.
2. **Link your car**: `docker compose exec chargeplan chargeplan renault-login` (your My Renault credentials, then
   the code sent by e-mail; your password is never stored). One car per server: if your account has several, the
   command asks which one. The sign-in must be renewed about every 30 days: the app tells you.
3. **Set up [notifications](#notifications)**: without them, no reminder or alert is sent.
4. **Pair your iPhone**: **Plus › Appareils › Relier un iPhone**, then point the iPhone's camera at the QR code: the
   phone gets its own key, you never type it. Another browser (a second computer, your partner's phone) gets a
   one-time link from **Relier un navigateur**; turn on « Navigateur principal » to make it a second owner browser,
   able to pair and remove devices too. No iPhone app? The web app installs on the home screen (Safari,
   Share, "Add to Home Screen"): copy the link from **Relier un navigateur**, open the home-screen app and paste it.
   Nothing to set for the address: the server remembers the one you opened the web app with. If the iPhone refuses the QR code ("address not encrypted"), write your server's https address in
   `api.public_url` in `config.yaml`, then `docker compose restart`.
5. **Check**: `docker compose exec chargeplan chargeplan doctor` checks everything and tells you what to fix.

No car yet, or just curious? Set `vehicle.provider: demo` in `config.yaml`: a sample Renault 5 that drives, plugs in
and charges on its own, nothing sent anywhere. No server yet? The iPhone app has a demo mode with sample data. No
Tailscale? Replace `127.0.0.1:8080:8080` with `8080:8080` in `docker-compose.yml` and open
`http://<machine's-address>:8080` from home: the web app works, the iPhone app doesn't (it wants https). The
interface is in French for now (English is on the roadmap).

The commands in this README run in the project folder, on the server. Without Docker, use the same command without
`docker compose exec chargeplan` (for example `chargeplan doctor`).

## Notifications

Without this, **no notification is sent**: no evening reminder, no unplug-by time, no alert when Renault wants you
to sign in again. They go through [ntfy](https://ntfy.sh), free and self-hostable.

1. Install the ntfy app on your phone (App Store, Google Play, F-Droid).
2. Pick a long, unguessable topic name: `openssl rand -hex 16`.
3. Add it to the `.env` file next to `docker-compose.yml`: `CHARGEPLAN_NTFY_TOPIC=el-<the name>`, then
   `docker compose up -d`.
4. In the ntfy app, "Subscribe to topic", paste the same name (`el-<the name>`).
5. `docker compose exec chargeplan chargeplan doctor --notif`: a test notification arrives, with a button.

Notification buttons ("Limiter à 80 %", "Pas cette fois"...) point to the server's https address, learned when you
open the web app through that address (otherwise `api.public_url`): they carry a single-use signature, never your
key.

On ntfy.sh, the content of your alerts goes through their servers, and whoever guesses the topic reads them: hence
the long name. Better: your own ntfy, closed with a token (the `ntfy` service commented out in `docker-compose.yml`,
settings in [ntfy's documentation](https://docs.ntfy.sh/config/)); in `config.yaml`, `notify.ntfy_url: http://ntfy`,
and in `.env`, `CHARGEPLAN_NTFY_TOKEN`. For the iPhone to get your ntfy's alerts instantly, set it up with
`upstream-base-url: https://ntfy.sh`: only a message ID goes through ntfy.sh, never the content.

With the iPhone app, written alerts still go through ntfy. Apple notifications, on top and optional, only carry the
icon badge (the %), widgets and live activities kept up to date with the app closed; they need a paid Apple team
and your own APNs key (`apns` block in `config.example.yaml`, [ios/README.md](ios/README.md)). The TestFlight build
gets none from your server (only a server holding the publisher's key could send them): it refreshes when you open it
and in the background.

## Calendar (optional)

A calendar dedicated to the car makes trips reliable: every event is a trip, even without a location (the place is
then guessed from the title, otherwise the app asks you).

1. In Google Calendar (or any calendar that gives an iCal address), create a calendar named "Charge Voiture".
2. In its settings, "Integrate calendar": copy the "Secret address in iCal format" into `.env`
   (`CHARGEPLAN_ICAL_URL=...`), and the "Calendar ID" into `agenda.calendar_id` in `config.yaml` (used by the web
   app's "Ajouter au calendrier" link).
3. Keep `agenda.dedicated: true` (already in the example), then `docker compose up -d`.

Your everyday calendar can be used instead, with `agenda.dedicated: false`: only events with a location count, a
cancelled event is not a trip, and a received invitation never starts the climate (anyone who knows your e-mail
address can send you one).

## Routes (OSRM, optional)

Trip distances, durations and motorway shares come from [OSRM](https://project-osrm.org). By default, its public
demo server (`router.project-osrm.org`): no guarantee, fine to start with (`doctor` flags it). For your own OSRM,
once, in the project folder (preparing the map of France needs a lot of memory and disk, not measured on our side
yet):

```bash
mkdir osrm && cd osrm
curl -LO https://download.geofabrik.de/europe/france-latest.osm.pbf
docker run --rm -t -v "$PWD:/data" ghcr.io/project-osrm/osrm-backend osrm-extract -p /opt/car.lua /data/france-latest.osm.pbf
docker run --rm -t -v "$PWD:/data" ghcr.io/project-osrm/osrm-backend osrm-partition /data/france-latest.osrm
docker run --rm -t -v "$PWD:/data" ghcr.io/project-osrm/osrm-backend osrm-customize /data/france-latest.osrm
cd ..
```

Then uncomment the `osrm` service in `docker-compose.yml`, write `services.osrm_url: http://osrm:5000` in
`config.yaml`, and `docker compose up -d`.

## Check, update, back up

- **Check**: `docker compose exec chargeplan chargeplan doctor` checks everything (car, chargers, calendar,
  notifications, backup) and tells you what to fix. `--notif` sends a test notification, `--poll` reads the car for
  real.
- **Update**: `git pull && docker compose up -d --build`; the database upgrades itself. The iPhone app updates on its own
  through TestFlight: if it says your server is older than the app, this is the command.
- **Backup**: a copy of the database every night in `data/backups/` (14 days and 8 Sundays), on the same disk: copy
  that folder elsewhere from time to time, with `config.yaml` and `.env`.
- **Restore**: `docker compose down`, then
  `gunzip -c data/backups/electron-libre-YYYY-MM-DD.sqlite.gz > data/chargeplan.sqlite`, delete
  `data/chargeplan.sqlite-wal` and `data/chargeplan.sqlite-shm`, then `docker compose up -d`.
- **Renault account**: the sign-in must be renewed about every 30 days
  (`docker compose exec chargeplan chargeplan renault-login`); the app tells you, and so does a notification.
- **Lost the owner browser** (browser data wiped): from another owner browser, pair a new one; otherwise, on the
  server, `docker compose exec chargeplan chargeplan welcome --reopen`, then `docker compose restart`, and open the
  web app within 15 minutes. The former owner browser is removed, iPhones stay paired.

## Security and privacy

- **Closed by default.** The server creates a long random key on first start and every route requires a key. The
  container only listens on the machine itself; reach it through Tailscale (or WireGuard, or an HTTPS reverse
  proxy). Opening port 8080 to your home network is one line in `docker-compose.yml`, your call.
- **First run without a key to copy**, on a blank server only (no browser or device paired, main key never used):
  the first browser to open it becomes its owner, within 15 minutes of startup, and only from a private network
  (home LAN or Tailscale; requests relayed from the Internet by a tunnel or Tailscale Funnel are refused). After that,
  the welcome is closed for good. Behind a reverse proxy, or on a Docker that hides the callers' addresses (Docker
  Desktop, Synology), the server can't tell the Internet from your LAN: open the web app before exposing anything.
- **Each device has its own key**, handed over once by a one-time QR code or link (10 minutes, single use), stored in
  the iPhone's keychain, revocable in one tap. Only owner browsers (or the server's main key) add or remove devices.
  The server only stores hashes. The iPhone app refuses to send a key in clear text, except to a Tailscale address.
- **Notification buttons** carry a signature for that one action, valid 36 hours and usable once; never the key.
  With the public ntfy.sh, pick a long unguessable topic, or better, run your own ntfy with a token.
- **Your Renault password is never stored**: it's exchanged for a token, kept in a file only the server can read.
- **Abuse limits**: failed key attempts are throttled, car commands (horn, lights, climate) are spaced by 20 s,
  request bodies are capped, dependencies are pinned with hashes in the Docker image.
- **No data goes to the publisher**: no account, no analytics, no crash reports. What goes where, service by
  service: [PRIVACY.md](PRIVACY.md).
- Found a vulnerability? See [SECURITY.md](SECURITY.md).

## Honest limits

- **Renault and Dacia only for now**, through [renault-api](https://github.com/hacf-fr/renault-api), an unofficial
  library. Profiles for the Zoe, Twingo, Mégane, Scénic, R5, R4 and Spring, every value sourced in
  [docs/PROFILS-SOURCES.md](docs/PROFILS-SOURCES.md), picked automatically from the car's model and the battery size
  measured from its charge history; the buttons follow what Renault allows for each model. Only the Scénic E-Tech
  87 kWh has been tested on a real car: **testers wanted** for the others (open an issue).
  Renault changed its private API several times in 2026: it can break any day, and using it is your choice and
  your responsibility under My Renault's terms (personal, non-commercial use). Not affiliated with Renault.
- **One car per server**: for two cars, run two servers (two folders, with another port and another
  `container_name` in the second `docker-compose.yml`).
- **The in-car app (Android Automotive) is experimental**: tried in the emulator only, never in a real car, and it
  needs a server address reachable outside Tailscale. **Lights and horn**: buttons made from renault-api's table,
  not yet tried on a car.
- **CarPlay**: no CarPlay app; iOS 26 shows the iPhone app's live activities there by itself (not yet seen in a
  car).
- **France-centric data** (national charger database, tariffs, French UI).
- **iPhone app in public beta** on [TestFlight](https://testflight.apple.com/join/ByDgMtbc), not on the App Store yet; or build it yourself with a Mac
  and Xcode 26 ([ios/README.md](ios/README.md)). Either way it needs an iPhone on iOS 26 and Tailscale (or an https
  address) between the iPhone and the server. The car app is not on Google Play yet: build it yourself
  ([android/README.md](android/README.md)).
- **No Android phone app yet**: the web app installs on Android from Chrome (*Add to home screen*), with
  notifications through the ntfy app. A native Android app is coming, and so is the car app on Google Play.

## Roadmap

- The App Store; the car app through a Google Play test track; CarPlay.
- An Android phone app, with widgets.
- **Other brands**: if you drive something else and want it supported, open an issue. I'm keen to work with you on
  it: I'll need your feedback and a few test runs on your car.
- English interface.
- Learning your usual departure times, so the car is ready without you asking.
- **Your feedback drives the next versions**: issues and ideas are welcome, every one is read.

## Credits

Built by **Augustin** ([cajyl](https://github.com/cajyl)), published by **Cape Pebble**, as part of the cajyl
lab: projects we give away to show what we can build.

Thanks to [renault-api](https://github.com/hacf-fr/renault-api), [data.gouv.fr](https://www.data.gouv.fr) (IRVE),
QualiCharge, OpenStreetMap, Open-Meteo, IGN Géoplateforme, OSRM and ntfy.

Licensed under the [MIT license](LICENSE). Renault and Scénic are trademarks of Renault; this project is not
affiliated with, endorsed or supported by Renault.
