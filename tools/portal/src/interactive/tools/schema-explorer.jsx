---
title: "YAML Schema Explorer"
lang: en
---

import React, { useState, useMemo } from 'react';
import SILENT_SCHEMA from './_common/data/silent-mode-schema.json';
import { silentModeExpires } from './tenant-manager/utils/mode-expiry.js';
import { THRESHOLD_KEYS } from './_common/data/threshold-catalog.js';
import { PACK_IDS } from './_common/data/pack-catalog.js';

const t = window.__t || ((zh, en) => en);

// _silent_mode is rendered from a verbatim copy of the schema definition, not
// restated here (#1988): docs/schemas/tenant-config.schema.json
// #/definitions/silentMode (deep-equal drift guard in
// tests/silent-mode-schema.drift.test.ts). Types are read from the
// definition, and each sub-key shows the definition's own description; only
// the short labels are written here.
const SILENT = SILENT_SCHEMA.definition;
const SILENT_LABELS = {
  target: t('要靜默的 severity', 'Severity to silence'),
  expires: t('自動失效時間', 'Auto-expiry time'),
  reason: t('原因', 'Reason'),
};
const typeOf = (d) => (d.enum
  ? d.enum.map(v => JSON.stringify(v)).join(' | ')
  : (d.format ? `${d.type} (${d.format})` : d.type));
// Insertable example taken from the schema itself (examples[0], else
// default). Timestamps are skipped: a fixed date is either already past or
// silences for decades (#1988), so a date-time field offers no insert.
const schemaExample = (p) => {
  if (p.format === 'date-time') return undefined;
  const v = p.examples ? p.examples[0] : p.default;
  return v === undefined ? undefined : JSON.stringify(v);
};
function silentModeNode() {
  const object = SILENT.oneOf.find(b => b.type === 'object') || {};
  const required = object.required || [];
  return {
    key: '_silent_mode',
    type: SILENT.oneOf.map(typeOf).join(' | '),
    desc: t('靜默模式：告警照常產生，通知被抑制', 'Silent mode: alerts still fire, notifications are suppressed'),
    rulePack: 'all',
    children: Object.entries(object.properties || {}).map(([key, p]) => ({
      key,
      type: typeOf(p),
      desc: (SILENT_LABELS[key] || key) + (required.includes(key) ? t('（必填）', ' (required)') : '')
        + (p.description ? `: ${p.description}` : ''),
      rulePack: 'all',
      example: schemaExample(p),
    })),
  };
}

// Not enumerated here: the per-type contract lives in
// tenant-config.schema.json#/definitions/receiver, and a receiver breaking it
// has its whole route dropped (#2033). The examples inserted from here are
// pinned by tests/receiver-required.drift.test.ts.
const RECEIVER_RANGE = 'type decides the required fields (see tenant-config.schema.json)';

/* ── Tenant-file schema tree ──
 * Every key below is written under tenants.<id>: in a tenant file
 * (docs/schemas/tenant-config.schema.json#/definitions/tenantConfig).
 * Platform files (_defaults.yaml, _routing_profiles.yaml, _domain_policy.yaml)
 * have their own schemas and are not listed here
 * (#2033). tests/schema-explorer-schema.drift.test.tsx checks every path below
 * against the live tenant schema and validates every insert.
 * `<tenant_name>` stands for the tenant itself: its children sit directly
 * under tenants.<id>:. A `[].` prefix marks a key inside an array item. */
