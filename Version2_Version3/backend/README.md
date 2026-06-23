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
- Chargement du graphe métro depuis les données GTFS
- Endpoints pour stations, arêtes, connectivité, départs temps réel et itinéraires
- Plusieurs options de trajet via `/api/route/options`
- Paramètre `departure_time` accepté sur `/api/route`

### Limites connues

Le moteur temporel est encore partiel:

- la prise en compte des horaires GTFS n'est pas encore complète dans la recherche de chemin
- les correspondances utilisent une estimation à pied basée sur la distance géographique et une vitesse moyenne de 4 km/h
- la recomputation réellement schedule-aware du meilleur chemin reste à finaliser
- l'intégration fine des prochains départs GTFS par segment est encore à renforcer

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

### Exemple

```bash
curl "http://localhost:8000/api/route?source=Nation&target=Ch%C3%A2telet&departure_time=2026-06-23T10:30:00Z"
```

## Architecture de données

Le graphe utilise un modèle `station × ligne`:

- chaque nœud représente une station sur une ligne donnée
- les arêtes `travel` représentent les trajets entre deux stations d'une même ligne
- les arêtes `transfer` représentent les correspondances entre lignes au sein d'une station physique

## Cache

Le backend conserve les données GTFS dans le dossier `data/`:

- CSV extraits du GTFS
- `graph_meta.json`
- `metro_graph.pkl`

Le cache est validé à partir du `Last-Modified` distant lorsque l'en-tête est disponible.

## Développement

### Vérification rapide

```powershell
python -m py_compile main.py bootstrap.py config.py gtfs_service.py realtime_api.py route_service.py schemas.py graph_builder.py temporal_routing.py
```

### Logs utiles

- le chargement GTFS affiche les fichiers extraits
- le graphe affiche le nombre de nœuds et d'arêtes
- les requêtes `/api/route` peuvent échouer si une station n'existe pas dans les données importées ou si le graphe ne contient pas de chemin entre les deux stations

## Travaux à faire

### Priorité haute

- rendre la recherche d'itinéraire réellement schedule-aware de bout en bout
- utiliser les horaires GTFS pour calculer l'attente au prochain départ
- propager proprement `departure_time` dans le calcul du chemin
- enrichir les temps de correspondance avec les données `transfers.txt` quand elles existent

### Priorité moyenne

- ajouter des tests d'intégration sur `/api/route`
- améliorer la gestion des erreurs quand une station est introuvable
- exposer dans la réponse l'horaire de départ et d'arrivée estimés
- mieux documenter les identifiants GTFS utilisés par le graphe

### Priorité basse

- nettoyer les logs et les messages de console
- ajouter un README au niveau racine qui renvoie vers ce dossier
- ajouter un schéma d'architecture du pipeline GTFS → graphe → itinéraire

## Notes

Ce backend a été refactoré pour rester modulaire et lisible sans changer l'objectif fonctionnel du projet. Les endpoints existants ont été conservés, et l'évolution actuelle vise surtout à fiabiliser le démarrage, le cache et le calcul d'itinéraires.
