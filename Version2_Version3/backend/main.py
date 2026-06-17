import requests
import pandas as pd
import zipfile
import io
import os
import json
import time
from datetime import datetime

# --- CONFIGURATION ---
# URL du GTFS Statique IDFM (Mise à jour hebdo)
# Source: https://data.iledefrance-mobilites.fr/explore/dataset/offre-horaires-tc-gtfs-idfm/information/
GTFS_URL = "https://eu.ftp.opendatasoft.com/stif/GTFS/IDFM-gtfs.zip"

# URL de l'API Temps Réel (Point d'Accès National)
# Documentation: https://doc.transport.data.gouv.fr/
API_BASE_URL = "https://transport.data.gouv.fr/api/stop_points"

with open(os.path.dirname(os.path.abspath(__file__)) + "\\api.env", "r") as f:
    API_KEY = f.readline()

# ID de station pour le test (Ex: Châtelet - Les Halles)
TEST_STOP_ID = "STIF:StopPoint:Q:463079:"

# --- CACHE CONFIGURATION ---
# Dossier de cache relatif au script (remontée d'un niveau puis /data)
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data')
CACHE_META_FILE = os.path.join(CACHE_DIR, 'gtfs_meta.json')
FILES_TO_LOAD = ['stops.txt', 'routes.txt', 'trips.txt', 'stop_times.txt', 'transfers.txt']


def ensure_cache_dir():
    """Crée le dossier de cache s'il n'existe pas."""
    os.makedirs(CACHE_DIR, exist_ok=True)


def get_remote_last_modified() -> str | None:
    """
    Récupère la date de dernière modification du fichier GTFS distant
    via un HEAD request (sans télécharger le fichier).
    Retourne la valeur du header 'Last-Modified' ou None en cas d'échec.
    """
    try:
        response = requests.head(GTFS_URL, timeout=10)
        response.raise_for_status()
        last_modified = response.headers.get('Last-Modified')
        if last_modified:
            print(f" Date distante du GTFS : {last_modified}")
        return last_modified
    except Exception as e:
        print(f"  Impossible de vérifier la date distante : {e}")
        return None


