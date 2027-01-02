---
title: "Alert Noise Analyzer — analysis engine"
purpose: |
  Pure alert-history analysis: analyzeAlerts derives counts by
  severity/tenant/name, MTTR over resolved alerts, flapping detection
  (one series fires >=3 times within a sliding 1h window), the top-5 noisiest alerts, and a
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
    series: seriesOf(raw),
  };
}

// What tells one series of an alert from another (three pods of one alert are
// three series), or undefined where the JSON does not say.
function seriesOf(raw) {
  return raw.fingerprint || (isObject(raw.labels) ? JSON.stringify(Object.entries(raw.labels).sort()) : undefined);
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
// An alert routed to several receivers is in several groups, and a saved list
// of webhook bodies has it firing and then resolved: one firing (same series,
// same start), so it is read once, resolved when any of them is.
function eachAlert(list) {
  const firings = new Map();
  const read = (a) => {
    const series = a.startsAt && seriesOf(a);
    // Nothing to tell it by: a firing of its own.
    const key = series ? JSON.stringify([series, a.startsAt]) : Symbol('unnamed');
    if (!firings.has(key) || readStatus(a) === 'resolved') firings.set(key, a);
  };
  list.filter(isObject).forEach((a) => {
    if (Array.isArray(a.alerts)) a.alerts.filter(isObject).forEach(read);
    else firings.set(Symbol('listed'), a); // a flat list is a history: nothing in it is merged
  });
  return [...firings.values()];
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

// The most of *starts* (epoch ms) that fall within one hour.
function mostInAnHour(starts) {
  const times = [...starts].sort((a, b) => a - b);
  let first = 0;
  return times.reduce((most, t, i) => {
    while (t - times[first] > 3600000) first += 1;
    return Math.max(most, i - first + 1);
  }, 0);
}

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

  const nameGroups = {};
  alerts.forEach(a => {
    const key = `${a.tenant}/${a.alertname}`;
    (nameGroups[key] ||= []).push(a);
  });

  // Flapping: one series of the alert starts ≥3 times within 1h. Three pods
  // that each fire once do not flap. An alert whose JSON names no series is
  // taken as one; one with no known start time (alert-correlate --json has
  // none) cannot flap.
  const flapping = [];
  Object.entries(nameGroups).forEach(([key, group]) => {
    const startsOf = new Map();
    group.forEach((a) => {
      const start = parseTime(a.startsAt);
      if (start !== null) startsOf.set(a.series, (startsOf.get(a.series) || new Set()).add(start));
    });
    const count = [...startsOf.values()].reduce((most, starts) => Math.max(most, mostInAnHour(starts)), 0);
    if (count >= 3) flapping.push({ key, count });
  });

  // Top noisy alerts
  const topNoisy = Object.entries(byName)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 5)
    .map(([name, count]) => ({ name, count, pct: (count / totalAlerts * 100).toFixed(1) }));

  // Repeats: every alert after the first with the same name and tenant. Their
  // times are not compared, so this is the most that deduplication could save.
  let dedupCandidates = 0;
  Object.values(nameGroups).forEach(group => {
    dedupCandidates += group.length - 1;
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
