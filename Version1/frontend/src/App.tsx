import { useMemo, useState, useEffect } from 'react'
import './App.css'
import {
  buildRouteLegs,
  countTransfers,
  formatLineLabel,
  getLineColor,
  isTransferSegment,
  segmentLineColor,
} from './metroLines'

type Station = {
  id: number
  name: string
  line: string
  is_terminus: boolean
  branch: number
  x?: number | null
  y?: number | null
}

type Edge = {
  from_id: number
  to_id: number
  weight: number
}

type RouteResponse = {
  total_time: number
  nodes: Station[]
  edges: Edge[]
}

type ConnectivityResponse = {
  is_connected: boolean
  visited_count: number
  node_count: number
}

type MstResponse = {
  total_weight: number
  node_count: number
  edges: Edge[]
}

const API_BASE = '/api'
const MAP_WIDTH = 987
const MAP_HEIGHT = 952

function edgeKey(fromId: number, toId: number) {
  return fromId < toId ? `${fromId}-${toId}` : `${toId}-${fromId}`
}

function LineBadge({ line }: { line: string }) {
  const color = getLineColor(line)
  const label = formatLineLabel(line)
  const darkText = ['1', '9', '10'].includes(line)
  return (
    <span
      className="line-badge"
      style={{ backgroundColor: color, color: darkText ? '#1f2933' : '#ffffff' }}
    >
      {label}
    </span>
  )
}

function formatDuration(totalSeconds: number): string {
  const hours = Math.floor(totalSeconds / 3600)
  const minutes = Math.floor((totalSeconds % 3600) / 60)
  const seconds = totalSeconds % 60
  const parts: string[] = []
  if (hours > 0) {
    parts.push(`${hours} h`)
  }
  if (minutes > 0) {
    parts.push(`${minutes} min`)
  }
  if (seconds > 0 || parts.length === 0) {
    parts.push(`${seconds} s`)
  }
  return parts.join(' ')
}

