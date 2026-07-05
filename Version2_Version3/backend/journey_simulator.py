"""
journey_simulator.py

Moteur de simulation d'itinéraire.

Responsabilités :
  - Prendre un chemin (liste de node_ids depuis Dijkstra) + heure de départ
  - Calculer segment par segment :
      * attente au quai jusqu'au prochain train réel (PRIM ou GTFS)
      * temps dans le métro (somme des poids des arêtes du segment)
      * correspondances (durée stockée dans les arêtes transfer)
  - Retourner un SimulatedJourney avec tous les champs nécessaires à
    l'affichage frontend

Ce module NE fait PAS de recherche d'itinéraire (c'est graph_builder.py).
Ce module NE fait PAS d'appels PRIM directs (c'est prim_cache.py).

Architecture :
    graph_builder  →  chemin (node_ids)
         ↓
    JourneySimulator  →  SimulatedJourney
         ↓                     ↓
    prim_cache            route_service → API response
"""

# Accessoirement, tous les terminus sont fixés SAUF SPECIFIQUEMENT sur la 13 quand on va de la branche Saint-Denis et on s'arrête exactement à La Fourche, et sur la 7 quand on va de la branche Villejuif et on s'arrête exactement à Maison Blanche.
# Dans ces deux cas, le problème ne fonctionne que dans cette direction spécifiquement. Si on s'essaie dans l'autre direction (ex. Maison Blanche à Villejuif Léo Lagrange) le terminus s'affiche correctement.

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import networkx as nx

import prim_cache as _cache
from prim_cache import SOURCE_STATIC, SOURCE_GTFS, SOURCE_PRIM, SOURCE_MIXED
from graph_builder import _find_terminus
from temporal_routing import (
    JourneyLeg,
    _find_next_scheduled_departures_impl,
    estimate_transfer_time,
)
DISPLAY_DEPARTURES = 5


# ---------------------------------------------------------------------------
# Types de sortie
# ---------------------------------------------------------------------------

@dataclass
class SimulatedLeg:
    """Un segment d'itinéraire après simulation temporelle complète."""

    # Identification
    line_id:        str
    line_name:      str
    stop_id_from:   str
    stop_id_to:     str
    station_from:   str
    station_to:     str
    edge_type:      str          # "travel" | "transfer" | "walk"
    direction:      str          # headsign/destination ("Mairie d'Ivry")

    # Horaires
    departure_time:  datetime
    arrival_time:    datetime
    wait_seconds:    int         # attente au quai avant montée
    travel_seconds:  int         # temps effectif dans le métro/marche

    # Stations intermédiaires (pour l'affichage détaillé)
    intermediate_stations: list[str] = field(default_factory=list)

    # Données temps réel associées
    realtime_departures: list[dict] = field(default_factory=list)
    realtime_source: str = SOURCE_STATIC


@dataclass
class SimulatedJourney:
    """Résultat complet d'une simulation d'itinéraire."""

    # Identification
    source_name:  str
    target_name:  str
    path:         list[str]      # node_ids du graphe

    # Résumé
    departure_time:       datetime
    arrival_time:         datetime
    total_seconds:        int
    total_wait_seconds:   int     # somme des attentes à tous les quais
    total_travel_seconds: int     # somme des temps en transport
    total_transfer_seconds: int   # somme des correspondances

    # Détail
    legs: list[SimulatedLeg] = field(default_factory=list)

    # Méta
    realtime_source: str = SOURCE_STATIC
    distance_km: float = 0.0
    co2e_g: float = 0.0

    # Indicateur de dégradation
    is_fallback: bool = False


# ---------------------------------------------------------------------------
# Simulateur
# ---------------------------------------------------------------------------

