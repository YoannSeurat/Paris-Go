"""
traffic_service.py

Service de récupération, de filtrage et de mise en cache des informations trafic (perturbations)
depuis l'API PRIM d'Île-de-France Mobilités.
"""

import time
import re
import html as html_module
import threading
from typing import Dict, List, Set, Tuple, Any
import requests

from config import API_KEY

# Configuration du cache
CACHE_TTL_SECONDS = 300  # 5 minutes
LINE_REPORTS_URLS = [
    "https://prim.iledefrance-mobilites.fr/marketplace/v2/navitia/commercial_modes/commercial_mode:Metro/line_reports",
    "https://prim.iledefrance-mobilites.fr/marketplace/v2/navitia/commercial_modes/commercial_mode:RapidTransit/line_reports",
]

# Cache global thread-safe
_cache_data: List[Dict[str, Any]] = []
_cache_expires_at: float = 0.0
_cache_lock = threading.Lock()


def clear_cache() -> None:
    """Invalide le cache des perturbations (utile après rafraîchissement GTFS)."""
    global _cache_data, _cache_expires_at
    with _cache_lock:
        _cache_data = []
        _cache_expires_at = 0.0


# Phrases boilerplate SNCF/IDFM à supprimer des messages de perturbation
_BOILERPLATE_PATTERNS: list[re.Pattern] = [
    # Conseils de préparation de trajet
    re.compile(
        r"Pour pr[\u00e9e]parer votre trajet.*?appli de mobilit[\u00e9e]\.",
        re.DOTALL | re.IGNORECASE,
    ),
    # Lien vers le fil X / Twitter
    re.compile(
        r"Pour plus d.informations sur cette perturbation,\s*consultez le fil X[^.]*\.",
        re.IGNORECASE,
    ),
    # Référence aux horaires la veille à 17h (avec ou sans point final / guillemet)
    re.compile(
        r'Retrouvez les horaires des trains qui circuleront la veille[^"]*("[^"]*")?',
        re.IGNORECASE,
    ),
    # Ligne "Motif :" jusqu'à la fin de ligne ou point
    re.compile(
        r"Motif\s*:\s*[^\n]+",
        re.IGNORECASE,
    ),
]


def clean_html(text: str) -> str:
    """Nettoie le texte HTML en texte lisible et retire les phrases boilerplate SNCF."""
    if not text:
        return ""
    # 1. Remplacer les balises <br> par des sauts de ligne
    text = re.sub(r"<br\s*/?>", "\n", text)
    # 2. Supprimer toutes les autres balises HTML
    text = re.sub(r"<[^>]+>", "", text)
    # 3. Décoder toutes les entités HTML (&#233; → é, &amp; → &, etc.)
    text = html_module.unescape(text)
    # 4. Supprimer les phrases boilerplate récurrentes
    for pattern in _BOILERPLATE_PATTERNS:
        text = pattern.sub("", text)
    # 5. Normaliser les espaces / sauts de ligne multiples
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_messages(disruption: Dict[str, Any]) -> Tuple[str, str]:
    """
    Extrait le titre et le détail à partir des messages d'une perturbation.
    - Le titre est recherché dans le canal 'titre' ou 'notification' ou 'sms'.
    - Le détail est recherché dans le canal 'moteur' ou 'web' ou 'email'.
    """
    messages = disruption.get("messages", [])
    title = ""
    detail = ""

    # Dictionnaire de priorité pour les messages
    title_candidates = {}
    detail_candidates = {}

    for msg in messages:
        channel_name = msg.get("channel", {}).get("name", "")
        text = msg.get("text", "")
        if not text:
            continue

        if channel_name == "titre":
            title_candidates[1] = text
        elif channel_name in ("notification", "sms"):
            title_candidates[2] = text
        elif channel_name == "moteur":
            detail_candidates[1] = text
        elif channel_name in ("web", "email"):
            detail_candidates[2] = text

    # Sélection des meilleurs candidats
    if title_candidates:
        title = title_candidates[min(title_candidates.keys())]
    if detail_candidates:
        detail = detail_candidates[min(detail_candidates.keys())]

    # Fallbacks si certains messages manquent
    if not title and messages:
        title = messages[0].get("text", "")
    if not detail:
        detail = title

    return clean_html(title), clean_html(detail)


