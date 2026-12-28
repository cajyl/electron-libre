# Security / Sécurité

## Reporting a vulnerability / Signaler une faille

Please **do not open a public issue**. Use GitHub's private vulnerability reporting
(*Security › Report a vulnerability* on this repository). You'll get an answer within a week; fixes are credited
unless you prefer otherwise.

Merci de **ne pas ouvrir d'issue publique**. Utilise le signalement privé de GitHub (*Security › Report a
vulnerability* sur ce dépôt). Réponse sous une semaine ; les correctifs te sont crédités si tu le souhaites.

## The model / Le modèle

Électron libre is **self-hosted**: each person runs their own server and is responsible for it. Everyone can read
the code, so nothing relies on it staying secret, only on keys and simple rules. The design assumes the server
lives on a private network (home LAN, Tailscale, WireGuard) but stays safe if someone exposes it:

- every API route requires a key, except the static web app, the one-time pairing exchange and the first-run
  welcome; without a configured key, the server creates a long random one on first start (`data/api_token`, mode
  600), kept as a fallback (`chargeplan key`);
- first run (welcome) exists **only on a blank server**: as long as no browser has claimed it, no device has ever
  been paired (even if revoked since) and the main key has never been used. As soon as one of these happens, it is
  closed for good, restarts included. While it exists, the first browser can become the owner without any key, but
  only within 15 minutes of each startup (`api.welcome_minutes`), and only if the caller and every forwarded address
  (`X-Forwarded-For`, `X-Real-IP`, `CF-Connecting-IP`, `True-Client-IP`, `Forwarded`) are on a private network (RFC
  1918, Tailscale 100.64.0.0/10, IPv6 fc00::/7, loopback, link-local), without `Tailscale-Funnel-Request`, and from the
  app's own page (`Sec-Fetch-Site` or `Origin`), under a name nobody can buy (IP address, single-label name,
  `.local`, `.home.arpa`, `.internal`, `.ts.net`, or `api.public_url` / `api.local_names`), against DNS rebinding.
  The owner gets a notification (through ntfy). Turn it off with `api.welcome_minutes: 0`;
- **behind a reverse proxy, or on a Docker that hides the callers' addresses** (Docker Desktop, rootless Docker,
  Synology), the server cannot tell the Internet from your home network: every caller looks private. Open the web app
  and claim the server **before** forwarding a port or publishing anything;
- recovery, from the server only: `chargeplan welcome --reopen` then a restart reopens the welcome (for the 15
  minutes after that start, within 24 hours at most), even with paired devices, and removes the former owner browser
  (iPhones and other devices stay paired); or use the main key. An owner browser can make a second one (*Plus › Appareils › Relier un
  navigateur*, « Navigateur principal ») so that losing one browser does not lock you out;
- the "this machine without a key" mode is opt-in, for a development machine only: the server then listens on
  127.0.0.1 only, accepts loopback callers only, checks the `Host` header (DNS rebinding), `Sec-Fetch-Site` and
  `Origin` (cross-site requests) and refuses requests carrying proxy headers; it can never pair or revoke a device.
  Any tunnel or port forward to that port (ssh, socat, a bare reverse proxy) would make it reachable: don't use this
  mode on a machine that has one;
- devices get their own keys through one-time QR codes or links (10 minutes, single use; the link carries the code
  in the URL fragment, never sent to the server or proxies); only hashes are stored; only an owner browser or the
  main key can add or revoke devices, and the last owner cannot be revoked from the app;
- an AI (MCP) runs on its user's computer and gets a key with the `assistant` role: the server refuses it (403) everywhere
  except `/api/v1/assistant/`, a view with no car command, no setting, no exact position, home address, plate or VIN. It can write three
  things (a trip, a tariff, a price paid), never silently replacing an existing one, 10 times a minute at most. Titles and
  places of received invitations are withheld (anyone can send you one, with instructions aimed at an AI), and a trip an
  AI wrote never starts the climate by itself. Pairing links for phones and for AIs are not interchangeable;
- a key in the URL (`?token=`) is only accepted for reads (GET), never for commands;
- notification buttons are signed per method, path and parameters, expire after 36 hours and work once;
- failed key attempts are throttled per source (429), a valid key always passes; car commands and calls to
  Renault are spaced out (20 s to 10 min); request bodies are capped at 64 KB; downloads are capped in size;
