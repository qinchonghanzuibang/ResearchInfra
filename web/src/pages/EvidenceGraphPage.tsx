import { useCallback, useMemo, useState } from "react"
import { useQuery } from "@tanstack/react-query"
import {
  Background,
  Controls,
  MarkerType,
  MiniMap,
  ReactFlow,
  type Edge,
  type Node,
  type NodeMouseHandler,
} from "@xyflow/react"
import { Focus, Search, X } from "lucide-react"

import { api } from "../api"
import { EmptyState, ErrorState, LoadingState, PageHeader, StatusBadge } from "../components"
import type { Collection, GraphData, Project } from "../types"

const nodeColors: Record<string, string> = {
  source: "#66756e", document: "#4f6f7a", reading: "#806f55", paper: "#756988",
  idea: "#8a6a6a", project: "#445f59", experiment: "#6f704f", run: "#536b83",
  metric: "#58756b", table: "#6a6684", figure: "#7e6658", claim: "#915e5e",
  draft: "#665f56", agent_task: "#5c6375", evidence: "#49726b", unknown: "#a05c5c",
}

export function EvidenceGraphPage() {
  const [projectId, setProjectId] = useState("")
  const [search, setSearch] = useState("")
  const [types, setTypes] = useState<string[]>([])
  const [inspector, setInspector] = useState<any>(null)
  const graph = useQuery({ queryKey: ["graph", projectId], queryFn: () => api<GraphData>(`/evidence-graph${projectId ? `?project_id=${projectId}` : ""}`) })
  const projects = useQuery({ queryKey: ["projects"], queryFn: () => api<Collection<Project>>("/projects") })
  const allTypes = useMemo(() => [...new Set(graph.data?.nodes.map((node) => node.type) ?? [])].sort(), [graph.data])
  const visible = useMemo(() => {
    const nodes = (graph.data?.nodes ?? []).filter((node) => (!types.length || types.includes(node.type)) && (!search || `${node.label} ${node.id}`.toLowerCase().includes(search.toLowerCase())))
    const ids = new Set(nodes.map((node) => node.id))
    return { nodes, edges: (graph.data?.edges ?? []).filter((edge) => ids.has(edge.source) && ids.has(edge.target)) }
  }, [graph.data, search, types])
  const flowNodes: Node[] = visible.nodes.map((node, index) => ({ id: node.id, position: radialPosition(index, visible.nodes.length), data: { label: node.label, kind: node.type }, className: `graph-node ${node.dangling ? "dangling" : ""}`, style: { borderColor: nodeColors[node.type] ?? nodeColors.unknown } }))
  const flowEdges: Edge[] = visible.edges.map((edge) => ({ id: edge.id, source: edge.source, target: edge.target, label: edge.label, animated: edge.relationship === "contradicts", className: edge.dangling ? "dangling-edge" : edge.relationship === "contradicts" ? "contradictory-edge" : "", markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14 } }))
  const onNodeClick: NodeMouseHandler = useCallback((_event, node) => setInspector(graph.data?.nodes.find((item) => item.id === node.id)), [graph.data])

  return <div className="page graph-page"><PageHeader eyebrow="Provenance map" title="Evidence Graph" description="Only relationships stored in workspace files are drawn. Dangling references remain visible." actions={<div className="graph-count">{visible.nodes.length} nodes · {visible.edges.length} edges</div>} />
    <div className="graph-toolbar"><label className="search-field"><Search size={15} /><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Find node" /></label><select value={projectId} onChange={(event) => setProjectId(event.target.value)}><option value="">All projects</option>{projects.data?.items.map((project) => <option value={project.id} key={project.id}>{project.title}</option>)}</select><div className="type-filters">{allTypes.map((type) => <button className={types.includes(type) ? "active" : ""} key={type} onClick={() => setTypes((current) => current.includes(type) ? current.filter((item) => item !== type) : [...current, type])}>{type.replaceAll("_", " ")}</button>)}</div></div>
    <div className="graph-canvas">{graph.isLoading ? <LoadingState /> : graph.error ? <ErrorState error={graph.error} retry={() => graph.refetch()} /> : visible.nodes.length ? <ReactFlow nodes={flowNodes} edges={flowEdges} onNodeClick={onNodeClick} onEdgeClick={(_event, edge) => setInspector(graph.data?.edges.find((item) => item.id === edge.id))} fitView minZoom={0.2} maxZoom={1.8}><Background gap={24} size={1} /><MiniMap pannable zoomable nodeColor={(node) => node.style?.borderColor as string ?? "#66756e"} /><Controls showInteractive={false} /></ReactFlow> : <EmptyState title="No evidence relationships" detail="Nodes and edges appear only when canonical files contain real objects and references." />}
      {inspector && <aside className="graph-inspector"><button className="icon-button inspector-close" onClick={() => setInspector(null)}><X size={16} /></button><div className="eyebrow">{"source" in inspector ? "Relationship" : inspector.type}</div><h2>{inspector.label || inspector.id}</h2>{inspector.dangling && <StatusBadge value="dangling reference" />}<dl className="metadata-list">{Object.entries(inspector).filter(([key]) => !["label"].includes(key)).map(([key, value]) => <div key={key}><dt>{key.replaceAll("_", " ")}</dt><dd>{String(value ?? "not recorded")}</dd></div>)}</dl></aside>}
    </div>
    <div className="graph-legend"><Focus size={14} /><span>Click a node or edge to inspect its stored provenance.</span>{Object.entries(nodeColors).slice(0, 7).map(([type, color]) => <span key={type}><i style={{ background: color }} />{type.replaceAll("_", " ")}</span>)}</div>
  </div>
}

function radialPosition(index: number, total: number) {
  const ring = Math.floor(index / 12)
  const ringStart = ring * 12
  const inRing = Math.min(12, total - ringStart)
  const angle = ((index - ringStart) / Math.max(inRing, 1)) * Math.PI * 2
  const radius = 240 + ring * 230
  return { x: 520 + Math.cos(angle) * radius, y: 360 + Math.sin(angle) * radius }
}
