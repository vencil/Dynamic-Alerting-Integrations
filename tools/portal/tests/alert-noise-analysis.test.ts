/**
 * alert-noise-analyzer/analysis.js — alert-history analysis engine.
 *
 * Extracted from alert-noise-analyzer.jsx (PR-portal-22), previously
 * 0%-covered. analyzeAlerts derives counts, MTTR, flapping (>=3 fires in a
 * sliding 1h window), top-noisy, and dedup rate.
 */
import { describe, it, expect } from 'vitest';
import {
  readAlerts,
  alertsNotListed,
  parseTime,
  durationMinutes,
  formatDuration,
  analyzeAlerts,
} from '../src/interactive/tools/alert-noise-analyzer/analysis.js';

const ALERTS = [
  { alertname: 'A', tenant: 'db-a', severity: 'warning', startsAt: '2025-01-15T10:00:00Z', endsAt: '2025-01-15T10:10:00Z', status: 'resolved' },
  { alertname: 'A', tenant: 'db-a', severity: 'warning', startsAt: '2025-01-15T10:20:00Z', endsAt: '2025-01-15T10:30:00Z', status: 'resolved' },
  { alertname: 'A', tenant: 'db-a', severity: 'warning', startsAt: '2025-01-15T10:40:00Z', endsAt: '2025-01-15T10:50:00Z', status: 'resolved' },
  { alertname: 'B', tenant: 'db-b', severity: 'critical', startsAt: '2025-01-15T11:00:00Z', endsAt: '2025-01-15T11:30:00Z', status: 'resolved' },
];

describe('time helpers', () => {
  it('parseTime parses an ISO timestamp to epoch ms', () => {
    expect(parseTime('2025-01-15T10:00:00Z')).toBe(Date.parse('2025-01-15T10:00:00Z'));
  });

  it('parseTime is null for a time that is absent, unparsable or Go\'s zero time', () => {
    for (const ts of [undefined, null, '', 'not-a-date', '0001-01-01T00:00:00Z']) expect(parseTime(ts)).toBeNull();
  });

  it('durationMinutes converts and clamps negatives to 0', () => {
    expect(durationMinutes(0, 600000)).toBe(10);
    expect(durationMinutes(600000, 0)).toBe(0);
  });

  it('formatDuration renders seconds / minutes / hours', () => {
    expect(formatDuration(0.5)).toBe('30s');
    expect(formatDuration(12)).toBe('12m');
    expect(formatDuration(90)).toBe('1.5h');
  });
});

describe('analyzeAlerts', () => {
  it('returns null for an empty list', () => {
    expect(analyzeAlerts([])).toBeNull();
  });

  it('derives counts, MTTR, top-noisy, dedup and resolved totals', () => {
    const r = analyzeAlerts(ALERTS);
    expect(r.totalAlerts).toBe(4);
    expect(r.bySeverity).toEqual({ warning: 3, critical: 1 });
    expect(r.byTenant).toEqual({ 'db-a': 3, 'db-b': 1 });
    expect(r.mttrCount).toBe(4);
    // durations: A=10m x3, B=30m -> mean (10+10+10+30)/4 = 15
    expect(r.mttr).toBeCloseTo(15, 10);
    // top-noisy sorted by count, with percentage of total
    expect(r.topNoisy[0]).toEqual({ name: 'A', count: 3, pct: '75.0' });
    // dedup candidates: db-a/A has 3 (=> +2), db-b/B has 1 (=> 0) -> 2/4 = 50.0%
    expect(r.dedupRate).toBe('50.0');
  });

  it('flags an alert firing >=3 times within an hour as flapping', () => {
    const r = analyzeAlerts(ALERTS);
    expect(r.flapping).toEqual([{ key: 'db-a/A', count: 3 }]);
  });

  it('counts the firings of each series apart: three pods firing once do not flap', () => {
    const pod = (name: string, startsAt = '2025-01-15T10:00:00Z') =>
      ({ labels: { alertname: 'PodCrashLoop', tenant: 't1', pod: name }, startsAt, status: { state: 'active' } });
    expect(analyzeAlerts(readAlerts([pod('p1'), pod('p2'), pod('p3')])).flapping).toEqual([]);
    const again = ['10:00', '10:20', '10:40'].map((at) => pod('p1', `2025-01-15T${at}:00Z`));
    expect(analyzeAlerts(readAlerts([...again, pod('p2')])).flapping).toEqual([{ key: 't1/PodCrashLoop', count: 3 }]);
  });

  it('does not flap a single-fire alert', () => {
    const single = [
      { alertname: 'C', tenant: 't', severity: 'info', startsAt: '2025-01-15T09:00:00Z', endsAt: '2025-01-15T09:05:00Z', status: 'resolved' },
    ];
    expect(analyzeAlerts(single).flapping).toEqual([]);
  });
});

