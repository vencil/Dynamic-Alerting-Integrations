---
title: "YAML Playground"
lang: en
---

import React, { useState, useMemo, useRef, useLayoutEffect } from 'react';

// Parse-layer check only (#2033): YAML syntax + tenants structure via js-yaml.
// No semantic verdicts — the exporter is the authority on values.
import { validateTenantConfig } from './playground/validation.js';
import { useCopyToClipboard } from './_common/hooks/useCopyToClipboard.js';
import { useDownload } from './_common/hooks/useDownload.js';
import { silentModeExpires } from './tenant-manager/utils/mode-expiry.js';

const t = window.__t || ((zh, en) => en);

// Built per page load (#1988): every expires (redis _silent_mode, postgresql
// _state_maintenance) is computed from `now`, so an exported example never
// silences for decades nor ships already expired. Reserved-key shapes follow
// docs/schemas/tenant-config.schema.json (#2033): `_routing.receiver` is an
// object whose `type` picks the required fields; every template is validated
// against the schema in tests/playground-templates.test.tsx.
function buildYamlTemplates(now = new Date()) {
  return {
  minimal: `# This is ALL a tenant needs to write — just 3 lines!
tenants:
  my-app:
    mysql_connection_usage_percent: "80"`,
  mariadb: `tenants:
  db-a:
    mysql_connection_usage_percent: "70"
    mysql_connection_usage_percent_critical: "95"
    mysql_threads_running: "40"
    _silent_mode: "disable"
    _routing:
      receiver:
        type: "webhook"
        url: "https://webhook.example.com/alerts"
      group_wait: "30s"
      repeat_interval: "4h"`,
  postgresql: `tenants:
  db-b:
    pg_connections: "75"
    pg_connections_critical: "90"
    pg_replication_lag: "30"
    _state_maintenance:
      expires: "${silentModeExpires(now)}"
    _routing:
      receiver:
        type: "slack"
        api_url: "https://hooks.slack.com/services/example"
      group_wait: "1m"
      group_interval: "5m"
      repeat_interval: "12h"`,
  redis: `tenants:
  cache:
    redis_memory_used_bytes: "4294967296"
    redis_memory_used_bytes_critical: "6442450944"
    redis_evicted_keys_rate: "100"
    redis_connected_clients: "5000"
    _silent_mode:
      target: "warning"
      expires: "${silentModeExpires(now)}"
      reason: "Cache migration"
    _routing:
      receiver:
        type: "email"
        to: ["ops@example.com"]
        smarthost: "smtp.example.com:587"
        from: "alerts@example.com"
      group_wait: "45s"
      repeat_interval: "6h"`,
  kafka: `tenants:
  streaming:
    kafka_consumer_lag: "100000"
    kafka_consumer_lag_critical: "500000"
    kafka_broker_count: "3"
    _routing:
      receiver:
        type: "teams"
        webhook_url: "https://teams.example.com/webhook"
      group_wait: "2m"
      group_interval: "3m"
      repeat_interval: "24h"`,
  // A tenant file only references a profile by name. The profiles
  // themselves (routing_profiles:), _routing_defaults and _domain_policy
  // live in their own platform files, so they are not shown here (#2033).
  'routing-profiles': `# Cross-Domain Routing Profiles (ADR-104)
# Profiles are defined in _routing_profiles.yaml (platform-owned);
# a tenant file only names one.
tenants:
  db-a:
    mysql_connection_usage_percent: "80"
    _routing_profile: "team-sre-apac"
  db-b:
    pg_connections: "80"
    _routing_profile: "team-dba-global"`
  };
}

// Simple line diff: compare current yaml to selected template
function computeDiff(current, template) {
  const curLines = current.split('\n');
  const tplLines = template.split('\n');
  const maxLen = Math.max(curLines.length, tplLines.length);
  const result = [];
  for (let i = 0; i < maxLen; i++) {
    const cl = curLines[i];
    const tl = tplLines[i];
    if (cl === undefined) result.push({ type: 'removed', line: tl, num: i + 1 });
    else if (tl === undefined) result.push({ type: 'added', line: cl, num: i + 1 });
    else if (cl !== tl) result.push({ type: 'changed', line: cl, oldLine: tl, num: i + 1 });
    else result.push({ type: 'same', line: cl, num: i + 1 });
  }
  return result;
}

// Share link: compress YAML into URL-safe base64
function encodeYAML(yamlText) {
  try { return btoa(unescape(encodeURIComponent(yamlText))); } catch { return ''; }
}
function decodeYAML(encoded) {
  try { return decodeURIComponent(escape(atob(encoded))); } catch { return null; }
}
function readPlaygroundHash() {
  try {
    const params = new URLSearchParams(window.location.hash.slice(1));
    const encoded = params.get('yaml');
    const tpl = params.get('tpl');
    return { yaml: encoded ? decodeYAML(encoded) : null, tpl: tpl || null };
  } catch { return { yaml: null, tpl: null }; }
}