- the data folder (database with GPS history, plate and VIN, Renault token, keys) is readable by the server only;
- the iPhone app locks behind Face ID in a window above everything (sheets and dialogs included), never sends a key
  in clear text outside Tailscale, and forgets the key when you switch to another server;
- security headers on every response (`nosniff`, `no-referrer`, `frame-ancestors 'none'`, a Content Security Policy
  that only runs scripts from the server itself and from Leaflet's CDN); no `/docs` nor `/openapi.json` unless
  `api.docs: true`;
- calendar: a cancelled event is not a trip, and an invitation received in an everyday calendar never starts the
  climate by itself (anyone who knows your e-mail address can send one); auto mode is off until you turn it on;
- the in-car app (Android Automotive, experimental) carries its device key inside the APK: never share that APK nor
  upload it to Google Play;
- the Renault password is never stored, only the token, in a file readable by the server only;
- the Docker image installs pinned dependencies with hashes, runs as a non-root user, with no capabilities.

Électron libre est **auto-hébergé** : chacun fait tourner son serveur et en a la charge. Tout le monde peut lire le
code : rien ne repose sur son secret, seulement sur les clés et des règles simples. Il est pensé pour un réseau
privé (maison, Tailscale, WireGuard) mais doit rester sûr si quelqu'un l'expose : mêmes règles que ci-dessus. Les
trois qui comptent le plus :

- l'accueil (le premier navigateur devient propriétaire sans clé) n'existe que sur un **serveur vierge** : tant
  qu'aucun navigateur ne l'a pris, qu'aucun appareil n'a été relié (même retiré depuis) et que la clé principale n'a
  jamais servi ; seulement dans les 15 minutes qui suivent chaque démarrage, et depuis un réseau privé. Ensuite, il
  est fermé pour de bon. Secours, sur le serveur : `chargeplan welcome --reopen` puis un redémarrage le rouvre (dans
  les 15 minutes qui suivent ce démarrage, 24 h au plus) et retire l'ancien navigateur principal (les iPhone restent
  reliés). Un navigateur
  principal peut en relier un second (*Plus › Appareils › Relier un navigateur*, « Navigateur principal ») ;
- **derrière un proxy, ou sur un Docker qui masque l'adresse des appelants** (Docker Desktop, Docker sans root,
  Synology), le serveur ne distingue pas Internet du réseau de la maison : ouvre l'appli web et prends le serveur
  **avant** de rediriger un port ou de publier quoi que ce soit ;
- une IA reliée (MCP) a une clé que le serveur refuse partout, sauf dans la vue faite pour elle (`/api/v1/assistant/`) : elle
  lit et note, elle ne commande jamais la voiture. Le texte des invitations reçues ne lui est pas transmis.

Les commandes `chargeplan …` se lancent sur le serveur ; avec Docker : `docker compose exec chargeplan chargeplan …`,
dans le dossier de `docker-compose.yml` (puis `docker compose restart` quand il faut redémarrer). / The `chargeplan …`
commands run on the server; with Docker: `docker compose exec chargeplan chargeplan …`, in the folder of
`docker-compose.yml` (and `docker compose restart` when a restart is needed).

## Recommended setup / Installation conseillée

- Prefer **Tailscale** (`tailscale serve --bg 8080` gives you HTTPS on your tailnet) or WireGuard over opening a
  port. / Préfère **Tailscale** (`tailscale serve --bg 8080` te donne le HTTPS sur ton tailnet) ou WireGuard à un
  port ouvert.
- If exposed to the Internet: HTTPS reverse proxy, the generated key (or a long random one), regular updates. /
  Si exposé sur Internet : HTTPS par un proxy, la clé générée (ou une clé longue et aléatoire), mises à jour.
- Self-host ntfy with an access token, or use a long unguessable topic on ntfy.sh. / Héberge ton ntfy avec un jeton,
  ou prends un sujet long et imprévisible sur ntfy.sh.
- Open the web app right after the first start, before exposing anything: it becomes yours. / Ouvre l'appli web juste
  après le premier démarrage, avant d'exposer quoi que ce soit : elle devient la tienne.
- Give the main key to no device: pair them by QR code or link
  (`docker compose exec chargeplan chargeplan device-key "Voiture"` for the car app). / Ne donne la clé principale à
  aucun appareil : relie-les par QR code ou par lien
  (`docker compose exec chargeplan chargeplan device-key "Voiture"` pour la voiture).
- Never share an APK of the car app built with your key. / Ne partage jamais un APK de l'appli de la voiture construit
  avec ta clé.
