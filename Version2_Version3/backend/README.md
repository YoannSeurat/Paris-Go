# Backend Paris'Go

Backend FastAPI du projet Paris'Go. Ce module constitue le moteur de calcul d'itinéraires métro basé sur les données GTFS d'Île-de-France Mobilités.

## Architecture du Projet

Le backend est structuré de manière modulaire :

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
- Calcul de l'empreinte carbone des trajets en différenciant métro (`3.8 gCO2e / voyageur-km`) et RER (`5.5 gCO2e / voyageur-km`)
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
cd Version2_Version3\backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 3. Installation des dépendances
```bash
pip install -r requirements.txt
```

### 4. Configuration (Optionnel)
Si l'accès à certaines API temps réel nécessite une clé, définissez-la dans une variable d'environnement :
```bash
export IDFM_API_KEY="votre_cle_api"
```
*Si aucune clé n'est fournie, le système bascule automatiquement en mode simulation.*

## Lancement du Serveur

### Mode Développement (Local)
Pour un développement standard sur votre machine locale :
```bash
uvicorn main:app --reload
```
*Accessible sur : `http://localhost:8000`*

### Mode Serveur / Déploiement (Réseau)
Pour rendre l'API accessible depuis d'autres machines (ex: frontend sur un autre PC, réseau local, ou via tunnel) :
```bash
# Écoute sur toutes les interfaces réseau (0.0.0.0)
uvicorn main:app --host 0.0.0.0 --port 8000
```
*Note : Assurez-vous que le port 8000 est ouvert dans le firewall (ex: `sudo ufw allow 8000`).*

### Mode Test Rapide (Sans Uvicorn manuel)
Certains scripts permettent un lancement direct (si configuré dans `main.py`) :
```bash
python main.py
```

## Documentation de l'API

Une fois le serveur lancé, la documentation interactive est disponible à :
- **Swagger UI :** `http://localhost:8000/docs`
- **ReDoc :** `http://localhost:8000/redoc`

### Endpoints Principaux

#### 1. Données du Réseau
- `GET /api/stations` : Liste toutes les stations du graphe.
- `GET /api/connectivity` : Vérifie si le réseau est connexe.
- `GET /api/edges` : Exporte la liste des arêtes (pour visualisation).

#### 2. Itinéraires (Cœur du système)
- `GET /api/route` : Calcule un itinéraire optimal.
  - Params : `source` (nom station), `target` (nom station), `departure_time` (ISO 8601, optionnel).
  - Exemple : `curl "http://localhost:8000/api/route?source=Nation&target=Châtelet&departure_time=2026-06-23T10:30:00Z"`
- `GET /api/route/options` : Propose plusieurs variantes de trajets.

#### 3. Temps Réel
- `GET /api/realtime/departures` : Prochains départs pour un arrêt donné.
  - Params : `stop_id`, `line_id`.

### Format des Réponses
Les réponses d'itinéraires incluent :
- `duration` : Temps total (secondes).
- `distance_km` : Distance estimée.
- `co2e_g` : Empreinte carbone totale.
- `legs` : Détail segment par segment (ligne, horaires, type).

## Gestion des Données (Cache)

Le backend stocke automatiquement les données dans le dossier `data/` à la racine du backend :
- `gtfs_latest.zip` : Archive brute téléchargée.
- `metro_graph.pkl` : Graphe sérialisé pour chargement rapide.
- `graph_meta.json` : Métadonnées de version.

*Au premier lancement, le téléchargement et le parsing peuvent prendre 1 à 3 minutes selon la connexion et le disque. Les lancements suivants sont quasi-instantanés.*

## Tests et Développement

### Vérification de la syntaxe
```bash
python3 -m py_compile main.py bootstrap.py graph_builder.py route_service.py
```

### Lancer les tests unitaires
```bash
pytest tests/ -v
```

## Limites et Travaux en Cours

- **Données Temps Réel :** Dépend de la disponibilité des API externes. Un mode de simulation est actif en cas d'indisponibilité.
- **Précision des correspondances :** Le calcul piéton est une estimation (4km/h). L'intégration fine de `transfers.txt` est en cours d'amélioration.
- **Performance :** Le premier chargement du graphe est coûteux en RAM (~2GB) et en CPU.

## Licence & Crédits

Projet réalisé dans le cadre du Mastercamp à l'Efrei Paris.
Données fournies par [Île-de-France Mobilités](https://data.iledefrance-mobilites.fr/).