const TENANT_PLACEHOLDER = '<tenant_name>';
// The threshold keys come from the platform's own catalog
// (_common/data/threshold-catalog.js), not a list typed here: that list taught
// `mariadb_connections_warning`, `node_disk_usage_warning` and more keys no
// reader reads. A key with no platform value says so; its number is a
// reference to start from. `<key>_critical` is not listed per key (see the
// catalog for why).
const THRESHOLD_CHILDREN = THRESHOLD_KEYS.map(({ key, pack, unit, desc, value, declared }) => ({
  key,
  type: 'number | "disable"',
  desc: declared
    ? t(`${desc}（${unit}；平台不給值，參考值 ${value}）`, `${desc} (${unit}; no platform value, reference ${value})`)
    : t(`${desc}（${unit}；平台值 ${value}）`, `${desc} (${unit}; platform value ${value})`),
  rulePack: pack,
  example: `"${value}"`,
}));
const SCHEMA = [
  {
    key: TENANT_PLACEHOLDER,
    type: 'map',
    desc: t('Tenant 配置區塊（如 db-a, db-b）', 'Tenant config block (e.g., db-a, db-b)'),
    rulePack: 'all',
    children: [
      ...THRESHOLD_CHILDREN,
    ],
  },
  silentModeNode(),
  {
    key: '_state_maintenance',
    type: '"enable" | "disable" | object',
    desc: t('維護模式：大多數告警不觸發，少數照響', 'Maintenance mode: most alerts do not fire, a few still do'),
    rulePack: 'all',
    children: [
      { key: 'target', type: '"enable" | "disable" | "disabled" | "off" | "false"', desc: t('開關：enable 開、disable（或 disabled／off／false）關；與 enabled 擇一，兩者矛盾時整個值讀不懂、不開', 'Switch: enable turns it on, disable (or disabled / off / false) off; use it or enabled — if they disagree the whole value is not read and maintenance stays off'), rulePack: 'all', example: '"enable"' },
      { key: 'enabled', type: 'boolean', desc: t('開關（布林）：true 開、false 關。沒寫開關時有 expires 就開到到期；recurring 的每個窗口內也開（exporter 自己判斷）；開關說關時窗口內也不開', 'Switch (boolean): true on, false off. With no switch, expires turns it on until it lapses; inside each recurring window it is on too (the exporter evaluates the windows); a switch that says off keeps the windows off as well'), rulePack: 'all', example: 'true' },
      { key: 'expires', type: 'string (date-time, RFC3339)', desc: t('自動失效時間（UTC，例如 now + 7 天）；無法解析時整個設定被忽略', 'Auto-expiry timestamp (UTC, e.g. now + 7 days); an unparseable value makes the whole setting ignored'), rulePack: 'all' },
      { key: 'reason', type: 'string', desc: t('原因', 'Reason'), rulePack: 'all', example: '"Planned DB migration"' },
      { key: 'recurring', type: 'array', desc: t('每週維護窗口：窗口內開啟維護模式（UTC；舊的 cron + duration 寫法不再接受）', 'Weekly maintenance windows: maintenance mode is on inside them (UTC; the old cron + duration form is no longer accepted)'), rulePack: 'all',
        children: [
          { key: '[].weekdays', type: 'array', desc: t('開窗的星期（UTC，必填）：sun mon tue wed thu fri sat', 'Weekdays the window opens on (UTC, required): sun mon tue wed thu fri sat'), rulePack: 'all', example: '["sun"]' },
          { key: '[].window', type: 'string', desc: t('UTC HH:MM-HH:MM（必填）；跨午夜的窗口算在開始那天', 'UTC HH:MM-HH:MM (required); a window that crosses midnight belongs to the day it starts on'), rulePack: 'all', example: '"02:00-06:00"' },
          { key: '[].reason', type: 'string', desc: t('原因（選填）', 'Reason (optional)'), rulePack: 'all', example: '"Weekly patching"' },
        ],
      },
    ],
  },
  {
    key: '_routing',
    type: 'object',
    desc: t('告警路由配置', 'Alert routing configuration'),
    rulePack: 'all',
    children: [
      { key: 'receiver', type: 'object', desc: t('接收器（exporter 必讀；缺少時整個 _routing 被略過）。以 type 決定必填欄位', 'Receiver (required by the exporter; without it the whole _routing is skipped). `type` decides the required fields'), rulePack: 'all', range: RECEIVER_RANGE },
      { key: 'group_by', type: 'array', desc: t('分組標籤', 'Grouping labels'), rulePack: 'all', example: '["alertname", "tenant"]' },
      { key: 'group_wait', type: 'string', desc: t('告警分組等待時間', 'Alert group wait time'), rulePack: 'all', example: '"30s"', range: '5s–5m' },
      { key: 'group_interval', type: 'string', desc: t('告警分組間隔', 'Alert group interval'), rulePack: 'all', example: '"5m"', range: '5s–5m' },
      { key: 'repeat_interval', type: 'string', desc: t('重複通知間隔', 'Repeat notification interval'), rulePack: 'all', example: '"4h"', range: '1m–72h' },
      { key: 'overrides', type: 'array', desc: t('Per-rule 路由覆寫', 'Per-rule routing overrides'), rulePack: 'all' },
      { key: 'routes', type: 'array', desc: t('依 label 等值分流的子路由（排在 overrides 之後；ADR-104）', 'Label-equality sub-routes, matched after overrides (ADR-104)'), rulePack: 'all' },
    ],
  },
  {
    key: '_routing_profile',
    type: 'string',
    desc: t('引用 _routing_profiles.yaml 中的具名路由設定檔（ADR-104）', 'Name of a routing profile defined in _routing_profiles.yaml (ADR-104)'),
    rulePack: 'all',
    example: '"team-sre-apac"',
  },
  {
    key: '_metadata',
    type: 'object',
    desc: t('Tenant metadata，透過 info metric 注入 Runbook 等', 'Tenant metadata injected via info metric for Runbook etc.'),
    rulePack: 'all',
    children: [
      { key: 'runbook_url', type: 'string', desc: t('Runbook 基底 URL', 'Runbook base URL'), rulePack: 'all' },
      { key: 'owner', type: 'string', desc: t('負責團隊或人', 'Owning team or person'), rulePack: 'all', example: '"dba-team"' },
      { key: 'tier', type: 'string', desc: t('服務等級', 'Service tier'), rulePack: 'all', example: '"tier-1"' },
    ],
  },
];

