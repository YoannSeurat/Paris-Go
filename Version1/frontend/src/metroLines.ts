/** Couleurs officielles RATP (approx.) pour le plan métro parisien. */
export const LINE_COLORS: Record<string, string> = {
  '1': '#FFCE00',
  '2': '#0064B0',
  '3': '#9B9836',
  '3bis': '#6EC4E8',
  '4': '#C04191',
  '5': '#F28E42',
  '6': '#83C491',
  '7': '#FA83B4',
  '7bis': '#6EC4E8',
  '8': '#CEADD2',
  '9': '#D5C900',
  '10': '#E3B32A',
  '11': '#8D5E2A',
  '12': '#00814F',
  '13': '#98D4E8',
  '14': '#662483',
}

const DEFAULT_LINE_COLOR = '#64748b'
const TRANSFER_COLOR = '#facc15'

export function formatLineLabel(line: string): string {
  return `M${line}`
}

export function getLineColor(line: string): string {
  return LINE_COLORS[line] ?? DEFAULT_LINE_COLOR
}

export function getTransferColor(): string {
  return TRANSFER_COLOR
}

export type RouteLeg = {
  line: string
  stations: Array<{ node: { id: number; name: string; line: string }; index: number }>
}

export function buildRouteLegs(
  nodes: Array<{ id: number; name: string; line: string }>,
): RouteLeg[] {
  if (nodes.length === 0) {
    return []
  }

  const legs: RouteLeg[] = []
  let current: RouteLeg = {
    line: nodes[0].line,
    stations: [{ node: nodes[0], index: 0 }],
  }

  for (let i = 1; i < nodes.length; i++) {
    const node = nodes[i]
    if (node.line === current.line) {
      current.stations.push({ node, index: i })
    } else {
      legs.push(current)
      current = { line: node.line, stations: [{ node, index: i }] }
    }
  }
  legs.push(current)
  return legs
}

export function countTransfers(legs: RouteLeg[]): number {
  return Math.max(0, legs.length - 1)
}

export function segmentLineColor(fromLine: string, toLine: string): string {
  return fromLine === toLine ? getLineColor(fromLine) : getTransferColor()
}

export function isTransferSegment(fromLine: string, toLine: string): boolean {
  return fromLine !== toLine
}
