<div align="center">
  <img src="Version2_Version3/frontend/public/logo.png" alt="Paris'Go logo" />
</div>
<br>

> **Auteur original :** Youssef Ait El Mahjoub  
> **Équipe Projet :** Yoann SEURAT, Mathieu MENDOUGA-NDZAMBANA, Mélia TANGUY, Leyan VERY, Daïf MOINDJIE

---

L’application est accessible sur **[paris-go.yoannseurat.com](https://paris-go.yoannseurat.com/)**.

Le frontend est publié sur GitHub Pages et communique avec une API hébergée séparément sur [paris-go-api.yoannseurat.com](https://paris-go-api.yoannseurat.com/).

---

### <img src="Version2_Version3/frontend/public/favicon_dark.png" alt="Paris'Go favicon" width="20" /> Lancement de la Version finale (Version 2 & 3)

#### 1. Backend

**Création et activation de l'environnement virtuel :**

* **Sous Windows (PowerShell) :**
```powershell
cd Version2_Version3/backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

* **Sous Windows (Invite de commandes / CMD) :**
```cmd
cd Version2_Version3\backend
python -m venv .venv
.\.venv\Scripts\activate.bat
pip install -r requirements.txt
```

* **Sous macOS / Linux :**
```bash
cd Version2_Version3/backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

**Configuration pour l'API temps réel PRIM :**
* *Option 1 : Via les variables d'environnement selon votre OS*
  - **Sous Windows (PowerShell) :**
  ```powershell
  $env:IDFM_API_KEY="votre_cle_api"
  ```
  - **Sous Windows (Invite de commandes / CMD) :**
  ```cmd
  set IDFM_API_KEY=votre_cle_api
  ```
  - **Sous MacOS / Linux :**
  ```bash
  export IDFM_API_KEY="votre_cle_api"
  ```
* *Option 2 : Créer un fichier `Version2_Version3/backend/api.env` et y coller `votre_cle_api`*

**Lancement du serveur :**
```bash
uvicorn main:app --reload
```
*(Le backend est alors accessible sur : `http://localhost:8000`)*

#### 2. Frontend
*(Commandes identiques sur tous les OS)*
```bash
cd Version2_Version3/frontend
npm install
npm run dev
```
L'application finale s'exécute sur : `http://localhost:5173`.

---

## <img src="Version2_Version3/frontend/public/favicon_dark.png" alt="Paris'Go favicon" width="20" /> Présentation du Projet


**Paris'Go** est une application web d'optimisation de la mobilité urbaine. L'objectif principal est de concevoir une solution interactive permettant aux usagers du métro parisien d'optimiser leurs trajets au quotidien en réduisant leur temps de déplacement et leur empreinte carbone, tout en s'adaptant aux perturbations en temps réel.

L'application cible deux profils d'utilisateurs distincts :
1. Les Parisiens réguliers : Ils connaissent le réseau de base, mais ont besoin de réactivité pour contourner les retards, les fermetures de stations et les incidents de ligne.
2. Les Visiteurs / Touristes : Ils ne connaissent pas le réseau et ont besoin de recommandations fiables, simples à suivre et incluant les temps de correspondance réels.

---

## <img src="Version2_Version3/frontend/public/favicon_dark.png" alt="Paris'Go favicon" width="20" /> Valeur Ajoutée du Projet

Face aux solutions existantes sur le marché, Paris'Go propose une combinaison unique de fonctionnalités clés :

| Fonctionnalités | CityMapper | Google Maps | Bonjour RATP | Paris'Go |
| :--- | :---: | :---: | :---: | :---: |
| **Calcul d'itinéraire le plus court** | ✅ | ✅ | ✅ | ✅ |
| **Annonce des stations fermées** | ❌ | ✅ | ✅ | ✅ |
| **Information retards en temps réel** | ❌ | ❌ | ✅ | ✅ |
| **Visualisation interactive du réseau** | ❌ | ❌ | ✅ | ✅ |
| **Calcul de l'empreinte carbone** | ❌ | ❌ | ❌ | ✅ |
| **Souveraineté des données** | ❌ | ❌ | ❌ | ✅ |

---

## <img src="Version2_Version3/frontend/public/favicon_dark.png" alt="Paris'Go favicon" width="20" /> Architecture Technique & Évolutions du Projet

Le projet a été développé de manière incrémentale en trois versions de complexité croissante, réparties dans deux répertoires principaux :

```
Paris-Go
 ┣ Version1
 ┃ ┣ backend
 ┃ ┗ frontend
 ┗ Version2_Version3
   ┣ backend
   ┣ data
   ┗ frontend
```

### 🔴 Version 1 : Graphe Statique Historique (1998 - 2002)
* **Données :** Chargement depuis les fichiers statiques `metro.txt` (stations et connexions physiques) et `pospoints.txt` (coordonnées en pixels pour l'affichage graphique).
* **Algorithmes :**
  - **Dijkstra :** Calcul du plus court chemin en temps (poids des arêtes statiques).
  - **Kruskal (MST) :** Calcul de l'Arbre Couvrant de Poids Minimum (ACPM) pour déterminer le réseau de métro minimal reliant toutes les stations, avec visualisation de sa propagation.
  - **BFS (Breadth-First Search) :** Vérification de la connexité globale du réseau.
* **Simplification :** Pas de prise en compte des horaires réels ni des temps de correspondance (supposés égaux à zéro).

### 🔴 Version 2 : Graphe Réel & Données Ouvertes (2024)
* **Données :** Intégration des fichiers GTFS d'Île-de-France Mobilités (IDFM) datés de mars 2024. Le graphe est construit sous forme de multi-graphe orienté (chaque arrêt physique est relié à son voisin direct sur la même ligne).
* **Traitement des Données :** Extraction des temps de parcours moyens à partir d'un trajet type (trip) pour chaque ligne de métro, éliminant le besoin de traiter les horaires complets de la journée.
* **Calcul Carbone :** Évaluation écologique basée sur la distance totale du trajet (facteur métrique standard).

### 🔴 Version 3 : Routage Temporel et Temps Réel (Version Finale)
* **Horaires Exacts (Routage Temporel) :** Respect strict des horaires réels de passage des rames selon l'heure de départ choisie par l'utilisateur.
* **Correspondances Complexes :** Intégration du fichier `transfers.txt` pour modéliser les vrais temps de correspondance à pied inter-stations. Si non disponible, utilisation de la formule de Haversine (coordonnées GPS lat/lon) pour évaluer la distance à pied, à une vitesse de marche moyenne de 4 km/h (avec 30s de battement).
* **Double Algorithme en Parallèle :** Lancement simultané des algorithmes Dijkstra et A (utilisant la distance géographique comme heuristique) pour les trajets longue distance, retenant le premier résultat disponible pour optimiser le temps de réponse sous les 3 secondes.
* **Intégration Temps Réel :** Connexion à l'API PRIM (IDFM) pour récupérer les perturbations actives et les prochains départs. En cas d'indisponibilité, le backend bascule sur un simulateur de trafic local robuste.
* **Cache Intelligent :** Cache de 60 secondes sur les requêtes d'incidents temps réel pour alléger les appels externes et stabiliser les performances de l'application.
* **Recherche par Adresses Libres (Géocodage) :** Saisie d'adresses de départ/arrivée quelconques. Le backend intègre l'API Adresse gouv.fr (BAN) avec un repli Nominatim pour géocoder les adresses, calcule la marche d'approche vers les stations les plus proches, et propose un itinéraire mixte (marche + métro) ou 100% à pied.
* **Info Trafic & Perturbations :** Interface de suivi en temps réel de l'état des lignes et des incidents en cours sur le réseau, alimentée par l'API PRIM.
* **Accessibilité PMR :** Prise en compte de l'accessibilité en fauteuil roulant pour chaque station et affichage d'indicateurs clairs pour les usagers à mobilité réduite.

---

## <img src="Version2_Version3/frontend/public/favicon_dark.png" alt="Paris'Go favicon" width="22" /> Stack Technique

### Backend (FastAPI / Python)
* **Framework :** FastAPI (pour son asynchronisme et sa documentation interactive Swagger intégrée).
* **Modélisation & Graphes :** NetworkX, Pandas (chargement efficace des données GTFS tabulaires).
* **Tests :** Pytest.

### Frontend (React / TypeScript)
* **Framework :** React 19 + Vite (pour un démarrage et un rafraîchissement instantané).
* **Cartographie :** Leaflet.js (`react-leaflet` pour l'intégration de la carte OpenStreetMap).
* **Design & UI :** Figma, Tailwind CSS, Lucide Icons, Shadcn UI / Radix UI.

---

## <img src="Version2_Version3/frontend/public/favicon_dark.png" alt="Paris'Go favicon" width="20" /> Bibliographie & Sources
Données GTFS et API Temps Réel : 
* [Plateforme d'Île-de-France Mobilités](https://data.iledefrance-mobilites.fr/) 
* [Plateforme des mobilités de l'API PRIM](https://prim.iledefrance-mobilites.fr/fr) 
* [Plateforme du Ministère des Transports](https://transport.data.gouv.fr) 