const RULE_PACKS = ['all', ...PACK_IDS];

// Insert payload for a leaf at `path` (the keys from the tree root to the
// leaf): a whole tenant document, `tenants:` at the root and the leaf nested
// under its parents, so the playground receives something it can check.
// `<tenant_name>` is the tenant itself; `[].key` opens an array item.
function insertSegments(path) {
  return path
    .filter(k => k !== TENANT_PLACEHOLDER)
    .flatMap(k => (k.startsWith('[].') ? ['[]', k.slice(3)] : [k]));
}
// A leaf under these roots is not safe on its own, so its insert also carries
// a sibling (#2033): a `_routing` without `receiver` is skipped by the
// exporter (WARN) and rejected by da-guard; a `_state_maintenance` without
// `expires` keeps the tenant in maintenance indefinitely, so it gets a
// relative expiry computed from `now` (never a fixed date).
const INSERT_SIBLINGS = {
  _routing: () => [
    'receiver:',
    '  type: "webhook"',
    '  url: "https://webhook.example.com/alerts"',
  ],
  _state_maintenance: (now) => [`expires: "${silentModeExpires(now)}"`],
};

function buildInsertYaml(path, example, now = new Date(), tenantId = 'db-a') {
  const lines = ['# Inserted from Schema Explorer', 'tenants:', `  ${tenantId}:`];
  const segs = insertSegments(path);
  let indent = 4;
  let item = false;
  segs.forEach((seg, i) => {
    if (seg === '[]') { item = true; return; }
    const last = i === segs.length - 1;
    lines.push(`${' '.repeat(indent)}${item ? '- ' : ''}${seg}:${last ? ` ${example}` : ''}`);
    if (i === 0 && !last && INSERT_SIBLINGS[seg]) {
      for (const l of INSERT_SIBLINGS[seg](now)) lines.push(`${' '.repeat(indent + 2)}${l}`);
    }
    indent += item ? 4 : 2;
    item = false;
  });
  return lines.join('\n');
}

