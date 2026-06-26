# Backend Paris'Go

Backend FastAPI du projet Paris'Go. Ce module constitue le moteur de calcul d'itinéraires métro basé sur les données GTFS d'Île-de-France Mobilités.

## Architecture du Projet

Le backend est structuré de manière modulaire :

| Fichier | Rôle |
| :--- | :--- |
| `main.py` | Point d'entrée FastAPI, configuration CORS, routes HTTP et gestion du cycle de vie (`lifespan`). |
| `bootstrap.py` | Initialisation : chargement du cache GTFS et construction du graphe en mémoire. |
| `gtfs_service.py` | Gestion du cache local, téléchargement des données, validation des mises à jour (`Last-Modified`). |
| `graph_builder.py` | Construction du graphe (nœuds/arêtes), calcul des poids et gestion des options de trajet. |
| `route_service.py` | Composition des réponses JSON d'itinéraires (formatage des legs, temps, CO2). |
| `realtime_api.py` | Connecteur vers les API externes (IDFM/PRIM) pour les départs en temps réel. |
| `temporal_routing.py` | Cœur algorithmique : routage temporel, calcul des correspondances et attentes. |
| `schemas.py` | Définition des modèles de données Pydantic (validation des entrées/sorties). |

## Fonctionnalités Implémentées

- **Moteur Temporel :** Calcul d'itinéraires (Dijkstra) prenant en compte l'heure de départ réelle et les horaires GTFS.
- **Cache Intelligent :** Stockage local des données GTFS (`data/`) avec vérification de fraîcheur automatique.
- **Calculs Avancés :**
  - Correspondances à pied (vitesse moyenne 4 km/h).
  - Empreinte carbone (`3.8 gCO2e / voyageur-km`).
  - Vérification de la connexité du réseau.
- **API RESTful :** Endpoints documentés (Swagger/ReDoc) pour les stations, trajets et outils réseau.

## Installation & Démarrage (Linux/Unix)

### 1. Prérequis
Assurez-vous d'avoir Python 3.8+ et `pip` installés.
```bash
python3 --version
pip3 --version
```

### 2. Clonage et Préparation
```bash
# Se placer dans le dossier du backend
cd Version2_Version3/backend

# Création de l'environnement virtuel (Recommandé pour isoler les dépendances)
python3 -m venv .venv

# Activation de l'environnement
source .venv/bin/activate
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