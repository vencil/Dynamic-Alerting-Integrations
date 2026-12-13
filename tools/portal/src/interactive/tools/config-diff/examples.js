---
title: "Config Diff — the two example versions the page opens with"
purpose: |
  A tenant file before and after a change. Every threshold key is one the
  platform reads (tests/data-catalogs-drift.test.ts checks them against
  platform-data.json and the threshold registry), and `_routing` has the
  receiver object the exporter reads.
---

const EXAMPLE_OLD = `tenants:
  db-a:
    mysql_connection_usage_percent: "80"
    mysql_threads_running: "45"
    _routing:
      receiver:
        type: "slack"
        api_url: "https://hooks.slack.com/services/xxx/old"
      group_wait: "30s"
  db-b:
    pg_connections: "70"
    pg_replication_lag: "30"`;

const EXAMPLE_NEW = `tenants:
  db-a:
    mysql_connection_usage_percent: "85"
    mysql_connection_usage_percent_critical: "95"
    mysql_threads_running: "45"
    _routing:
      receiver:
        type: "webhook"
        url: "https://hooks.example.com/alerts"
      group_wait: "30s"
  db-b:
    pg_connections: "80"
    pg_replication_lag: "60"
  cache:
    redis_memory_used_bytes: "4294967296"
    redis_memory_used_bytes_critical: "6442450944"`;

export { EXAMPLE_OLD, EXAMPLE_NEW };