describe('alerts whose times are missing or wrong', () => {
  const at = (startsAt?: string, endsAt?: string) => ({ alertname: 'A', tenant: 't', severity: 'warning', startsAt, endsAt, status: 'resolved' });
  const good = at('2025-01-15T10:00:00Z', '2025-01-15T10:20:00Z');

  it('are left out of MTTR and its count', () => {
    const r = analyzeAlerts([
      good,
      at('not-a-date', good.endsAt),
      at(undefined, good.endsAt),
      at(good.startsAt, '2999-01-01T00:00:00Z'),
      at(good.startsAt, '0001-01-01T00:00:00Z'),
    ]);
    expect(r.mttr).toBe(20);
    expect(r.mttrCount).toBe(1);
    expect(r.totalAlerts).toBe(5);
  });

  it('do not disturb the flapping count of the others', () => {
    const starts = ['2025-01-15T10:10:00Z', '2025-01-15T10:20:00Z', '2025-01-15T10:30:00Z', 'not-a-date', '2025-01-15T10:00:00Z'];
    expect(analyzeAlerts(starts.map((s) => at(s))).flapping).toEqual([{ key: 't/A', count: 4 }]);
  });
});

describe('readAlerts', () => {
  const flat = {
    alertname: 'A', tenant: 't1', severity: 'critical',
    startsAt: '2025-01-15T10:00:00Z', endsAt: '2025-01-15T10:10:00Z', status: 'resolved',
  };
  const labels = { alertname: 'A', tenant: 't1', severity: 'critical' };
  const times = { startsAt: flat.startsAt, endsAt: flat.endsAt };

  it('reads Alertmanager /api/v2/alerts: not resolved, even when its timeout has passed since', () => {
    const alerts = readAlerts([{ labels, ...times, status: { state: 'active', silencedBy: [], inhibitedBy: [] } }]);
    expect(alerts).toEqual([{ ...flat, status: 'active', series: expect.any(String) }]);
    expect(analyzeAlerts(alerts).mttrCount).toBe(0);
  });

  it('reads Alertmanager /api/v2/alerts/groups: the alerts of every group', () => {
    const other = { labels: { ...labels, instance: 'b' }, ...times };
    const group = { labels: { alertname: 'A' }, receiver: { name: 'default' }, alerts: [{ labels, ...times }, other] };
    const alerts = readAlerts([group, { ...group, alerts: [null] }]);
    expect(alerts).toHaveLength(2);
    expect(alerts[0]).toMatchObject({ tenant: 't1', startsAt: flat.startsAt });
  });

  it('reads an alert that is in several groups once, but every firing of it', () => {
    const alert = { fingerprint: 'f1', labels, ...times };
    const again = { ...alert, startsAt: '2025-01-15T10:30:00Z' };
    expect(readAlerts([{ alerts: [alert] }, { alerts: [alert] }, { alerts: [alert, again] }])).toHaveLength(2);
    // A flat list is a history: nothing in it is merged.
    expect(readAlerts([alert, alert])).toHaveLength(2);
  });

  it('reads the firing and the resolved notice of one firing once, as resolved', () => {
    const firing = { labels, startsAt: times.startsAt, endsAt: '0001-01-01T00:00:00Z', status: 'firing' };
    const resolved = { labels, ...times, status: 'resolved' };
    for (const bodies of [[firing, resolved], [resolved, firing]]) {
      const alerts = readAlerts(bodies.map((a) => ({ status: a.status, alerts: [a] })));
      expect(alerts).toHaveLength(1);
      expect(alerts[0]).toMatchObject({ status: 'resolved', endsAt: times.endsAt });
    }
  });

  it('keeps every alert of a group that has neither fingerprint nor labels', () => {
    const at = { startsAt: times.startsAt, status: 'firing' };
    expect(readAlerts([{ alerts: [{ alertname: 'A', ...at }, { alertname: 'B', ...at }] }])).toHaveLength(2);
  });

  it('keeps the outer fields of an alert whose labels hold only some', () => {
    expect(readAlerts([{ alertname: 'Top', tenant: 't1', labels: { severity: 'critical' } }])[0])
      .toMatchObject({ alertname: 'Top', tenant: 't1', severity: 'critical' });
  });

  it('reads a webhook body: { alerts: [...] } with a string status', () => {
    expect(readAlerts({ version: '4', alerts: [{ labels, ...times, status: 'resolved' }] })).toEqual([{ ...flat, series: expect.any(String) }]);
  });

  it('reads Prometheus /api/v1/alerts: data.alerts and activeAt', () => {
    const [a] = readAlerts({ status: 'success', data: { alerts: [{ labels, activeAt: flat.startsAt, state: 'firing' }] } });
    expect(a).toMatchObject({ alertname: 'A', tenant: 't1', startsAt: flat.startsAt, status: 'firing' });
  });

  it('leaves out Prometheus alerts that are pending: they have not fired', () => {
    const alert = (state: string) => ({ labels, activeAt: flat.startsAt, state });
    expect(readAlerts({ data: { alerts: [alert('pending'), alert('pending'), alert('firing')] } })).toHaveLength(1);
  });

  it('reads da-tools alert-correlate --json: the alerts of every cluster', () => {
    const report = { total_alerts: 4, clusters: [{ alerts: [labels, labels] }, { alerts: [labels, labels] }] };
    const alerts = readAlerts(report);
    expect(alerts).toHaveLength(4);
    // The report carries no times, so nothing in it can be called flapping.
    const r = analyzeAlerts(alerts);
    expect(r.byTenant).toEqual({ t1: 4 });
    expect(r.flapping).toEqual([]);
  });

  it('counts the alerts an alert-correlate report does not list, and survives a broken cluster', () => {
    expect(alertsNotListed({ total_alerts: 5, clusters: [] })).toBe(5);
    const report = { total_alerts: 5, clusters: [null, { alerts: [labels, labels] }] };
    expect(readAlerts(report)).toHaveLength(2);
    expect(alertsNotListed(report)).toBe(3);
    expect(alertsNotListed([flat])).toBe(0);
  });

  it('analyzes one alert with more series than a call takes arguments', () => {
    const many = Array.from({ length: 130000 }, (_, i) => ({
      labels: { alertname: 'A', tenant: 't1', pod: `p${i}` }, startsAt: '2027-01-02T00:00:00Z',
    }));
    const r = analyzeAlerts(readAlerts(many));
    expect(r.totalAlerts).toBe(130000);
    expect(r.flapping).toEqual([]);
  });

  it('leaves alerts that are already flat unchanged', () => {
    expect(readAlerts([flat])).toEqual([flat]);
  });

  it('falls back the way alert_correlate.py does, never to undefined', () => {
    expect(readAlerts([{ labels: { namespace: 'ns1' } }])[0])
      .toMatchObject({ alertname: 'unknown', tenant: 'ns1', severity: 'warning' });
  });

  it('returns no alert for JSON that holds none', () => {
    for (const v of [null, {}, [], { data: null }, 'text', 3, [null, 1]]) expect(readAlerts(v)).toEqual([]);
  });
});
