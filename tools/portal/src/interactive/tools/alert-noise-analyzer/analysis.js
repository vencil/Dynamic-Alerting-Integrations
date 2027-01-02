---
title: "Alert Noise Analyzer — analysis engine"
purpose: |
  Pure alert-history analysis: analyzeAlerts derives counts by
  severity/tenant/name, MTTR over resolved alerts, flapping detection
  (>=3 fires within a sliding 1h window), the top-5 noisiest alerts, and a
  dedup-opportunity rate. Plus the small time helpers it builds on.

  Pre-PR-portal-22 these were inline in alert-noise-analyzer.jsx (367 LOC)
  with 0% coverage. The analysis carries no i18n, so this module has no
  window.__t dependency. A timestamp that is absent, unparsable or Go's zero
  time is null, and the alert is left out of the figures that need it.

  Public API:
    readAlerts(parsed)           -> flat alerts from what the page accepts:
                                    Alertmanager /api/v2/alerts (or a webhook
                                    body), Prometheus /api/v1/alerts,
                                    `da-tools alert-correlate --json`, or
                                    alerts that are already flat
    alertsNotListed(parsed)      -> how many alerts an alert-correlate report
                                    counts but does not list (it lists only
                                    the clustered ones)
    analyzeAlerts(alerts)        -> { totalAlerts, bySeverity, byTenant, topNoisy, mttr, flapping, dedupRate, mttrCount } | null
    formatDuration(minutes)      -> e.g. "45s" / "12m" / "1.5h"
    parseTime(ts)  durationMinutes(startMs, endMs)

  Closure deps: none (analysis is i18n-free).
---

// ── Utility ───────────────────────────────────────────────────────

// Epoch ms, or null for a time that is absent, unparsable, or Go's zero time
// (0001-01-01T00:00:00Z, which means "not set").
function parseTime(ts) {
  const ms = ts ? new Date(ts).getTime() : NaN;
  return ms > 0 ? ms : null;
}

function durationMinutes(startMs, endMs) {
  return Math.max(0, (endMs - startMs) / 60000);
}

function formatDuration(minutes) {
  if (minutes < 1) return `${Math.round(minutes * 60)}s`;
  if (minutes < 60) return `${Math.round(minutes)}m`;
  return `${(minutes / 60).toFixed(1)}h`;
}

// ── Input shapes ───────────────────────────────────────────────────

// Same reading as alert_correlate.py's AlertEvent.from_alertmanager: the
// identity is under `labels`, and Prometheus names the start `activeAt`.
function flattenAlert(raw) {
  const labels = { ...raw, ...raw.labels };
  return {
    alertname: labels.alertname || 'unknown',
    tenant: labels.tenant || labels.namespace || 'unknown',
    severity: labels.severity || 'warning',
    startsAt: raw.startsAt || raw.activeAt,
    endsAt: raw.endsAt,
    status: readStatus(raw),
  };
}

// A webhook body says firing / resolved. /api/v2/alerts has an object whose
// state is active / suppressed / unprocessed: it leaves out alerts that are
// over, and the endsAt of those it returns is a timeout. So none of them is
// resolved, however late the saved JSON is loaded here.
function readStatus(raw) {
  return isObject(raw.status) ? raw.status.state : raw.status || raw.state;
}

const isObject = (v) => v !== null && typeof v === 'object';

// Each alert of *list*. An entry that holds alerts itself (a group of
// /api/v2/alerts/groups, a cluster of alert-correlate) is replaced by them.
// An alert routed to several receivers is in several groups: one firing (same
// labels, same start), so it is read once.
function eachAlert(list) {
  const seen = new Set();
  const isNew = (a) => {
    if (!a.startsAt) return true;
    const key = JSON.stringify([a.fingerprint || a.labels, a.startsAt, readStatus(a)]);
    return !seen.has(key) && Boolean(seen.add(key));
  };
  return list.filter(isObject)
    .flatMap((a) => (Array.isArray(a.alerts) ? a.alerts.filter((x) => isObject(x) && isNew(x)) : [a]));
}

function readAlerts(parsed) {
  const root = parsed || {};
  const data = root.data || root;
  const list = [data, data.alerts, data.clusters].find(Array.isArray) || [];
  // A Prometheus `pending` alert has not fired, so it is no noise yet.
  return eachAlert(list)
    .filter((a) => a.state !== 'pending')
    .map(flattenAlert);
}

function alertsNotListed(parsed) {
  if (!parsed || !Array.isArray(parsed.clusters)) return 0;
  return Math.max(0, (Number(parsed.total_alerts) || 0) - readAlerts(parsed).length);
}

// ── Analysis Functions ─────────────────────────────────────────────

function analyzeAlerts(alerts) {
  if (!alerts.length) return null;

  // Basic counts
  const totalAlerts = alerts.length;
  const bySeverity = {};
  const byTenant = {};
  const byName = {};

  alerts.forEach(a => {
    bySeverity[a.severity] = (bySeverity[a.severity] || 0) + 1;
    byTenant[a.tenant] = (byTenant[a.tenant] || 0) + 1;
    byName[a.alertname] = (byName[a.alertname] || 0) + 1;
  });

  // MTTR: Mean Time To Resolve, over the resolved alerts whose start and end
  // are both known. An end in the future is a timeout, not a resolution.
  const now = Date.now();
  const durations = alerts
    .filter(a => a.status === 'resolved')
    .map(a => [parseTime(a.startsAt), parseTime(a.endsAt)])
    .filter(([start, end]) => start !== null && end !== null && end <= now)
    .map(([start, end]) => durationMinutes(start, end));
  const mttr = durations.length ? durations.reduce((s, d) => s + d, 0) / durations.length : 0;

  // Flapping detection: alerts that fire ≥3 times in 1h
  const flapping = [];
  const nameGroups = {};
  alerts.forEach(a => {
    const key = `${a.tenant}/${a.alertname}`;
    if (!nameGroups[key]) nameGroups[key] = [];
    // No known start time (alert-correlate --json has none): it cannot flap.
    nameGroups[key].push(parseTime(a.startsAt));
  });
  Object.entries(nameGroups).forEach(([key, starts]) => {
    const times = starts.filter((ts) => ts !== null).sort((a, b) => a - b);
    // Sliding 1-hour window
    for (let i = 0; i < times.length; i++) {
      const windowEnd = times[i] + 3600000;
      const count = times.filter(t => t >= times[i] && t <= windowEnd).length;
      if (count >= 3) { flapping.push({ key, count }); break; }
    }
  });

  // Top noisy alerts
  const topNoisy = Object.entries(byName)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 5)
    .map(([name, count]) => ({ name, count, pct: (count / totalAlerts * 100).toFixed(1) }));

  // Repeats: every alert after the first with the same name and tenant. Their
  // times are not compared, so this is the most that deduplication could save.
  let dedupCandidates = 0;
  Object.values(nameGroups).forEach(times => {
    if (times.length > 1) dedupCandidates += times.length - 1;
  });
  const dedupRate = totalAlerts > 0 ? ((dedupCandidates / totalAlerts) * 100).toFixed(1) : 0;

  return {
    totalAlerts,
    bySeverity,
    byTenant,
    topNoisy,
    mttr,
    flapping,
    dedupRate,
    mttrCount: durations.length,
  };
}

export { readAlerts, alertsNotListed, parseTime, durationMinutes, formatDuration, analyzeAlerts };
