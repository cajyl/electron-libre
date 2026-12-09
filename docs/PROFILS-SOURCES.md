# Profils des Renault et Dacia électriques : valeurs et sources

Recherche du 9/12/2026 pour écrire un profil (`profiles/*.yaml`) par voiture électrique Renault ou Dacia vendue en
France et connue de la bibliothèque `renault-api`. Aucune valeur n'est inventée : chaque chiffre renvoie à la page où il
a été lu, avec la date de lecture. Quand deux sources se contredisent, les deux sont données et l'écart est signalé.

Ce que veulent dire les lignes des tableaux :

- **Code modèle** : clé de la table des points d'accès de `renault-api` (`src/renault_api/kamereon/models.py`, lu au
  commit `9111da7` du 8/12/2026), avec le commentaire qui l'accompagne dans le code.
- **Période** : dates de commande données par ev-database (Royaume-Uni, Pays-Bas, Allemagne ; pas forcément les dates
  françaises).
- **Batterie utile / brute** : capacité utilisable et capacité nominale. ev-database marque d'un astérisque ses
  valeurs estimées ; elles sont signalées « estimation ».
- **AC** : puissance maximale du chargeur embarqué et nombre de phases (déduit du tableau de recharge d'ev-database :
  puissance obtenue sur une borne monophasée 32 A, triphasée 16 A et triphasée 32 A).
- **DC** : puissance de pointe en charge rapide.
- **10 à 80 %** : d'abord une mesure publiée (essai), puis l'estimation d'ev-database (qui dit s'appuyer sur des
  essais réels quand il en a, sinon sur la fiche du constructeur), puis l'annonce du constructeur (souvent de 15 à
  80 %).
- **Courbe DC** : points `[% de batterie, kW côté borne]`, arrondis au kW, tirés des courbes publiées par Fastned
  (données par pas de 1 %, ici un point tous les 10 %, plus le début, le pic et la fin). Fastned précise que sa courbe
  vaut « batterie dans des conditions optimales (environ 30 °C) » ; ev-database reprend ces courbes (« Data made
  available by Fastned »).
- **Conso EVDB** : consommation de l'« EVDB Real Range » d'ev-database, usage mixte moyen, **côté batterie** (« Vehicle
  consumption », pertes de charge exclues), convertie de Wh/km en kWh/100 km. C'est la valeur la plus proche de
  `consumption.reference_kwh_100` (le Scénic 87 : 18,1 chez ev-database, 18,5 relevé par le conducteur).
- **Conso WLTP** : consommation homologuée (« Rated consumption », côté prise, pertes de charge comprises), de TEL à
  TEH.
- **Conso mesurée** : relevé d'Automobile Propre (Supertest) sur sa boucle mixte, quand il existe.

---

## 1. Renault Zoe phase 1 (2012 à 2019)

Toutes les Zoe phase 1 ont le chargeur « Caméléon » en courant alternatif, apparu avec la première Zoe et repris par
la Twingo électrique ([Automobile Propre, Twingo 2023][ap-tw3] (lu le 9/12/2026)). Les versions « R » (R240, R90,
R110) chargent jusqu'à 22 kW AC ; les versions « Q » (Q210, Q90) jusqu'à 43 kW AC ; aucune des fiches ev-database des
Zoe phase 1 n'indique de charge DC (fiches citées dans chaque tableau ci-dessous, lues le 9/12/2026).

### 1.1 Zoe 22 kWh R240 et R90 « Entry » (AC 22 kW)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `X101VE` (« ZOE phase 1 ») | [renault-api, models.py][rapi-X101VE] (lu le 9/12/2026) |
| Période | R240 : juin 2015 à janvier 2017 ; R90 Entry : septembre 2016 à juin 2018 | [ev-database 1050][e1050], [ev-database 1079][e1079] (lu le 9/12/2026) |
| Batterie utile | 23,3 kWh (la batterie est vendue sous le nom « 22 kWh » : écart non résolu) | [ev-database 1050][e1050] (lu le 9/12/2026) |
| Batterie brute | 25,9 kWh | [ev-database 1050][e1050] (lu le 9/12/2026) |
| AC | 22 kW, triphasé 32 A (7,4 kW en monophasé 32 A, 11 kW en triphasé 16 A) | [ev-database 1050][e1050] (lu le 9/12/2026) |
| DC | aucune | [ev-database 1050][e1050] (lu le 9/12/2026) |
| 10 à 80 % | sans objet (pas de DC) ; aucun temps mesuré en AC trouvé | |
| Courbe | aucune trouvée | |
| Conso EVDB | 16,1 kWh/100 km (R240) ; 16,6 kWh/100 km (R90 Entry) | [ev-database 1050][e1050], [ev-database 1079][e1079] (lu le 9/12/2026) |

### 1.2 Zoe 22 kWh Q210 (AC 43 kW)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `X101VE` | [renault-api, models.py][rapi-X101VE] (lu le 9/12/2026) |
| Période | mars 2013 à janvier 2017 | [ev-database 1026][e1026] (lu le 9/12/2026) |
| Batterie utile / brute | 23,3 kWh / 25,9 kWh | [ev-database 1026][e1026] (lu le 9/12/2026) |
| AC | 43 kW en courant alternatif (charge « rapide » AC) ; 22 kW sur borne triphasée 32 A | [ev-database 1026][e1026] (lu le 9/12/2026) |
| DC | aucune | [ev-database 1026][e1026] (lu le 9/12/2026) |
| 10 à 80 % (à 43 kW AC) | 31 min, 33 kW de moyenne (estimation ev-database) | [ev-database 1026][e1026] (lu le 9/12/2026) |
| Courbe | aucune trouvée | |
| Conso EVDB | 16,6 kWh/100 km | [ev-database 1026][e1026] (lu le 9/12/2026) |

### 1.3 Zoe ZE40 R90 et R110 (41 kWh, AC 22 kW)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `X101VE` | [renault-api, models.py][rapi-X101VE] (lu le 9/12/2026) |
| Période | R90 : septembre 2016 à août 2018, puis août 2018 à octobre 2019 ; R110 : mars 2018 à décembre 2019 | [ev-database 1077][e1077], [ev-database 1150][e1150], [ev-database 1128][e1128] (lu le 9/12/2026) |
| Batterie utile / brute | 41,0 kWh / 44,1 kWh, NMC622 | [ev-database 1077][e1077] (lu le 9/12/2026) |
| AC | 22 kW, triphasé 32 A | [ev-database 1077][e1077] (lu le 9/12/2026) |
| DC | aucune | [ev-database 1077][e1077] (lu le 9/12/2026) |
| 10 à 80 % | sans objet (pas de DC) | |
| Courbe | aucune trouvée | |
| Conso EVDB | 16,1 kWh/100 km (R90) ; 16,4 kWh/100 km (R110) ; R90 en mixte : 13,9 par temps doux, 19,1 par temps froid | [ev-database 1077][e1077], [ev-database 1128][e1128] (lu le 9/12/2026) |
| Conso WLTP | R90 2018-2019 : 16,8 à 18,0 kWh/100 km ; R110 : 14,4 à 17,8 kWh/100 km | [ev-database 1150][e1150], [ev-database 1128][e1128] (lu le 9/12/2026) |

### 1.4 Zoe ZE40 Q90 (41 kWh, AC 43 kW)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `X101VE` | [renault-api, models.py][rapi-X101VE] (lu le 9/12/2026) |
| Période | septembre 2016 à mars 2018, puis mars 2018 à février 2019 | [ev-database 1078][e1078], [ev-database 1131][e1131] (lu le 9/12/2026) |
| Batterie utile / brute | 41,0 kWh / 44,1 kWh, NMC622 | [ev-database 1078][e1078] (lu le 9/12/2026) |
| AC | 43 kW en courant alternatif | [ev-database 1078][e1078] (lu le 9/12/2026) |
| DC | aucune ; Fastned range la Zoe « AC Quickcharge » à 43 kW, sans courbe publiée | [ev-database 1078][e1078], [Fastned Zoe][fn-zoe] (lu le 9/12/2026) |
| 10 à 80 % (à 43 kW AC) | 55 min, 33 kW de moyenne (estimation ev-database) | [ev-database 1078][e1078] (lu le 9/12/2026) |
| Courbe | aucune trouvée | |
| Conso EVDB | 16,7 kWh/100 km | [ev-database 1078][e1078] (lu le 9/12/2026) |
| Conso WLTP | 18,0 à 19,0 kWh/100 km (version 2018-2019) | [ev-database 1131][e1131] (lu le 9/12/2026) |

## 2. Renault Zoe phase 2 (fin 2019 à 2024)

