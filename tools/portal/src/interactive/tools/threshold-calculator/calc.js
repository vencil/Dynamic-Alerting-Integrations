---
title: "Threshold Calculator — percentile → threshold suggestion engine"
purpose: |
  Pure data + functions extracted from threshold-calculator.jsx (portal ROI
  wave 6) so the percentile-based threshold heuristic and the YAML emitter can
  be exercised without React. Pre-extraction these were inline at the top of the
  .jsx with 0% unit coverage — the core value of the tool (the suggestion math)
  was untested.

  Behavior is a VERBATIM move, not a re-derivation: the orchestrator now imports
  these back and keeps only React state + render. Any change to the numbers here
  is a behavior change and must be intentional.

  Public API:
    METRIC_PROFILES   per-metric { label, unit, desc, typical:{min,max,p50,p90,p95,p99} }
                      keyed by real threshold keys: each key and its <key>_critical
                      are keys the platform reads (threshold-calculator-calc.test.ts
                      checks them against platform-data.json and threshold-registry.yaml)
    PERCENTILES       ['p50','p90','p95','p99'] — slider / target render order
    suggestThreshold(profile, percentile, customValues) -> { warning, critical }
      base = customValues[percentile] (if defined) else profile.typical[percentile]
      warning = round(base * 1.15), critical = round(base * 1.4);
      a unit starting with `%` caps both at 100
    generateYAML(selections) -> string
      selections: array of { metric, warning, critical }; emits
      `<metric>: "<warning>"` + `<metric>_critical: "<critical>"` under tenants.my-app

  Closure deps: none. Pure functions; receive profile / config as args.
---

const METRIC_PROFILES = {
  mysql_connection_usage_percent: {
    label: 'MySQL Connection Usage',
    unit: '% of max_connections',
    desc: 'threads_connected as a share of max_connections, busiest instance (#3778)',
    typical: { min: 5, max: 100, p50: 30, p90: 50, p95: 60, p99: 70 },
  },
  mysql_threads_running: {
    label: 'MySQL Threads Running',
    unit: 'threads',
    desc: 'Running-threads saturation (threads_running, NOT host CPU%); Nichter tiers: busy 10–30, high 30–50, overloaded 50–100 (#944)',
    typical: { min: 2, max: 100, p50: 25, p90: 60, p95: 75, p99: 90 },
  },
  pg_connections: {
    label: 'PostgreSQL Connection Usage',
    unit: '% of max_connections',
    desc: 'Connections in use as a share of max_connections',
    typical: { min: 5, max: 100, p50: 30, p90: 55, p95: 65, p99: 80 },
  },
  pg_replication_lag: {
    label: 'PostgreSQL Replication Lag',
    unit: 'seconds',
    desc: 'Replica lag behind the primary',
    typical: { min: 0, max: 600, p50: 2, p90: 10, p95: 20, p99: 60 },
  },
  redis_memory_used_bytes: {
    label: 'Redis Memory Used',
    unit: 'bytes',
    desc: 'used_memory in bytes (1 GiB = 1073741824)',
    typical: { min: 0, max: 17179869184, p50: 1073741824, p90: 3221225472, p95: 4294967296, p99: 6442450944 },
  },
  redis_connected_clients: {
    label: 'Redis Connected Clients',
    unit: 'clients',
    desc: 'Client connections open on the instance',
    typical: { min: 1, max: 2000, p50: 50, p90: 150, p95: 250, p99: 500 },
  },
  kafka_consumer_lag: {
    label: 'Kafka Consumer Lag',
    unit: 'messages',
    desc: 'Max consumer group lag in messages',
    typical: { min: 0, max: 1000000, p50: 1000, p90: 50000, p95: 100000, p99: 500000 },
  },
};

const PERCENTILES = ['p50', 'p90', 'p95', 'p99'];

// A share cannot exceed the whole: a `%` unit caps both tiers at 100
// (pg_connections p99 80 x 1.4 would otherwise suggest 112%).
const isPercentUnit = (profile) => profile.unit.startsWith('%');

function suggestThreshold(profile, percentile, customValues) {
  const cv = customValues || {};
  const base = cv[percentile] !== undefined ? cv[percentile] : profile.typical[percentile];
  // Warning = selected percentile + 15% headroom, Critical = +40% headroom
  const cap = isPercentUnit(profile) ? 100 : Infinity;
  const warning = Math.min(cap, Math.round(base * 1.15));
  const critical = Math.min(cap, Math.round(base * 1.4));
  return { warning, critical };
}

function generateYAML(selections) {
  const lines = ['tenants:', '  my-app:'];
  selections.forEach(s => {
    lines.push(`    ${s.metric}: "${s.warning}"`);
    lines.push(`    ${s.metric}_critical: "${s.critical}"`);
  });
  return lines.join('\n');
}

export { METRIC_PROFILES, PERCENTILES, suggestThreshold, generateYAML };
