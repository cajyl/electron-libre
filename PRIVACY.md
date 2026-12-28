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
- **Your server's web app**, when you open the charger map, loads its tiles from OpenStreetMap and the Leaflet library from cdnjs (Cloudflare),
  which see your browser's address; OpenStreetMap also sees the name of your server, as its rules require. "See the
  reviews" opens Google Maps with the name and address of the charger, only when you tap it. Its "go there" and "add to calendar" (« Ajouter au calendrier ») links open Apple Maps, Google Maps or
  Google Calendar only when you tap them.
- **Your server** keeps its data at home (an SQLite database): car readings (battery, mileage, position), charging
  sessions, trips, settings. They stay as long as you keep them: nothing is erased on its own, and the README says how to
  export or erase everything. The car maker's password is never stored: only a token is, on your server.
- **Other drivers**: if someone else drives the car, tell them its position and trips are recorded. For a company car
  given to an employee, the employer is responsible, and location tracking is regulated.
- **Services called by your server**, not by us: the car maker's connected service (with your credentials), the
  French national charger database and published tariffs (data.gouv.fr), the average petrol price in France
  (data.economie.gouv.fr, nothing about you in the request), address search and the name of the town where the car is (IGN
  Géoplateforme, with the national address database as a fallback; the car's position is rounded to about 100 m), the
  weather at the car's position, rounded to about 1 km (Open-Meteo), routes (the public OSRM server) and, if you set them up, your calendar (the iCal address you provide) and ntfy (the public ntfy.sh
  server by default, or your own).
- **An AI, only if you link one** (*Plus › Appareils › Relier une IA*): what it reads goes to the provider of that AI, under
  that provider's rules: battery, trips with their titles and addresses, chargers, charges and costs, and the car's place in
  words ("at home", the name of a saved place, the town). Never your home address (it becomes "maison"), the car's exact
  position, its plate or VIN, nor the title and place of an invitation you received. Distances from the car or your home are
  given to the kilometre; the neighbourhood can still be guessed from the chargers nearby.
- **Apple notifications**: only if your server has an Apple key; the content goes from your server to Apple, then to
  your iPhone.
- **TestFlight**: Apple may pass on to the publisher the crash reports and feedback you choose to send, under its
  own rules. They only serve to fix the app; write to `electronlibre@cajyl.com` to have a message deleted.

Questions: the Discussions of the `github.com/cajyl/electron-libre` repository, or `electronlibre@cajyl.com`.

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
- **L'appli de l'écran de la voiture** (Android Automotive, expérimentale) lit dans la voiture la batterie, l'autonomie, la
  prise et, si tu l'autorises, la position, et les envoie à ton serveur seulement. « Y aller » ouvre le GPS de la voiture.
- **L'appli web** de ton serveur, quand tu ouvres la carte des bornes, la charge depuis OpenStreetMap et la bibliothèque Leaflet depuis cdnjs
  (Cloudflare), qui voient l'adresse de ton navigateur ; OpenStreetMap voit aussi le nom de ton serveur, comme ses règles
  le demandent. « Voir les avis » ouvre Google Maps avec le nom et l'adresse de la borne, seulement quand tu le touches. Ses liens « Y aller » et « Ajouter au calendrier » ouvrent Plans,
  Google Maps ou Google Agenda seulement quand tu les touches.
- **Ton serveur** garde ses données chez toi (base SQLite) : relevés de la voiture (batterie, kilométrage,
  position), charges, trajets, réglages. Elles restent tant que tu les gardes : rien ne s'efface tout seul, et le README
  dit comment tout exporter ou tout effacer. Le mot de passe du constructeur n'est jamais stocké : seul un jeton l'est,
  sur ton serveur.
- **Les autres conducteurs** : si quelqu'un d'autre conduit la voiture, dis-lui que sa position et ses trajets sont
  enregistrés. Pour une voiture de société confiée à un salarié, l'employeur est responsable, et la géolocalisation est
  encadrée.
- **Services appelés par ton serveur**, pas par nous : le service connecté du constructeur de ta voiture (avec tes
  identifiants), la base nationale des bornes et les tarifs publiés (data.gouv.fr), le prix moyen de l'essence en France
  (data.economie.gouv.fr, une demande qui ne dit rien de toi), la recherche d'adresses et le nom de la commune où est la
  voiture (Géoplateforme de l'IGN, et la Base Adresse Nationale en secours ; position arrondie à une centaine de mètres),
  la météo à la position de la voiture, arrondie à un kilomètre environ (Open-Meteo), les itinéraires (serveur public OSRM) et, si tu les branches, ton agenda (l'adresse iCal que tu
  donnes) et ntfy (le serveur public ntfy.sh par défaut, ou le tien).
- **Une IA, seulement si tu en relies une** (*Plus › Appareils › Relier une IA*) : ce qu'elle lit part chez le fournisseur de
  cette IA, selon ses propres règles : batterie, trajets avec leur titre et leur adresse, bornes, recharges et coûts, et le
  lieu de la voiture en mots (« à la maison », le nom d'un lieu enregistré, la commune). Jamais l'adresse de ta maison (elle
  devient « maison »), la position exacte de la voiture, sa plaque ni son numéro de série, ni le titre et le lieu d'une
  invitation reçue. Les distances depuis la voiture ou la maison sont données au kilomètre ; le quartier, lui, se devine
  aux bornes voisines.
- **Notifications d'Apple** : seulement si ton serveur a une clé d'Apple ; le contenu va de ton serveur à Apple,
  puis à ton iPhone.
- **TestFlight** : Apple peut transmettre à l'éditeur les rapports de plantage et les commentaires que tu choisis
  d'envoyer, selon ses propres règles. Ils ne servent qu'à corriger l'appli ; écris à `electronlibre@cajyl.com` pour faire
  effacer un message.

Questions : les Discussions du dépôt `github.com/cajyl/electron-libre`, ou `electronlibre@cajyl.com`.