def load_cache_meta() -> dict:
    """
    Charge les métadonnées du cache local (date de téléchargement, Last-Modified distant).
    Retourne un dict vide si le fichier n'existe pas.
    """
    if os.path.exists(CACHE_META_FILE):
        try:
            with open(CACHE_META_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            print(f"  Impossible de lire le fichier meta : {e}")
    return {}


def save_cache_meta(last_modified: str):
    """Sauvegarde les métadonnées du cache (date distante + date locale du téléchargement)."""
    meta = {
        'last_modified': last_modified,
        'downloaded_at': datetime.now().isoformat(),
    }
    with open(CACHE_META_FILE, 'w', encoding='utf-8') as f:
        json.dump(meta, f, indent=2)
    print(f" Métadonnées du cache sauvegardées dans {CACHE_META_FILE}")


def cache_is_valid(remote_last_modified: str | None) -> bool:
    """
    Vérifie si le cache local est à jour en comparant le header Last-Modified
    distant avec celui enregistré lors du dernier téléchargement.

    Retourne True si le cache est valide (pas besoin de re-télécharger).
    """
    # Vérifier que tous les fichiers CSV existent dans le cache
    for name in FILES_TO_LOAD:
        csv_path = os.path.join(CACHE_DIR, name.replace('.txt', '.csv'))
        if not os.path.exists(csv_path):
            print(f" Fichier manquant dans le cache : {name}")
            return False

    # Si on n'a pas pu récupérer la date distante, on se fie au cache existant
    if remote_last_modified is None:
        print("  Date distante indisponible — utilisation du cache existant.")
        return True

    meta = load_cache_meta()
    cached_last_modified = meta.get('last_modified')

    if cached_last_modified and cached_last_modified == remote_last_modified:
        print(f" Cache à jour (Last-Modified : {cached_last_modified})")
        return True

    print(f" Cache périmé — ancienne date : {cached_last_modified or 'inconnue'}")
    return False


def load_from_cache() -> dict:
    """
    Charge les DataFrames depuis les CSV locaux dans ../data/.
    Retourne un dictionnaire {nom_fichier: DataFrame}.
    """
    print(" Chargement des données depuis le cache local...")
    dataframes = {}
    for file_name in FILES_TO_LOAD:
        csv_path = os.path.join(CACHE_DIR, file_name.replace('.txt', '.csv'))
        df = pd.read_csv(csv_path, low_memory=False)
        key = file_name.replace('.txt', '')
        dataframes[key] = df
        print(f"    Chargé depuis cache : {file_name} ({len(df)} lignes)")
    return dataframes


def save_to_cache(dataframes: dict):
    """
    Sauvegarde les DataFrames en CSV dans ../data/ pour les réutiliser.
    """
    print(" Sauvegarde des données dans le cache local...")
    for key, df in dataframes.items():
        csv_path = os.path.join(CACHE_DIR, f"{key}.csv")
        df.to_csv(csv_path, index=False)
        print(f"    Sauvegardé : {key}.csv ({len(df)} lignes)")


def download_gtfs() -> dict | None:
    """
    Télécharge le fichier GTFS depuis le serveur distant, l'extrait et retourne
    un dictionnaire de DataFrames. Sauvegarde aussi les CSV en cache.
    """
    print(" Téléchargement du fichier GTFS statique (peut être lourd ~100Mo+)...")

    try:
        response = requests.get(GTFS_URL, timeout=120)
        response.raise_for_status()

        with zipfile.ZipFile(io.BytesIO(response.content)) as z:
            print(" Extraction des fichiers...")
            dataframes = {}

            for file_name in z.namelist():
                if any(file_name.endswith(f) for f in FILES_TO_LOAD):
                    df = pd.read_csv(z.open(file_name), low_memory=False)
                    key = file_name.replace('.txt', '')
                    dataframes[key] = df
                    print(f"    Extrait : {file_name} ({len(df)} lignes)")

        return dataframes

    except Exception as e:
        print(f" Erreur lors du téléchargement du GTFS : {e}")
        return None


def fetch_static_gtfs() -> dict | None:
    """
    Point d'entrée principal pour obtenir les données GTFS.
    - Si le cache local est à jour → charge depuis ../data/ (rapide)
    - Sinon → télécharge depuis le serveur, sauvegarde en cache, puis retourne les données
    """
    ensure_cache_dir()

    # 1. Vérifier la date distante (HEAD request léger)
    remote_last_modified = get_remote_last_modified()

    # 2. Cache valide ? → chargement local
    if cache_is_valid(remote_last_modified):
        return load_from_cache()

    # 3. Cache périmé ou absent → téléchargement complet
    dataframes = download_gtfs()
    if dataframes is None:
        # Téléchargement échoué : fallback sur le cache existant s'il y en a un
        meta = load_cache_meta()
        if meta:
            print("  Téléchargement échoué — utilisation du cache existant (potentiellement périmé).")
            return load_from_cache()
        return None

    # 4. Sauvegarder les nouvelles données + mettre à jour les métadonnées
    save_to_cache(dataframes)
    if remote_last_modified:
        save_cache_meta(remote_last_modified)

    return dataframes


# ---------------------------------------------------------------------------
# API Temps Réel — PRIM Île-de-France Mobilités (SIRI Lite)
# Doc : https://prim.iledefrance-mobilites.fr/marketplace/stop-monitoring
# Compte PRIM requis. Clé API à mettre dans api.env (lue au démarrage).
# Quota : 1 000 000 requêtes / jour.
# ---------------------------------------------------------------------------

# URL du endpoint Stop Monitoring IDFM
PRIM_STOP_MONITORING_URL = "https://prim.iledefrance-mobilites.fr/marketplace/stop-monitoring"


def _to_stif_ref(stop_id: str) -> str:
    """
    Convertit un identifiant d'arrêt en format STIF long attendu par PRIM.

    PRIM accepte UNIQUEMENT le format :  "STIF:StopPoint:Q:{id}:"
    Les formats suivants sont convertis automatiquement :
      - "IDFM:463079"   → "STIF:StopPoint:Q:463079:"
      - "463079"        → "STIF:StopPoint:Q:463079:"
      - "STIF:StopPoint:Q:463079:"  → inchangé (déjà correct)

    L'ID numérique se trouve dans le GTFS IDFM : colonne `stop_id` de stops.txt,
    en retirant le préfixe "IDFM:".
    """
    if stop_id.startswith("STIF:StopPoint:Q:"):
        return stop_id  # déjà au bon format
    numeric_id = stop_id.replace("IDFM:", "").strip(":")
    return f"STIF:StopPoint:Q:{numeric_id}:"


def fetch_realtime_departures(stop_id: str, line_id: str | None = None, debug: bool = False) -> list:
    """
    Récupère les prochains passages en temps réel pour un arrêt donné,
    via l'API SIRI Lite Stop Monitoring du portail PRIM (Île-de-France Mobilités).

    :param stop_id:  ID de l'arrêt dans n'importe quel format IDFM :
                     "IDFM:463079", "463079" ou "STIF:StopPoint:Q:463079:"
    :param line_id:  Optionnel — filtre par ligne (ex: "IDFM:C01371")
    :param debug:    Si True, affiche la réponse SIRI brète complète en cas d'erreur
    :return:         Liste de dicts avec les clés : line, destination, delay_seconds, real_time.
    """
    monitoring_ref = _to_stif_ref(stop_id)

    params: dict = {
        "MonitoringRef": monitoring_ref,
        # Paramètres optionnels utiles :
        # "MaximumStopVisits": 10,       # Nombre max de passages retournés
        # "PreviewInterval": "PT30M",    # Fenêtre de temps (ISO 8601 duration)
    }
    if line_id:
        # La ligne doit aussi être au format STIF : "STIF:Line::C01371:"
        params["LineRef"] = line_id

    headers = {
        "Accept": "application/json",
        "apikey": API_KEY.strip(),
    }

    try:
        print(f" Appel API PRIM IDFM — MonitoringRef={monitoring_ref}...")
        response = requests.get(
            PRIM_STOP_MONITORING_URL,
            params=params,
            headers=headers,
            timeout=10,
        )

        if response.status_code == 200:
            data = response.json()
            results = parse_siri_response(data)
            if not results and debug:
                print("  Réponse 200 mais aucun passage trouvé. Réponse SIRI brute :")
                print(json.dumps(data, indent=2, ensure_ascii=False))
            return results

        # --- Gestion des erreurs HTTP ---
        elif response.status_code == 401:
            print(" Clé API invalide ou absente (401). Vérifiez api.env et votre compte PRIM.")
        elif response.status_code == 429:
            print("  Quota dépassé (429). Attendez avant de re-requêter.")
        else:
            # PRIM retourne parfois du SIRI dans le corps même en 400 (erreur sémantique)
            # On affiche toujours la réponse complète pour faciliter le diagnostic
            print(f" Erreur API PRIM ({response.status_code})")
            try:
                siri_error = response.json()
                # Extraire le message d'erreur SIRI si présent
                deliveries = (
                    siri_error.get("Siri", {})
                              .get("ServiceDelivery", {})
                              .get("StopMonitoringDelivery", [{}])
                )
                for d in deliveries:
                    status = d.get("Status", "?")
                    error_condition = d.get("ErrorCondition", {})
                    error_text = (
                        error_condition.get("Description", {}).get("value")
                        or error_condition.get("OtherError", {}).get("ErrorText")
                        or str(error_condition)
                    )
                    print(f"   SIRI Status : {status}")
                    if error_text:
                        print(f"   SIRI Erreur : {error_text}")
                if debug:
                    print("   Réponse complète :")
                    print(json.dumps(siri_error, indent=2, ensure_ascii=False))
            except Exception:
                print(f"   Réponse brute : {response.text}")

        return []

    except requests.exceptions.Timeout:
        print("  Timeout — le serveur PRIM n'a pas répondu dans les 10s.")
        return []
    except Exception as e:
        print(f"  Impossible de joindre l'API PRIM: {e}")
        return []


def parse_siri_response(data: dict) -> list:
    """
    Extrait les passages depuis une réponse SIRI Lite PRIM IDFM.

    Particularités de la réponse PRIM (différentes du SIRI générique) :
    - LineRef, DestinationName, etc. sont des objets {"value": "..."} et non des strings
    - AimedDepartureTime est souvent absent ; on utilise DepartureStatus à la place
    - Le retard est 0 quand DepartureStatus == "onTime" ; sinon on calcule si les deux
      timestamps sont présents.
    """
    results = []
    try:
        deliveries = (
            data.get('Siri', {})
                .get('ServiceDelivery', {})
                .get('StopMonitoringDelivery', [])
        )
        for delivery in deliveries:
            for visit in delivery.get('MonitoredStopVisit', []):
                journey = visit.get('MonitoredVehicleJourney', {})
                call    = journey.get('MonitoredCall', {})   # MonitoredCall est dans journey, pas dans visit

                # LineRef est un objet {"value": "STIF:Line::C01381:"}
                line_raw = journey.get('LineRef', {})
                line_ref = line_raw.get('value', '') if isinstance(line_raw, dict) else str(line_raw)
                # On extrait juste l'ID court : "STIF:Line::C01381:" → "C01381"
                line_short = line_ref.split('::')[-1].rstrip(':') if '::' in line_ref else line_ref

                # DestinationName est une liste d'objets {"value": "..."}
                dest_list   = journey.get('DestinationName', [])
                destination = dest_list[0].get('value', 'Inconnu') if dest_list else 'Inconnu'

                dir_list  = journey.get('DirectionName', [])
                direction = dir_list[0].get('value', '') if dir_list else ''

                stop_list = call.get('StopPointName', [])
                stop_name = stop_list[0].get('value', '') if stop_list else ''

                at_stop = call.get('VehicleAtStop', False)

                # Horaires
                expected_time = call.get('ExpectedDepartureTime') or call.get('ExpectedArrivalTime')
                aimed_time    = call.get('AimedDepartureTime')    or call.get('AimedArrivalTime')
                dep_status    = call.get('DepartureStatus', '')  # "onTime", "delayed", ...

                # Minutes restantes avant depart
                minutes_left = None
                if expected_time:
                    try:
                        from datetime import timezone
                        exp_dt = datetime.fromisoformat(expected_time.replace('Z', '+00:00'))
                        minutes_left = max(0, int((exp_dt - datetime.now(tz=timezone.utc)).total_seconds() / 60))
                    except Exception:
                        pass

                # Calcul du retard
                if aimed_time and expected_time:
                    delay = calculate_delay(expected_time, aimed_time)
                elif dep_status.lower() == 'ontime':
                    delay = 0
                else:
                    delay = None  # delayed sans timestamp precis

                if expected_time:
                    results.append({
                        "line":          line_short,
                        "destination":   destination,
                        "direction":     direction,
                        "stop_name":     stop_name,
                        "expected_time": expected_time,
                        "minutes_left":  minutes_left,
                        "delay_seconds": delay,
                        "dep_status":    dep_status,
                        "at_stop":       at_stop,
                        "real_time":     True,
                    })
    except Exception as e:
        print(f"Erreur de parsing SIRI: {e}")
    return results


def calculate_delay(expected_time_str: str, aimed_time_str: str) -> int:
    """
    Calcule le retard en secondes entre l'heure réelle (expected) et l'heure théorique (aimed).

    Args:
        expected_time_str: Heure réelle de départ  (ex: "2026-06-16T14:35:00+02:00")
        aimed_time_str:    Heure théorique de départ (ex: "2026-06-16T14:32:00+02:00")

    Returns:
        Retard en secondes (positif = retard, négatif = avance, 0 = à l'heure ou erreur)
    """
    if not expected_time_str or not aimed_time_str:
        return 0

    def parse_iso_date(date_str: str) -> datetime:
        return datetime.fromisoformat(date_str.replace('Z', '+00:00'))

    try:
        return int((parse_iso_date(expected_time_str) - parse_iso_date(aimed_time_str)).total_seconds())
    except ValueError as e:
        print(f"  Erreur de format de date : {e} | expected={expected_time_str} aimed={aimed_time_str}")
        return 0
    except Exception as e:
        print(f" Erreur inattendue lors du calcul du retard : {e}")
        return 0


# ---------------------------------------------------------------------------
# Traitement du graphe
# ---------------------------------------------------------------------------

def process_graph_data(gtfs_data: dict) -> dict | None:
    """Transforme les DataFrames bruts en structures utilisables pour le graphe (métro uniquement)."""
    if not gtfs_data:
        return None

    stops = gtfs_data['stops']
    routes = gtfs_data['routes']
    stop_times = gtfs_data['stop_times']
    trips = gtfs_data['trips']

    # Filtrer uniquement le Métro (route_type = 1 dans GTFS IDFM)
    metro_routes = routes[routes['route_type'] == 1]
    metro_route_ids = set(metro_routes['route_id'])
    print(f"{len(metro_routes)} lignes de métro identifiées.")

    metro_trips = trips[trips['route_id'].isin(metro_route_ids)]
    metro_trip_ids = set(metro_trips['trip_id'])

    metro_stop_times = stop_times[stop_times['trip_id'].isin(metro_trip_ids)].copy()
    print(f"  {len(metro_stop_times)} passages de métro extraits pour calcul des durées.")

    def time_to_seconds(t_str: str) -> int:
        try:
            h, m, s = map(int, str(t_str).split(':'))
            return h * 3600 + m * 60 + s
        except Exception:
            return 0

    metro_stop_times['arrival_sec'] = metro_stop_times['arrival_time'].apply(time_to_seconds)
    metro_stop_times['departure_sec'] = metro_stop_times['departure_time'].apply(time_to_seconds)

    return {
        'stops': stops,
        'routes': metro_routes,
        'stop_times': metro_stop_times,
        'trips': metro_trips,
    }


# ---------------------------------------------------------------------------
# Point d'entrée
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    # 1. Charger les données statiques (cache local si dispo et à jour, sinon téléchargement)
    gtfs_raw = fetch_static_gtfs()

    if gtfs_raw:
        # 2. Pré-traiter pour le graphe
        graph_data = process_graph_data(gtfs_raw)

        if graph_data:
            print("\n--- APERÇU DES DONNÉES ---")
            print(f"Stations totales : {len(graph_data['stops'])}")
            print(f"Exemple de station : {graph_data['stops'].iloc[0]['stop_name']}")

            while True:
                # 3. Tester le fetch Temps Réel
                realtime_data = fetch_realtime_departures(TEST_STOP_ID, debug=True)

                print(f"\n--- TEMPS RÉEL {datetime.now().strftime('%H:%M:%S')} — {TEST_STOP_ID} ---")
                if not realtime_data:
                    print("  (aucun passage disponible)")
                for dep in realtime_data:
                    line     = dep.get('line', '?')
                    dest     = dep.get('destination', '?')
                    mins     = dep.get('minutes_left')
                    delay    = dep.get('delay_seconds')
                    at_stop  = dep.get('at_stop', False)
                    expected = dep.get('expected_time', '')[:19].replace('T', ' ')

                    if at_stop:
                        time_str = "à quai   "
                    elif mins == 0:
                        time_str = "à l'arrêt   "
                    elif mins is not None:
                        time_str = f"dans {mins:>2} min  "
                    else:
                        time_str = expected

                    if at_stop:
                        status_icon = ""
                    elif delay is None:
                        status_icon = f" {dep.get('dep_status', '?')}"
                    elif delay > 60:
                        status_icon = f"+{delay//60}min{delay%60:02d}s"
                    elif delay < -30:
                        status_icon = f"-{abs(delay)//60}min{abs(delay)%60:02d}s"
                    else:
                        status_icon = ""

                    print(f"  Ligne {line:>6}  →  {dest:<30} {time_str}  {status_icon}")

                time.sleep(5)

            print("\n Données prêtes pour la construction du graphe et l'algo Dijkstra !")
        else:
            print(" Échec du pré-traitement des données.")
    else:
        print(" Impossible de charger les données statiques. Vérifiez votre connexion.")