### 2.1 Zoe ZE40 R110 phase 2 (41 kWh)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `X102VE` (« ZOE phase 2 ») | [renault-api, models.py][rapi-X102VE] (lu le 9/12/2026) |
| Période | novembre 2019 à février 2022 (vente en France de cette batterie en phase 2 non vérifiée) | [ev-database 1236][e1236] (lu le 9/12/2026) |
| Batterie utile / brute | 41,0 kWh / 44,1 kWh, NMC721 | [ev-database 1236][e1236] (lu le 9/12/2026) |
| AC | 22 kW, triphasé 32 A | [ev-database 1236][e1236] (lu le 9/12/2026) |
| DC | 45 kW selon ev-database (prise CCS : en option, comme sur la ZE50, non vérifié pour cette batterie) | [ev-database 1236][e1236] (lu le 9/12/2026) |
| 10 à 80 % | 45 min, 40 kW de moyenne (estimation ev-database) ; aucun essai trouvé | [ev-database 1236][e1236] (lu le 9/12/2026) |
| Courbe | aucune propre à cette batterie | |
| Conso EVDB | 16,4 kWh/100 km | [ev-database 1236][e1236] (lu le 9/12/2026) |
| Conso WLTP | 16,9 à 19,7 kWh/100 km | [ev-database 1236][e1236] (lu le 9/12/2026) |

### 2.2 Zoe ZE50 R110 et R135 (52 kWh)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `X102VE` | [renault-api, models.py][rapi-X102VE] (lu le 9/12/2026) |
| Période | novembre 2019 à mai 2024 (R110 et R135) | [ev-database 1164][e1164], [ev-database 1205][e1205] (lu le 9/12/2026) |
| Batterie utile | 52,0 kWh | [ev-database 1164][e1164] (lu le 9/12/2026) |
| Batterie brute | 54,7 kWh (estimation ev-database) ; 55 kWh selon Automobile Propre (« valeurs strictement identiques » à celles de la R5 52 kWh : 55 brut, 52 utile) | [ev-database 1164][e1164], [Automobile Propre, R5 conso][ap-r5-conso] (lu le 9/12/2026) |
| Chimie | NMC721 | [ev-database 1164][e1164] (lu le 9/12/2026) |
| AC | 22 kW (chargeur Caméléon, de 2,3 à 22 kW), triphasé 32 A | [Renault Group, 13/09/2019][rg-zoe2019], [ev-database 1164][e1164] (lu le 9/12/2026) |
| DC | 50 kW annoncés ; 46 kW de pic retenus par ev-database ; 45,7 kW de pic sur la courbe Fastned ; prise CCS en option sur les finitions hautes | [Renault Group, 13/09/2019][rg-zoe2019], [ev-database 1164][e1164], [Fastned Zoe][fn-zoe], [Zap-Map][zap-zoe] (lu le 9/12/2026) |
| 10 à 80 % (essai) | 53 min (Zoé R135, Supertests 2022) | [Automobile Propre, Supertests 2022][ap-st2022] (lu le 9/12/2026) |
| 10 à 80 % (ev-database) | 56 min, 41 kW de moyenne | [ev-database 1164][e1164] (lu le 9/12/2026) |
| Constructeur | borne rapide 50 kW : 15 min pour 50 km, 55 min pour 250 km (brochure pro 2023, 20 °C) | [brochure Zoe pro][rpro-zoe] (lu le 9/12/2026) |
| Courbe DC (Fastned « ZOE CCS ») | [9, 43], [10, 44], [20, 45], [30, 45], [40, 46], [50, 46], [60, 41], [70, 36], [80, 28], [90, 25], [96, 24] | [Fastned Zoe][fn-zoe] (lu le 9/12/2026) |
| Conso EVDB | 16,5 kWh/100 km (R110) ; 16,8 kWh/100 km (R135) | [ev-database 1164][e1164], [ev-database 1205][e1205] (lu le 9/12/2026) |
| Conso WLTP | 16,4 à 20,0 kWh/100 km | [ev-database 1164][e1164] (lu le 9/12/2026) |

## 3. Renault Twingo

### 3.1 Twingo III électrique, dite Twingo E-Tech électrique (2020 à 2024)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `X071VE` (« TWINGO III ») | [renault-api, models.py][rapi-X071VE] (lu le 9/12/2026) |
| Période | novembre 2020 à mai 2024 | [ev-database 1270][e1270] (lu le 9/12/2026) |
| Batterie utile | 21,3 kWh | [ev-database 1270][e1270] (lu le 9/12/2026) |
| Batterie brute | 23,0 kWh (estimation ev-database) ; Fastned nomme la version « 23 kWh » | [ev-database 1270][e1270], [Fastned Twingo Electric][fn-twel] (lu le 9/12/2026) |
| AC | 22 kW, triphasé 32 A (chargeur Caméléon) ; 21,5 kW observés | [ev-database 1270][e1270], [Automobile Propre, Twingo 2023][ap-tw3] (lu le 9/12/2026) |
| DC | aucune | [ev-database 1270][e1270], [Fastned Twingo Electric][fn-twel] (lu le 9/12/2026) |
| 10 à 80 % (essai, borne AC 22 kW) | 46 min ; 10 à 100 % en 78 min | [Automobile Propre, Twingo 2023][ap-tw3] (lu le 9/12/2026) |
| Courbe AC (essai) | 21,5 kW de 10 à 55 %, puis baisse lente jusqu'à 15 kW à 80 % | [Automobile Propre, Twingo 2023][ap-tw3] (lu le 9/12/2026) |
| Conso EVDB | 15,8 kWh/100 km | [ev-database 1270][e1270] (lu le 9/12/2026) |
| Conso WLTP | 15,1 à 16,5 kWh/100 km | [ev-database 1270][e1270] (lu le 9/12/2026) |
| Conso mesurée | 22,4 kWh/100 km sur autoroute | [Automobile Propre, Twingo 2023][ap-tw3] (lu le 9/12/2026) |

### 3.2 Twingo E-Tech électrique 2026 (27,5 kWh LFP)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `TWE1VE` (« Renault Twingo E-Tech ») ; confirmé sur une « Twingo E-Tech Electric » par un utilisateur | [renault-api, models.py][rapi-TWE1VE], [renault-api, ticket 2424][i2424] (lu le 9/12/2026) |
| Période | depuis décembre 2025 | [ev-database 3392][e3392] (lu le 9/12/2026) |
| Batterie utile | 27,5 kWh, LFP, 96 cellules (96s1p), 300 V | [Automobile Propre, Twingo 2026 conso][ap-tw26-conso], [ev-database 3392][e3392] (lu le 9/12/2026) |
| Batterie brute | 29,0 kWh (estimation ev-database) | [ev-database 3392][e3392] (lu le 9/12/2026) |
| AC | 6,6 kW monophasé de série ; 11 kW triphasé en option (avec la charge DC, 500 € selon Automobile Propre) | [ev-database 3392][e3392], [Automobile Propre, Twingo 2026 recharge][ap-tw26-rech] (lu le 9/12/2026) |
| DC | 50 kW annoncés, en option ; 54 kW mesurés | [ev-database 3392][e3392], [Automobile Propre, Twingo 2026 recharge][ap-tw26-rech] (lu le 9/12/2026) |
| 10 à 80 % (essai) | 29 min à la première charge (41 kW de moyenne) ; à la charge suivante, batterie chaude après autoroute : 55 min de 15 à 80 % | [Automobile Propre, Twingo 2026 recharge][ap-tw26-rech] (lu le 9/12/2026) |
| 10 à 80 % (ev-database) | 30 min, 40 kW de moyenne ; annonce Renault : 10 à 80 % en 30 min | [ev-database 3392][e3392] (lu le 9/12/2026) |
| Courbe DC (Fastned) | [3, 52], [10, 53], [20, 54], [30, 53], [40, 47], [50, 42], [60, 37], [70, 31], [80, 25], [90, 17], [95, 14] | [Fastned Twingo E-Tech][fn-twe] (lu le 9/12/2026) |
| Courbe DC (essai) | 54 kW tenus jusqu'à 35 %, puis pente linéaire ; 24 kW à 80 % | [Automobile Propre, Twingo 2026 recharge][ap-tw26-rech] (lu le 9/12/2026) |
| Conso EVDB | 14,9 kWh/100 km | [ev-database 3392][e3392] (lu le 9/12/2026) |
| Conso WLTP | 12,2 à 13,6 kWh/100 km (Automobile Propre : 12,6) | [ev-database 3392][e3392], [Automobile Propre, Twingo 2026 conso][ap-tw26-conso] (lu le 9/12/2026) |
| Conso mesurée | 13,5 kWh/100 km en mixte (le texte du même article dit 13,6 à 15 °C) ; 19,5 kWh/100 km en longue distance | [Automobile Propre, Twingo 2026 conso][ap-tw26-conso], [Automobile Propre, Twingo 2026 recharge][ap-tw26-rech] (lu le 9/12/2026) |
| Bidirectionnel | V2L, V2H et V2G en AC selon ev-database | [ev-database 3392][e3392] (lu le 9/12/2026) |

## 4. Renault Mégane E-Tech électrique