export { buildYamlTemplates };

export default function TenantYAMLPlayground() {
  const YAML_TEMPLATES = useMemo(() => buildYamlTemplates(), []);

  const initial = readPlaygroundHash();
  const [yaml, setYaml] = useState(initial.yaml || YAML_TEMPLATES[initial.tpl] || YAML_TEMPLATES.mariadb);
  const [selectedTemplate, setSelectedTemplate] = useState(initial.tpl || 'mariadb');
  const [showDiff, setShowDiff] = useState(false);
  const { copied: shareCopied, copy } = useCopyToClipboard(2500);
  const { download } = useDownload();

  const validation = useMemo(() => validateTenantConfig(yaml), [yaml]);
  const diff = useMemo(() => computeDiff(yaml, YAML_TEMPLATES[selectedTemplate]), [yaml, selectedTemplate]);
  const hasChanges = diff.some(d => d.type !== 'same');

  const handleResetExample = () => {
    setYaml(YAML_TEMPLATES[selectedTemplate]);
  };

  const handleTemplateChange = (e) => {
    const template = e.target.value;
    setSelectedTemplate(template);
    setYaml(YAML_TEMPLATES[template]);
  };

  const handleExport = () => download('tenant-config.yaml', yaml, 'application/x-yaml');

  const handleShareLink = () => {
    const encoded = encodeYAML(yaml);
    const base = window.location.origin + window.location.pathname + window.location.search;
    const link = base + '#yaml=' + encoded;
    copy(link);
  };

  // The page fills the window under the shared shell's bar, whose height
  // depends on the width (its items wrap), so it is measured. On a short
  // window the panes keep their own minimum and the page scrolls instead.
  const rootRef = useRef(null);
  const lineNumbersRef = useRef(null);
  const [top, setTop] = useState(0);
  useLayoutEffect(() => {
    const measure = () => setTop(Math.ceil(rootRef.current.getBoundingClientRect().top + window.scrollY));
    measure();
    window.addEventListener('resize', measure);
    return () => window.removeEventListener('resize', measure);
  }, []);

  return (
    <div ref={rootRef} className="flex flex-col bg-[color:var(--da-color-surface)]" style={{ height: `calc(100vh - ${top}px)` }}>
      {/* Header: in the flow, under the shared shell's bar. Fixed to the
          window top it covered the back link and the language/theme buttons. */}
      <div className="bg-[color:var(--da-color-card-bg)] border-b border-[color:var(--da-color-surface-border)] p-4 shadow-sm">
        <div className="max-w-7xl mx-auto flex items-center justify-between">
          <div>
            <h1 className="text-2xl font-bold text-[color:var(--da-color-fg)]">{t('租戶 YAML 語法檢查器', 'Tenant YAML Syntax Checker')}</h1>
            <p className="text-sm text-[color:var(--da-color-muted)] mt-1">{t('檢查租戶 YAML 的語法與結構（不檢查值的語意）', 'Checks tenant YAML syntax and structure (not the meaning of values)')}</p>
          </div>
          <div className="flex gap-3">
            <select
              value={selectedTemplate}
              onChange={handleTemplateChange}
              aria-label={t('選擇範本', 'Select template')}
              className="px-3 py-2 bg-[color:var(--da-color-card-bg)] border border-[color:var(--da-color-surface-border)] rounded-md text-sm font-medium text-[color:var(--da-color-fg)] hover:bg-[color:var(--da-color-surface)] focus:outline-none focus:ring-2 focus:ring-[color:var(--da-color-accent)]"
            >
              <option value="minimal">{t('最小化 (3行!)', 'Minimal (3 lines!)')}</option>
              <option value="mariadb">{t('MariaDB 示例', 'MariaDB Example')}</option>
              <option value="postgresql">{t('PostgreSQL 示例', 'PostgreSQL Example')}</option>
              <option value="redis">{t('Redis 示例', 'Redis Example')}</option>
              <option value="kafka">{t('Kafka 示例', 'Kafka Example')}</option>
            </select>
            <button
              onClick={handleResetExample}
              className="px-4 py-2 bg-[color:var(--da-color-fg)] text-[color:var(--da-color-card-bg)] rounded-md text-sm font-medium hover:bg-[color:var(--da-color-accent-hover)] focus:outline-none focus:ring-2 focus:ring-[color:var(--da-color-fg)]"
            >
              {t('重置', 'Reset')}
            </button>
            <button
              onClick={() => setShowDiff(!showDiff)}
              className={`px-4 py-2 rounded-md text-sm font-medium focus:outline-none focus:ring-2 focus:ring-[color:var(--da-color-accent)] ${
                showDiff ? 'bg-[color:var(--da-color-accent)] text-[color:var(--da-color-card-bg)]' : 'bg-[color:var(--da-color-accent-soft)] text-[color:var(--da-color-accent)] hover:bg-[color:var(--da-color-accent-soft)]'
              }`}
            >
              {showDiff ? t('隱藏差異', 'Hide Diff') : t('差異對比', 'Diff')}
              {hasChanges && !showDiff && <span className="ml-1 text-xs">●</span>}
            </button>
            <button
              onClick={handleExport}
              disabled={!validation.valid}
              className="px-4 py-2 bg-[color:var(--da-color-success)] text-[color:var(--da-color-card-bg)] rounded-md text-sm font-medium hover:bg-[color:var(--da-color-success)] disabled:opacity-40 disabled:cursor-not-allowed focus:outline-none focus:ring-2 focus:ring-[color:var(--da-color-success)]"
            >
              {t('匯出 .yaml', 'Export .yaml')}
            </button>
            <button
              onClick={handleShareLink}
              className={`px-4 py-2 rounded-md text-sm font-medium focus:outline-none focus:ring-2 focus:ring-[color:var(--da-color-accent)] ${
                shareCopied ? 'bg-[color:var(--da-color-accent)] text-[color:var(--da-color-card-bg)]' : 'bg-[color:var(--da-color-accent-soft)] text-[color:var(--da-color-accent)] hover:bg-[color:var(--da-color-accent-soft)]'
              }`}
            >
              {shareCopied ? <><span aria-hidden="true">✓</span> {t('已複製', 'Link Copied')}</> : t('分享連結', 'Share Link')}
            </button>
          </div>
        </div>
      </div>

      {/* Main Content */}
      <div className="flex flex-1 min-h-[24rem] w-full">
        {/* Left Pane: YAML Editor */}
        <div className="w-1/2 border-r border-[color:var(--da-color-surface-border)] flex flex-col bg-[color:var(--da-color-card-bg)]">
          <div className="px-6 py-4 border-b border-[color:var(--da-color-surface-border)]">
            <h2 className="text-lg font-semibold text-[color:var(--da-color-fg)]">{t('租戶 YAML', 'Tenant YAML')}</h2>
            <p className="text-xs text-[color:var(--da-color-muted)] mt-1">{t('在下方編輯 YAML。語法檢查即時更新。', 'Edit YAML below. The syntax check updates in real-time.')}</p>
          </div>
          {showDiff && (
            <div className="border-b border-[color:var(--da-color-surface-border)] bg-[color:var(--da-color-surface)] px-6 py-3 max-h-[30%] shrink-0 overflow-y-auto" tabIndex={0} role="region" aria-label={t('相對於範本的變化', 'Changes vs. template')}>
              <div className="text-xs font-semibold text-[color:var(--da-color-fg)] mb-2">{t('相對於範本的變化:', 'Changes vs. template:')}</div>
              <pre className="font-mono text-xs leading-relaxed">
                {diff.map((d, i) => {
                  if (d.type === 'same') return null;
                  const color = d.type === 'added' ? 'text-[color:var(--da-color-success)] bg-[color:var(--da-color-success-soft)]' : d.type === 'removed' ? 'text-[color:var(--da-color-error-text)] bg-[color:var(--da-color-error-soft)]' : 'text-[color:var(--da-color-warning-text)] bg-[color:var(--da-color-warning-soft)]';
                  return (
                    <div key={i} className={`${color} px-2 py-0.5 rounded`}>
                      <span className="text-[color:var(--da-color-muted)] mr-2">{d.num}</span>
                      {d.type === 'removed' ? '- ' : d.type === 'added' ? '+ ' : '~ '}{d.line}
                    </div>
                  );
                })}
                {!hasChanges && <div className="text-[color:var(--da-color-muted)]">{t('相對於範本沒有更改。', 'No changes from template.')}</div>}
              </pre>
            </div>
          )}
          <div className="flex-1 overflow-hidden flex">
            {/* One number per line of text: the same top padding and line
                height as the textarea, which does not wrap, and moved with it
                when it scrolls. */}
            <div className="w-12 shrink-0 overflow-hidden bg-[color:var(--da-color-tag-bg)] border-r border-[color:var(--da-color-surface-border)] text-xs text-[color:var(--da-color-tag-fg)] font-mono">
              <div ref={lineNumbersRef} data-testid="line-numbers" className="pt-4 text-center">
                {yaml.split('\n').map((_, i) => (
                  <div key={i} className="h-5 leading-5">{i + 1}</div>
                ))}
              </div>
            </div>
            <textarea
              wrap="off"
              onScroll={(e) => { lineNumbersRef.current.style.transform = `translateY(${-e.currentTarget.scrollTop}px)`; }}
              value={yaml}
              onChange={(e) => setYaml(e.target.value)}
              aria-label={t('租戶 YAML 編輯器', 'Tenant YAML editor')}
              className="flex-1 min-w-0 p-4 font-mono text-sm leading-5 text-[color:var(--da-color-fg)] bg-[color:var(--da-color-card-bg)] focus:outline-none focus:ring-2 focus:ring-inset focus:ring-[color:var(--da-color-accent)] resize-none"
              spellCheck="false"
            />
          </div>
        </div>

        {/* Right Pane: Check Results */}
        <div className="w-1/2 flex flex-col bg-[color:var(--da-color-surface)] overflow-hidden">
          {/* Check Summary */}
          <div className="px-6 py-4 border-b border-[color:var(--da-color-surface-border)] bg-[color:var(--da-color-card-bg)]">
            <div className="flex items-center justify-between">
              <div>
                <h2 className="text-lg font-semibold text-[color:var(--da-color-fg)]">{t('檢查結果', 'Check Results')}</h2>
                <p className="text-xs text-[color:var(--da-color-muted)] mt-1" role="status" aria-live="polite" data-testid="validation-status">
                  {validation.errors.length === 0
                    ? t('YAML 語法與結構正確', 'YAML syntax and structure OK')
                    : t(`找到 ${validation.errors.length} 個錯誤`, `${validation.errors.length} ${validation.errors.length === 1 ? 'error' : 'errors'} found`)}
                </p>
              </div>
              <div className="text-right">
                <div className="text-3xl font-bold">
                  {validation.valid ? (
                    <span className="text-[color:var(--da-color-success)]"><span aria-hidden="true">✓</span></span>
                  ) : (
                    <span className="text-[color:var(--da-color-error-text)]"><span aria-hidden="true">✗</span></span>
                  )}
                </div>
              </div>
            </div>
          </div>

          {/* Results Scroll Area */}
          <div className="flex-1 overflow-y-auto p-6 space-y-6" role="region" aria-label={t('檢查結果', 'Check results')} tabIndex={0}>
            {/* Scope disclosure (#2033): constant, not parse-derived. */}
            <div data-testid="semantics-not-checked" className="text-xs text-[color:var(--da-color-muted)]">
              {t('本工具以 js-yaml 檢查 YAML 語法與結構，與 exporter 使用的 yaml.v3 在少數邊角讀法不同（兩個方向都可能：這裡通過但 exporter 拒收，或反之），也不檢查語意；是否生效以 exporter 為準。',
                 'This tool checks YAML syntax and structure with js-yaml, which differs from the exporter\'s yaml.v3 on a few edge cases (in both directions: passing here but rejected by the exporter, or the reverse), and it does not check semantics. Whether a config takes effect is up to the exporter.')}
            </div>

            {/* Errors */}
            {validation.errors.length > 0 && (
              <div>
                <h3 className="font-semibold text-[color:var(--da-color-error-text)] mb-3 flex items-center gap-2">
                  <span className="text-lg"><span aria-hidden="true">✗</span></span> {t('錯誤', 'Errors')} ({validation.errors.length})
                </h3>
                <div className="space-y-2">
                  {validation.errors.map((err, i) => (
                    <div
                      key={i}
                      className="bg-[color:var(--da-color-error-soft)] border border-[color:var(--da-color-error)] rounded-md p-3 text-sm text-[color:var(--da-color-error-text)]"
                    >
                      <div className="font-mono font-bold text-xs text-[color:var(--da-color-error-text)] mb-1">{err.rule}</div>
                      <div>{err.message}</div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Parses cleanly */}
            {validation.valid && (
              <div className="bg-[color:var(--da-color-success-soft)] border border-[color:var(--da-color-success)] rounded-md p-4 text-center">
                <div className="text-2xl mb-2"><span aria-hidden="true">✓</span></div>
                <div className="text-[color:var(--da-color-success)] font-semibold">{t('YAML 可解析', 'YAML parses cleanly')}</div>
                <div className="text-xs text-[color:var(--da-color-success)] mt-2">
                  {t(`${validation.summary.tenants} 個租戶`, `${validation.summary.tenants} ${validation.summary.tenants === 1 ? 'tenant' : 'tenants'}`)}
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