function SchemaNode({ node, depth, path = [node.key], search, expandedKeys, toggleExpand, onInsert }) {
  const matchesSearch = search && (
    node.key.toLowerCase().includes(search.toLowerCase()) ||
    node.desc.toLowerCase().includes(search.toLowerCase())
  );
  const hasChildren = node.children && node.children.length > 0;
  const isExpanded = expandedKeys.has(node.key);
  const indent = depth * 20;

  // If searching and this node + children don't match, hide
  const childrenMatch = hasChildren && node.children.some(c =>
    c.key.toLowerCase().includes((search || '').toLowerCase()) ||
    c.desc.toLowerCase().includes((search || '').toLowerCase())
  );
  if (search && !matchesSearch && !childrenMatch && depth > 0) return null;

  const nodePaddingStyle = { paddingLeft: indent + 12 };
  return (
    <>
      <div
        className={`flex items-start gap-2 py-2 px-3 rounded-lg transition-colors ${matchesSearch ? 'bg-[color:var(--da-color-warning-soft)]' : 'hover:bg-[color:var(--da-color-surface-hover)]'}`}
        style={nodePaddingStyle}
      >
        {hasChildren ? (
          <button onClick={() => toggleExpand(node.key)} className="mt-0.5 text-[color:var(--da-color-muted)] hover:text-[color:var(--da-color-fg)] flex-shrink-0 w-5 text-center">
            {isExpanded ? '▾' : '▸'}
          </button>
        ) : (
          <span className="w-5 flex-shrink-0" />
        )}
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2 flex-wrap">
            <code className="text-sm font-bold text-[color:var(--da-color-info-text)] bg-[color:var(--da-color-accent-soft)] px-1.5 py-0.5 rounded">{node.key}</code>
            <span className="text-xs text-[color:var(--da-color-muted)] font-mono">{node.type}</span>
            {node.rulePack && node.rulePack !== 'all' && (
              <span className="text-xs px-1.5 py-0.5 rounded bg-[color:var(--da-color-tag-bg)] text-[color:var(--da-color-semantic-other)]">{node.rulePack}</span>
            )}
            {node.range && (
              <span className="text-xs text-[color:var(--da-color-muted)]">[{node.range}]</span>
            )}
          </div>
          <p className="text-xs text-[color:var(--da-color-muted)] mt-0.5">{node.desc}</p>
          {node.example && (
            <div className="flex items-center gap-2 mt-1">
              <span className="text-xs text-[color:var(--da-color-muted)]">{t('範例', 'e.g.')}:</span>
              <code className="text-xs bg-[color:var(--da-color-surface-hover)] px-1.5 py-0.5 rounded text-[color:var(--da-color-fg)]">{node.example}</code>
              {onInsert && !hasChildren && (
                <button onClick={() => onInsert(node, path)} className="text-xs text-[color:var(--da-color-accent)] hover:underline">
                  {t('插入 Playground', 'Insert to Playground')} →
                </button>
              )}
            </div>
          )}
        </div>
      </div>
      {hasChildren && isExpanded && node.children.map((child, i) => (
        <SchemaNode key={`${node.key}-${i}`} node={child} depth={depth + 1} path={[...path, child.key]}
          search={search} expandedKeys={expandedKeys} toggleExpand={toggleExpand} onInsert={onInsert} />
      ))}
    </>
  );
}

export { SCHEMA, TENANT_PLACEHOLDER, buildInsertYaml };