### 4.1 Mégane EV40 « Standard Charge » (130 ch, sans DC)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `XCB1VE` (« MEGANE E-TECH ») | [renault-api, models.py][rapi-XCB1VE] (lu le 9/12/2026) |
| Batterie utile / brute | 40 kWh / 43,3 kWh | [L'argus, essai EV40, 29/07/2022][la-megev40], [ev-database 1536][e1536] (lu le 9/12/2026) |
| AC | 7,4 kW (« plafonne à 7,4 kW ») ; L'argus écrivait « 7 kW » en 2021 | [L'argus, essai EV40][la-megev40], [L'argus, 11/11/2021][la-meg85] (lu le 9/12/2026) |
| DC | aucune (« ne peut tout simplement pas s'abreuver sur les bornes rapides ») | [L'argus, essai EV40][la-megev40] (lu le 9/12/2026) |
| Conso EVDB | 15,1 kWh/100 km (valeur de l'EV40, fiche Boost Charge) | [ev-database 1536][e1536] (lu le 9/12/2026) |

### 4.2 Mégane EV40 « Boost Charge » (130 ch)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `XCB1VE` | [renault-api, models.py][rapi-XCB1VE] (lu le 9/12/2026) |
| Période | avril 2022 à mars 2025 ; commandes ouvertes en France le 1/06/2022 | [ev-database 1536][e1536], [L'argus, 11/11/2021, mis à jour le 7/06/2022][la-meg85] (lu le 9/12/2026) |
| Batterie utile / brute | 40,0 kWh / 43,3 kWh, NMC | [ev-database 1536][e1536] (lu le 9/12/2026) |
| AC | 22 kW, triphasé | [ev-database 1536][e1536], [L'argus, essai EV40][la-megev40] (lu le 9/12/2026) |
| DC | 85 kW | [ev-database 1536][e1536], [L'argus, 11/11/2021][la-meg85] (lu le 9/12/2026) |
| 10 à 80 % (ev-database) | 36 min, 49 kW de moyenne ; annonce Renault : 15 à 80 % en 35 min | [ev-database 1536][e1536] (lu le 9/12/2026) |
| Autre annonce | 20 à 80 % en 30 min | [L'argus, essai EV40][la-megev40] (lu le 9/12/2026) |
| Courbe DC (Fastned « V40 ») | [11, 85], [20, 79], [30, 68], [40, 58], [50, 49], [60, 38], [70, 34], [80, 30], [90, 24], [93, 18] | [Fastned Mégane V40][fn-meg40] (lu le 9/12/2026) |
| Conso EVDB | 15,1 kWh/100 km | [ev-database 1536][e1536] (lu le 9/12/2026) |
| Conso WLTP | 14,7 à 16,3 kWh/100 km | [ev-database 1536][e1536] (lu le 9/12/2026) |

### 4.3 Mégane EV60 130 ch et 220 ch (2022 à 2024)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `XCB1VE` | [renault-api, models.py][rapi-XCB1VE] (lu le 9/12/2026) |
| Période | 220 ch : avril 2022 à avril 2025 ; 130 ch : avril 2022 à mai 2024 | [ev-database 1521][e1521], [ev-database 1588][e1588] (lu le 9/12/2026) |
| Batterie utile / brute | 60,0 kWh / 65,0 kWh, NMC | [ev-database 1521][e1521] (lu le 9/12/2026) |
| AC | 7,4 kW monophasé de série ; 22 kW triphasé en option | [ev-database 1521][e1521] (lu le 9/12/2026) |
| DC | 130 kW annoncés (129 kW retenus par ev-database) ; 128 kW mesurés | [ev-database 1521][e1521], [Automobile Propre, Mégane recharge][ap-meg-rech] (lu le 9/12/2026) |
| 10 à 80 % (essai) | 37 min (à peine une minute de moins avec le préchauffage) | [Automobile Propre, Mégane recharge][ap-meg-rech], [Automobile Propre, Supertests 2022][ap-st2022] (lu le 9/12/2026) |
| 10 à 80 % (ev-database) | 33 min, 80 kW de moyenne ; annonce Renault : 15 à 80 % en 32 min | [ev-database 1521][e1521] (lu le 9/12/2026) |
| Courbe DC (Fastned « V60 ») | [2, 124], [10, 129], [14, 131], [20, 127], [30, 107], [40, 89], [50, 74], [60, 66], [70, 59], [80, 52], [90, 36], [95, 24] | [Fastned Mégane V60][fn-meg60] (lu le 9/12/2026) |
| Courbe DC (essai) | pic à 128 kW, chute à 106 kW, léger plateau, puis baisse presque linéaire | [Automobile Propre, Mégane recharge][ap-meg-rech] (lu le 9/12/2026) |
| Conso EVDB | 15,4 kWh/100 km (130 et 220 ch) | [ev-database 1521][e1521], [ev-database 1588][e1588] (lu le 9/12/2026) |
| Conso WLTP | 15,2 à 17,0 kWh/100 km (220 ch) ; 15,4 à 16,2 kWh/100 km (130 ch) | [ev-database 1521][e1521], [ev-database 1588][e1588] (lu le 9/12/2026) |
| Conso mesurée | 16,4 kWh/100 km en ville, 16,9 kWh/100 km sur route ; 23,8 à 130 km/h, 19,6 à 110 km/h | [Automobile Propre, Mégane conso][ap-meg-conso] (lu le 9/12/2026) |

### 4.4 Mégane EV60, chargeur 11 kW de série (depuis mai 2024)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `XCB1VE` probable (même voiture), non vérifié | |
| Période | 130 ch : mai 2024 à janvier 2026 ; 220 ch : mai 2024 à octobre 2026 | [ev-database 3131][e3131], [ev-database 3132][e3132] (lu le 9/12/2026) |
| Batterie utile / brute | 60,0 kWh / 65,0 kWh | [ev-database 3131][e3131] (lu le 9/12/2026) |
| AC | 11 kW triphasé de série ; 22 kW en option | [ev-database 3131][e3131] (lu le 9/12/2026) |
| DC | 130 kW (129 retenus) | [ev-database 3131][e3131] (lu le 9/12/2026) |
| 10 à 80 % (ev-database) | 33 min, 80 kW de moyenne | [ev-database 3131][e3131] (lu le 9/12/2026) |
| Courbe DC | celle de la Mégane V60 (Fastned « 60 kWh (2023+) ») | [Fastned Mégane V60][fn-meg60] (lu le 9/12/2026) |
| Conso EVDB | 15,4 kWh/100 km | [ev-database 3131][e3131] (lu le 9/12/2026) |
| Conso WLTP | 14,7 à 15,0 kWh/100 km (130 ch) ; 15,0 à 15,4 kWh/100 km (220 ch) | [ev-database 3131][e3131], [ev-database 3132][e3132] (lu le 9/12/2026) |
| Bidirectionnel | V2L, V2H et V2G en AC | [ev-database 3131][e3131] (lu le 9/12/2026) |

### 4.5 Mégane E-Tech 67 kWh LFP (millésime 2027 chez ev-database)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | inconnu | |
| Période | depuis septembre 2026 | [ev-database 3783][e3783] (lu le 9/12/2026) |
| Batterie utile / brute | 67,0 kWh LFP / 68,5 kWh (estimation) | [ev-database 3783][e3783] (lu le 9/12/2026) |
| AC | 11 kW triphasé de série ; 22 kW en option | [ev-database 3783][e3783] (lu le 9/12/2026) |
| DC | 165 kW | [ev-database 3783][e3783] (lu le 9/12/2026) |
| 10 à 80 % (ev-database) | 27 min, 110 kW de moyenne ; annonce Renault : 15 à 80 % en 24 min | [ev-database 3783][e3783] (lu le 9/12/2026) |
| Courbe | aucune trouvée | |
| Conso EVDB | 16,0 kWh/100 km | [ev-database 3783][e3783] (lu le 9/12/2026) |
| Conso WLTP | 15,7 à 16,5 kWh/100 km | [ev-database 3783][e3783] (lu le 9/12/2026) |

## 5. Renault Scénic E-Tech électrique

### 5.1 Scénic 60 kWh (170 ch)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `XCB1SE` (« SCENIC E-TECH ») | [renault-api, models.py][rapi-XCB1SE] (lu le 9/12/2026) |
| Période | décembre 2023 à juin 2025, puis juin 2025 à septembre 2026 | [ev-database 2068][e2068], [ev-database 3218][e3218] (lu le 9/12/2026) |
| Batterie utile / brute | 60,0 kWh / 65,0 kWh, NMC | [ev-database 2068][e2068] (lu le 9/12/2026) |
| AC | jusqu'en juin 2025 : 7,4 kW monophasé de série, 22 kW en option ; depuis juin 2025 : 11 kW triphasé de série, 22 kW en option | [ev-database 2068][e2068], [ev-database 3218][e3218] (lu le 9/12/2026) |
| DC | 130 kW (129 retenus) | [ev-database 2068][e2068] (lu le 9/12/2026) |
| 10 à 80 % (ev-database) | 33 min, 80 kW de moyenne ; annonce Renault : 15 à 80 % en 32 min ; aucun essai trouvé | [ev-database 2068][e2068] (lu le 9/12/2026) |
| Courbe DC (Fastned « EV60 ») | identique point par point à celle de la Mégane V60 (probablement recopiée) : [2, 124], [10, 129], [14, 131], [20, 127], [30, 107], [40, 89], [50, 74], [60, 66], [70, 59], [80, 52], [90, 36], [95, 24] | [Fastned Scénic EV60][fn-sce60] (lu le 9/12/2026) |
| Conso EVDB | 17,6 kWh/100 km | [ev-database 2068][e2068] (lu le 9/12/2026) |
| Conso WLTP | 16,3 à 17,0 kWh/100 km | [ev-database 2068][e2068] (lu le 9/12/2026) |
| Bidirectionnel | V2L, V2H et V2G en AC sur la version de juin 2025 | [ev-database 3218][e3218] (lu le 9/12/2026) |

### 5.2 Scénic 87 kWh (220 ch), pour contrôle du profil existant

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `XCB1SE` | [renault-api, models.py][rapi-XCB1SE] (lu le 9/12/2026) |
| Batterie utile / brute | 87,0 kWh / 92,0 kWh (estimation) | [ev-database 2069][e2069] (lu le 9/12/2026) |
| AC | jusqu'en juin 2025 : 7,4 kW monophasé de série, 22 kW en option ; depuis juin 2025 : 11 kW de série, 22 kW en option | [ev-database 2069][e2069], [ev-database 3219][e3219] (lu le 9/12/2026) |
| DC | 150 kW ; pic Fastned 148,7 kW à 15 % | [ev-database 2069][e2069], [Fastned Scénic EV87][fn-sce87] (lu le 9/12/2026) |
| 10 à 80 % (ev-database) | 40 min, 95 kW de moyenne ; annonce Renault : 15 à 80 % en 37 min | [ev-database 2069][e2069] (lu le 9/12/2026) |
| Courbe DC (Fastned « EV87 ») | [7, 145], [10, 145], [15, 149], [20, 130], [30, 131], [40, 122], [50, 94], [60, 96], [70, 88], [80, 57], [85, 46] | [Fastned Scénic EV87][fn-sce87] (lu le 9/12/2026) |
| Conso EVDB | 18,1 kWh/100 km | [ev-database 2069][e2069] (lu le 9/12/2026) |
| Conso WLTP | 16,8 à 18,1 kWh/100 km | [ev-database 2069][e2069] (lu le 9/12/2026) |

Contrôle avec `profiles/renault_scenic_etech_87.yaml` : utile 87, DC 150, 56 kW à 80 % (Fastned : 57) concordent ;
écart à 70 % (profil : 70 kW, Fastned : 88 kW) et entre 50 et 60 % (profil : palier vers 88 à 95 kW, Fastned : 94 à
96 kW, donc proches).

### 5.3 Scénic millésime 2027 chez ev-database (67 kWh LFP et 89 kWh)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | inconnu | |
| Période | depuis septembre 2026 (les deux) | [ev-database 3786][e3786], [ev-database 3787][e3787] (lu le 9/12/2026) |
| Batterie utile | 67,0 kWh LFP (brute 68,5, estimation) ; 89,0 kWh NMC (brute 93,5, estimation) | [ev-database 3786][e3786], [ev-database 3787][e3787] (lu le 9/12/2026) |
| AC | 11 kW triphasé de série, 22 kW en option (les deux) | [ev-database 3786][e3786], [ev-database 3787][e3787] (lu le 9/12/2026) |
| DC | 165 kW (67 kWh) ; 150 kW (89 kWh) | [ev-database 3786][e3786], [ev-database 3787][e3787] (lu le 9/12/2026) |
| 10 à 80 % (ev-database) | 27 min (67 kWh, 110 kW de moyenne ; Renault : 15 à 80 % en 24 min) ; 31 min (89 kWh, 125 kW de moyenne ; Renault : 15 à 80 % en 28 min) | [ev-database 3786][e3786], [ev-database 3787][e3787] (lu le 9/12/2026) |
| Courbe | aucune trouvée | |
| Conso EVDB | 17,9 kWh/100 km (67 kWh) ; 17,8 kWh/100 km (89 kWh) | [ev-database 3786][e3786], [ev-database 3787][e3787] (lu le 9/12/2026) |

## 6. Renault 5 E-Tech électrique

Code commun : `R5E1VE` (« Renault 5 E-TECH ») dans [renault-api, models.py][rapi-R5E1VE] (lu le 9/12/2026),
confirmé sur une « 2025 Renault 5 Iconic+ Comfort » (52 kWh) dans le [ticket 2053][i2053] (lu le 9/12/2026). Aucune
option de chargeur AC 22 kW trouvée : Renault écrit que la charge est « limitée à 11 kW sur une borne publique standard
22 kW » ([Renault, R5 motorisation][rfr-r5-motor] (lu le 9/12/2026)).

### 6.1 R5 40 kWh 95 ch « Five » (sans DC)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `R5E1VE` (version précise non vérifiée) | [renault-api, models.py][rapi-R5E1VE] (lu le 9/12/2026) |
| Période | depuis juin 2025 (ev-database) ; remplacée en France par la Five LFP selon electrive | [ev-database 2133][e2133], [electrive, 25/08/2026][elec-r5] (lu le 9/12/2026) |
| Batterie utile / brute | 40,0 kWh / 43 kWh (estimation) | [ev-database 2133][e2133] (lu le 9/12/2026) |
| AC | 11 kW triphasé | [ev-database 2133][e2133], [L'argus, essai Five, 12/09/2025][la-r5five] (lu le 9/12/2026) |
| DC | aucune (« Sans prise Combo CCS ») ; Fastned la range à part, « no fastcharging », AC 11 kW | [L'argus, essai Five][la-r5five], [ev-database 2133][e2133], [Fastned R5 sans DC][fn-r5nodc] (lu le 9/12/2026) |
| Bidirectionnel | ni V2G ni V2L | [L'argus, essai Five][la-r5five] (lu le 9/12/2026) |
| Conso EVDB | 15,4 kWh/100 km | [ev-database 2133][e2133] (lu le 9/12/2026) |
| Conso WLTP | 14,5 à 14,8 kWh/100 km | [ev-database 2133][e2133] (lu le 9/12/2026) |

### 6.2 R5 40 kWh 120 ch

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `R5E1VE` | [renault-api, models.py][rapi-R5E1VE] (lu le 9/12/2026) |
| Période | novembre 2024 à septembre 2026, puis millésime 2027 depuis août 2026 | [ev-database 2134][e2134], [ev-database 3709][e3709] (lu le 9/12/2026) |
| Batterie utile / brute | 40,0 kWh / 43 kWh (estimation), NMC | [ev-database 2134][e2134] (lu le 9/12/2026) |
| AC | 11 kW triphasé (« charge AC 11 kW triphasé + DC 80 kW (pic) + compatible charge bidirectionnelle Vehicle-to-Grid ») | [Renault, fiche technique R5][rfr-r5-fiche] (lu le 9/12/2026) |
| DC | 80 kW | [Renault, fiche technique R5][rfr-r5-fiche], [ev-database 2134][e2134] (lu le 9/12/2026) |
| 10 à 80 % (ev-database) | 32 min, 55 kW de moyenne ; aucun essai trouvé | [ev-database 2134][e2134] (lu le 9/12/2026) |
| Constructeur | 15 à 80 % en 30 min | [Renault, R5 motorisation][rfr-r5-motor] (lu le 9/12/2026) |
| Courbe | aucune : Fastned liste la 40 kWh sans courbe | [Fastned R5][fn-r5] (lu le 9/12/2026) |
| Conso EVDB | 15,4 kWh/100 km ; millésime 2027 : 14,8 kWh/100 km | [ev-database 2134][e2134], [ev-database 3709][e3709] (lu le 9/12/2026) |
| Conso WLTP | 14,5 à 14,9 kWh/100 km ; millésime 2027 : 14,2 à 14,6 kWh/100 km | [ev-database 2134][e2134], [ev-database 3709][e3709] (lu le 9/12/2026) |
| Bidirectionnel | V2L, V2H et V2G en AC | [ev-database 2134][e2134] (lu le 9/12/2026) |

### 6.3 R5 52 kWh 150 ch

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `R5E1VE` | [renault-api, models.py][rapi-R5E1VE], [ticket 2053][i2053] (lu le 9/12/2026) |
| Période | juin 2024 à septembre 2026, puis millésime 2027 depuis août 2026 | [ev-database 2135][e2135], [ev-database 3710][e3710] (lu le 9/12/2026) |
| Batterie utile / brute | 52 kWh / 55 kWh, NMC, 184 cellules | [Automobile Propre, R5 conso][ap-r5-conso] (lu le 9/12/2026) |
| AC | 11 kW triphasé | [ev-database 2135][e2135], [Renault, R5 motorisation][rfr-r5-motor] (lu le 9/12/2026) |
| DC | 100 kW annoncés ; 102 kW mesurés ; 101 kW chez ev-database | [Automobile Propre, R5 recharge][ap-r5-rech], [ev-database 2135][e2135] (lu le 9/12/2026) |
| 10 à 80 % (essai) | 30 min, 75 kW de moyenne, 37,3 kWh délivrés ; 47 min sur borne 50 kW ; 3 h 16 sur borne AC 11 kW | [Automobile Propre, R5 recharge, 10/11/2024][ap-r5-rech] (lu le 9/12/2026) |
| 10 à 80 % (ev-database) | 31 min, 75 kW de moyenne | [ev-database 2135][e2135] (lu le 9/12/2026) |
| Constructeur | 15 à 80 % en 30 min | [Renault, R5 motorisation][rfr-r5-motor] (lu le 9/12/2026) |
| Courbe DC (Fastned « 52 kWh (2024+) ») | [14, 100], [20, 101], [30, 96], [40, 89], [50, 76], [60, 66], [70, 60], [80, 42], [90, 32], [97, 15] | [Fastned R5][fn-r5] (lu le 9/12/2026) |
| Courbe DC (essai) | 102 kW jusqu'à près de 20 %, puis baisse linéaire jusqu'à 49 kW à 80 % (Fastned : 42 kW à 80 %, écart) | [Automobile Propre, R5 recharge][ap-r5-rech] (lu le 9/12/2026) |
| Conso EVDB | 15,5 kWh/100 km ; millésime 2027 : 15,1 kWh/100 km | [ev-database 2135][e2135], [ev-database 3710][e3710] (lu le 9/12/2026) |
| Conso WLTP | 14,8 à 15,5 kWh/100 km ; millésime 2027 : 13,9 à 14,3 kWh/100 km | [ev-database 2135][e2135], [ev-database 3710][e3710] (lu le 9/12/2026) |
| Conso mesurée | 16,0 kWh/100 km en mixte ; 23,2 kWh/100 km sur autoroute | [Automobile Propre, R5 conso][ap-r5-conso], [Automobile Propre, R5 recharge][ap-r5-rech] (lu le 9/12/2026) |
| Bidirectionnel | V2L, V2H et V2G en AC | [ev-database 2135][e2135] (lu le 9/12/2026) |

### 6.4 R5 37 kWh LFP 110 ch (« Five » du millésime 2027)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `R5E1VE` probable, non vérifié | |
| Période | « disponible à la commande ultérieurement » (Renault) ; attendue en janvier 2027 (ev-database) | [Renault, R5 motorisation][rfr-r5-motor], [ev-database 3708][e3708] (lu le 9/12/2026) |
| Batterie utile | 36,5 kWh LFP (Renault l'appelle « 37 kWh ») ; brute 37,5 kWh (estimation ev-database) | [ev-database 3708][e3708], [electrive, 25/08/2026][elec-r5], [Renault, R5 motorisation][rfr-r5-motor] (lu le 9/12/2026) |
| AC | 6,6 kW monophasé (Renault écrit « chargeurs AC 7 kW AC 11 kW » pour la gamme) | [ev-database 3708][e3708], [electrive, 25/08/2026][elec-r5], [Renault, R5 motorisation][rfr-r5-motor] (lu le 9/12/2026) |
| DC | 80 kW | [ev-database 3708][e3708], [electrive, 25/08/2026][elec-r5] (lu le 9/12/2026) |
| 10 à 80 % | désaccord : Renault annonce 15 à 80 % en 21 min ; ev-database estime 32 min de 10 à 80 % (50 kW de moyenne, sans donnée constructeur) | [Renault, R5 motorisation][rfr-r5-motor], [ev-database 3708][e3708] (lu le 9/12/2026) |
| Courbe | aucune trouvée | |
| Conso EVDB | 15,2 kWh/100 km | [ev-database 3708][e3708] (lu le 9/12/2026) |
| Conso WLTP | 305 km ; consommation homologuée non publiée | [ev-database 3708][e3708], [Renault, R5 motorisation][rfr-r5-motor] (lu le 9/12/2026) |

## 7. Renault 4 E-Tech électrique

Code commun : `A4E1VE` (« Renault R4 E-Tech ») dans [renault-api, models.py][rapi-A4E1VE] et la
[demande de fusion 1926][p1926] (lu le 9/12/2026).

### 7.1 R4 40 kWh 120 ch

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `A4E1VE` | [renault-api, models.py][rapi-A4E1VE] (lu le 9/12/2026) |
| Période | mars 2025 à octobre 2026, puis millésime 2027 depuis octobre 2026 | [ev-database 3126][e3126], [ev-database 3853][e3853] (lu le 9/12/2026) |
| Batterie utile / brute | 40,0 kWh / 43 kWh (estimation), NMC | [ev-database 3126][e3126] (lu le 9/12/2026) |
| AC | 11 kW triphasé | [ev-database 3126][e3126] (lu le 9/12/2026) |
| DC | 80 kW | [ev-database 3126][e3126] (lu le 9/12/2026) |
| 10 à 80 % (ev-database) | 32 min, 55 kW de moyenne ; annonce Renault : 15 à 80 % en 30 min ; aucun essai trouvé | [ev-database 3126][e3126] (lu le 9/12/2026) |
| Courbe | aucune : Fastned liste la 40 kWh sans courbe | [Fastned R4][fn-r4] (lu le 9/12/2026) |
| Conso EVDB | 16,3 kWh/100 km (millésime 2027 : 16,3 aussi) | [ev-database 3126][e3126], [ev-database 3853][e3853] (lu le 9/12/2026) |
| Conso WLTP | 14,7 à 14,9 kWh/100 km | [ev-database 3126][e3126] (lu le 9/12/2026) |
| Bidirectionnel | V2L et V2G en AC ; pas de V2H | [ev-database 3126][e3126] (lu le 9/12/2026) |

### 7.2 R4 52 kWh 150 ch

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `A4E1VE` | [renault-api, models.py][rapi-A4E1VE] (lu le 9/12/2026) |
| Période | depuis mars 2025 ; millésime 2027 depuis octobre 2026 | [ev-database 3127][e3127], [ev-database 3854][e3854] (lu le 9/12/2026) |
| Batterie utile / brute | 52,0 kWh / 55 kWh (estimation), NMC | [ev-database 3127][e3127] (lu le 9/12/2026) |
| AC | 11 kW triphasé | [ev-database 3127][e3127] (lu le 9/12/2026) |
| DC | 100 kW (101 retenus) | [Automobile Propre, R4 recharge][ap-r4], [ev-database 3127][e3127] (lu le 9/12/2026) |
| 10 à 80 % (essai) | 30 min, 75 kW de moyenne ; batterie froide : 36 min ; 34 min de plus pour 100 % | [Automobile Propre, R4 recharge, 8/03/2026][ap-r4] (lu le 9/12/2026) |
| 10 à 80 % (ev-database) | 31 min, 75 kW de moyenne ; annonce Renault : 15 à 80 % en 31 min | [ev-database 3127][e3127] (lu le 9/12/2026) |
| Courbe DC (Fastned) | identique point par point à celle de la R5 52 kWh (probablement recopiée) : [14, 100], [20, 101], [30, 96], [40, 89], [50, 76], [60, 66], [70, 60], [80, 42], [90, 32], [97, 15] | [Fastned R4][fn-r4] (lu le 9/12/2026) |
| Conso EVDB | 16,5 kWh/100 km ; millésime 2027 : 16,3 kWh/100 km | [ev-database 3127][e3127], [ev-database 3854][e3854] (lu le 9/12/2026) |
| Conso WLTP | 15,1 à 16,0 kWh/100 km (Automobile Propre : 15,5) | [ev-database 3127][e3127], [Automobile Propre, R4 recharge][ap-r4] (lu le 9/12/2026) |
| Conso mesurée | 16,3 kWh/100 km en mixte ; 23,7 kWh/100 km sur autoroute | [Automobile Propre, R4 recharge][ap-r4] (lu le 9/12/2026) |

### 7.3 R4 37 kWh LFP 110 ch (millésime 2027)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `A4E1VE` probable, non vérifié | |
| Période | attendue en janvier 2027 | [ev-database 3855][e3855] (lu le 9/12/2026) |
| Batterie utile / brute | 36,5 kWh LFP / 37,5 kWh (estimation) | [ev-database 3855][e3855] (lu le 9/12/2026) |
| AC | 6,6 kW monophasé | [ev-database 3855][e3855] (lu le 9/12/2026) |
| DC | 80 kW | [ev-database 3855][e3855] (lu le 9/12/2026) |
| 10 à 80 % (ev-database) | 25 min, 65 kW de moyenne ; annonce Renault : 10 à 80 % en 25 min | [ev-database 3855][e3855] (lu le 9/12/2026) |
| Courbe | aucune trouvée | |
| Conso EVDB | 16,2 kWh/100 km | [ev-database 3855][e3855] (lu le 9/12/2026) |

## 8. Dacia Spring

### 8.1 Spring 26,8 kWh, 2021 à 2024

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `XBG1VE` (« DACIA SPRING ») | [renault-api, models.py][rapi-XBG1VE] (lu le 9/12/2026) |
| Période | juin à novembre 2021 ; novembre 2021 à juillet 2022 ; Spring 45 : juillet 2022 à avril 2024 ; Spring 65 Extreme : janvier 2023 à avril 2024 | [ev-database 1319][e1319], [ev-database 1704][e1704], [ev-database 1705][e1705], [ev-database 1813][e1813] (lu le 9/12/2026) |
| Batterie | désaccord : ev-database donne 26,8 kWh nominaux et 25,0 kWh utiles (estimation) ; L'argus parle d'une « capacité utile de 26,8 kWh » | [ev-database 1319][e1319], [L'argus, 6/10/2025][la-spring25] (lu le 9/12/2026) |
| Chimie | NMC, 240 V, 72s1p | [ev-database 1704][e1704], [L'argus, 6/10/2025][la-spring25] (lu le 9/12/2026) |
| AC | 6,6 kW monophasé | [ev-database 1319][e1319] (lu le 9/12/2026) |
| DC | 30 kW annoncés, en option ; 34 kW de pic chez ev-database ; 33,7 kW de pic sur la courbe Fastned | [ev-database 1319][e1319], [Automobile Propre, Spring 2025][ap-spring26], [Fastned Spring][fn-spring] (lu le 9/12/2026) |
| 10 à 80 % (ev-database) | 38 min, 29 kW de moyenne ; annonce Dacia reprise par ev-database : 20 à 80 % en 45 min ; aucun essai trouvé | [ev-database 1319][e1319] (lu le 9/12/2026) |
| Courbe DC (Fastned « 26,8 kWh (2021 - 2024) ») | [2, 32], [10, 33], [20, 34], [30, 33], [40, 31], [50, 29], [60, 27], [70, 24], [80, 21], [90, 16], [99, 11] | [Fastned Spring][fn-spring] (lu le 9/12/2026) |
| Conso EVDB | 15,6 kWh/100 km (2021) ; 15,2 kWh/100 km (Spring 45) ; 15,6 kWh/100 km (65 Extreme) | [ev-database 1319][e1319], [ev-database 1705][e1705], [ev-database 1813][e1813] (lu le 9/12/2026) |
| Conso WLTP | 15,2 kWh/100 km (2021) ; 13,9 kWh/100 km (fin 2021 à 2022 et Spring 45) ; 14,5 kWh/100 km (65 Extreme) | [ev-database 1319][e1319], [ev-database 1704][e1704], [ev-database 1813][e1813] (lu le 9/12/2026) |

### 8.2 Spring restylée, 26,8 kWh (2024 à 2025)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `XBG2VE` (« DACIA SPRING MY25 ») ; un utilisateur l'attribue à la « Dacia Spring 2024 (… 2024 facelift) » | [renault-api, models.py][rapi-XBG2VE], [renault-api, ticket 2293][i2293] (lu le 9/12/2026) |
| Période | Spring 45 et Spring 65 : avril 2024 à décembre 2025 | [ev-database 2126][e2126], [ev-database 2127][e2127] (lu le 9/12/2026) |
| Batterie | 26,8 kWh nominaux, 25,0 kWh utiles (estimation ev-database) ; même désaccord qu'en 8.1 | [ev-database 2126][e2126], [L'argus, 6/10/2025][la-spring25] (lu le 9/12/2026) |
| AC | désaccord : 6,6 kW monophasé selon ev-database ; « chargeur embarqué de 7 kW » selon L'argus | [ev-database 2126][e2126], [L'argus, 6/10/2025][la-spring25] (lu le 9/12/2026) |
| DC | 30 kW, en option ; 34 kW de pic chez ev-database | [ev-database 2126][e2126], [Automobile Propre, Spring 2025][ap-spring26] (lu le 9/12/2026) |
| 10 à 80 % (ev-database) | 38 min, 29 kW de moyenne ; aucun essai trouvé | [ev-database 2126][e2126] (lu le 9/12/2026) |
| Constructeur | désaccord : 20 à 80 % en 45 min (ev-database) ; 35 min (L'argus : « tombe de 35 à 29 minutes » avec la version suivante) | [ev-database 2126][e2126], [L'argus, 6/10/2025][la-spring25] (lu le 9/12/2026) |
| Courbe | Fastned publie une version « 26,8 kWh (2024+) » à 30 kW sans courbe ; la courbe 2021-2024 (8.1) est la plus proche trouvée | [Fastned Spring][fn-spring] (lu le 9/12/2026) |
| Conso EVDB | 15,2 kWh/100 km (Spring 45) ; 15,6 kWh/100 km (Spring 65) | [ev-database 2126][e2126], [ev-database 2127][e2127] (lu le 9/12/2026) |
| Conso WLTP | 14,1 kWh/100 km (45) ; 13,1 à 13,3 kWh/100 km (65) ; L'argus : 13,3 avant le passage au LFP | [ev-database 2126][e2126], [ev-database 2127][e2127], [L'argus, 6/10/2025][la-spring25] (lu le 9/12/2026) |
| Bidirectionnel | V2L sur la Spring 65 | [ev-database 2127][e2127] (lu le 9/12/2026) |

### 8.3 Spring 24,3 kWh LFP (Spring 70 et 100, fin 2025)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | incertain : `XBG2DE` est rapporté pour une « Dacia Spring 2026 » sans préciser la batterie, et n'est pas encore dans la table de models.py (commit 9111da7) | [renault-api, ticket 2419][i2419] (lu le 9/12/2026) |
| Période | depuis décembre 2025 | [ev-database 3408][e3408] (lu le 9/12/2026) |
| Batterie | 24,3 kWh LFP (ev-database : 24,3 nominaux, 24,0 utiles en estimation) | [L'argus, 6/10/2025][la-spring25], [Automobile Propre, Spring 2025][ap-spring26], [ev-database 3408][e3408] (lu le 9/12/2026) |
| AC | désaccord : 7 kW selon L'argus et Automobile Propre ; 6,6 kW monophasé selon ev-database | [L'argus, 6/10/2025][la-spring25], [Automobile Propre, Spring 2025][ap-spring26], [ev-database 3408][e3408] (lu le 9/12/2026) |
| DC | 40 kW, en option (pack Power, 500 €) | [L'argus, 6/10/2025][la-spring25], [ev-database 3408][e3408] (lu le 9/12/2026) |
| 10 à 80 % (ev-database) | 30 min, 35 kW de moyenne ; annonce Dacia : 20 à 80 % en 29 min ; aucun essai trouvé | [ev-database 3408][e3408], [L'argus, 6/10/2025][la-spring25] (lu le 9/12/2026) |
| Courbe | aucune trouvée | |
| Conso EVDB | 14,5 kWh/100 km | [ev-database 3408][e3408] (lu le 9/12/2026) |
| Conso WLTP | 12,4 kWh/100 km en mixte (225 km) ; ev-database : 12,4 à 12,7 | [L'argus, 6/10/2025][la-spring25], [ev-database 3408][e3408] (lu le 9/12/2026) |

### 8.4 Nouvelle Spring 27,5 kWh LFP (commandable depuis le 8/09/2026)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | inconnu (plate-forme « RGEV small » selon Electra, qui note que la Twingo E-Tech « embarque elle aussi une batterie de 27,5 kWh » ; code de la Twingo : `TWE1VE`, parenté non vérifiée) | [Electra][electra-spring] (lu le 9/12/2026) |
| Période | depuis septembre 2026 | [ev-database 3729][e3729], [Electra][electra-spring] (lu le 9/12/2026) |
| Batterie utile | 27,5 kWh LFP ; brute 29,0 kWh (estimation ev-database) | [Electra][electra-spring], [ev-database 3729][e3729] (lu le 9/12/2026) |
| AC | 6,6 kW monophasé de série ; 11 kW triphasé dans le « Pack charge rapide » (500 €, finition journey) | [Electra][electra-spring], [ev-database 3729][e3729] (lu le 9/12/2026) |
| DC | 50 kW (même pack) | [Electra][electra-spring], [ev-database 3729][e3729] (lu le 9/12/2026) |
| 10 à 80 % (ev-database) | 30 min, 40 kW de moyenne ; annonce Dacia : 15 à 80 % en 28 min ; aucun essai trouvé | [ev-database 3729][e3729], [Electra][electra-spring] (lu le 9/12/2026) |
| Courbe | aucune trouvée | |
| Conso EVDB | 15,7 kWh/100 km | [ev-database 3729][e3729] (lu le 9/12/2026) |
| Conso WLTP | 12,7 à 12,9 kWh/100 km | [Electra][electra-spring], [ev-database 3729][e3729] (lu le 9/12/2026) |
| Bidirectionnel | V2L (préparation incluse dans le pack) | [Electra][electra-spring] (lu le 9/12/2026) |

## 9. Renault Kangoo E-Tech électrique (45 kWh)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `XFK1EV` (« RENAULT KANGOO 3 ») | [renault-api, models.py][rapi-XFK1EV] (lu le 9/12/2026) |
| Période | Kangoo : depuis décembre 2022 ; Grand Kangoo : depuis septembre 2024 | [ev-database 1802][e1802], [ev-database 2043][e2043] (lu le 9/12/2026) |
| Batterie utile / brute | 45,0 kWh / 48 kWh (estimation) | [ev-database 1802][e1802] (lu le 9/12/2026) |
| AC | 11 kW triphasé de série ; 22 kW triphasé en option ; Grand Kangoo : 22 kW | [ev-database 1802][e1802], [ev-database 2043][e2043] (lu le 9/12/2026) |
| DC | 80 kW ; Fastned indique 75 kW pour le Kangoo utilitaire 45 kWh, sans courbe | [ev-database 1802][e1802], [Fastned Kangoo][fn-kangoo] (lu le 9/12/2026) |
| 10 à 80 % (ev-database) | 40 min, 50 kW de moyenne ; annonce Renault : 15 à 80 % en 31 min ; aucun essai trouvé | [ev-database 1802][e1802] (lu le 9/12/2026) |
| Courbe | aucune trouvée | |
| Conso EVDB | 20,0 kWh/100 km ; Grand Kangoo : 20,5 kWh/100 km | [ev-database 1802][e1802], [ev-database 2043][e2043] (lu le 9/12/2026) |
| Conso WLTP | 18,7 à 19,1 kWh/100 km ; Grand Kangoo : 20,4 à 20,8 kWh/100 km | [ev-database 1802][e1802], [ev-database 2043][e2043] (lu le 9/12/2026) |

## 10. Renault Master E-Tech électrique (génération 2024)

| Donnée | Valeur | Source |
|---|---|---|
| Code modèle | `XDD1VE` (« Renault Master E-Tech ») ; rattachement à la génération 2024 probable, non vérifié | [renault-api, models.py][rapi-XDD1VE] (lu le 9/12/2026) |
| Batteries | 40 kWh et 87 kWh (« la même que celle présente à bord du Scénic E-Tech ») ; utile ou brute non précisé | [L'argus, 5/02/2024][la-master] (lu le 9/12/2026) |
| AC | 2024 : 22 kW ; mise à jour 2026 : 11 kW bidirectionnel de série, 22 kW bidirectionnel en option ; phases non précisées | [L'argus, 5/02/2024][la-master], [electrive, 8/07/2026][elec-master] (lu le 9/12/2026) |
| DC | 130 kW (87 kWh) ; version 40 kWh : inconnue (Fastned affiche 130 kW pour les deux batteries, sans courbe, valeur douteuse pour la 40 kWh) | [L'argus, 5/02/2024][la-master], [Fastned Master][fn-master] (lu le 9/12/2026) |
| 10 à 80 % | aucun ; annonce Renault : 15 à 80 % en 38 min (87 kWh) | [Renault Irlande][rie-master] (lu le 9/12/2026) |
| Courbe | aucune trouvée | |
| Autonomie WLTP | jusqu'à 460 km (L2H2, 87 kWh) ; environ 200 km (40 kWh) ; jusqu'à 448 km selon la version après la mise à jour 2026 | [Renault Irlande][rie-master], [L'argus, 5/02/2024][la-master], [electrive, 8/07/2026][elec-master] (lu le 9/12/2026) |
| Conso | aucune valeur trouvée (pas de fiche ev-database) | |

---

## Ce que je n'ai pas trouvé

- **Courbes DC** : rien de publié pour les R5 et R4 40 kWh, les R5 et R4 37 kWh LFP, la Mégane 67 kWh, les Scénic du
  millésime 2027, le Kangoo, le Master, la Spring restylée de 2024 et les Spring LFP (24,3 et 27,5 kWh). Les courbes
  Fastned du Scénic 60 et de la R4 52 kWh sont identiques point par point à celles de la Mégane V60 et de la R5 52 kWh :
  probablement recopiées, pas mesurées sur ces voitures.
- **Courbes AC** des Zoe (22 et 43 kW) : aucune (seule la Twingo III a une courbe AC mesurée).
- **Temps de 10 à 80 % mesurés** : aucun essai trouvé pour la Zoe ZE40 phase 2, la Mégane EV40, le Scénic 60, les R5
  et R4 40 kWh, le Kangoo, le Master et toutes les Spring ; seuls restent l'estimation d'ev-database et l'annonce du
  constructeur.
- **Capacités** : utile ou brute pour la Spring NMC (25,0 estimés contre 26,8 « utiles ») et pour le Master ; brute de
  la Zoe ZE50 et de la Twingo III seulement estimée ; la Zoe « 22 kWh » donnée à 23,3 kWh utiles par ev-database.
- **Chargeur AC des Spring** : 6,6 kW (ev-database) ou 7 kW (L'argus, Automobile Propre), non tranché.
- **Prise CCS de la Zoe ZE40 phase 2** et sa vente en France : non vérifiées.
- **Option AC 22 kW sur la R5** : aucune trouvée (Renault : 11 kW au plus sur une borne 22 kW).
- **Codes modèles** inconnus : Mégane 67 kWh, Scénic du millésime 2027, R5 et R4 37 kWh LFP, nouvelle Spring 27,5 kWh ;
  `XBG2DE` (Spring 2026) pas encore dans la table de models.py et non rattaché à une batterie. Hors périmètre mais
  présentes dans la table : Alpine A290 (`A5E1AE`) et Alpine A390 (`Z1D1CE`). Aucune entrée de la table (commit
  9111da7) n'a de commentaire nommant l'ancien Kangoo Z.E. ou l'ancien Master Z.E. (52 kWh).
- **Non consultés** : P3 Charging Index, tableaux de Bjørn Nyland, ADAC ; à voir pour compléter les courbes
  manquantes.
- **Consommation du Master** : aucune valeur.

## Liens

[rapi-X101VE]: https://github.com/hacf-fr/renault-api/blob/9111da779f359a10aa84b409b77b3eed832c514b/src/renault_api/kamereon/models.py#L374
[rapi-X102VE]: https://github.com/hacf-fr/renault-api/blob/9111da779f359a10aa84b409b77b3eed832c514b/src/renault_api/kamereon/models.py#L392
[rapi-X071VE]: https://github.com/hacf-fr/renault-api/blob/9111da779f359a10aa84b409b77b3eed832c514b/src/renault_api/kamereon/models.py#L342
[rapi-TWE1VE]: https://github.com/hacf-fr/renault-api/blob/9111da779f359a10aa84b409b77b3eed832c514b/src/renault_api/kamereon/models.py#L314
[rapi-XCB1VE]: https://github.com/hacf-fr/renault-api/blob/9111da779f359a10aa84b409b77b3eed832c514b/src/renault_api/kamereon/models.py#L493
[rapi-XCB1SE]: https://github.com/hacf-fr/renault-api/blob/9111da779f359a10aa84b409b77b3eed832c514b/src/renault_api/kamereon/models.py#L472
[rapi-R5E1VE]: https://github.com/hacf-fr/renault-api/blob/9111da779f359a10aa84b409b77b3eed832c514b/src/renault_api/kamereon/models.py#L284
[rapi-A4E1VE]: https://github.com/hacf-fr/renault-api/blob/9111da779f359a10aa84b409b77b3eed832c514b/src/renault_api/kamereon/models.py#L183
[rapi-XBG1VE]: https://github.com/hacf-fr/renault-api/blob/9111da779f359a10aa84b409b77b3eed832c514b/src/renault_api/kamereon/models.py#L418
[rapi-XBG2VE]: https://github.com/hacf-fr/renault-api/blob/9111da779f359a10aa84b409b77b3eed832c514b/src/renault_api/kamereon/models.py#L444
[rapi-XFK1EV]: https://github.com/hacf-fr/renault-api/blob/9111da779f359a10aa84b409b77b3eed832c514b/src/renault_api/kamereon/models.py#L579
[rapi-XDD1VE]: https://github.com/hacf-fr/renault-api/blob/9111da779f359a10aa84b409b77b3eed832c514b/src/renault_api/kamereon/models.py#L518
[i2053]: https://github.com/hacf-fr/renault-api/issues/2053
[i2293]: https://github.com/hacf-fr/renault-api/issues/2293
[i2419]: https://github.com/hacf-fr/renault-api/issues/2419
[i2424]: https://github.com/hacf-fr/renault-api/issues/2424
[p1926]: https://github.com/hacf-fr/renault-api/pull/1926

[e1026]: https://ev-database.org/car/1026/Renault-Zoe-Q210
[e1050]: https://ev-database.org/car/1050/Renault-Zoe-R240
[e1077]: https://ev-database.org/car/1077/Renault-Zoe-R90
[e1078]: https://ev-database.org/car/1078/Renault-Zoe-Q90
[e1079]: https://ev-database.org/car/1079/Renault-Zoe-R90-Entry
[e1128]: https://ev-database.org/car/1128/Renault-Zoe-R110
[e1131]: https://ev-database.org/car/1131/Renault-Zoe-Q90
[e1150]: https://ev-database.org/car/1150/Renault-Zoe-R90
[e1164]: https://ev-database.org/car/1164/Renault-Zoe-ZE50-R110
[e1205]: https://ev-database.org/car/1205/Renault-Zoe-ZE50-R135
[e1236]: https://ev-database.org/car/1236/Renault-Zoe-ZE40-R110
[e1270]: https://ev-database.org/car/1270/Renault-Twingo-Electric
[e3392]: https://ev-database.org/car/3392/Renault-Twingo-E-Tech-275-kWh
[e1536]: https://ev-database.org/car/1536/Renault-Megane-E-Tech-EV40-130hp
[e1521]: https://ev-database.org/car/1521/Renault-Megane-E-Tech-EV60-220hp
[e1588]: https://ev-database.org/car/1588/Renault-Megane-E-Tech-EV60-130hp
[e3131]: https://ev-database.org/car/3131/Renault-Megane-E-Tech-EV60-130hp
[e3132]: https://ev-database.org/car/3132/Renault-Megane-E-Tech-EV60-220hp
[e3783]: https://ev-database.org/car/3783/Renault-Megane-E-Tech-67-kWh-220hp
[e2068]: https://ev-database.org/car/2068/Renault-Scenic-E-Tech-EV60-170hp
[e3218]: https://ev-database.org/car/3218/Renault-Scenic-E-Tech-EV60-170hp
[e2069]: https://ev-database.org/car/2069/Renault-Scenic-E-Tech-EV87-220hp
[e3219]: https://ev-database.org/car/3219/Renault-Scenic-E-Tech-EV87-220hp
[e3786]: https://ev-database.org/car/3786/Renault-Scenic-E-Tech-67-kWh-220hp
[e3787]: https://ev-database.org/car/3787/Renault-Scenic-E-Tech-89-kWh-220hp
[e2133]: https://ev-database.org/car/2133/Renault-5-E-Tech-40kWh-95hp
[e2134]: https://ev-database.org/car/2134/Renault-5-E-Tech-40kWh-120hp
[e2135]: https://ev-database.org/car/2135/Renault-5-E-Tech-52kWh-150hp
[e3708]: https://ev-database.org/car/3708/Renault-5-E-Tech-37kWh-110hp
[e3709]: https://ev-database.org/car/3709/Renault-5-E-Tech-40kWh-120hp
[e3710]: https://ev-database.org/car/3710/Renault-5-E-Tech-52kWh-150hp
[e3126]: https://ev-database.org/car/3126/Renault-4-E-Tech-40kWh-120hp
[e3127]: https://ev-database.org/car/3127/Renault-4-E-Tech-52kWh-150hp
[e3853]: https://ev-database.org/car/3853/Renault-4-E-Tech-40kWh-120hp
[e3854]: https://ev-database.org/car/3854/Renault-4-E-Tech-52kWh-150hp
[e3855]: https://ev-database.org/car/3855/Renault-4-E-Tech-37kWh-110hp
[e1319]: https://ev-database.org/car/1319/Dacia-Spring-Electric
[e1704]: https://ev-database.org/car/1704/Dacia-Spring-Electric
[e1705]: https://ev-database.org/car/1705/Dacia-Spring-Electric-45
[e1813]: https://ev-database.org/car/1813/Dacia-Spring-Electric-65-Extreme
[e2126]: https://ev-database.org/car/2126/Dacia-Spring-Electric-45
[e2127]: https://ev-database.org/car/2127/Dacia-Spring-Electric-65
[e3408]: https://ev-database.org/car/3408/Dacia-Spring-Electric-70
[e3729]: https://ev-database.org/car/3729/Dacia-Spring-Electric-80
[e1802]: https://ev-database.org/car/1802/Renault-Kangoo-E-Tech-Electric
[e2043]: https://ev-database.org/car/2043/Renault-Kangoo-Grand-E-Tech-Electric

[fn-zoe]: https://www.fastnedcharging.com/en/brands-overview/renault?model=ZOE
[fn-twel]: https://www.fastnedcharging.com/en/brands-overview/renault?model=Twingo%20Electric
[fn-twe]: https://www.fastnedcharging.com/en/brands-overview/renault?model=Twingo%20E-Tech
[fn-meg40]: https://www.fastnedcharging.com/en/brands-overview/renault?model=Megane%20E-Tech%20V40
[fn-meg60]: https://www.fastnedcharging.com/en/brands-overview/renault?model=Megane%20E-Tech%20V60
[fn-sce60]: https://www.fastnedcharging.com/en/brands-overview/renault?model=Scenic%20E-Tech%20EV60
[fn-sce87]: https://www.fastnedcharging.com/en/brands-overview/renault?model=Scenic%20E-Tech%20EV87
[fn-r5]: https://www.fastnedcharging.com/en/brands-overview/renault?model=5%20E-Tech
[fn-r5nodc]: https://www.fastnedcharging.com/en/brands-overview/renault?model=5%20E-Tech%20%28no%20fastcharging%29
[fn-r4]: https://www.fastnedcharging.com/en/brands-overview/renault?model=4%20E-Tech
[fn-kangoo]: https://www.fastnedcharging.com/en/brands-overview/renault?model=Kangoo%20E-Tech%20Electric
[fn-master]: https://www.fastnedcharging.com/en/brands-overview/renault?model=Master%20Electric
[fn-spring]: https://www.fastnedcharging.com/en/brands-overview/dacia?model=Spring%20Electric

[ap-r5-rech]: https://www.automobile-propre.com/articles/essai-renault-5-electrique-les-temps-de-recharge-et-de-voyage-de-notre-supertest/
[ap-r5-conso]: https://www.automobile-propre.com/articles/essai-renault-5-electrique-toutes-les-consommations-et-autonomies-mesurees-de-notre-supertest/
[ap-r4]: https://www.automobile-propre.com/articles/supertest-renault-4-e-tech-les-temps-de-recharge-et-de-voyage-de-notre-essai/
[ap-tw26-rech]: https://www.automobile-propre.com/articles/supertest-renault-twingo-e-tech-les-temps-de-recharge-et-de-voyage-de-notre-essai/
[ap-tw26-conso]: https://www.automobile-propre.com/articles/supertest-renault-twingo-e-tech-les-consommations-et-autonomies-mesurees-de-notre-essai/
[ap-tw3]: https://www.automobile-propre.com/articles/essai-renault-twingo-e-tech-temps-recharge-voyage-supertest/
[ap-meg-rech]: https://www.automobile-propre.com/articles/essai-renault-megane-e-tech-les-temps-de-recharge-et-de-voyage-issus-de-notre-supertest/
[ap-meg-conso]: https://www.automobile-propre.com/articles/essai-renault-megane-e-tech-le-supertest-automobile-propre/
[ap-st2022]: https://www.automobile-propre.com/articles/supertest-2022-note-classement-des-voitures-qui-rechargent-le-plus-vite/
[ap-spring26]: https://www.automobile-propre.com/articles/dacia-spring-electrique-de-grosses-ameliorations-techniques-sans-hausse-des-prix/

[la-spring25]: https://www.largus.fr/actualite-automobile/dacia-spring-2025-performances-boostees-et-prix-reduits-pour-la-citadine-electrique-30043718.html
[la-r5five]: https://www.largus.fr/actualite-automobile/essai-renault-5-five-2025-le-test-de-la-r5-a-20-000-e-30043397.html
[la-megev40]: https://www.largus.fr/actualite-automobile/essai-renault-megane-e-tech-ev40-l-electrique-du-quotidien-30000826.html
[la-meg85]: https://www.largus.fr/actualite-automobile/renault-megane-e-tech-charge-rapide-85-kw-pour-la-petite-batterie-10771398.html
[la-master]: https://www.largus.fr/actualite-automobile/renault-master-e-tech-2024-performances-et-autonomie-du-fourgon-electrique-30031947.html

[rfr-r5-motor]: https://www.renault.fr/vehicules-electriques/r5-e-tech-electrique/motorisation.html
[rfr-r5-fiche]: https://www.renault.fr/vehicules-electriques/r5-e-tech-electrique/comparateur-specifications.html
[rie-master]: https://www.renault.ie/vans/master/e-tech-electric.html
[rg-zoe2019]: https://www.renaultgroup.com/en/news-on-air/news/new-zoe-unmatched-charging-flexibility/
[rpro-zoe]: https://cdn.group.renault.com/ren/fr/pro/brochures/e_brochure_ZOE.pdf.asset.pdf/51cfc3f5ea.pdf
[zap-zoe]: https://www.zapmap.com/ev-guides/model-charging/Renault-Zoe
[elec-r5]: https://electrive.com/2026/08/25/renault-5-gains-more-range-and-new-entry-level-lfp-version
[elec-master]: https://www.electrive.com/es/2026/07/08/renault-renueva-el-master-e-tech-con-mejoras-en-la-bateria-y-el-confort/
[electra-spring]: https://www.go-electra.com/fr/newsroom/new-dacia-spring-range-and-charging-the-electric-city-car/
