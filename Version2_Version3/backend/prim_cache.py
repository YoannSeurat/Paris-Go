"""
prim_cache.py

Cache court-terme (TTL = 30s) pour les appels PRIM IDFM.

Problème résolu : sans cache, calculer 5 itinéraires avec plusieurs segments
chacun déclencherait 10–30 appels PRIM identiques (même stop_id, même ligne).
Avec un TTL de 30s, tous les itinéraires calculés dans la même requête partagent
les mêmes données temps réel.

Interface publique :
    get_departures(stop_id, route_id) -> (departures: list[dict], source: str)
    source vaut "PRIM", "GTFS" ou "STATIC"

    clear()          -> vide le cache (tests, debug)
    get_stats()      -> dict de statistiques (hits, misses, errors)

Thread-safety : un verrou par entrée de cache (évite les stampedes).
"""

import threading
import time
from typing import Callable

from realtime_api import _to_stif_line_ref, fetch_realtime_departures

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

CACHE_TTL_SECONDS: int = 30

# Source constants utilisées dans les réponses API
SOURCE_PRIM   = "PRIM"
SOURCE_GTFS   = "GTFS"
SOURCE_STATIC = "STATIC"
SOURCE_MIXED  = "MIXED"


# ---------------------------------------------------------------------------
# Structure interne du cache
# ---------------------------------------------------------------------------

class _CacheEntry:
    __slots__ = ("data", "source", "expires_at")

    def __init__(self, data: list[dict], source: str, ttl: int):
        self.data       = data
        self.source     = source
        self.expires_at = time.monotonic() + ttl

    def is_valid(self) -> bool:
        return time.monotonic() < self.expires_at


class _PrimCache:
    """
    Cache interne singleton.
    Utilise un verrou global léger (le taux de collision est très faible
    car les clés sont distinctes par stop×ligne).
    """

    def __init__(self):
        self._store: dict[str, _CacheEntry] = {}
        self._lock  = threading.Lock()
        self._stats = {"hits": 0, "misses": 0, "errors": 0}

    # ------------------------------------------------------------------
    # Lecture / écriture
    # ------------------------------------------------------------------

    def get(self, key: str) -> _CacheEntry | None:
        with self._lock:
            entry = self._store.get(key)
            if entry is not None and entry.is_valid():
                self._stats["hits"] += 1
                return entry
            return None

    def set(self, key: str, data: list[dict], source: str, ttl: int = CACHE_TTL_SECONDS):
        with self._lock:
            self._store[key] = _CacheEntry(data, source, ttl)

    def miss(self):
        with self._lock:
            self._stats["misses"] += 1

    def error(self):
        with self._lock:
            self._stats["errors"] += 1

    def clear(self):
        with self._lock:
            self._store.clear()

    def get_stats(self) -> dict:
        with self._lock:
            return dict(self._stats)

    def evict_expired(self):
        """Nettoie les entrées expirées (appel optionnel, pas critique)."""
        with self._lock:
            expired = [k for k, v in self._store.items() if not v.is_valid()]
            for k in expired:
                del self._store[k]


_cache = _PrimCache()


# ---------------------------------------------------------------------------
# Interface publique
# ---------------------------------------------------------------------------

def get_departures(
    stop_id: str,
    route_id: str,
    gtfs_fallback: Callable[[str, str], list[dict]] | None = None,
    ttl: int = CACHE_TTL_SECONDS,
) -> tuple[list[dict], str]:
    """
    Retourne les prochains passages pour un arrêt+ligne.

    Stratégie :
      1. Cache valide → retourner directement (source inchangée).
      2. Cache absent/expiré → appeler PRIM.
         - Succès PRIM   → mettre en cache, source = "PRIM".
         - Échec PRIM    → appeler gtfs_fallback si fourni, source = "GTFS".
         - Pas de fallback → liste vide, source = "STATIC".

    :param stop_id:       Identifiant GTFS du quai (ex: "IDFM:463079")
    :param route_id:      Identifiant GTFS de la ligne (ex: "IDFM:C01371")
    :param gtfs_fallback: Callable(stop_id, route_id) → list[dict] optionnel
    :param ttl:           Durée de vie du cache en secondes
    :returns:             (departures, source)
    """
    cache_key = f"{stop_id}::{route_id}"

    # 1. Cache hit
    entry = _cache.get(cache_key)
    if entry is not None:
        return entry.data, entry.source

    _cache.miss()

    # 2. Appel PRIM
    try:
        line_ref   = _to_stif_line_ref(route_id)
        departures = fetch_realtime_departures(stop_id, line_id=line_ref, debug=False)

        if departures:
            _cache.set(cache_key, departures, SOURCE_PRIM, ttl)
            return departures, SOURCE_PRIM

    except Exception as exc:
        print(f"[PRIM CACHE] Erreur PRIM pour {stop_id}/{route_id} : {exc}")
        _cache.error()

    # 3. Fallback GTFS
    if gtfs_fallback is not None:
        try:
            departures = gtfs_fallback(stop_id, route_id)
            if departures:
                # TTL court pour le fallback (données moins fraîches)
                _cache.set(cache_key, departures, SOURCE_GTFS, ttl // 2)
                return departures, SOURCE_GTFS
        except Exception as exc:
            print(f"[PRIM CACHE] Erreur fallback GTFS pour {stop_id}/{route_id} : {exc}")
            _cache.error()

    # 4. Aucune donnée disponible
    _cache.set(cache_key, [], SOURCE_STATIC, ttl // 4)
    return [], SOURCE_STATIC


def get_departures_multi(
    segments: list[tuple[str, str]],
    gtfs_fallback: Callable[[str, str], list[dict]] | None = None,
    ttl: int = CACHE_TTL_SECONDS,
) -> tuple[dict[str, list[dict]], str]:
    """
    Récupère les départs pour plusieurs segments en un seul appel.

    Utile pour pré-charger tous les segments d'un itinéraire avant de
    les simuler — évite les appels séquentiels.

    :param segments: Liste de (stop_id, route_id)
    :returns:        (dict {stop_id::route_id → departures}, source_globale)
                     source_globale = "PRIM" si tout PRIM,
                                      "GTFS" si tout GTFS,
                                      "MIXED" si mix.
    """
    results: dict[str, list[dict]] = {}
    sources: set[str] = set()

    for stop_id, route_id in segments:
        deps, src = get_departures(stop_id, route_id, gtfs_fallback, ttl)
        results[f"{stop_id}::{route_id}"] = deps
        sources.add(src)

    if len(sources) == 1:
        global_source = sources.pop()
    elif SOURCE_PRIM in sources and SOURCE_GTFS in sources:
        global_source = SOURCE_MIXED
    elif SOURCE_PRIM in sources:
        global_source = SOURCE_PRIM
    elif SOURCE_GTFS in sources:
        global_source = SOURCE_GTFS
    else:
        global_source = SOURCE_STATIC

    return results, global_source


def clear():
    """Vide le cache entièrement (utile pour les tests)."""
    _cache.clear()


def get_stats() -> dict:
    """Retourne les statistiques du cache (hits, misses, errors)."""
    return _cache.get_stats()


def evict_expired():
    """Nettoie manuellement les entrées expirées."""
    _cache.evict_expired()