export default function SchemaExplorer() {
  const [search, setSearch] = useState('');
  const [filterPack, setFilterPack] = useState('all');
  const [expandedKeys, setExpandedKeys] = useState(new Set(['<tenant_name>', '_routing']));

  const toggleExpand = (key) => {
    setExpandedKeys(prev => {
      const next = new Set(prev);
      next.has(key) ? next.delete(key) : next.add(key);
      return next;
    });
  };

  const expandAll = () => {
    const all = new Set();
    const collect = (nodes) => nodes.forEach(n => { all.add(n.key); if (n.children) collect(n.children); });
    collect(SCHEMA);
    setExpandedKeys(all);
  };
  const collapseAll = () => setExpandedKeys(new Set());

  const filtered = useMemo(() => {
    if (filterPack === 'all') return SCHEMA;
    return SCHEMA.map(node => {
      if (!node.children) return node;
      const filteredChildren = node.children.filter(c => c.rulePack === 'all' || c.rulePack === filterPack);
      return { ...node, children: filteredChildren };
    }).filter(n => !n.children || n.children.length > 0);
  }, [filterPack]);

  // Count all leaf keys
  const totalKeys = useMemo(() => {
    let count = 0;
    const walk = (nodes) => nodes.forEach(n => { count++; if (n.children) walk(n.children); });
    walk(filtered);
    return count;
  }, [filtered]);

  const handleInsert = (node, path) => {
    const encoded = btoa(unescape(encodeURIComponent(buildInsertYaml(path, node.example))));
    window.open(`../assets/jsx-loader.html?component=../playground.jsx#yaml=${encoded}`, '_blank');
  };

  return (
    <div className="min-h-screen bg-gradient-to-br from-[color:var(--da-color-bg)] to-[color:var(--da-color-surface-hover)] p-8">
      <div className="max-w-5xl mx-auto">
        <h1 className="text-3xl font-bold text-[color:var(--da-color-fg)] mb-2">{t('YAML Schema 瀏覽器', 'YAML Schema Explorer')}</h1>
        <p className="text-[color:var(--da-color-muted)] mb-6">{t('互動式瀏覽租戶檔 tenants.<id>: 之下的合法 YAML key，了解型別、範圍和所屬 Rule Pack。平台檔（_defaults.yaml、_routing_profiles.yaml、_domain_policy.yaml 等）有各自的 schema，不在此列。',
          'Browse the valid YAML keys under tenants.<id>: in a tenant file — types, ranges, and Rule Pack ownership. Platform files (_defaults.yaml, _routing_profiles.yaml, _domain_policy.yaml, …) have their own schemas and are not listed here.')}</p>

        {/* Toolbar */}
        <div className="flex flex-wrap items-center gap-3 mb-6">
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={t('搜尋 key 或描述...', 'Search key or description...')}
            className="flex-1 min-w-48 px-4 py-2 border border-[color:var(--da-color-surface-border)] rounded-lg text-sm bg-[color:var(--da-color-card-bg)] text-[color:var(--da-color-fg)] focus:ring-2 focus:ring-[color:var(--da-color-accent)] focus:border-[color:var(--da-color-accent)]"
          />
          <select value={filterPack} onChange={(e) => setFilterPack(e.target.value)}
            aria-label={t('依 Rule Pack 篩選', 'Filter by Rule Pack')}
            className="px-3 py-2 border border-[color:var(--da-color-surface-border)] rounded-lg text-sm bg-[color:var(--da-color-card-bg)]">
            {RULE_PACKS.map(rp => (
              <option key={rp} value={rp}>{rp === 'all' ? t('所有 Rule Pack', 'All Rule Packs') : rp}</option>
            ))}
          </select>
          <button onClick={expandAll} className="px-3 py-2 text-xs text-[color:var(--da-color-accent)] hover:text-[color:var(--da-color-accent-hover)] border border-[color:var(--da-color-accent-border-soft)] rounded-lg hover:bg-[color:var(--da-color-accent-soft)]">
            {t('全部展開', 'Expand All')}
          </button>
          <button onClick={collapseAll} className="px-3 py-2 text-xs text-[color:var(--da-color-muted)] hover:text-[color:var(--da-color-fg)] border border-[color:var(--da-color-surface-border)] rounded-lg hover:bg-[color:var(--da-color-surface-hover)]">
            {t('全部收合', 'Collapse All')}
          </button>
        </div>

        {/* Stats */}
        <div className="text-xs text-[color:var(--da-color-muted)] mb-3">
          {t(`顯示 ${totalKeys} 個 key`, `Showing ${totalKeys} keys`)}
          {filterPack !== 'all' && <span className="ml-2 px-2 py-0.5 bg-[color:var(--da-color-tag-bg)] text-[color:var(--da-color-semantic-other)] rounded">{filterPack}</span>}
        </div>

        {/* Tree */}
        <div className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-4 space-y-0.5">
          {filtered.map((node, i) => (
            <SchemaNode key={i} node={node} depth={0} search={search}
              expandedKeys={expandedKeys} toggleExpand={toggleExpand} onInsert={handleInsert} />
          ))}
        </div>

        {/* Legend */}
        <div className="mt-6 flex flex-wrap gap-4 text-xs text-[color:var(--da-color-muted)]">
          <span><code className="bg-[color:var(--da-color-accent-soft)] text-[color:var(--da-color-info-text)] px-1 rounded">key</code> {t('鍵名', 'Key name')}</span>
          <span><span className="font-mono text-[color:var(--da-color-muted)]">type</span> {t('資料類型', 'Data type')}</span>
          <span><span className="px-1.5 py-0.5 rounded bg-[color:var(--da-color-tag-bg)] text-[color:var(--da-color-semantic-other)]">pack</span> {t('所屬 Rule Pack', 'Rule Pack')}</span>
          <span>[range] {t('合法範圍', 'Valid range')}</span>
        </div>
      </div>
    </div>
  );
}
