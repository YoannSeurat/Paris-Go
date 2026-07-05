import json
from datetime import datetime, timezone

import requests

from config import API_KEY, PRIM_STOP_MONITORING_URL


def _to_stif_ref(stop_id: str) -> str:
    """Convertit un stop_id GTFS/IDFM en MonitoringRef PRIM.

    Formats GTFS rencontrés :
      - "IDFM:463079"                    → StopPoint (quai métro)
      - "IDFM:monomodalStopPlace:53783"  → StopArea  (station RER/train)

    L'API PRIM accepte :
      - STIF:StopPoint:Q:<id>:   pour un quai
      - STIF:StopArea:SP:<id>:   pour une zone de correspondance
    """
    if stop_id.startswith("STIF:"):
        return stop_id

    # Cas RER / train : "IDFM:monomodalStopPlace:<numérique>"
    if "monomodalStopPlace:" in stop_id:
        numeric_id = stop_id.split("monomodalStopPlace:")[-1].strip(":")
        return f"STIF:StopArea:SP:{numeric_id}:"

    # Cas métro standard : "IDFM:<numérique>"
    numeric_id = stop_id.replace("IDFM:", "").strip(":")
    return f"STIF:StopPoint:Q:{numeric_id}:"


def _to_stif_line_ref(route_id: str) -> str:
    if route_id.startswith("STIF:Line::"):
        return route_id
    numeric_id = route_id.replace("IDFM:", "").strip(":")
    return f"STIF:Line::{numeric_id}:"


def parse_siri_response(data: dict) -> list:
    results = []
    try:
        deliveries = data.get("Siri", {}).get("ServiceDelivery", {}).get("StopMonitoringDelivery", [])
        for delivery in deliveries:
            for visit in delivery.get("MonitoredStopVisit", []):
                journey = visit.get("MonitoredVehicleJourney", {})
                call = journey.get("MonitoredCall", {})
                results.append(
                    {
                        "line": journey.get("LineRef", {}).get("value", ""),
                        "destination": journey.get("DestinationName", [{}])[0].get("value", ""),
                        "expected": call.get("ExpectedDepartureTime", call.get("ExpectedArrivalTime", "")),
                        "aimed": call.get("AimedDepartureTime", call.get("AimedArrivalTime", "")),
                    }
                )
    except Exception as exc:
        print(f" Erreur de parsing SIRI : {exc}")
    return results


def fetch_realtime_departures(stop_id: str, line_id: str | None = None, debug: bool = False) -> list:
    monitoring_ref = _to_stif_ref(stop_id)
    params: dict = {"MonitoringRef": monitoring_ref}
    if line_id:
        params["LineRef"] = line_id
    headers = {"Accept": "application/json", "apikey": API_KEY.strip()}

    try:
        print(f" Appel API PRIM IDFM — MonitoringRef={monitoring_ref}...")
        response = requests.get(PRIM_STOP_MONITORING_URL, params=params, headers=headers, timeout=10)

        if response.status_code == 200:
            data = response.json()
            results = parse_siri_response(data)
            if not results and debug:
                print(json.dumps(data, indent=2, ensure_ascii=False))
            return results
        if response.status_code == 401:
            print(" Clé API invalide (401).")
        elif response.status_code == 429:
            print("  Quota dépassé (429).")
        else:
            print(f" Erreur API PRIM ({response.status_code})")
    except Exception as exc:
        print(f" Exception lors de l'appel API PRIM : {exc}")
    return []


def parse_expected_seconds(time_str: str) -> float | None:
    if not time_str:
        return None
    try:
        dt = datetime.fromisoformat(time_str)
        now = datetime.now(timezone.utc).astimezone(dt.tzinfo)
        delta = (dt - now).total_seconds()
        return max(delta, 0)
    except Exception:
        return None