function App() {
  const [stations, setStations] = useState<Station[]>([])
  const [edges, setEdges] = useState<Edge[]>([])
  const [fromId, setFromId] = useState<number | null>(null)
  const [toId, setToId] = useState<number | null>(null)
  const [route, setRoute] = useState<RouteResponse | null>(null)
  const [connectivity, setConnectivity] = useState<ConnectivityResponse | null>(null)
  const [mst, setMst] = useState<MstResponse | null>(null)
  const [status, setStatus] = useState<string | null>(null)
  const [isLoading, setIsLoading] = useState(true)

  useEffect(() => {
    async function loadInitial() {
      setIsLoading(true)
      setStatus(null)
      try {
        const [stationsRes, edgesRes] = await Promise.all([
          fetch(`${API_BASE}/stations`),
          fetch(`${API_BASE}/edges`),
        ])
        if (!stationsRes.ok || !edgesRes.ok) {
          throw new Error(
            'Impossible de charger les données. Vérifiez que le backend tourne (uvicorn sur le port 8000).',
          )
        }
        const stationsData = (await stationsRes.json()) as Station[]
        const edgesData = (await edgesRes.json()) as Edge[]
        setStations(stationsData)
        setEdges(edgesData)
        if (stationsData.length >= 2) {
          setFromId(stationsData[0].id)
          setToId(stationsData[1].id)
        }
      } catch (error) {
        setStations([])
        setEdges([])
        setFromId(null)
        setToId(null)
        setStatus((error as Error).message)
      } finally {
        setIsLoading(false)
      }
    }

    loadInitial()
  }, [])

  const stationsSorted = useMemo(
    () =>
      [...stations].sort((a, b) => {
        const nameCompare = a.name.localeCompare(b.name)
        return nameCompare !== 0 ? nameCompare : a.line.localeCompare(b.line)
      }),
    [stations],
  )

  const stationById = useMemo(() => {
    return new Map(stations.map((station) => [station.id, station]))
  }, [stations])

  const routeEdgeKeys = useMemo(() => {
    if (!route) {
      return new Set<string>()
    }
    return new Set(route.edges.map((edge) => edgeKey(edge.from_id, edge.to_id)))
  }, [route])

  const routeNodeIds = useMemo(() => {
    if (!route) {
      return new Set<number>()
    }
    return new Set(route.nodes.map((node) => node.id))
  }, [route])

  const mstEdgeKeys = useMemo(() => {
    if (!mst) {
      return new Set<string>()
    }
    return new Set(mst.edges.map((edge) => edgeKey(edge.from_id, edge.to_id)))
  }, [mst])

  const stationsWithPos = useMemo(
    () => stations.filter((station) => station.x != null && station.y != null),
    [stations],
  )

  const routeLegs = useMemo(() => (route ? buildRouteLegs(route.nodes) : []), [route])

  const handleRoute = async () => {
    if (fromId == null || toId == null) {
      setStatus('Sélectionnez deux stations.')
      return
    }
    setStatus(null)
    try {
      const response = await fetch(`${API_BASE}/route?from_id=${fromId}&to_id=${toId}`)
      if (!response.ok) {
        throw new Error('Aucun trajet trouvé.')
      }
      const data = (await response.json()) as RouteResponse
      setRoute(data)
    } catch (error) {
      setStatus((error as Error).message)
    }
  }

  const handleConnectivity = async () => {
    setStatus(null)
    try {
      const response = await fetch(`${API_BASE}/connectivity`)
      if (!response.ok) {
        throw new Error('Impossible de vérifier la connexité.')
      }
      const data = (await response.json()) as ConnectivityResponse
      setConnectivity(data)
    } catch (error) {
      setStatus((error as Error).message)
    }
  }

  const handleMst = async () => {
    setStatus(null)
    try {
      const response = await fetch(`${API_BASE}/mst`)
      if (!response.ok) {
        throw new Error("Impossible de calculer l'ACPM.")
      }
      const data = (await response.json()) as MstResponse
      setMst(data)
    } catch (error) {
      setStatus((error as Error).message)
    }
  }

  const handleReset = () => {
    setRoute(null)
    setConnectivity(null)
    setMst(null)
    setStatus(null)
  }

  return (
    <div className="app">
      <aside className="panel">
        <div className="panel-header">
          <h1>MYMDL V1</h1>
          <p>Métro parisien 1998-2002 — itinéraires, connexité et ACPM.</p>
        </div>

        <div className="panel-section">
          <label>
            Station de départ
            <select
              value={fromId !== null ? String(fromId) : ''}
              onChange={(event) => setFromId(Number(event.target.value))}
              disabled={isLoading || stationsSorted.length === 0}
            >
              <option value="" disabled>
                {isLoading
                  ? 'Chargement des stations…'
                  : stationsSorted.length === 0
                    ? 'Aucune station disponible'
                    : 'Choisir une station'}
              </option>
              {stationsSorted.map((station) => (
                <option key={station.id} value={String(station.id)}>
                  {station.name} ({formatLineLabel(station.line)})
                </option>
              ))}
            </select>
          </label>
          <label>
            Station d&apos;arrivée
            <select
              value={toId !== null ? String(toId) : ''}
              onChange={(event) => setToId(Number(event.target.value))}
              disabled={isLoading || stationsSorted.length === 0}
            >
              <option value="" disabled>
                {isLoading
                  ? 'Chargement des stations…'
                  : stationsSorted.length === 0
                    ? 'Aucune station disponible'
                    : 'Choisir une station'}
              </option>
              {stationsSorted.map((station) => (
                <option key={station.id} value={String(station.id)}>
                  {station.name} ({formatLineLabel(station.line)})
                </option>
              ))}
            </select>
          </label>
          <button type="button" onClick={handleRoute}>
            Calculer le trajet
          </button>
        </div>

        <div className="panel-section buttons">
          <button type="button" onClick={handleConnectivity}>
            Vérifier la connexité
          </button>
          <button type="button" onClick={handleMst}>
            Calculer l&apos;ACPM
          </button>
          <button type="button" className="ghost" onClick={handleReset}>
            Réinitialiser
          </button>
        </div>

        <div className="panel-section">
          {status && <div className="status warning">{status}</div>}
          {connectivity && (
            <div className="status">
              {connectivity.is_connected
                ? 'Réseau connexe'
                : 'Réseau non connexe'}{' '}
              ({connectivity.visited_count}/{connectivity.node_count})
            </div>
          )}
          {route && (
            <div className="result">
              <h2>Itinéraire</h2>
              <p>
                Temps estimé : <strong>{formatDuration(route.total_time)}</strong>
              </p>
              <p className="route-summary">
                {routeLegs.length > 1 ? (
                  <>
                    {countTransfers(routeLegs)} correspondance
                    {countTransfers(routeLegs) > 1 ? 's' : ''} :{' '}
                    {routeLegs.map((leg) => formatLineLabel(leg.line)).join(' → ')}
                  </>
                ) : (
                  <>Ligne directe : {formatLineLabel(routeLegs[0]?.line ?? '')}</>
                )}
              </p>
              <ul className="route-steps">
                {routeLegs.map((leg, legIndex) => (
                  <li key={`leg-${legIndex}-${leg.line}`} className="route-leg">
                    {legIndex > 0 && (
                      <div className="route-transfer">
                        <span className="route-transfer-icon" aria-hidden="true">
                          ⟳
                        </span>
                        <div className="route-transfer-text">
                          <strong>Correspondance</strong>
                          <span>
                            <LineBadge line={routeLegs[legIndex - 1].line} /> →{' '}
                            <LineBadge line={leg.line} />
                          </span>
                          <span className="route-transfer-station">
                            à {leg.stations[0]?.node.name}
                          </span>
                        </div>
                      </div>
                    )}
                    <div className="route-leg-header">
                      <LineBadge line={leg.line} />
                      <span>
                        {leg.stations.length} arrêt{leg.stations.length > 1 ? 's' : ''} sur cette
                        ligne
                      </span>
                    </div>
                    <ul className="route-leg-stops">
                      {leg.stations.map(({ node, index }) => (
                        <li key={`${node.id}-${index}`}>
                          <span className="route-step-num">{index + 1}</span>
                          <span className="route-step-name">{node.name}</span>
                        </li>
                      ))}
                    </ul>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {mst && (
            <div className="result">
              <h2>ACPM</h2>
              <p>
                Poids total : <strong>{formatDuration(mst.total_weight)}</strong>
              </p>
              <p>Arêtes : {mst.edges.length}</p>
            </div>
          )}
        </div>
      </aside>

      <main className="map-panel">
        <div
          className={`map-container${route ? ' has-route' : ''}${mst ? ' has-mst' : ''}`}
        >
          <img src="/metrof_r.png" alt="" className="map-image" />
          <div className="map-dim" aria-hidden="true" />
          <svg
            className="map-overlay"
            viewBox={`0 0 ${MAP_WIDTH} ${MAP_HEIGHT}`}
            preserveAspectRatio="xMidYMid meet"
          >
            <g className="edges edges-base">
              {edges.map((edge) => {
                const from = stationById.get(edge.from_id)
                const to = stationById.get(edge.to_id)
                if (!from || !to || from.x == null || from.y == null || to.x == null || to.y == null) {
                  return null
                }
                const key = edgeKey(edge.from_id, edge.to_id)
                const isRoute = routeEdgeKeys.has(key)
                const isMst = mstEdgeKeys.has(key)
                if (route && isRoute) {
                  return null
                }
                return (
                  <line
                    key={`${edge.from_id}-${edge.to_id}`}
                    x1={from.x}
                    y1={from.y}
                    x2={to.x}
                    y2={to.y}
                    className={`edge ${isMst ? 'edge-mst' : ''}`}
                  />
                )
              })}
            </g>
            {route && (
              <g className="edges edges-route">
                {route.edges.map((edge) => {
                  const from = stationById.get(edge.from_id) ?? route.nodes.find((n) => n.id === edge.from_id)
                  const to = stationById.get(edge.to_id) ?? route.nodes.find((n) => n.id === edge.to_id)
                  if (!from || !to || from.x == null || from.y == null || to.x == null || to.y == null) {
                    return null
                  }
                  const key = edgeKey(edge.from_id, edge.to_id)
                  const transfer = isTransferSegment(from.line, to.line)
                  const color = segmentLineColor(from.line, to.line)
                  return (
                    <g key={`route-${key}`}>
                      <line
                        x1={from.x}
                        y1={from.y}
                        x2={to.x}
                        y2={to.y}
                        className="edge-route-halo"
                        stroke={transfer ? '#ffffff' : color}
                      />
                      <line
                        x1={from.x}
                        y1={from.y}
                        x2={to.x}
                        y2={to.y}
                        className={`edge-route ${transfer ? 'edge-route-transfer' : ''}`}
                        stroke={color}
                        strokeDasharray={transfer ? '8 5' : undefined}
                      />
                    </g>
                  )
                })}
              </g>
            )}
            <g className="stations stations-base">
              {stationsWithPos.map((station) => {
                if (route && routeNodeIds.has(station.id)) {
                  return null
                }
                const isSelected = station.id === fromId || station.id === toId
                return (
                  <circle
                    key={station.id}
                    cx={station.x ?? 0}
                    cy={station.y ?? 0}
                    r={isSelected ? 5 : 2.5}
                    className={`station ${isSelected ? 'station-selected' : ''}`}
                  />
                )
              })}
            </g>
            {route && (
              <g className="stations stations-route">
                {route.nodes.map((node, index) => {
                  if (node.x == null || node.y == null) {
                    return null
                  }
                  const isEndpoint = index === 0 || index === route.nodes.length - 1
                  const isTransferStop =
                    index > 0 && node.line !== route.nodes[index - 1].line
                  const lineColor = getLineColor(node.line)
                  return (
                    <g key={`route-node-${node.id}-${index}`}>
                      <circle
                        cx={node.x}
                        cy={node.y}
                        r={isEndpoint || isTransferStop ? 9 : 7}
                        className="station-route-halo"
                        fill={isTransferStop ? '#facc15' : '#ffffff'}
                      />
                      <circle
                        cx={node.x}
                        cy={node.y}
                        r={isEndpoint ? 6 : 5}
                        className={`station station-route ${
                          isEndpoint ? 'station-route-end' : ''
                        } ${isTransferStop ? 'station-route-transfer' : ''}`}
                        fill={lineColor}
                      />
                      <text
                        x={node.x}
                        y={node.y - 10}
                        className="station-route-label"
                        textAnchor="middle"
                      >
                        {index + 1}
                      </text>
                    </g>
                  )
                })}
              </g>
            )}
          </svg>
        </div>
      </main>
    </div>
  )
}

export default App
