---
title: "Dependency Graph"
lang: en
---

import React, { useState, useMemo } from 'react';
import { RULE_PACK_DATA } from './_common/data/rule-packs.js';

const t = window.__t || ((zh, en) => en);

// Category mapping for dependency graph (uses broader categories for visual grouping)
const DEP_GRAPH_CAT = { database: 'database', messaging: 'middleware', runtime: 'runtime', webserver: 'middleware', infrastructure: 'infra' };

// Conceptual nodes the graph draws but the platform does not ship as Rule Packs.
// Counts here are illustrative, not derived from platform-data.json.
const CONCEPTUAL_NODES = [
  { id: 'node', label: 'Node Exporter', category: 'infra', exporter: 'node_exporter', metrics: 25, alerts: 12 },
  { id: 'etcd', label: 'etcd', category: 'infra', exporter: 'etcd', metrics: 10, alerts: 6 },
  { id: 'coredns', label: 'CoreDNS', category: 'infra', exporter: 'coredns', metrics: 8, alerts: 5 },
  { id: 'custom', label: 'Custom', category: 'custom', exporter: 'user-defined', metrics: 10, alerts: 5 },
];

// Real Rule Pack nodes from the canonical accessor (canonicalize PR-3). Online
// this resolves to window.__PLATFORM_DATA.rulePacks; offline to the baked-in
// mirror in _common/data/rule-packs.js — one catalog, drift-gated against
// platform-data.json. The old offline table had drifted to a v2.7.0 snapshot,
// omitted 6 packs entirely, and filed Elasticsearch under `middleware` while
// the online path filed it under `database`.
const PACKS = (() => {
  const packs = Object.entries(RULE_PACK_DATA).map(([key, p]) => ({
    id: key,
    label: p.label,
    category: DEP_GRAPH_CAT[p.category] || p.category,
    exporter: p.exporter,
    metrics: (p.metrics || []).length,
    alerts: p.alertRules,
  }));
  for (const node of CONCEPTUAL_NODES) {
    if (!RULE_PACK_DATA[node.id]) packs.push(node);
  }
  return packs;
})();

// Pack -> pack edges are the catalog's `suggests` (rule-packs/pack-catalog.yaml,
// via RULE_PACK_DATA[*].dependencies), each with its pack's suggest_reason. They
// used to be typed here and had drifted: kafka/elasticsearch -> jvm drawn as
// 'requires' while the catalog only suggests it, oracle / db2 / clickhouse /
// jvm -> kubernetes missing (#4989). The platform has no "requires" between
// packs: every pack can be deployed on its own.
const PACK_EDGES = Object.entries(RULE_PACK_DATA).flatMap(([from, p]) => {
  const dep = p.dependencies;
  if (!dep) return [];
  const reason = typeof dep.reason === 'object' ? t(dep.reason.zh, dep.reason.en) : dep.reason;
  return (dep.suggests || []).map((to) => ({ from, to, type: 'suggests', reason }));
});

// ⛔ CONCEPTUAL edges only: each touches a node the platform does not ship as a
// Rule Pack (CONCEPTUAL_NODES above — node, etcd, coredns), so no
// catalog can derive them. Hand-written on purpose; never put a pack -> pack
// edge here (write `suggests` in the catalog instead).
const CONCEPTUAL_EDGES = [
  { from: 'kubernetes', to: 'node', type: 'suggests', reason: t('節點層監控補充 Pod 監控', 'Node-level monitoring complements pod monitoring') },
  { from: 'etcd', to: 'kubernetes', type: 'requires', reason: t('etcd 是 K8s 核心元件', 'etcd is a core K8s component') },
  { from: 'coredns', to: 'kubernetes', type: 'requires', reason: t('CoreDNS 是 K8s DNS 服務', 'CoreDNS is K8s DNS service') },
];

const EDGES = [...PACK_EDGES, ...CONCEPTUAL_EDGES];

