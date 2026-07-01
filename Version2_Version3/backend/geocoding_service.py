"""
geocoding_service.py

Transforme une adresse texte en coordonnées géographiques (lat, lon).

Deux sources utilisées en cascade :
  1. API Adresse data.gouv.fr — précise pour les adresses françaises, sans clé
  2. Nominatim (OpenStreetMap)  — fallback international, sans clé

Les deux sont gratuites et ne nécessitent aucune configuration.
"""

from dataclasses import dataclass
import requests

# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------

@dataclass
class GeocodedAddress:
    label: str              # adresse normalisée retournée par l'API
    lat: float
    lon: float
    score: float            # confiance 0-1 (API gouv) ou 1.0 (Nominatim)
    city: str = ""
    postcode: str = ""


# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------

GOUV_API_URL      = "https://api-adresse.data.gouv.fr/search/"
NOMINATIM_API_URL = "https://nominatim.openstreetmap.org/search"
REQUEST_TIMEOUT   = 8   # secondes
NOMINATIM_HEADERS = {"User-Agent": "ParisGo/1.0 (contact@parisgo.local)"}

# Bounding box Île-de-France pour restreindre les résultats Nominatim
IDF_VIEWBOX = "1.4,49.2,3.6,48.0"   # lon_min,lat_max,lon_max,lat_min


# ---------------------------------------------------------------------------
# Implémentations
# ---------------------------------------------------------------------------

def _geocode_gouv(address: str) -> GeocodedAddress | None:
    """
    Appel à l'API Adresse du gouvernement français.
    Retourne None si l'adresse n'est pas trouvée ou si l'API est indisponible.
    """
    try:
        resp = requests.get(
            GOUV_API_URL,
            params={"q": address, "limit": 1},
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json()

        features = data.get("features", [])
        if not features:
            return None

        feat = features[0]
        props = feat.get("properties", {})
        coords = feat.get("geometry", {}).get("coordinates", [])

        if len(coords) < 2:
            return None

        lon, lat = coords[0], coords[1]
        return GeocodedAddress(
            label=props.get("label", address),
            lat=lat,
            lon=lon,
            score=props.get("score", 1.0),
            city=props.get("city", ""),
            postcode=props.get("postcode", ""),
        )

    except Exception as exc:
        print(f"[GEOCODING] API gouv échouée pour '{address}' : {exc}")
        return None


def _geocode_nominatim(address: str) -> GeocodedAddress | None:
    """
    Appel à Nominatim (OpenStreetMap) en fallback.
    Restreint à l'Île-de-France via le viewbox.
    """
    try:
        resp = requests.get(
            NOMINATIM_API_URL,
            params={
                "q": address,
                "format": "json",
                "limit": 1,
                "viewbox": IDF_VIEWBOX,
                "bounded": 1,
                "addressdetails": 1,
            },
            headers=NOMINATIM_HEADERS,
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        results = resp.json()

        if not results:
            # Deuxième essai sans restriction géographique
            resp2 = requests.get(
                NOMINATIM_API_URL,
                params={"q": address + " Paris", "format": "json", "limit": 1},
                headers=NOMINATIM_HEADERS,
                timeout=REQUEST_TIMEOUT,
            )
            results = resp2.json()

        if not results:
            return None

        r = results[0]
        addr = r.get("address", {})
        return GeocodedAddress(
            label=r.get("display_name", address),
            lat=float(r["lat"]),
            lon=float(r["lon"]),
            score=1.0,
            city=addr.get("city") or addr.get("town") or addr.get("village") or "",
            postcode=addr.get("postcode", ""),
        )

    except Exception as exc:
        print(f"[GEOCODING] Nominatim échoué pour '{address}' : {exc}")
        return None


# ---------------------------------------------------------------------------
# Interface publique
# ---------------------------------------------------------------------------

def geocode(address: str) -> GeocodedAddress | None:
    """
    Géocode une adresse en coordonnées (lat, lon).

    Essaie d'abord l'API Adresse gouvernementale (meilleure précision pour
    les adresses françaises), puis Nominatim en fallback.

    Retourne None si aucune API ne peut résoudre l'adresse.
    """
    result = _geocode_gouv(address)
    if result is not None:
        print(f"[GEOCODING] '{address}' → {result.label} ({result.lat:.5f}, {result.lon:.5f}) [gouv]")
        return result

    result = _geocode_nominatim(address)
    if result is not None:
        print(f"[GEOCODING] '{address}' → {result.label} ({result.lat:.5f}, {result.lon:.5f}) [nominatim]")
        return result

    print(f"[GEOCODING] Impossible de géocoder '{address}'")
    return None


def geocode_batch(addresses: list[str]) -> list[GeocodedAddress | None]:
    """Géocode plusieurs adresses. Pratique pour origin + destination en parallèle."""
    return [geocode(a) for a in addresses]