# Électron libre

**Your electric car, your server, your rules.** A self-hosted companion that plans your charging instead of making
you suffer it: battery and range, trips ahead, chargers you can actually trust (with the real price for *your* car),
charging sessions, climate before you leave, monthly report. Web app, iPhone, Apple Watch and in-car app included.

*[Version française](README.fr.md)*

![The iPhone app: the car while charging, chargers around it with the real price, trips ahead with the battery forecast, the monthly report](docs/public/apercu.png)

> Renault first (built and tested on a Scénic E-Tech 87 kWh). Interested in another brand? See the
> [roadmap](#roadmap): let's build it together.

## How it started

A Saturday night in December. 16 % battery, at family's in the countryside, 100 km from home. The national
charger database says there are fast chargers at the fast-food place down the road: they were removed months ago.
The slow charger next door starts, then delivers... 0 kW. The official app knew the battery level. Nobody knew
the rest.

So we built the rest. In 48 hours: a full server that watches the car, reads the calendar, scores every charger in
France, converts per-minute tariffs into the real price per kWh for your car, warns you the day before and tells
you when to unplug. Then a web app, an iPhone app with widgets and Live Activity, an Apple Watch app, and an
Android Automotive app that runs on the car's own screen. Built with an AI pair programmer (Claude Code), on
purpose: it's also a showcase of what a small team can ship.

## What it does

- **Battery, range, where the car is**, read every 30 minutes (10 while charging), with the weather at the car.
- **Trips ahead**: a dedicated calendar ("Charge Voiture") plus two gentle questions, *weekend mode* on Friday
  morning and *week mode* on Sunday evening, only when the battery is under 50 % and nothing is planned. Energy per
  trip is corrected for cold, heat and the motorway share; you're warned the day before, with the fix.
- **Chargers you can trust**: the national open database (IRVE) with live status, a 0-100 reliability score with
  its reasons, opening hours, and **the price for your car** (a 6 €/hour tariff at 7.4 kW is 0.81 €/kWh, and
  that's what is shown). Your favorite chargers, live. Which pass to use where (study of public tariffs).
- **Charging sessions**: the charger is recognized, the target is set (80 % or more if a trip needs it), and you
  get the **unplug-by time** before idle fees or pricier hours kick in.
- **Climate before you leave**: *auto mode* prepares the car before every known departure (only when it's cold
  or hot enough), or "I leave at 8:10". Never launched by a single tap.
- **Find my car**: lights, horn, walking directions. Charge limit from your wrist.
- **Monthly report**: what charging really cost, kWh/100 km by temperature, what went right and what to fix.
- **Apps**: web app (installable), iPhone (widgets, Live Activity, Face ID), Apple Watch (complications),
  Android Automotive (the car's screen, reads the battery from the car itself). Pair a phone by scanning a QR code.
- **Live, with the app closed**: polling tightens while the car is awake or driving (every 5 min, back to 30 min
  parked); a live trip activity on the lock screen, Dynamic Island, Watch and CarPlay with the one line that matters
  (arrival with how much %, advised stop, nearest reliable charger, enough to get home). With your own APNs key
  (optional, `apns` in `config.example.yaml`): battery badge on the icon, widgets and live activities pushed by the
  server. Control Center controls and Siri shortcuts too. Each of these can be turned off in the iPhone's settings.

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

You need a small always-on machine with Docker (a NAS, a mini PC, a Raspberry Pi) and, ideally,
[Tailscale](https://tailscale.com) on it and on your phone.

```bash
git clone https://github.com/cajyl/electron-libre && cd electron-libre
cp config.example.yaml config.yaml        # your home, your car's AC power
docker compose up -d
docker compose exec chargeplan chargeplan renault-login   # e-mail code; your password is never stored
tailscale serve --bg 8080                                 # https://<machine>.<tailnet>.ts.net, for your devices only
```

<img src="docs/public/accueil.png" width="240" align="right" alt="First launch of the iPhone app: scan the server's QR code, or try it with sample data">

Open that address within 15 minutes of starting the server: it offers to make it yours (**C'est mon serveur**), no
key to copy, like Home Assistant's first run. Then **Plus › Appareils › Relier un iPhone** and scan the QR code with
your iPhone's camera: the phone gets its own key, you never type it. Another browser (a second computer, your
partner's phone) gets a one-time link from **Relier un navigateur**. Missed the 15 minutes? Restart the container. No car yet, or just curious? Set `vehicle.provider: demo` in `config.yaml`: a sample Renault 5 that drives,
plugs in and charges on its own, nothing sent anywhere. The national charger database downloads by itself on
the first start. No server yet? The iPhone app has a demo mode with
sample data. Notifications go through [ntfy](https://ntfy.sh)
(self-hostable). The interface is in French for now (English is on the roadmap).

## Security and privacy

- **Closed by default.** The server creates a long random key on first start and every route requires a key. The
  container only listens on the machine itself; reach it through Tailscale (or WireGuard, or an HTTPS reverse
  proxy). Opening port 8080 to your home network is one line in `docker-compose.yml`, your call.
- **First run without a key to copy**: the first browser to open a new server becomes its owner, only within 15
  minutes of startup, only once, and only from a private network (home LAN or Tailscale; requests relayed from the
  Internet by a tunnel or Tailscale Funnel are refused). Set it up before exposing anything.
- **Each device has its own key**, handed over once by a one-time QR code or link (10 minutes, single use), stored in
  the iPhone's keychain, revocable in one tap. Only the owner browser (or the server's main key) adds or removes
  devices. The server only stores
  hashes. The iPhone app refuses to send a key in clear text, except to a Tailscale address.
- **Notification buttons** carry a signature for that one action, valid 36 hours and usable once; never the key.
  With the public ntfy.sh, pick a long unguessable topic, or better, run your own ntfy with a token.
- **Your Renault password is never stored**: it's exchanged for a token, kept in a file only the server can read.
- **Abuse limits**: failed key attempts are throttled, car commands (horn, lights, climate) are spaced by 20 s,
  request bodies are capped, dependencies are pinned with hashes in the Docker image.
- Found a vulnerability? See [SECURITY.md](SECURITY.md).

## Honest limits

- **Renault and Dacia only for now**, through [renault-api](https://github.com/hacf-fr/renault-api), an unofficial
  library. Profiles for the Zoe, Twingo, Mégane, Scénic, R5, R4 and Spring, every value sourced in
  [docs/PROFILS-SOURCES.md](docs/PROFILS-SOURCES.md), picked automatically from the car's model and the battery size
  measured from its charge history; the buttons follow what Renault allows for each model. Only the Scénic E-Tech
  87 kWh has been tested on a real car: **testers wanted** for the others (open an issue).
  Renault changed its private API several times in 2026: it can break any day, and using it is your choice and
  your responsibility under My Renault's terms (personal, non-commercial use). Not affiliated with Renault.
- **France-centric data** (national charger database, tariffs, French UI).
- The iPhone and car apps are not on the stores yet: build them yourself for now (`ios/README.md`,
  `android/README.md`).
- **No Android phone app yet**: the web app installs on Android from Chrome (*Add to home screen*), with
  notifications through the ntfy app. A native Android app is coming, and so is the car app on Google Play.

## Roadmap

- TestFlight, then the App Store; the car app through a Google Play test track; CarPlay.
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