def get_traffic_reports(graph_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Récupère, filtre et renvoie les perturbations de trafic affectant le réseau de métro.
    Gère un cache interne de 5 minutes.
    """
    global _cache_data, _cache_expires_at

    now = time.monotonic()

    with _cache_lock:
        if now < _cache_expires_at:
            return _cache_data

    # Construction des sets d'identifiants métro depuis le GTFS
    metro_route_ids: Set[str] = set()
    metro_stop_ids: Set[str] = set()
    route_short_names: Dict[str, str] = {}

    if graph_data:
        routes_df = graph_data.get("routes")
        stops_df = graph_data.get("stops")

        if routes_df is not None:
            metro_route_ids = set(routes_df["route_id"].unique())
            route_short_names = routes_df.set_index("route_id")["route_short_name"].astype(str).to_dict()

        if stops_df is not None:
            metro_stop_ids = set(stops_df["stop_id"].unique())

    # Appel de l'API PRIM
    headers = {
        "Accept": "application/json",
        "apikey": API_KEY.strip()
    }
    params = {
        "disable_geojson": "true",
        "count": 200
    }

    try:
        print("[TRAFFIC SERVICE] Appel de l'API PRIM line_reports (Métro + RER)...")

        all_disruptions: List[Dict[str, Any]] = []
        for url in LINE_REPORTS_URLS:
            resp = requests.get(url, headers=headers, params=params, timeout=15)
            if resp.status_code == 200:
                all_disruptions.extend(resp.json().get("disruptions", []))
            else:
                print(f"[TRAFFIC SERVICE] Erreur API PRIM ({resp.status_code}) pour {url}")

        if all_disruptions:
            disruptions = all_disruptions
            filtered_reports = []
            seen_ids = set()

            for disruption in disruptions:
                disruption_id = disruption.get("id", "")
                if not disruption_id or disruption_id in seen_ids:
                    continue

                # Filtrer par statut (ignorer les perturbations passées)
                status = disruption.get("status", "active")
                if status == "past":
                    continue

                impacted_objects = disruption.get("impacted_objects", [])
                metro_impacted_objects = []

                for obj in impacted_objects:
                    pt_obj = obj.get("pt_object", {})
                    if not pt_obj:
                        continue

                    raw_id = pt_obj.get("id", "")
                    obj_type = pt_obj.get("embedded_type", "")

                    stripped_id = raw_id
                    is_metro_impact = False
                    mapped_name = pt_obj.get("name", "")

                    if obj_type == "line":
                        if raw_id.startswith("line:"):
                            stripped_id = raw_id[5:]
                        if stripped_id in metro_route_ids:
                            is_metro_impact = True
                            # Utiliser le nom court propre du GTFS (ex: "13" au lieu de "RATP Métro 13")
                            mapped_name = route_short_names.get(stripped_id, mapped_name)

                    elif obj_type == "stop_area":
                        if raw_id.startswith("stop_area:"):
                            stripped_id = raw_id[10:]
                        if stripped_id in metro_stop_ids:
                            is_metro_impact = True

                    elif obj_type == "stop_point":
                        if raw_id.startswith("stop_point:"):
                            stripped_id = raw_id[11:]
                        if stripped_id in metro_stop_ids:
                            is_metro_impact = True

                    if is_metro_impact:
                        metro_impacted_objects.append({
                            "id": stripped_id,
                            "name": mapped_name,
                            "type": obj_type
                        })

                # Si au moins un objet impacté appartient au métro, on garde la perturbation
                if metro_impacted_objects:
                    seen_ids.add(disruption_id)
                    title, detail = extract_messages(disruption)
                    severity = disruption.get("severity", {})

                    filtered_reports.append({
                        "id": disruption.get("id", ""),
                        "status": status,
                        "cause": disruption.get("cause", "incident"),
                        "severity": {
                            "name": severity.get("name", "perturbée"),
                            "effect": severity.get("effect", "UNKNOWN_EFFECT"),
                            "color": severity.get("color", "#EF662F"),
                            "priority": severity.get("priority", 30)
                        },
                        "title": title,
                        "detail": detail,
                        "impacted_objects": metro_impacted_objects,
                        "updated_at": disruption.get("updated_at", "")
                    })

            with _cache_lock:
                _cache_data = filtered_reports
                _cache_expires_at = time.monotonic() + CACHE_TTL_SECONDS
                print(f"[TRAFFIC SERVICE] Cache mis à jour avec {len(filtered_reports)} alertes (Métro + RER).")

            return filtered_reports
        else:
            print("[TRAFFIC SERVICE] Aucune perturbation reçue des APIs PRIM.")
    except Exception as exc:
        print(f"[TRAFFIC SERVICE] Exception lors de l'appel de l'API : {exc}")

    # Fallback sur le cache existant même s'il est expiré en cas d'erreur réseau
    with _cache_lock:
        return _cache_data
