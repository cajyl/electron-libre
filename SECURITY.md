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
- first run (welcome): while no owner exists, the first browser can become the owner without any key, but only
  within 15 minutes of startup (`api.welcome_minutes`), and only if the caller and every forwarded address
  (`X-Forwarded-For`, `X-Real-IP`, `CF-Connecting-IP`, `True-Client-IP`, `Forwarded`) are on a private network (RFC
  1918, Tailscale 100.64.0.0/10, IPv6 fc00::/7, loopback, link-local), without `Tailscale-Funnel-Request`, and from the
  app's own page (`Sec-Fetch-Site` or `Origin`), under a name nobody can buy (IP address, single-label name,
  `.local`, `.home.arpa`, `.internal`, `.ts.net`, or `api.public_url` / `api.local_names`), against DNS rebinding.
  A silent reverse proxy exposed to the Internet cannot be detected: that is why the window is short and the welcome
  works once, for good (it does not reopen if the owner is later revoked). The owner gets a notification. Turn it off
  with `api.welcome_minutes: 0`. Recovery: the main key, or `chargeplan welcome --reopen` and a restart;
- the "this machine without a key" mode is opt-in, for a development machine only: the server then listens on
  127.0.0.1 only, accepts loopback callers only, checks the `Host` header (DNS rebinding), `Sec-Fetch-Site` and
  `Origin` (cross-site requests) and refuses requests carrying proxy headers; it can never pair or revoke a device.
  Any tunnel or port forward to that port (ssh, socat, a bare reverse proxy) would make it reachable: don't use this
  mode on a machine that has one;
- devices get their own keys through one-time QR codes or links (10 minutes, single use; the link carries the code
  in the URL fragment, never sent to the server or proxies); only hashes are stored; only the owner browser or the
  main key can add or revoke devices, and the last owner cannot be revoked from the app;
- a key in the URL (`?token=`) is only accepted for reads (GET), never for commands;
- notification buttons are signed per method, path and parameters, expire after 36 hours and work once;
- failed key attempts are throttled per source (429), a valid key always passes; car commands and calls to
  Renault are spaced out (20 s to 10 min); request bodies are capped at 64 KB; downloads are capped in size;
- the data folder (database with GPS history, plate and VIN, Renault token, keys) is readable by the server only;
- the iPhone app locks behind Face ID in a window above everything (sheets and dialogs included), never sends a key
  in clear text outside Tailscale, and forgets the key when you switch to another server;
- security headers on every response (`nosniff`, `no-referrer`, `frame-ancestors 'none'`); no `/docs` by default;
- the Renault password is never stored, only the token, in a file readable by the server only;
- the Docker image installs pinned dependencies with hashes, runs as a non-root user, with no capabilities.

Électron libre est **auto-hébergé** : chacun fait tourner son serveur et en a la charge. Tout le monde peut lire le
code : rien ne repose sur son secret, seulement sur les clés et des règles simples. Il est pensé pour un réseau
privé (maison, Tailscale, WireGuard) mais doit rester sûr si quelqu'un l'expose : mêmes règles que ci-dessus.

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
- Give the main key to no device: pair them by QR code or link (`chargeplan device-key` for the car app). / Ne donne
  la clé principale à aucun appareil : relie-les par QR code ou par lien (`chargeplan device-key` pour la voiture).
