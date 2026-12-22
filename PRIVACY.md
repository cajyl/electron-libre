# Privacy / Confidentialité

[English](#english) · [Français](#français)

## English

**Électron libre: privacy**

Électron libre is free software that everyone hosts on their own server. Its publisher, Cape Pebble, receives no
data: no account, no location, no car data, no usage statistics. Neither the server nor the apps contain any
analytics or crash-reporting library.

- **The iPhone and Apple Watch app** shows what **your** server sends it, at the address you give it, with a key
  specific to your iPhone, kept in the iOS keychain. It keeps a copy of the latest summary on the iPhone (for the
  widgets and the watch) and writes nothing anywhere else. The watch only talks to the iPhone. The chargers map is
  Apple's (Maps), which receives the area shown. When you type an address to add a trip or a place, what you type goes
  to Apple Maps for suggestions; the one you pick is then kept on your server only. "Go there" opens Apple Maps with the position of the charger (or of the car, to walk back to it), and "See on Google
  Maps" opens Google Maps with the position of the car, only when you tap them. "Add to calendar" is
  optional. If you allow access to your calendars, the app reads their list (names and accounts), never their events, to
  put the trip straight into the one you choose; nothing about them is sent anywhere. If you refuse, it opens the event
  form of iOS, already filled in, and cannot read your calendars.
- If you allow notifications, the app gives your server the iPhone's Apple notification token, kept on your
  server.
- **Your server's web app** loads its map tiles from OpenStreetMap and the Leaflet library from cdnjs (Cloudflare),
  which see your browser's address. Its "go there" and "add to calendar" (« Ajouter au calendrier ») links open Apple Maps, Google Maps or
  Google Calendar only when you tap them.
- **Your server** keeps its data at home (an SQLite database): car readings (battery, mileage, position), charging
  sessions, trips, settings. The car maker's password is never stored: only a token is, on your server.
- **Services called by your server**, not by us: the car maker's connected service (with your credentials), the
  French national charger database and published tariffs (data.gouv.fr), address search (IGN Géoplateforme, with
  the national address database as a fallback), the weather at the car's position (Open-Meteo), routes (the public
  OSRM server) and, if you set them up, your calendar (the iCal address you provide) and ntfy (the public ntfy.sh
  server by default, or your own).
- **Apple notifications**: only if your server has an Apple key; the content goes from your server to Apple, then to
  your iPhone.
- **TestFlight**: Apple may pass on to the publisher the crash reports and feedback you choose to send, under its
  own rules.

Questions: the Discussions of the `github.com/cajyl/electron-libre` repository.

## Français

**Électron libre : confidentialité**

Électron libre est un logiciel libre que chacun héberge sur son propre serveur. L'éditeur, Cape Pebble, ne reçoit
aucune donnée : ni compte, ni position, ni données de la voiture, ni statistiques d'usage. Ni le serveur ni les
applis ne contiennent de bibliothèque de statistiques ou de rapports de plantage.

- **L'appli iPhone et Apple Watch** affiche ce que lui envoie **ton** serveur, à l'adresse que tu lui donnes, avec
  une clé propre à ton iPhone, gardée dans le trousseau d'iOS. Elle garde sur l'iPhone une copie du dernier résumé
  (pour les widgets et la montre) et n'écrit rien ailleurs. La montre ne parle qu'à l'iPhone. Sa carte des bornes est
  celle d'Apple (Plans), qui reçoit la zone affichée. Quand tu tapes une adresse pour noter un trajet ou un lieu, ce que
  tu tapes part vers Plans, qui propose des adresses ; celle que tu choisis n'est ensuite gardée que sur ton serveur. « Y aller » ouvre Plans vers la borne (ou vers la voiture, à pied), et
  « Voir sur Google Maps » ouvre Google Maps sur la position de la voiture, seulement quand tu les touches. « Ajouter au
  calendrier » est facultatif. Si tu autorises l'accès à tes calendriers, l'appli en lit la liste (noms et comptes),
  jamais les événements, pour poser le trajet directement dans celui que tu choisis ; rien n'en est envoyé nulle part. Si
  tu refuses, elle ouvre la fiche d'événement d'iOS, déjà remplie, et ne peut pas lire tes calendriers.
- Si tu acceptes les notifications, l'appli donne à ton serveur le jeton de notification d'Apple de l'iPhone, gardé
  sur ton serveur.
- **L'appli web** de ton serveur charge sa carte depuis OpenStreetMap et la bibliothèque Leaflet depuis cdnjs
  (Cloudflare), qui voient l'adresse de ton navigateur. Ses liens « Y aller » et « Ajouter au calendrier » ouvrent Plans,
  Google Maps ou Google Agenda seulement quand tu les touches.
- **Ton serveur** garde ses données chez toi (base SQLite) : relevés de la voiture (batterie, kilométrage,
  position), charges, trajets, réglages. Le mot de passe du constructeur n'est jamais stocké : seul un jeton l'est,
  sur ton serveur.
- **Services appelés par ton serveur**, pas par nous : le service connecté du constructeur de ta voiture (avec tes
  identifiants), la base nationale des bornes et les tarifs publiés (data.gouv.fr), la recherche d'adresses
  (Géoplateforme de l'IGN, et la Base Adresse Nationale en secours), la météo à la position de la voiture
  (Open-Meteo), les itinéraires (serveur public OSRM) et, si tu les branches, ton agenda (l'adresse iCal que tu
  donnes) et ntfy (le serveur public ntfy.sh par défaut, ou le tien).
- **Notifications d'Apple** : seulement si ton serveur a une clé d'Apple ; le contenu va de ton serveur à Apple,
  puis à ton iPhone.
- **TestFlight** : Apple peut transmettre à l'éditeur les rapports de plantage et les commentaires que tu choisis
  d'envoyer, selon ses propres règles.

Questions : les Discussions du dépôt `github.com/cajyl/electron-libre`.