// Node category colors → design tokens (#444). Each category resolves to a
// --da-color-dep-<cat>-{bg,light,text} triple defined in design-tokens.css
// (light + dark), so the graph follows theme switching automatically.
// bg = the circle's outline; light = fill, text = label. A selected node swaps
// light and text, so its label keeps the pair's contrast in both themes.
// var() resolves in SVG fill/stroke attrs — same mechanism the
// edge <line>/<marker> already use above.
const CATEGORY_COLORS = {
  infra: { bg: 'var(--da-color-dep-infra-bg)', light: 'var(--da-color-dep-infra-light)', text: 'var(--da-color-dep-infra-text)' },
  database: { bg: 'var(--da-color-dep-database-bg)', light: 'var(--da-color-dep-database-light)', text: 'var(--da-color-dep-database-text)' },
  middleware: { bg: 'var(--da-color-dep-middleware-bg)', light: 'var(--da-color-dep-middleware-light)', text: 'var(--da-color-dep-middleware-text)' },
  runtime: { bg: 'var(--da-color-dep-runtime-bg)', light: 'var(--da-color-dep-runtime-light)', text: 'var(--da-color-dep-runtime-text)' },
  custom: { bg: 'var(--da-color-dep-custom-bg)', light: 'var(--da-color-dep-custom-light)', text: 'var(--da-color-dep-custom-text)' },
};

/* ── Layout: circular ── */
function computeLayout(packs) {
  const cx = 400, cy = 300, rx = 300, ry = 220;
  const positions = {};
  packs.forEach((p, i) => {
    const angle = (2 * Math.PI * i) / packs.length - Math.PI / 2;
    positions[p.id] = { x: cx + rx * Math.cos(angle), y: cy + ry * Math.sin(angle) };
  });
  return positions;
}

