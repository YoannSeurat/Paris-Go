# Backend Paris Go

Backend FastAPI du projet Paris Go. Ce dossier contient la version modulaire du moteur métro basée sur les données GTFS d'Île-de-France Mobilités.

## État actuel

Le backend est structuré autour de plusieurs modules:

- `main.py` : point d'entrée FastAPI, routes HTTP et démarrage via `lifespan`
- `bootstrap.py` : chargement initial du GTFS et construction du graphe
- `gtfs_service.py` : cache local, téléchargement GTFS, validation du `Last-Modified`
- `graph_builder.py` : construction du graphe métro, poids des arêtes, options d'itinéraires
- `route_service.py` : composition des réponses d'itinéraire
- `realtime_api.py` : récupération des départs temps réel IDFM/PRIM
- `temporal_routing.py` : briques de routage temporel et calcul des correspondances à pied

### Ce qui est déjà en place

- Démarrage FastAPI avec `lifespan`
- Cache GTFS local unifié
- Chargement du graphe métro depuis les données GTFS et cache pickle du graphe
- Endpoints pour stations, arêtes, connectivité, départs temps réel et itinéraires
- Plusieurs options de trajet via `/api/route/options`
- Paramètre `departure_time` accepté sur `/api/route`
- Routage temporel réel basé sur les horaires GTFS, les `service_id` actifs et le prochain départ disponible
- Calcul des correspondances à pied à partir des coordonnées géographiques avec une vitesse moyenne de 4 km/h
- Calcul de l'empreinte carbone des trajets avec la valeur IDFM métro de `3.8 gCO2e / voyageur-km`
- Tests unitaires ciblés sur le moteur temporel

### Ce qui a été validé

- `python -m py_compile` passe sur les modules backend principaux
- Le backend démarre via `uvicorn main:app --reload`
- L'endpoint `/api/connectivity` répond correctement sur le serveur en local
- Les tests `tests/test_temporal_routing.py` passent

### Limites connues / suites à faire

Le moteur a maintenant une base temporelle fonctionnelle, mais il reste des améliorations utiles:

- exposer dans la réponse `/api/route` le détail des legs temporels et les horaires estimés
- enrichir encore la logique de correspondance avec `transfers.txt` quand une correspondance explicite existe
- ajouter des tests d'intégration API sur `/api/route` avec `departure_time`
- mieux documenter les cas où une station n'est pas trouvée ou où le graphe ne contient pas de chemin
- alléger certains logs de bootstrap si l'on veut une sortie console plus propre

## Installation

### 1. Créer un environnement Python

```powershell
cd c:\Users\Yoann\Documents\GitHub\Paris-Go\Version2_Version3\backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 2. Installer les dépendances

```powershell
pip install -r requirements.txt
```

### 3. Configurer la clé IDFM

Le backend peut lire la clé API depuis la variable d'environnement `IDFM_API_KEY` ou depuis `api.env`.

Exemple:

```powershell
$env:IDFM_API_KEY="votre_cle"
```

## Lancement

### Mode API recommandé

```powershell
uvicorn main:app --reload
```

Le serveur sera disponible sur:

- API: `http://localhost:8000`
- Swagger: `http://localhost:8000/docs`
- ReDoc: `http://localhost:8000/redoc`

### Mode production / manuel

```powershell
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Si le port `8000` est déjà utilisé, il faut arrêter l'instance en cours avant de relancer le serveur.

### Mode test rapide

```powershell
python main.py
```

Ce mode charge le graphe et lance aussi le serveur si le script est exécuté directement.

## Endpoints

### Santé et données du graphe

- `GET /api/stations`
- `GET /api/connectivity`
- `GET /api/edges`

### Temps réel

- `GET /api/realtime/departures?stop_id=...&line_id=...`

### Itinéraires

- `GET /api/route?source=...&target=...&option_index=0`
- `GET /api/route?source=...&target=...&option_index=0&departure_time=2026-06-23T10:30:00Z`
- `GET /api/route/options?source=...&target=...&max_options=5`

Les réponses `/api/route` et `/api/route/options` incluent maintenant aussi :

- `distance_km` : distance estimée du trajet métro
- `co2e_g` : empreinte carbone estimée du trajet, calculée avec `3.8 gCO2e / voyageur-km`

### Exemple

```bash
curl "http://localhost:8000/api/route?source=Nation&target=Ch%C3%A2telet&departure_time=2026-06-23T10:30:00Z"
```

`departure_time` doit être au format ISO 8601. Si l'heure n'est pas fournie, le backend utilise l'heure courante UTC.

## Architecture de données

Le graphe utilise un modèle `station × ligne`:

- chaque nœud représente une station sur une ligne donnée
- les arêtes `travel` représentent les trajets entre deux stations d'une même ligne
- les arêtes `transfer` représentent les correspondances entre lignes au sein d'une station physique
- le moteur temporel s'appuie sur `trips.txt`, `stop_times.txt`, `calendar.txt` et `calendar_dates.txt` quand ils sont disponibles dans le cache

## Cache

Le backend conserve les données GTFS dans le dossier `data/`:

- CSV extraits du GTFS
- `graph_meta.json`
- `metro_graph.pkl`

Le cache est validé à partir du `Last-Modified` distant lorsque l'en-tête est disponible.
Les fichiers `calendar.txt` et `calendar_dates.txt` sont traités comme optionnels pour ne pas bloquer un démarrage si le cache a été créé avant leur ajout.

## Développement

### Vérification rapide

```powershell
python -m py_compile main.py bootstrap.py config.py gtfs_service.py realtime_api.py route_service.py schemas.py graph_builder.py temporal_routing.py
```

### Tests

```powershell
python -m pytest -q tests\test_temporal_routing.py
```

### Logs utiles

- le chargement GTFS affiche les fichiers extraits
- le graphe affiche le nombre de nœuds et d'arêtes
- les requêtes `/api/route` peuvent échouer si une station n'existe pas dans les données importées ou si le graphe ne contient pas de chemin entre les deux stations
- les réponses d'itinéraire exposent maintenant aussi la distance estimée et le CO2e total

## Travaux à faire

### Priorité haute

- exposer dans la réponse `/api/route` les horaires de départ et d'arrivée de chaque segment
- relier plus finement les correspondances aux données `transfers.txt`
- ajouter un test d'intégration HTTP complet sur `/api/route?departure_time=...`
- exposer le détail du CO2e par segment si l'UI en a besoin plus tard

### Priorité moyenne

- améliorer la gestion des erreurs quand une station est introuvable
- exposer dans la réponse l'horaire de départ et d'arrivée estimés
- mieux documenter les identifiants GTFS utilisés par le graphe
- documenter les conventions de nommage des nœuds `stop_id::route_id`

### Priorité basse

- nettoyer les logs et les messages de console
- ajouter un README au niveau racine qui renvoie vers ce dossier
- ajouter un schéma d'architecture du pipeline GTFS → graphe → itinéraire
- ajouter des exemples de réponses JSON pour `/api/route` et `/api/route/options`

## Notes

Ce backend a été refactoré pour rester modulaire et lisible sans changer l'objectif fonctionnel du projet. Les endpoints existants ont été conservés. L'évolution actuelle vise surtout à fiabiliser le démarrage, le cache et le calcul d'itinéraires temporels.