class JourneySimulator:
    """
    Simule temporellement un itinéraire à partir d'un chemin de node_ids.

    Usage :
        sim = JourneySimulator(graph, graph_data)
        journey = sim.simulate(path, departure_time)
    """

    def __init__(
        self,
        graph: nx.Graph,
        graph_data: dict,
        transfer_time_default: int = 120,
        gtfs_fallback=None,
    ):
        """
        :param graph:                  Graphe NetworkX du réseau
        :param graph_data:             Dict GTFS (stop_times, trips, calendar, ...)
        :param transfer_time_default:  Temps de correspondance par défaut (s)
        :param gtfs_fallback:          Callable(stop_id, route_id) optionnel pour
                                       construire des départs synthétiques depuis GTFS
        """
        self._graph    = graph
        self._graph_data = graph_data
        self._default_transfer = transfer_time_default
        self._gtfs_fallback    = gtfs_fallback

    # ------------------------------------------------------------------
    # API publique
    # ------------------------------------------------------------------

    def simulate(
        self,
        path: list[str],
        departure_time: datetime,
        source_name: str = "",
        target_name: str = "",
    ) -> SimulatedJourney:
        """
        Simule un trajet complet.

        :param path:           Liste de node_ids (résultat de Dijkstra)
        :param departure_time: Heure de départ (datetime timezone-aware UTC)
        :param source_name:    Nom de la station de départ (pour le résumé)
        :param target_name:    Nom de la station d'arrivée (pour le résumé)
        :returns:              SimulatedJourney entièrement rempli
        """
        if not path or len(path) < 2:
            return self._empty_journey(path, departure_time, source_name, target_name)

        # S'assurer que departure_time est timezone-aware
        if departure_time.tzinfo is None:
            departure_time = departure_time.replace(tzinfo=timezone.utc)

        # Découper le chemin en segments homogènes
        raw_segments = self._split_into_segments(path)

        # Simuler chaque segment
        legs: list[SimulatedLeg] = []
        sources_used: set[str] = set()
        current_time = departure_time

        for seg_type, seg_edges in raw_segments:
            if seg_type == "transfer":
                leg, current_time = self._simulate_transfer(seg_edges[0], current_time)
                legs.append(leg)
                sources_used.add(SOURCE_STATIC)
            else:
                leg, current_time, src = self._simulate_travel_segment(seg_edges, current_time)
                legs.append(leg)
                sources_used.add(src)

        # Calculer les totaux
        arrival_time         = current_time

        # Ajuster le départ au vrai passage si la première étape est du métro (travel)
        # pour éviter d'afficher "maintenant" et de gonfler le temps de trajet avec l'attente initiale.
        journey_departure_time = departure_time
        if legs and legs[0].edge_type == "travel":
            legs[0].wait_seconds = 0
            journey_departure_time = legs[0].departure_time

        total_seconds        = int((arrival_time - journey_departure_time).total_seconds())
        total_wait           = sum(l.wait_seconds for l in legs if l.edge_type == "travel")
        total_travel         = sum(l.travel_seconds for l in legs if l.edge_type in ("travel", "walk"))
        total_transfer       = sum(l.travel_seconds for l in legs if l.edge_type == "transfer")

        # Source globale
        realtime_source = self._resolve_source(sources_used)
        is_fallback = SOURCE_PRIM not in sources_used and any(
            l.edge_type == "travel" for l in legs
        )

        return SimulatedJourney(
            source_name=source_name or (legs[0].station_from if legs else ""),
            target_name=target_name or (legs[-1].station_to if legs else ""),
            path=path,
            departure_time=journey_departure_time,
            arrival_time=arrival_time,
            total_seconds=total_seconds,
            total_wait_seconds=total_wait,
            total_travel_seconds=total_travel,
            total_transfer_seconds=total_transfer,
            legs=legs,
            realtime_source=realtime_source,
            is_fallback=is_fallback,
        )

    # ------------------------------------------------------------------
    # Découpage du chemin en segments
    # ------------------------------------------------------------------

    def _split_into_segments(
        self,
        path: list[str],
    ) -> list[tuple[str, list[tuple[str, str, dict]]]]:
        """
        Découpe le chemin en segments homogènes.

        Retourne une liste de ("travel"|"transfer", [(u, v, edge_data), ...]).
        Les arêtes travel consécutives de la même ligne sont groupées.
        Chaque arête transfer est un segment solo.
        """
        segments: list[tuple[str, list]] = []
        current_seg: list[tuple[str, str, dict]] = []
        current_route: str | None = None

        for u, v in zip(path[:-1], path[1:]):
            edge = self._graph[u][v]
            etype = edge.get("edge_type", "travel")
            route = str(edge.get("route_id") or self._graph.nodes[u].get("route_id") or "")

            if etype == "transfer":
                if current_seg:
                    segments.append(("travel", current_seg))
                    current_seg = []
                    current_route = None
                segments.append(("transfer", [(u, v, edge)]))
            else:
                if current_route is None or current_route == route:
                    current_seg.append((u, v, edge))
                    current_route = route
                else:
                    # Changement de ligne sans transfer explicite
                    segments.append(("travel", current_seg))
                    current_seg = [(u, v, edge)]
                    current_route = route

        if current_seg:
            segments.append(("travel", current_seg))

        return segments

    # ------------------------------------------------------------------
    # Simulation d'un segment transfer
    # ------------------------------------------------------------------

    def _simulate_transfer(
        self,
        edge_tuple: tuple[str, str, dict],
        current_time: datetime,
    ) -> tuple[SimulatedLeg, datetime]:
        u, v, edge = edge_tuple
        transfer_seconds = int(edge.get("weight", self._default_transfer))
        arrival_time = current_time + timedelta(seconds=transfer_seconds)

        leg = SimulatedLeg(
            line_id=str(self._graph.nodes[u].get("route_id", "")),
            line_name=str(self._graph.nodes[u].get("line_name", "")),
            stop_id_from=str(self._graph.nodes[u].get("stop_id", "")),
            stop_id_to=str(self._graph.nodes[v].get("stop_id", "")),
            station_from=str(self._graph.nodes[u].get("station_name", "")),
            station_to=str(self._graph.nodes[v].get("station_name", "")),
            edge_type="transfer",
            direction="",
            departure_time=current_time,
            arrival_time=arrival_time,
            wait_seconds=0,
            travel_seconds=transfer_seconds,
            realtime_source=SOURCE_STATIC,
        )
        return leg, arrival_time

    # ------------------------------------------------------------------
    # Simulation d'un segment travel (plusieurs arêtes, même ligne)
    # ------------------------------------------------------------------

    def _simulate_travel_segment(
        self,
        edges: list[tuple[str, str, dict]],
        current_time: datetime,
    ) -> tuple[SimulatedLeg, datetime, str]:
        """
        Simule un segment de trajet en métro.

        Stratégie :
          1. Chercher le prochain train PRIM sur le premier tronçon.
          2. Si PRIM échoue, chercher via l'index GTFS (_find_next_scheduled_leg_impl).
          3. Si GTFS échoue, utiliser les poids statiques (fallback).

        Le temps de trajet total = somme des poids statiques des arêtes
        (la même rame est dans le même train sur tout le segment).
        Le temps d'attente = différence entre l'arrivée au quai et le départ du train.
        """
        first_u, first_v, first_edge = edges[0]
        last_v = edges[-1][1]

        route_id    = str(first_edge.get("route_id") or self._graph.nodes[first_u].get("route_id") or "")
        stop_from   = str(self._graph.nodes[first_u].get("stop_id", ""))
        stop_to     = str(self._graph.nodes[last_v].get("stop_id", ""))
        station_from = str(self._graph.nodes[first_u].get("station_name", ""))
        station_to   = str(self._graph.nodes[last_v].get("station_name", ""))
        line_name    = str(self._graph.nodes[first_u].get("line_name", ""))

        # Direction : on parcourt physiquement le graphe depuis last_v dans
        # le sens du segment jusqu'au bout de la ligne, ce qui donne le vrai
        # terminus sans ambiguïté même sur les lignes à embranchement.
        # Même logique que format_path._find_terminus (seule source fiable).
        penultimate_v = edges[-1][0]   # avant-dernier nœud du segment = u de la dernière arête
        direction = _find_terminus(self._graph, last_v, penultimate_v, route_id) or ""

        # direction_id : sur DiGraph, l'arc first_u→first_v porte directement
        # le bon direction_id pour le filtre GTFS (0 ou 1).
        direction_id_filter = first_edge.get("direction_id")
        if direction_id_filter is not None:
            direction_id_filter = int(direction_id_filter)

        # Temps de trajet statique total du segment
        static_seconds = sum(int(e.get("weight", 0)) for _, _, e in edges)

        # Stations intermediaires (pour affichage detaille)
        intermediate = [
            str(self._graph.nodes[u].get("station_name", ""))
            for u, _, _ in edges[1:]
        ]

        # --- Tentative 1 : PRIM ---
        rt_departures, src = _cache.get_departures(
            stop_from,
            route_id,
            self._gtfs_fallback,
        )

        rt_departures = self._filter_departures_after(
            rt_departures,
            current_time,
        )

        # Filtrer les departs PRIM par destination : ne garder que ceux dont le
        # terminus correspond au headsign de l'arete (ex: "Villejuif - Louis Aragon").
        # Sans ce filtre, les metros allant vers Mairie d'Ivry s'affichent aussi.
        filtered_rt_departures = (
            self._filter_departures_by_direction(rt_departures, direction)
            if direction
            else rt_departures
        )

        prim_departure_dt = self._find_next_prim_departure(filtered_rt_departures, current_time)

        # On aura besoin des scheduled_departures si pas de PRIM, ou s'il y a moins de 3 départs PRIM
        scheduled_departures = []
        if prim_departure_dt is None or len(filtered_rt_departures) < 3:
            stop_next = str(self._graph.nodes[first_v].get("stop_id", ""))
            scheduled_departures = _find_next_scheduled_departures_impl(
                self._graph_data,
                stop_from,
                stop_next,
                route_id,
                current_time,
                direction_id_filter,
                limit=5,
            )

        if prim_departure_dt is not None:
            wait_seconds = max(0, int((prim_departure_dt - current_time).total_seconds()))
            departure_dt = prim_departure_dt
            arrival_dt   = departure_dt + timedelta(seconds=static_seconds)
            used_src     = SOURCE_PRIM
            # N'exposer au frontend que les departs filtres dans la bonne direction
            rt_departures = filtered_rt_departures
            for dep in rt_departures:
                dep["source"] = "PRIM"

            # Si moins de 3 départs réels, compléter à 3 avec le GTFS planifié
            if len(rt_departures) < 3 and scheduled_departures:
                gtfs_departures = [
                    {
                        "expected": leg["departure_time"].isoformat(),
                        "aimed": leg["departure_time"].isoformat(),
                        "destination": direction,
                        "line": line_name,
                        "source": "GTFS",
                    }
                    for leg in scheduled_departures
                ]
                rt_departures = self._merge_departures(
                    rt_departures,
                    gtfs_departures,
                    limit=3,
                )
                used_src = SOURCE_MIXED
        else:
            # --- Tentative 2 : index GTFS avec filtre direction_id ---
            scheduled = (
                scheduled_departures[0]
                if scheduled_departures
                else None
            )

            if scheduled is not None:
                wait_seconds = scheduled["wait_time_seconds"]
                departure_dt = scheduled["departure_time"]
                arrival_dt   = departure_dt + timedelta(seconds=static_seconds)
                used_src     = SOURCE_GTFS
            else:
                # --- Fallback statique ---
                wait_seconds = 0
                departure_dt = current_time
                arrival_dt   = current_time + timedelta(seconds=static_seconds)
                used_src     = SOURCE_STATIC
                scheduled_departures = []

            # Convertir les departures GTFS en format compatible PRIM
            # pour les afficher dans le frontend avec les departures PRIM
            gtfs_departures = [
                {
                    "expected": leg["departure_time"].isoformat(),
                    "aimed": leg["departure_time"].isoformat(),
                    "destination": direction,
                    "line": line_name,
                    "source": "GTFS",
                }
                for leg in scheduled_departures
            ]

            rt_departures = self._merge_departures(
                rt_departures,
                gtfs_departures,
            )

        leg = SimulatedLeg(
            line_id=route_id,
            line_name=line_name,
            stop_id_from=stop_from,
            stop_id_to=stop_to,
            station_from=station_from,
            station_to=station_to,
            edge_type="travel",
            direction=direction,
            departure_time=departure_dt,
            arrival_time=arrival_dt,
            wait_seconds=wait_seconds,
            travel_seconds=static_seconds,
            intermediate_stations=intermediate,
            realtime_departures=rt_departures[:5],   # max 5 pour le frontend
            realtime_source=used_src,
        )

        return leg, arrival_dt, used_src

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize(s: str) -> str:
        """Normalise une chaine pour comparaison floue (minuscules, sans accents)."""
        import unicodedata
        s = unicodedata.normalize("NFD", s)
        s = "".join(c for c in s if unicodedata.category(c) != "Mn")
        return s.lower().strip()

    @classmethod
    def _filter_departures_by_direction(
        cls,
        departures: list[dict],
        direction: str,
    ) -> list[dict]:
        """
        Filtre les departs PRIM pour ne garder que ceux allant dans la bonne direction.

        Le champ "destination" des departs PRIM contient le terminus affiche
        sur la rame (ex: "Villejuif - Louis Aragon").
        Le champ "direction" de l'arete est le trip_headsign GTFS
        (ex: "Villejuif - Louis Aragon" ou "Mairie d'Ivry").

        Strategie de matching (du plus strict au plus souple) :
          1. Egalite exacte normalisee (sans accents, minuscules).
          2. L'un contient l'autre (gere les variations de libelle).
          3. Si aucun match -> retourner la liste originale en fallback
             (mieux que de ne rien afficher).
        """
        if not departures or not direction:
            return departures

        norm_dir = cls._normalize(direction)

        # Passe 1 : egalite stricte ou inclusion
        strict = [
            d for d in departures
            if cls._normalize(d.get("destination", "")) == norm_dir
            or norm_dir in cls._normalize(d.get("destination", ""))
            or cls._normalize(d.get("destination", "")) in norm_dir
        ]
        if strict:
            return strict

        # Passe 2 : matching par mots-cles (au moins un mot significatif en commun)
        dir_words = set(w for w in norm_dir.split() if len(w) > 3)
        fuzzy = [
            d for d in departures
            if dir_words & set(
                w for w in cls._normalize(d.get("destination", "")).split()
                if len(w) > 3
            )
        ]
        if fuzzy:
            return fuzzy

        # Fallback : aucun match -> on retourne tout plutot que rien
        return departures

    def _get_direction(self, u: str, v: str, edge: dict) -> str:
        """
        Recupere la destination affichee pour un arc orienté u→v.

        DiGraph : l'arc porte directement les bons attributs pour le sens
        de circulation. Lecture directe de edge.get("destination").
        """
        return str(edge.get("destination") or "")

    @staticmethod
    def _find_next_prim_departure(
        departures: list[dict],
        current_time: datetime,
    ) -> datetime | None:
        """
        Trouve le premier départ PRIM après current_time.

        Les données PRIM ont une clé "expected" au format ISO 8601.
        """
        for dep in departures:
            exp_str = dep.get("expected") or dep.get("aimed", "")
            if not exp_str:
                continue
            try:
                exp_dt = datetime.fromisoformat(exp_str.replace("Z", "+00:00"))
                if exp_dt >= current_time:
                    return exp_dt
            except (ValueError, AttributeError):
                continue
        return None

    @staticmethod
    def _resolve_source(sources: set[str]) -> str:
        if not sources or sources == {SOURCE_STATIC}:
            return SOURCE_STATIC
        if sources == {SOURCE_PRIM}:
            return SOURCE_PRIM
        if sources == {SOURCE_GTFS}:
            return SOURCE_GTFS
        return SOURCE_MIXED

    @staticmethod
    def _empty_journey(
        path: list[str],
        departure_time: datetime,
        source_name: str,
        target_name: str,
    ) -> SimulatedJourney:
        return SimulatedJourney(
            source_name=source_name,
            target_name=target_name,
            path=path,
            departure_time=departure_time,
            arrival_time=departure_time,
            total_seconds=0,
            total_wait_seconds=0,
            total_travel_seconds=0,
            total_transfer_seconds=0,
            legs=[],
            realtime_source=SOURCE_STATIC,
        )
    
    @staticmethod
    def _filter_departures_after(
        departures: list[dict],
        arrival_time: datetime,
    ) -> list[dict]:

        valid = []

        for dep in departures:

            expected = dep.get("expected") or dep.get("aimed")

            if not expected:
                continue

            try:
                dt = datetime.fromisoformat(
                    expected.replace("Z", "+00:00")
                )

            except Exception:
                continue

            if dt >= arrival_time:
                valid.append(dep)

        return valid
    
    @staticmethod
    def _normalize_time_to_minute(iso_str: str) -> tuple[int, int, int, int, int] | None:
        if not iso_str:
            return None
        try:
            if iso_str.endswith('Z'):
                iso_str = iso_str[:-1] + '+00:00'
            dt = datetime.fromisoformat(iso_str)
            if dt.tzinfo is not None:
                dt = dt.astimezone(timezone.utc)
            return (dt.year, dt.month, dt.day, dt.hour, dt.minute)
        except Exception:
            return None

    @staticmethod
    def _merge_departures(
        realtime: list[dict],
        scheduled: list[dict],
        limit: int = DISPLAY_DEPARTURES,
    ) -> list[dict]:

        # Trier d'abord les départs temps réel par heure croissante
        realtime_sorted = sorted(
            realtime,
            key=lambda d: d.get("expected") or d.get("aimed")
        )

        merged = realtime_sorted.copy()

        # Trouver la date/heure du dernier départ réel
        latest_rt_dt = None
        if realtime_sorted:
            last_dep = realtime_sorted[-1]
            last_time_str = last_dep.get("expected") or last_dep.get("aimed")
            if last_time_str:
                try:
                    if last_time_str.endswith('Z'):
                        last_time_str = last_time_str[:-1] + '+00:00'
                    latest_rt_dt = datetime.fromisoformat(last_time_str)
                    if latest_rt_dt.tzinfo is not None:
                        latest_rt_dt = latest_rt_dt.astimezone(timezone.utc)
                except Exception:
                    latest_rt_dt = None

        existing = set()
        for dep in realtime_sorted:
            key_str = dep.get("expected") or dep.get("aimed")
            norm = JourneySimulator._normalize_time_to_minute(key_str)
            if norm:
                existing.add(norm)

        # Ajouter les départs théoriques (GTFS) qui sont strictement après le dernier temps réel
        for dep in scheduled:
            key_str = dep.get("expected") or dep.get("aimed")
            norm = JourneySimulator._normalize_time_to_minute(key_str)

            if norm:
                try:
                    if key_str.endswith('Z'):
                        key_str = key_str[:-1] + '+00:00'
                    dep_dt = datetime.fromisoformat(key_str)
                    if dep_dt.tzinfo is not None:
                        dep_dt = dep_dt.astimezone(timezone.utc)
                except Exception:
                    dep_dt = None

                # Ignorer si le départ GTFS est antérieur ou égal au dernier temps réel
                if latest_rt_dt and dep_dt:
                    if dep_dt <= latest_rt_dt:
                        continue

                if norm not in existing:
                    merged.append(dep)
                    existing.add(norm)
            else:
                # Fallback string comparison en cas d'erreur de parsing
                key = dep.get("expected") or dep.get("aimed")
                if key not in {d.get("expected") or d.get("aimed") for d in merged}:
                    merged.append(dep)

        merged.sort(
            key=lambda d: d.get("expected") or d.get("aimed")
        )

        return merged[:limit]