export default function DependencyGraph() {
  const [selected, setSelected] = useState(null);
  const [hoveredEdge, setHoveredEdge] = useState(null);
  const [showType, setShowType] = useState('all'); // all, requires, suggests

  const positions = useMemo(() => computeLayout(PACKS), []);

  const filteredEdges = useMemo(() => {
    if (showType === 'all') return EDGES;
    return EDGES.filter(e => e.type === showType);
  }, [showType]);

  const selectedPack = selected ? PACKS.find(p => p.id === selected) : null;
  const relatedEdges = selected ? EDGES.filter(e => e.from === selected || e.to === selected) : [];
  const relatedIds = new Set(relatedEdges.flatMap(e => [e.from, e.to]));

  const svgW = 800, svgH = 600;
  const svgStyle = { minHeight: '400px' };
  const pointerStyle = { cursor: 'pointer' };

  return (
    <div className="min-h-screen bg-gradient-to-br from-[color:var(--da-color-surface)] to-[color:var(--da-color-surface-hover)] p-8">
      <div className="max-w-6xl mx-auto">
        <h1 className="text-3xl font-bold text-[color:var(--da-color-fg)] mb-2">{t('依賴關係圖', 'Dependency Graph')}</h1>
        <p className="text-[color:var(--da-color-muted)] mb-6">{t('視覺化 Rule Pack 之間的依賴和建議搭配關係', 'Visualize dependencies and suggested pairings between Rule Packs')}</p>

        {/* Filter */}
        <div className="flex items-center gap-3 mb-6">
          <span className="text-sm text-[color:var(--da-color-muted)]">{t('顯示', 'Show')}:</span>
          {[
            { v: 'all', label: t('全部', 'All') },
            { v: 'requires', label: t('必要依賴', 'Required') },
            { v: 'suggests', label: t('建議搭配', 'Suggested') },
          ].map(f => (
            <button key={f.v} onClick={() => setShowType(f.v)}
              className={`px-3 py-1.5 rounded-lg text-xs font-medium ${showType === f.v ? 'bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)]' : 'bg-[color:var(--da-color-card-bg)] border border-[color:var(--da-color-surface-border)] text-[color:var(--da-color-muted)] hover:border-[color:var(--da-color-accent)]'}`}>
              {f.label}
            </button>
          ))}
          {selected && (
            <button onClick={() => setSelected(null)} className="ml-auto text-xs text-[color:var(--da-color-muted)] hover:text-[color:var(--da-color-fg)] border border-[color:var(--da-color-surface-border)] px-3 py-1.5 rounded-lg">
              {t('清除選取', 'Clear Selection')}
            </button>
          )}
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          {/* SVG Graph */}
          <div className="lg:col-span-2 bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-4 overflow-hidden">
            <svg viewBox={'0 0 ' + svgW + ' ' + svgH} className="w-full" style={svgStyle}>
              <defs>
                <marker id="arrow-req" viewBox="0 0 10 7" refX="10" refY="3.5" markerWidth="8" markerHeight="6" orient="auto">
                  <polygon points="0 0, 10 3.5, 0 7" fill="var(--da-color-error)" />
                </marker>
                <marker id="arrow-sug" viewBox="0 0 10 7" refX="10" refY="3.5" markerWidth="8" markerHeight="6" orient="auto">
                  <polygon points="0 0, 10 3.5, 0 7" fill="var(--da-color-info)" />
                </marker>
              </defs>

              {/* Edges */}
              {filteredEdges.map((edge, i) => {
                const from = positions[edge.from];
                const to = positions[edge.to];
                if (!from || !to) return null;
                const isHighlighted = selected && (edge.from === selected || edge.to === selected);
                const isDimmed = selected && !isHighlighted;
                const isHovered = hoveredEdge === i;

                // Offset endpoint to not overlap node circle
                const dx = to.x - from.x, dy = to.y - from.y;
                const dist = Math.sqrt(dx * dx + dy * dy);
                const r = 28;
                const tx = to.x - (dx / dist) * r;
                const ty = to.y - (dy / dist) * r;
                const fx = from.x + (dx / dist) * r;
                const fy = from.y + (dy / dist) * r;

                return (
                  <g key={i}
                    onMouseEnter={() => setHoveredEdge(i)}
                    onMouseLeave={() => setHoveredEdge(null)}
                    style={pointerStyle} className="cursor-pointer">
                    <line x1={fx} y1={fy} x2={tx} y2={ty}
                      stroke={edge.type === 'requires' ? 'var(--da-color-error)' : 'var(--da-color-info)'}
                      strokeWidth={isHighlighted || isHovered ? 3 : 1.5}
                      strokeDasharray={edge.type === 'suggests' ? '6 4' : 'none'}
                      opacity={isDimmed ? 0.15 : isHighlighted || isHovered ? 1 : 0.5}
                      markerEnd={edge.type === 'requires' ? 'url(#arrow-req)' : 'url(#arrow-sug)'} />
                    {isHovered && (
                      <text x={(from.x + to.x) / 2} y={(from.y + to.y) / 2 - 8}
                        textAnchor="middle" fontSize="10" fill="var(--da-color-fg)"
                        className="pointer-events-none">
                        {edge.reason}
                      </text>
                    )}
                  </g>
                );
              })}

              {/* Nodes */}
              {PACKS.map(pack => {
                const pos = positions[pack.id];
                const color = CATEGORY_COLORS[pack.category];
                const isSelected = selected === pack.id;
                const isRelated = selected && relatedIds.has(pack.id);
                const isDimmed = selected && !isSelected && !isRelated;

                return (
                  <g key={pack.id}
                    onClick={() => setSelected(isSelected ? null : pack.id)}
                    style={pointerStyle} className="cursor-pointer"
                    opacity={isDimmed ? 0.25 : 1}>
                    <circle cx={pos.x} cy={pos.y} r={isSelected ? 30 : 24}
                      fill={isSelected ? color.text : color.light}
                      stroke={color.bg} strokeWidth={isSelected ? 3 : 1.5} />
                    <text x={pos.x} y={pos.y + 1} textAnchor="middle" dominantBaseline="middle"
                      fontSize={pack.label.length > 10 ? 9 : 10} fontWeight="bold"
                      fill={isSelected ? color.light : color.text}
                      stroke={isSelected ? color.text : 'none'} strokeWidth={isSelected ? 3 : 0}
                      paintOrder="stroke">
                      {pack.label}
                    </text>
                    <text x={pos.x} y={pos.y + 42} textAnchor="middle" fontSize="9" fill="var(--da-color-muted)">
                      {pack.alerts}a / {pack.metrics}m
                    </text>
                  </g>
                );
              })}
            </svg>
          </div>

          {/* Detail panel */}
          <div className="space-y-4">
            {/* Legend */}
            <div className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-4">
              <h3 className="text-xs font-semibold text-[color:var(--da-color-muted)] uppercase mb-3">{t('圖例', 'Legend')}</h3>
              <div className="space-y-2 text-xs">
                {Object.entries(CATEGORY_COLORS).map(([cat, c]) => (
                  <div key={cat} className="flex items-center gap-2">
                    <span className="w-3 h-3 rounded-full" style={({ backgroundColor: c.bg })}></span>
                    <span className="capitalize text-[color:var(--da-color-fg)]">{cat}</span>
                  </div>
                ))}
                <hr className="my-2 border-[color:var(--da-color-surface-border)]" />
                <div className="flex items-center gap-2">
                  <span className="w-8 h-0 border-t-2 border-[color:var(--da-color-error)]" />
                  <span className="text-[color:var(--da-color-muted)]">{t('必要依賴', 'Required')}</span>
                </div>
                <div className="flex items-center gap-2">
                  <span className="w-8 h-0 border-t-2 border-[color:var(--da-color-info)] border-dashed" />
                  <span className="text-[color:var(--da-color-muted)]">{t('建議搭配', 'Suggested')}</span>
                </div>
              </div>
            </div>

            {/* Selected pack detail */}
            {selectedPack ? (
              <div className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-4">
                <h3 className="font-semibold text-[color:var(--da-color-fg)] mb-2">{selectedPack.label}</h3>
                <div className="space-y-2 text-sm">
                  <div className="flex justify-between"><span className="text-[color:var(--da-color-muted)]">{t('分類', 'Category')}</span><span className="capitalize font-medium text-[color:var(--da-color-fg)]">{selectedPack.category}</span></div>
                  <div className="flex justify-between"><span className="text-[color:var(--da-color-muted)]">Exporter</span><span className="font-mono text-xs text-[color:var(--da-color-fg)]">{selectedPack.exporter}</span></div>
                  <div className="flex justify-between"><span className="text-[color:var(--da-color-muted)]">{t('Metrics', 'Metrics')}</span><span className="font-bold text-[color:var(--da-color-fg)]">{selectedPack.metrics}</span></div>
                  <div className="flex justify-between"><span className="text-[color:var(--da-color-muted)]">{t('Alerts', 'Alerts')}</span><span className="font-bold text-[color:var(--da-color-fg)]">{selectedPack.alerts}</span></div>
                </div>
                {relatedEdges.length > 0 && (
                  <div className="mt-4">
                    <h4 className="text-xs font-semibold text-[color:var(--da-color-muted)] uppercase mb-2">{t('關聯', 'Connections')}</h4>
                    <div className="space-y-2">
                      {relatedEdges.map((e, i) => {
                        const other = e.from === selected ? e.to : e.from;
                        const direction = e.from === selected ? '→' : '←';
                        return (
                          <div key={i} className="text-xs p-2 rounded-lg bg-[color:var(--da-color-surface)]">
                            <div className="flex items-center gap-1">
                              <span className={`px-1.5 py-0.5 rounded ${e.type === 'requires' ? 'bg-[color:var(--da-color-error-soft)] text-[color:var(--da-color-error-text)]' : 'bg-[color:var(--da-color-info-soft)] text-[color:var(--da-color-info-text)]'}`}>
                                {e.type}
                              </span>
                              <span className="text-[color:var(--da-color-fg)]">{direction} {other}</span>
                            </div>
                            <p className="text-[color:var(--da-color-muted)] mt-1">{e.reason}</p>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            ) : (
              <div className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-4 text-center text-sm text-[color:var(--da-color-muted)]">
                {t('點擊節點查看詳情', 'Click a node to see details')}
              </div>
            )}

            {/* Stats */}
            <div className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-4">
              <h3 className="text-xs font-semibold text-[color:var(--da-color-muted)] uppercase mb-2">{t('統計', 'Stats')}</h3>
              <div className="grid grid-cols-2 gap-2 text-xs">
                <div className="text-[color:var(--da-color-muted)]">{t('Rule Pack', 'Rule Packs')}</div><div className="font-bold text-[color:var(--da-color-fg)]">{PACKS.length}</div>
                <div className="text-[color:var(--da-color-muted)]">{t('依賴關係', 'Dependencies')}</div><div className="font-bold text-[color:var(--da-color-fg)]">{EDGES.filter(e => e.type === 'requires').length}</div>
                <div className="text-[color:var(--da-color-muted)]">{t('建議搭配', 'Suggestions')}</div><div className="font-bold text-[color:var(--da-color-fg)]">{EDGES.filter(e => e.type === 'suggests').length}</div>
                <div className="text-[color:var(--da-color-muted)]">{t('總 Alerts', 'Total Alerts')}</div><div className="font-bold text-[color:var(--da-color-fg)]">{PACKS.reduce((s, p) => s + p.alerts, 0)}</div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
