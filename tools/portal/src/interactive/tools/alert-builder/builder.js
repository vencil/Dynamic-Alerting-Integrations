---
title: "Alert Builder — PrometheusRule generation + validators"
purpose: |
  Pure helpers behind the alert builder wizard: identifier/threshold validators
  and buildYaml, which composes a PrometheusRule snippet from the wizard config
  (group, alert, expr = promql<op><threshold>, for, labels, annotations).

  Pre-PR-portal-19 these were inline in alert-builder.jsx (616 LOC) with 0%
  coverage. buildYaml is pure string assembly (no i18n, no globals), so this
  module needs no window.__t fallback.

  Public API:
    isValidAlertName(s)  isValidGroupName(s)
    isValidLabelKey(s)   isValidThreshold(s)
    (isValidAlertName / isValidLabelKey re-exported from
     _common/validation/prom-identifiers.js)
    isValidTenantLabel(labels)  (`tenant` label, if set, is a tenant id)
    buildYaml(config)    -> PrometheusRule YAML string
    canAdvance(step, config) -> bool (wizard step gate)

  Closure deps: ../_common/validation/tenant-id.js. Pure functions; receive config as args.
---

// The identifier rules are shared with routing-trace (one copy in _common).
import { isValidAlertName, isValidLabelKey } from '../_common/validation/prom-identifiers.js';
// ADR-202: a `tenant` label, if set, must be a tenant id (one copy in _common).
import { isValidTenantLabel } from '../_common/validation/tenant-id.js';

const GROUP_NAME_RE = /^[A-Za-z][A-Za-z0-9_-]*$/;

function isValidGroupName(s) {
  return typeof s === 'string' && GROUP_NAME_RE.test(s);
}
function isValidThreshold(s) {
  if (typeof s !== 'string' || s.trim() === '') return false;
  return !Number.isNaN(Number(s));
}

/* ── YAML generator ───────────────────────────────────────────────── */
function buildYaml(config) {
  const {
    alertName,
    groupName,
    summary,
    expression,
    op,
    threshold,
    forDuration,
    severity,
    description,
    labels,
  } = config;

  const yamlIndent = (n) => ' '.repeat(n);
  const lines = [];

  lines.push(`groups:`);
  lines.push(`  - name: ${groupName || 'my-alerts'}`);
  lines.push(`    rules:`);
  lines.push(`      - alert: ${alertName || 'MyAlert'}`);
  // Expr — the wizard composes "<promql_expr> <op> <threshold>". If user
  // already wrote `> 0.8` inside expression they get a malformed rule;
  // surfaced in review-step note.
  lines.push(`        expr: ${expression || 'rate(metric[5m])'} ${op || '>'} ${threshold || '0'}`);
  lines.push(`        for: ${forDuration || '5m'}`);
  lines.push(`        labels:`);
  lines.push(`${yamlIndent(10)}severity: ${severity || 'warning'}`);
  for (const [k, v] of Object.entries(labels || {})) {
    if (k && v) lines.push(`${yamlIndent(10)}${k}: ${v}`);
  }
  lines.push(`        annotations:`);
  lines.push(`${yamlIndent(10)}summary: ${JSON.stringify(summary || `${alertName || 'MyAlert'} fired`)}`);
  if (description) {
    lines.push(`${yamlIndent(10)}description: ${JSON.stringify(description)}`);
  }
  return lines.join('\n');
}

/* ── Step navigation gate ─────────────────────────────────────────── */
function canAdvance(step, config) {
  switch (step) {
    case 0:
      return (
        isValidAlertName(config.alertName) &&
        isValidGroupName(config.groupName) &&
        config.summary.trim() !== ''
      );
    case 1:
      return (
        config.expression.trim() !== '' &&
        config.op !== '' &&
        isValidThreshold(config.threshold) &&
        config.forDuration.trim() !== ''
      );
    case 2:
      return config.severity !== '' && isValidTenantLabel(config.labels);
    default:
      return true;
  }
}

export { isValidTenantLabel, isValidAlertName, isValidGroupName, isValidLabelKey, isValidThreshold, buildYaml, canAdvance };
