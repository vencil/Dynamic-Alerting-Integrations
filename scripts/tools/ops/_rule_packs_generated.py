"""GENERATED from rule-packs/threshold-registry.yaml and pack-catalog.yaml — DO NOT EDIT.

THRESHOLD_PACKS, the registry's packs as scaffold_tenant reads them: per pack
display/default_on (from the pack catalog), exporter, rule_pack_file (the
pack's file, as _lib_consumer_read.RULE_PACKS names it), the registry's
queries/presence/metric_prefixes/undeclared_notice/exporters/unchecked_alternatives
and its `thresholds` (registry key order), BUILTIN_DEFAULT_KEYS: the keys the
readers build in with a platform value (`arming: default`, the same derivation
as builtin_defaults_gen.go, #3832), and EXPECTED_EXPORTER_KINDS: the packs with
`presence:`, the kinds a tenant may name in `_expected_exporters` (#4097).
JOB_KIND_MAP: job name or keyword -> exporter kind, from the catalog's
job_names in catalog order (blind_spot_discovery). SHIPPED_METRIC_GROUPS
and SHIPPED_RULE_GROUPS: every alert `metric_group` label and every rule
group name of the shipped rule packs (the alertmanager route generator and
byo-check run where no rule-pack tree is).
SHIPS_WITH: the packs' files, which the da-tools image carries beside this
module (scripts/tools/lint/_shipped_set.py reads it).
Edit the registry, the catalog or a rule pack, then run
  python3 scripts/tools/lint/check_threshold_registry.py --regen
`--ci` (pre-commit, CI) fails while this file is stale.
"""

THRESHOLD_PACKS = {'kubernetes': {'display': 'Kubernetes (cAdvisor + kube-state-metrics)',
                'exporter': 'cAdvisor + kube-state-metrics',
                'default_on': True,
                'rule_pack_file': 'rule-packs/rule-pack-kubernetes.yaml',
                'metric_prefixes': ['container_', 'kube_', 'kubelet_'],
                'thresholds': {'container_cpu': {'value': 80,
                                                 'unit': '%',
                                                 'desc': 'Container CPU % of limit (weakest link)',
                                                 'metric_class': 'saturation',
                                                 'dimensions': ['version']},
                               'container_cpu_throttle': {'value': 25,
                                                          'unit': '%',
                                                          'desc': 'Chronic CFS throttle: % of '
                                                                  'ACTIVE 100ms periods throttled, '
                                                                  'NOT % CPU lost (critical tier '
                                                                  'opt-in via '
                                                                  'container_cpu_throttle_critical; '
                                                                  '#944)',
                                                          'metric_class': 'saturation'},
                               'container_memory': {'value': 85,
                                                    'unit': '%',
                                                    'desc': 'Container memory % of limit (weakest '
                                                            'link)',
                                                    'metric_class': 'saturation',
                                                    'dimensions': ['version']},
                               'volume_usage_percent': {'value': 85,
                                                        'unit': '%',
                                                        'desc': 'Used share of the fullest volume, '
                                                                'space or inodes',
                                                        'metric_class': 'capacity'},
                               'quota_usage_percent': {'value': 90,
                                                       'unit': '%',
                                                       'desc': 'Used share of the fullest '
                                                               'ResourceQuota limit',
                                                       'metric_class': 'capacity'},
                               'volume_usage_percent_critical': {'value': 97,
                                                                 'unit': '%',
                                                                 'desc': 'Volume usage critical',
                                                                 'metric_class': 'capacity'},
                               'container_cpu_critical': {'value': 95,
                                                          'unit': '%',
                                                          'desc': 'Container CPU critical',
                                                          'metric_class': 'saturation'},
                               'container_cpu_throttle_critical': {'value': 50,
                                                                   'unit': '%',
                                                                   'desc': 'CFS throttle critical',
                                                                   'metric_class': 'saturation'},
                               'container_memory_critical': {'value': 95,
                                                             'unit': '%',
                                                             'desc': 'Container memory critical',
                                                             'metric_class': 'saturation'}}},
 'postgresql': {'display': 'PostgreSQL (postgres_exporter)',
                'exporter': 'prometheus-community/postgres_exporter',
                'default_on': False,
                'rule_pack_file': 'rule-packs/rule-pack-postgresql.yaml',
                'presence': ['pg_up'],
                'metric_prefixes': ['pg_'],
                'exporters': [{'name': 'prometheus-community/postgres_exporter',
                               'image': 'quay.io/prometheuscommunity/postgres-exporter',
                               'tag': 'v0.21.1',
                               'digest': 'sha256:a88794758ad461c75f3825b51cde4bde730bdff04b3b24d00efe14217e41f615',
                               'flags': ['--collector.postmaster',
                                         '--collector.database_wraparound'],
                               'server': {'image': 'postgres',
                                          'tag': '16.15',
                                          'digest': 'sha256:f9a7b9ebf6f56201f949db745e47bc423c0f0f8294bafe991cc10bf74b029657'},
                               'states': ['primary', 'replica'],
                               'identity': {'primary': {'metric': 'pg_replication_is_replica',
                                                        'value': 0},
                                            'replica': {'metric': 'pg_replication_is_replica',
                                                        'value': 1}}}],
                'unchecked_alternatives': [{'metric': 'pg_replication_lag',
                                            'reason': 'postgres_exporter v0.12.1 以前的名稱，來自它範例 '
                                                      'queries.yaml 的 pg_replication 項目 '
                                                      '（--extend.query-path）；v0.13.0 起由 '
                                                      'replication collector 改供應 '
                                                      'pg_replication_lag_seconds。保留給還在用那份查詢檔的租戶，釘住的版本不供應這個名稱'}],
                'thresholds': {'pg_connections': {'value': 80,
                                                  'unit': '% of max_connections',
                                                  'desc': 'Connection usage % warning',
                                                  'metric_class': 'saturation'},
                               'pg_replication_lag': {'value': 30,
                                                      'unit': 'seconds',
                                                      'desc': 'Replication lag warning',
                                                      'metric_class': 'replication'},
                               'pg_deadlocks': {'value': 30,
                                                'unit': 'count/5m',
                                                'desc': 'Deadlocks in the last 5 minutes',
                                                'metric_class': 'errors'},
                               'pg_rollback_ratio': {'value': 0.05,
                                                     'unit': 'ratio',
                                                     'desc': 'Rollbacks as a share of all '
                                                             'transactions',
                                                     'metric_class': 'errors'},
                               'pg_long_transaction_seconds': {'value': 300,
                                                               'unit': 'seconds',
                                                               'desc': 'Age of the oldest open '
                                                                       'client transaction '
                                                                       '(autovacuum and walsenders '
                                                                       'left out)',
                                                               'metric_class': 'latency'},
                               'pg_connected_standbys': {'value': 1,
                                                         'unit': 'count',
                                                         'desc': 'Minimum connected standbys, per '
                                                                 'da_cluster that has a primary '
                                                                 '(fires below it); count every '
                                                                 'standby that connects to a '
                                                                 'server of the cluster, cascading '
                                                                 'ones included, not Aurora '
                                                                 'readers or standbys fed from a '
                                                                 'WAL archive',
                                                         'metric_class': 'replication'},
                               'pg_connections_critical': {'value': 90,
                                                           'unit': '% of max_connections',
                                                           'desc': 'Critical tier connections',
                                                           'metric_class': 'saturation'},
                               'pg_replication_lag_critical': {'value': 60,
                                                               'unit': 'seconds',
                                                               'desc': 'Critical tier replication '
                                                                       'lag',
                                                               'metric_class': 'replication'}}},
 'mariadb': {'display': 'MariaDB / MySQL (mysqld_exporter)',
             'exporter': 'prometheus/mysqld_exporter',
             'default_on': True,
             'rule_pack_file': 'rule-packs/rule-pack-mariadb.yaml',
             'presence': ['mysql_up'],
             'metric_prefixes': ['mysql_'],
             'exporters': [{'name': 'prometheus/mysqld_exporter',
                            'image': 'prom/mysqld-exporter',
                            'tag': 'v0.21.0',
                            'digest': 'sha256:afad0c59a154fea24ca5ea0e6f95f2b0b168601b111266963dc8a347715b5318',
                            'flags': [],
                            'server': {'image': 'mariadb',
                                       'tag': '11.4.14',
                                       'digest': 'sha256:3142de550b6cd60c30636e2b260eb2f923fe10a5675e88dc86a8ea09eacda8c5'},
                            'states': ['primary', 'replica'],
                            'identity': {'primary': {'metric': 'mysql_global_status_rpl_semi_sync_master_clients',
                                                     'value': 1},
                                         'replica': {'metric': 'mysql_slave_status_slave_sql_running',
                                                     'value': 1}}},
                           {'name': 'prometheus/mysqld_exporter',
                            'image': 'prom/mysqld-exporter',
                            'tag': 'v0.21.0',
                            'digest': 'sha256:afad0c59a154fea24ca5ea0e6f95f2b0b168601b111266963dc8a347715b5318',
                            'flags': [],
                            'server': {'image': 'percona/percona-server',
                                       'tag': '8.4.13-13',
                                       'digest': 'sha256:b07e51c6f1875e52db619aca6cf2da877cadbc22185186396085ef51b3c657df'},
                            'states': ['primary', 'replica'],
                            'identity': {'primary': {'metric': 'mysql_global_status_rpl_semi_sync_source_clients',
                                                     'value': 1},
                                         'replica': {'metric': 'mysql_slave_status_replica_sql_running',
                                                     'value': 1}}}],
             'thresholds': {'mysql_connection_usage_percent': {'value': 80,
                                                               'unit': '% of max_connections',
                                                               'desc': 'Connection usage warning: '
                                                                       'threads_connected as a '
                                                                       'share of max_connections, '
                                                                       'per instance, busiest '
                                                                       'instance per tenant; 80 = '
                                                                       'PMM "MySQL connections in '
                                                                       'use" template / '
                                                                       'awesome-prometheus-alerts. '
                                                                       'Replaces the '
                                                                       'absolute-count key '
                                                                       'mysql_connections (#3778: '
                                                                       'a unit change is a removal '
                                                                       'plus an addition, no '
                                                                       'alias)',
                                                               'metric_class': 'saturation'},
                            'mysql_threads_running': {'value': 30,
                                                      'unit': 'threads',
                                                      'desc': 'threads_running saturation, NOT '
                                                              'host CPU% — running-threads 1m-avg '
                                                              "warning; 30 = PMM/Nichter 'high' "
                                                              'tier, a reference start to '
                                                              'calibrate per host (a healthy count '
                                                              'scales with CPU cores); renamed '
                                                              'from mysql_cpu (2-release alias '
                                                              'window, old spelling still '
                                                              'resolves)',
                                                      'metric_class': 'saturation'},
                            'mysql_replication_lag': {'value': 30,
                                                      'unit': 'seconds',
                                                      'desc': 'Async replication lag warning '
                                                              '(seconds behind primary, '
                                                              'sql_delay-adjusted); 30 = '
                                                              'APA/mysqld-mixin consensus trigger '
                                                              '(they page critical at 30s; demoted '
                                                              "to warning — PMM's lag-template "
                                                              'family default is 600s warning). '
                                                              'Enabled by default',
                                                      'metric_class': 'replication'},
                            'mysql_slow_queries_rate': {'value': 1,
                                                        'unit': 'count/s',
                                                        'desc': 'Queries slower than '
                                                                'long_query_time, summed across '
                                                                'the cluster',
                                                        'metric_class': 'latency'},
                            'mysql_aborted_connections_rate': {'value': 5,
                                                               'unit': 'count/s',
                                                               'desc': 'Failed connection '
                                                                       'attempts, summed across '
                                                                       'the cluster',
                                                               'metric_class': 'errors'},
                            'mysql_innodb_log_waits_rate': {'value': 10,
                                                            'unit': 'count/s',
                                                            'desc': 'Waits for room in the InnoDB '
                                                                    'log buffer; 10/s is the '
                                                                    'trigger of mysqld-mixin and '
                                                                    'awesome-prometheus-alerts',
                                                            'metric_class': 'latency'},
                            'mysql_innodb_history_list_length': {'value': 50000,
                                                                 'unit': 'count',
                                                                 'desc': 'InnoDB history list '
                                                                         'length (undo log entries '
                                                                         'purge has not removed); '
                                                                         '50000 is '
                                                                         "awesome-prometheus-alerts' "
                                                                         'trigger. Not served by '
                                                                         'MySQL',
                                                                 'metric_class': 'capacity'},
                            'mysql_connection_usage_percent_critical': {'value': 90,
                                                                        'unit': '% of '
                                                                                'max_connections',
                                                                        'desc': 'Critical tier '
                                                                                'connection usage '
                                                                                '(same tier pair '
                                                                                'as '
                                                                                'pg_connections_critical)',
                                                                        'metric_class': 'saturation'},
                            'mysql_threads_running_critical': {'value': 50,
                                                               'unit': 'threads',
                                                               'desc': 'Critical tier '
                                                                       '(running-threads '
                                                                       'saturation); 120→50 = PMM '
                                                                       'critical-load / Nichter '
                                                                       "'overloaded' (#944); "
                                                                       'renamed from '
                                                                       'mysql_cpu_critical (#1231, '
                                                                       '2-release alias window)',
                                                               'metric_class': 'saturation'},
                            'mysql_replication_lag_critical': {'value': 120,
                                                               'unit': 'seconds',
                                                               'desc': 'Critical tier replication '
                                                                       'lag; 120 = 4x the '
                                                                       'APA/mixin 30s trigger, 5x '
                                                                       'below PMM family 600s — '
                                                                       'sustained minutes-level '
                                                                       'lag is a failover '
                                                                       'data-loss window',
                                                               'metric_class': 'replication'}}},
 'redis': {'display': 'Redis (redis_exporter)',
           'exporter': 'oliver006/redis_exporter',
           'default_on': False,
           'rule_pack_file': 'rule-packs/rule-pack-redis.yaml',
           'presence': ['redis_up'],
           'metric_prefixes': ['redis_'],
           'exporters': [{'name': 'oliver006/redis_exporter',
                          'image': 'oliver006/redis_exporter',
                          'tag': 'v1.97.0',
                          'digest': 'sha256:f5f903fbe77571d455ede0453b084d6840bc62fc105efac001034421cab83b99',
                          'flags': [],
                          'server': {'image': 'redis',
                                     'tag': '7.4.11',
                                     'digest': 'sha256:44960b3100c48159a66d28c18b0588c193492e25f7551d60e51dd464fc3eca5b'},
                          'states': ['primary', 'replica', 'cluster', 'sentinel'],
                          'identity': {'cluster': {'metric': 'redis_cluster_state', 'value': 1},
                                       'primary': {'metric': 'redis_connected_slaves', 'value': 1},
                                       'replica': {'metric': 'redis_master_link_up', 'value': 1},
                                       'sentinel': {'metric': 'redis_sentinel_masters',
                                                    'value': 1}}}],
           'thresholds': {'redis_memory_used_bytes': {'value': 4294967296,
                                                      'unit': 'bytes (4GB)',
                                                      'desc': 'Memory usage warning',
                                                      'metric_class': 'saturation'},
                          'redis_connected_clients': {'value': 200,
                                                      'unit': 'count',
                                                      'desc': 'Connected clients warning',
                                                      'metric_class': 'saturation'},
                          'redis_hit_ratio': {'value': 0.9,
                                              'unit': 'ratio',
                                              'desc': 'Keyspace hit ratio warning (fires below it)',
                                              'metric_class': 'efficiency'},
                          'redis_evicted_keys_rate': {'value': 100,
                                                      'unit': 'keys/s',
                                                      'desc': 'Key eviction rate (the name the '
                                                              'alert reads; '
                                                              'redis_evicted_keys_total is not '
                                                              'read)',
                                                      'metric_class': 'efficiency'},
                          'redis_replication_lag': {'value': 30,
                                                    'unit': 'seconds',
                                                    'desc': 'Replica lag warning; 30 = same anchor '
                                                            'as mysql/pg replication_lag — redis '
                                                            'replication is normally sub-second, '
                                                            'so 30s is unambiguous trouble '
                                                            '(noise-averse pick, #1231 owner call)',
                                                    'metric_class': 'replication'},
                          'redis_connected_clients_critical': {'value': 300,
                                                               'unit': 'count',
                                                               'desc': 'Connected clients critical',
                                                               'metric_class': 'saturation'},
                          'redis_memory_used_bytes_critical': {'value': 5368709120,
                                                               'unit': 'bytes',
                                                               'desc': 'Memory usage critical',
                                                               'metric_class': 'saturation'},
                          'redis_replication_lag_critical': {'value': 50,
                                                             'unit': 'seconds',
                                                             'desc': 'Replica lag critical',
                                                             'metric_class': 'replication'}}},
 'mongodb': {'display': 'MongoDB (mongodb_exporter)',
             'exporter': 'percona/mongodb_exporter',
             'default_on': False,
             'rule_pack_file': 'rule-packs/rule-pack-mongodb.yaml',
             'presence': ['mongodb_up'],
             'metric_prefixes': ['mongodb_'],
             'exporters': [{'name': 'percona/mongodb_exporter',
                            'image': 'percona/mongodb_exporter',
                            'tag': '0.54.0',
                            'digest': 'sha256:934e9db87e85e0fa63654e73c3504845993a254e898783ca905e65a68848b5a4',
                            'flags': ['--compatible-mode',
                                      '--collector.diagnosticdata',
                                      '--collector.replicasetstatus'],
                            'server': {'image': 'mongo',
                                       'tag': '9.0.8',
                                       'digest': 'sha256:f3ab7aaf2a3e69494655e418eb450569a0bb6a1a913c3dc624245a0000bfaf4b'},
                            'states': ['primary', 'secondary'],
                            'identity': {'primary': {'metric': 'mongodb_rs_myState', 'value': 1},
                                         'secondary': {'metric': 'mongodb_rs_myState',
                                                       'value': 2}}}],
             'thresholds': {'mongodb_connections_current': {'value': 300,
                                                            'unit': 'count',
                                                            'desc': 'Current connections warning',
                                                            'metric_class': 'saturation'},
                            'mongodb_replication_lag': {'value': 10,
                                                        'unit': 'seconds',
                                                        'desc': 'Replication lag warning (the name '
                                                                'the alert reads; '
                                                                'mongodb_repl_lag_seconds is not '
                                                                'read). The pinned exporter serves '
                                                                'the name (#3833); on an idle '
                                                                "healthy set the primary's view "
                                                                'reads 10s on about one scrape in '
                                                                'six, never two in a row, which '
                                                                'for: 2m absorbs; the exporter '
                                                                'reports whole seconds and the '
                                                                'alert is a strict >, so that '
                                                                'reading never crosses 10. Shipped '
                                                                'by default (#4719)',
                                                        'metric_class': 'replication'},
                            'mongodb_opcounters_rate': {'value': 10000,
                                                        'unit': 'ops/s',
                                                        'desc': 'Total operations rate (the name '
                                                                'the alert reads; '
                                                                'mongodb_opcounters_total is not '
                                                                'read)',
                                                        'metric_class': 'throughput'},
                            'mongodb_connections_current_critical': {'value': 450,
                                                                     'unit': 'count',
                                                                     'desc': 'Current connections '
                                                                             'critical',
                                                                     'metric_class': 'saturation'},
                            'mongodb_replication_lag_critical': {'value': 30,
                                                                 'unit': 'seconds',
                                                                 'desc': 'Replication lag critical',
                                                                 'metric_class': 'replication'}}},
 'elasticsearch': {'display': 'Elasticsearch (elasticsearch_exporter)',
                   'exporter': 'prometheus-community/elasticsearch_exporter',
                   'default_on': False,
                   'rule_pack_file': 'rule-packs/rule-pack-elasticsearch.yaml',
                   'presence': ['elasticsearch_exporter_build_info'],
                   'metric_prefixes': ['elasticsearch_'],
                   'exporters': [{'name': 'prometheus-community/elasticsearch_exporter',
                                  'image': 'quay.io/prometheuscommunity/elasticsearch-exporter',
                                  'tag': 'v1.11.0',
                                  'digest': 'sha256:a056739b095df4baaa076f0b31321394233da9a240eeada2623d1b028b7ee7a6',
                                  'flags': [],
                                  'address_flag': '--es.uri',
                                  'server': {'image': 'elasticsearch',
                                             'tag': '8.19.23',
                                             'digest': 'sha256:ef5cafd961d7e273f13fed8def82e63c5ae0491106b5eecb5a69aa12d64f089b'},
                                  'states': ['serving']}],
                   'thresholds': {'es_heap_usage_percent': {'value': 85,
                                                            'unit': '%',
                                                            'desc': 'JVM heap usage warning (the '
                                                                    'name the alert reads; '
                                                                    'es_jvm_memory_used_percent is '
                                                                    'not read)',
                                                            'metric_class': 'saturation'},
                                  'es_disk_usage_percent': {'value': 85,
                                                            'unit': '%',
                                                            'desc': 'Disk USAGE % warning (used = '
                                                                    '1 - available/size, recording '
                                                                    'rule '
                                                                    'tenant:es_disk_usage_percent:max, '
                                                                    'compared with >); 85 = same '
                                                                    'band as oracle/db2 '
                                                                    'tablespace_used_percent. A '
                                                                    'USED %, not the FREE % '
                                                                    'es_filesystem_free_percent '
                                                                    '(not read): a free-% value '
                                                                    'such as 15 would fire '
                                                                    'permanently here',
                                                            'metric_class': 'capacity'},
                                  'es_pending_tasks': {'value': 50,
                                                       'unit': 'count',
                                                       'desc': 'Pending cluster tasks warning; 50 '
                                                               '= existing de-facto shipped value '
                                                               '(init_project.py catalog + '
                                                               'examples/es-prod.yaml)',
                                                       'metric_class': 'state'},
                                  'es_search_latency_ms': {'value': 1000,
                                                           'unit': 'ms',
                                                           'desc': 'Avg search latency warning '
                                                                   '(rate(query_time)/rate(query_total), '
                                                                   'per-query mean); 1000 = '
                                                                   'Awesome Prometheus Alerts '
                                                                   'ElasticsearchHighQueryLatency '
                                                                   'anchor (same formula, 1s/5m '
                                                                   'warning) — the only community '
                                                                   'rule semantically identical to '
                                                                   'ours; full derivation + '
                                                                   'calibration caveat in the pack '
                                                                   'header',
                                                           'metric_class': 'latency'},
                                  'es_data_nodes': {'value': 3,
                                                    'unit': 'count',
                                                    'desc': 'Minimum data node count (fires below '
                                                            'it), compared with the smallest '
                                                            'cluster of the tenant',
                                                    'metric_class': 'state'},
                                  'es_disk_usage_percent_critical': {'value': 90,
                                                                     'unit': '%',
                                                                     'desc': 'Disk usage critical',
                                                                     'metric_class': 'capacity'},
                                  'es_heap_usage_percent_critical': {'value': 90,
                                                                     'unit': '%',
                                                                     'desc': 'JVM heap usage '
                                                                             'critical',
                                                                     'metric_class': 'saturation'},
                                  'es_pending_tasks_critical': {'value': 150,
                                                                'unit': 'count',
                                                                'desc': 'Pending cluster tasks '
                                                                        'critical',
                                                                'metric_class': 'state'},
                                  'es_search_latency_ms_critical': {'value': 2000,
                                                                    'unit': 'ms',
                                                                    'desc': 'Avg search latency '
                                                                            'critical',
                                                                    'metric_class': 'latency'}}},
 'oracle': {'display': 'Oracle Database (query-exporter)',
            'exporter': 'albertodonato/query-exporter',
            'default_on': False,
            'rule_pack_file': 'rule-packs/rule-pack-oracle.yaml',
            'queries': 'rule-packs/exporters/oracle.yaml',
            'presence': ['query_interval{query="oracle_liveness"}'],
            'metric_prefixes': ['oracledb_'],
            'thresholds': {'oracle_sessions_active': {'value': 200,
                                                      'unit': 'count',
                                                      'desc': 'Active sessions warning',
                                                      'metric_class': 'saturation',
                                                      'value_counterexample': {'issue': 1176,
                                                                               'direction': 'over_fire',
                                                                               'observed': 'a '
                                                                                           'healthy '
                                                                                           'diurnal '
                                                                                           'peak '
                                                                                           'reaches '
                                                                                           '240 '
                                                                                           'active '
                                                                                           'sessions',
                                                                               'observed_zh': '健康的日夜週期尖峰會到 '
                                                                                              '240 '
                                                                                              '個 '
                                                                                              'active '
                                                                                              'session'}},
                           'oracle_tablespace_used_percent': {'value': 85,
                                                              'unit': '%',
                                                              'desc': 'Tablespace usage warning',
                                                              'metric_class': 'capacity'},
                           'oracle_wait_time_rate': {'value': 50,
                                                     'unit': 's/s',
                                                     'desc': 'Wait time rate (5m), per exporter, '
                                                             'busiest per tenant',
                                                     'metric_class': 'latency'},
                           'oracle_hard_parse_time_percent': {'value': 20,
                                                              'unit': '% of DB time',
                                                              'desc': 'Hard parse time warning: '
                                                                      'v$sys_time_model "hard '
                                                                      'parse elapsed time" as a '
                                                                      'share of "DB time" over 5m '
                                                                      '(the AWR Time Model "% of '
                                                                      'DB Time" row), per '
                                                                      'exporter, busiest per '
                                                                      'tenant; only while the '
                                                                      'database averages at least '
                                                                      'one active session (AAS >= '
                                                                      '1)',
                                                              'metric_class': 'latency'},
                           'oracle_process_usage_percent': {'value': 85,
                                                            'unit': '% of PROCESSES',
                                                            'desc': 'Process usage warning: '
                                                                    'v$process rows as a share of '
                                                                    'the PROCESSES parameter, per '
                                                                    'exporter, busiest per tenant; '
                                                                    '85 = '
                                                                    'awesome-prometheus-alerts '
                                                                    '"Oracle DB processes reaching '
                                                                    'limit". Replaces the '
                                                                    'absolute-count key '
                                                                    'oracle_process_count (#1320: '
                                                                    'a unit change is a removal '
                                                                    'plus an addition, no alias)',
                                                            'metric_class': 'capacity'},
                           'oracle_pga_usage_percent': {'value': 85,
                                                        'unit': '% of PGA_AGGREGATE_LIMIT',
                                                        'desc': 'PGA usage warning: v$pgastat '
                                                                'total PGA allocated as a share of '
                                                                'PGA_AGGREGATE_LIMIT (past it '
                                                                'Oracle terminates sessions), per '
                                                                'exporter, busiest per tenant; a '
                                                                'database with no limit set (0) '
                                                                'has no share. Replaces the '
                                                                'absolute-bytes key '
                                                                'oracle_pga_allocated_bytes '
                                                                '(#1320: a unit change is a '
                                                                'removal plus an addition, no '
                                                                'alias)',
                                                        'metric_class': 'capacity'},
                           'oracle_sessions_active_critical': {'value': 280,
                                                               'unit': 'count',
                                                               'desc': 'Active sessions critical',
                                                               'metric_class': 'saturation'},
                           'oracle_tablespace_used_percent_critical': {'value': 95,
                                                                       'unit': '%',
                                                                       'desc': 'Tablespace usage '
                                                                               'critical',
                                                                       'metric_class': 'capacity'}}},
 'db2': {'display': 'IBM DB2 (query-exporter)',
         'exporter': 'albertodonato/query-exporter',
         'default_on': False,
         'rule_pack_file': 'rule-packs/rule-pack-db2.yaml',
         'queries': 'rule-packs/exporters/db2.yaml',
         'presence': ['query_interval{query="db2_liveness"}'],
         'metric_prefixes': ['db2_'],
         'thresholds': {'db2_connections_active': {'value': 200,
                                                   'unit': 'count',
                                                   'desc': 'Active connections warning',
                                                   'metric_class': 'saturation',
                                                   'value_counterexample': {'issue': 1176,
                                                                            'direction': 'over_fire',
                                                                            'observed': 'a '
                                                                                        'peak-hour '
                                                                                        'workload '
                                                                                        'reaches '
                                                                                        '360 '
                                                                                        'connections',
                                                                            'observed_zh': '尖峰時段的工作負載會到 '
                                                                                           '360 '
                                                                                           '個連線'}},
                        'db2_sort_overflow_ratio': {'value': 0.05,
                                                    'unit': 'ratio',
                                                    'desc': 'Sorts that spilled to disk as a share '
                                                            'of all sorts (needs at least 200 '
                                                            'sorts in 5 minutes)',
                                                    'metric_class': 'efficiency'},
                        'db2_bufferpool_hit_ratio': {'value': 0.95,
                                                     'unit': 'ratio',
                                                     'desc': 'Bufferpool hit ratio warning',
                                                     'metric_class': 'efficiency'},
                        'db2_lock_wait_time': {'value': 10,
                                               'unit': 's/s',
                                               'desc': 'Lock wait accumulation rate warning (rate '
                                                       "over 5m, summed across the tenant's "
                                                       'instances); 10 ≈ 6.7x the 1.5 normal level '
                                                       'both reference libraries agree on, below '
                                                       'both fault levels (25/60) — full '
                                                       'derivation + calibration workflow in the '
                                                       'pack header',
                                               'metric_class': 'latency',
                                               'value_counterexample': {'issue': 1176,
                                                                        'direction': 'over_fire',
                                                                        'observed': 'a benign '
                                                                                    'batch '
                                                                                    'lock-wait '
                                                                                    'transient '
                                                                                    'holds 18 s/s '
                                                                                    'for 7 min '
                                                                                    '(negative-db2.yaml)',
                                                                        'observed_zh': '良性批次的 '
                                                                                       'lock-wait '
                                                                                       '短暫維持 18 '
                                                                                       's/s 達 7 '
                                                                                       '分鐘（negative-db2.yaml）'}},
                        'db2_log_usage_percent': {'value': 75,
                                                  'unit': '%',
                                                  'desc': 'Transaction log usage warning: used '
                                                          'over used plus available active log '
                                                          'space, fullest database per tenant; 75 '
                                                          "= the warning value IBM's GET ALERT "
                                                          'CONFIGURATION page shows as the default '
                                                          'of the db.log_util health indicator, '
                                                          'which has the same formula (the health '
                                                          'monitor itself is deprecated; the '
                                                          'number is what is borrowed)',
                                                  'metric_class': 'capacity'},
                        'db2_deadlocks_per_5m': {'value': 5,
                                                 'unit': 'count/5m',
                                                 'desc': 'Deadlocks in the last 5 minutes, summed '
                                                         "over the tenant's exporters; 5 is the "
                                                         "threshold of the grafana ibm-db2 mixin's "
                                                         'IBMDB2HighNumberOfDeadlocks (increase '
                                                         'over 5m > 5, per database, for 5m). '
                                                         'Replaces the per-second key '
                                                         'db2_deadlock_rate (#1320: a unit change '
                                                         'is a removal plus an addition, no alias)',
                                                 'metric_class': 'errors',
                                                 'value_counterexample': {'issue': 1176,
                                                                          'direction': 'over_fire',
                                                                          'observed': 'one '
                                                                                      'reference '
                                                                                      "library's "
                                                                                      'normal '
                                                                                      'level is '
                                                                                      'about 6 '
                                                                                      'deadlocks '
                                                                                      'per 5 '
                                                                                      'minutes '
                                                                                      '(0.02/s), '
                                                                                      'above 5',
                                                                          'observed_zh': '其中一個參考庫的正常水位約每 '
                                                                                         '5 分鐘 6 次 '
                                                                                         'deadlock（0.02/s），高於 '
                                                                                         '5'}},
                        'db2_tablespace_used_percent': {'value': 80,
                                                        'unit': '%',
                                                        'desc': 'Tablespace usage warning: share '
                                                                'of the space a tablespace can '
                                                                'grow to (the smaller of its own '
                                                                'ceiling and its current size plus '
                                                                "its file systems' free bytes, as "
                                                                'Oracle reads an autoextensible '
                                                                'tablespace; #4533), fullest '
                                                                'tablespace per tenant; 80 = the '
                                                                'default warning threshold IBM '
                                                                'states for the ts.ts_util health '
                                                                'indicator (used over usable pages '
                                                                '— the form served for a '
                                                                'tablespace that does not '
                                                                'auto-resize; that indicator is '
                                                                'not evaluated for an '
                                                                'auto-resizing one, and the pages '
                                                                'cited state no default for the '
                                                                'auto-resize form, which reuses 80 '
                                                                'here). The health monitor itself '
                                                                'is deprecated; the number is what '
                                                                'is borrowed',
                                                        'metric_class': 'capacity'},
                        'db2_storage_path_used_percent': {'value': 80,
                                                          'unit': '%',
                                                          'desc': 'Storage path file system usage '
                                                                  'warning: bytes used over the '
                                                                  'size of the file system an '
                                                                  'automatic-storage path is on, '
                                                                  'fullest path per tenant — what '
                                                                  'a tablespace with no MAXSIZE '
                                                                  'runs out of (#4093). 80 is the '
                                                                  "warning threshold of Zabbix's "
                                                                  'Linux template and equals '
                                                                  'db2_tablespace_used_percent; '
                                                                  "Db2's own indicator for the LOG "
                                                                  'file system (db.log_fs_util, '
                                                                  'the same used / total) warns at '
                                                                  '75 — Db2 publishes none for '
                                                                  'storage paths. Zabbix leaves '
                                                                  'root-reserved blocks out of its '
                                                                  'total, so its figure reads a '
                                                                  'few points higher than this '
                                                                  'one. The file system may hold '
                                                                  'other data too',
                                                          'metric_class': 'capacity'},
                        'db2_connections_active_critical': {'value': 400,
                                                            'unit': 'count',
                                                            'desc': 'Active connections critical',
                                                            'metric_class': 'saturation'},
                        'db2_lock_wait_time_critical': {'value': 20,
                                                        'unit': 's/s',
                                                        'desc': 'Lock wait accumulation rate '
                                                                'critical',
                                                        'metric_class': 'latency'}}},
 'clickhouse': {'display': 'ClickHouse (built-in /metrics)',
                'exporter': 'clickhouse/clickhouse-server',
                'default_on': False,
                'rule_pack_file': 'rule-packs/rule-pack-clickhouse.yaml',
                'presence': ['ClickHouseMetrics_TCPConnection'],
                'metric_prefixes': ['ClickHouse'],
                'exporters': [{'name': 'clickhouse/clickhouse-server',
                               'image': 'clickhouse/clickhouse-server',
                               'tag': '25.8.33.6',
                               'digest': 'sha256:0152dd511befe6a2c2ef53e930726179669b08116da78500b37c51c96ff5ee77',
                               'flags': ['--',
                                         '--prometheus.endpoint=/metrics',
                                         '--prometheus.port=9363'],
                               'states': ['serving']}],
                'unchecked_alternatives': [{'metric': 'ClickHouseAsyncMetrics_TCPSecureRejectedConnections',
                                            'reason': 'TLS 埠（tcp_port_secure）的被拒數；25.8.33.6 的 '
                                                      'binary 內有此名稱，但預設設定（capture 的設定）下 /metrics '
                                                      '不輸出（#4660）'},
                                           {'metric': 'ClickHouseAsyncMetrics_HTTPSecureRejectedConnections',
                                            'reason': 'TLS 埠（https_port）的被拒數；25.8.33.6 的 binary '
                                                      '內有此名稱，但預設設定（capture 的設定）下 /metrics '
                                                      '不輸出（#4660）'},
                                           {'metric': 'ClickHouseAsyncMetrics_InterserverSecureRejectedConnections',
                                            'reason': 'TLS 埠（interserver_https_port）的被拒數；25.8.33.6 '
                                                      '的 binary 內有此名稱，但預設設定（capture 的設定）下 /metrics '
                                                      '不輸出（#4660）'}],
                'thresholds': {'clickhouse_failed_queries_rate': {'value': 10,
                                                                  'unit': 'count/s',
                                                                  'desc': 'Failed queries per '
                                                                          'second, summed across '
                                                                          'the cluster',
                                                                  'metric_class': 'errors'},
                               'clickhouse_queries_rate': {'value': 500,
                                                           'unit': 'qps',
                                                           'desc': 'Query rate warning (5m)',
                                                           'metric_class': 'throughput'},
                               'clickhouse_active_connections': {'value': 200,
                                                                 'unit': 'count',
                                                                 'desc': 'Active TCP connections '
                                                                         'warning',
                                                                 'metric_class': 'saturation'},
                               'clickhouse_max_part_count': {'value': 300,
                                                             'unit': 'count',
                                                             'desc': 'Max part count per partition',
                                                             'metric_class': 'capacity'},
                               'clickhouse_disk_usage_percent': {'value': 80,
                                                                 'unit': '%',
                                                                 'desc': 'Used share of the disk '
                                                                         'named "default" on the '
                                                                         'fullest server',
                                                                 'metric_class': 'capacity'},
                               'clickhouse_disk_usage_percent_critical': {'value': 90,
                                                                          'unit': '%',
                                                                          'desc': 'Disk usage '
                                                                                  'critical',
                                                                          'metric_class': 'capacity'},
                               'clickhouse_replication_queue': {'value': 50,
                                                                'unit': 'count',
                                                                'desc': 'Replication queue size',
                                                                'metric_class': 'replication'},
                               'clickhouse_active_connections_critical': {'value': 300,
                                                                          'unit': 'count',
                                                                          'desc': 'Active TCP '
                                                                                  'connections '
                                                                                  'critical',
                                                                          'metric_class': 'saturation'}}},
 'kafka': {'display': 'Apache Kafka (kafka_exporter)',
           'exporter': 'danielqsj/kafka-exporter',
           'default_on': False,
           'rule_pack_file': 'rule-packs/rule-pack-kafka.yaml',
           'presence': ['kafka_brokers'],
           'metric_prefixes': ['kafka_'],
           'exporters': [{'name': 'danielqsj/kafka-exporter',
                          'image': 'danielqsj/kafka-exporter',
                          'tag': 'v1.11.0',
                          'digest': 'sha256:54d4296c5b8ce01232f6762e06cbc3eec25887c0b5c5940ccb9e891ac7fc51d8',
                          'flags': [],
                          'address_flag': '--kafka.server',
                          'server': {'image': 'apache/kafka',
                                     'tag': '4.4.0',
                                     'digest': 'sha256:833b867a9585a141da455dc2b57431c65cbccb27f11c91f694444cca9f777e0f'},
                          'states': ['serving']}],
           'thresholds': {'kafka_consumer_lag': {'value': 1000,
                                                 'unit': 'messages',
                                                 'desc': 'Consumer lag warning',
                                                 'metric_class': 'saturation'},
                          'kafka_under_replicated_partitions': {'value': 0,
                                                                'unit': 'count',
                                                                'desc': 'Under-replicated '
                                                                        'partitions (should be 0). '
                                                                        'Shipped by default '
                                                                        '(#4719). kafka_exporter '
                                                                        'counts len(ISR) < '
                                                                        'len(replicas), so '
                                                                        'replicas a reassignment '
                                                                        'is still adding count too '
                                                                        '(broker JMX does not): a '
                                                                        'reassignment longer than '
                                                                        'for: 5m fires; mute it '
                                                                        'with maintenance',
                                                                'metric_class': 'replication'},
                          'kafka_broker_count': {'value': 3,
                                                 'unit': 'count',
                                                 'desc': 'Minimum broker count warning',
                                                 'metric_class': 'state'},
                          'kafka_consumer_lag_critical': {'value': 10000,
                                                          'unit': 'messages',
                                                          'desc': 'Consumer lag critical',
                                                          'metric_class': 'saturation'},
                          'kafka_under_replicated_partitions_critical': {'value': 1,
                                                                         'unit': 'count',
                                                                         'desc': 'Under-replicated '
                                                                                 'critical',
                                                                         'metric_class': 'replication'}}},
 'rabbitmq': {'display': 'RabbitMQ (built-in rabbitmq_prometheus)',
              'exporter': 'rabbitmq',
              'default_on': False,
              'rule_pack_file': 'rule-packs/rule-pack-rabbitmq.yaml',
              'presence': ['rabbitmq_identity_info'],
              'metric_prefixes': ['rabbitmq_'],
              'exporters': [{'name': 'rabbitmq',
                             'image': 'rabbitmq',
                             'tag': '4.4.1',
                             'digest': 'sha256:081a2fa04e33290157429b45fd6ec58ac4ed4007d7851fdc33d9d18f626699d7',
                             'flags': [],
                             'config': ['prometheus.return_per_object_metrics = true'],
                             'states': ['serving']}],
              'thresholds': {'rabbitmq_queue_messages': {'value': 100000,
                                                         'unit': 'messages',
                                                         'desc': 'Queue depth warning',
                                                         'metric_class': 'saturation'},
                             'rabbitmq_node_mem_percent': {'value': 90,
                                                           'unit': '%',
                                                           'desc': 'Node memory warning: resident '
                                                                   'memory as % of the memory high '
                                                                   'watermark, fullest node '
                                                                   '(#3929: 80 → 90, measured per '
                                                                   'node)',
                                                           'metric_class': 'saturation'},
                             'rabbitmq_connections': {'value': 1000,
                                                      'unit': 'count',
                                                      'desc': 'Connection count warning',
                                                      'metric_class': 'saturation'},
                             'rabbitmq_unacked_messages': {'value': 10000,
                                                           'unit': 'messages',
                                                           'desc': 'Unacknowledged messages '
                                                                   'warning',
                                                           'metric_class': 'saturation'},
                             'rabbitmq_queue_messages_critical': {'value': 500000,
                                                                  'unit': 'messages',
                                                                  'desc': 'Queue depth critical',
                                                                  'metric_class': 'saturation'},
                             'rabbitmq_node_mem_percent_critical': {'value': 95,
                                                                    'unit': '%',
                                                                    'desc': 'Node memory critical',
                                                                    'metric_class': 'saturation'},
                             'rabbitmq_connections_critical': {'value': 1500,
                                                               'unit': 'count',
                                                               'desc': 'Connection count critical',
                                                               'metric_class': 'saturation'},
                             'rabbitmq_unacked_messages_critical': {'value': 50000,
                                                                    'unit': 'messages',
                                                                    'desc': 'Unacknowledged '
                                                                            'messages critical',
                                                                    'metric_class': 'saturation'}}},
 'jvm': {'display': 'JVM (Micrometer / client_java / jmx_exporter)',
         'exporter': 'prometheus/client_java or Micrometer',
         'default_on': False,
         'rule_pack_file': 'rule-packs/rule-pack-jvm.yaml',
         'presence': ['jvm_memory_used_bytes'],
         'metric_prefixes': ['jvm_'],
         'undeclared_notice': False,
         'exporters': [{'name': 'prometheus/client_java',
                        'image': 'eclipse-temurin',
                        'tag': '25.0.5.1_2-jdk',
                        'digest': 'sha256:eb239215d8ac266fa3bee3a79b24274dcfb53ce7e762d24d2147685435b1aaec',
                        'flags': [],
                        'jars': [{'coordinates': 'io.prometheus:prometheus-metrics-instrumentation-jvm:1.10.0',
                                  'sha256': 'd9a4085ee0c59f77d73ae3c7024af28a2cfe5079a07541140a471567edc548ae'},
                                 {'coordinates': 'io.prometheus:prometheus-metrics-core:1.10.0',
                                  'sha256': 'a83cb5935bf71c3c0595929d82a321f0c6fbd7dcfb963d9d6d2ef37407ecc470'},
                                 {'coordinates': 'io.prometheus:prometheus-metrics-model:1.10.0',
                                  'sha256': '7f3aefbe01052f993e4b7fdee2e4c11770c347a48385d7cfd13c36b7c475d34f'},
                                 {'coordinates': 'io.prometheus:prometheus-metrics-config:1.10.0',
                                  'sha256': 'c934d7b26cbd21a03f0a60c94b813272de261673c5a0b6ca053d6bf54f35ee96'},
                                 {'coordinates': 'io.prometheus:prometheus-metrics-exposition-textformats:1.10.0',
                                  'sha256': '3feb08530c19c961d358d0379bb40beb4b1a7bc42d32164188524306ce5ffb70'}],
                        'states': ['serving']},
                       {'name': 'Micrometer',
                        'image': 'eclipse-temurin',
                        'tag': '25.0.5.1_2-jdk',
                        'digest': 'sha256:eb239215d8ac266fa3bee3a79b24274dcfb53ce7e762d24d2147685435b1aaec',
                        'flags': [],
                        'jars': [{'coordinates': 'io.micrometer:micrometer-registry-prometheus:1.17.2',
                                  'sha256': '407d7da0bf04caaabc53203344835b8d0587f6c3c10b4358a7689bb0e584427b'},
                                 {'coordinates': 'io.micrometer:micrometer-core:1.17.2',
                                  'sha256': 'e28ddecbd27477cc7020defd1c2061a3d8b6b2e543d90856186711fe7f346532'},
                                 {'coordinates': 'io.micrometer:micrometer-commons:1.17.2',
                                  'sha256': 'af8c85e879025ce30c381e6810e14c4f52b4150894e36c815860d14763271348'},
                                 {'coordinates': 'io.micrometer:micrometer-observation:1.17.2',
                                  'sha256': 'd3ff53cfa0532dc1af0de349073f9aeb985e01f4b88c1d904350178805859695'},
                                 {'coordinates': 'io.prometheus:prometheus-metrics-core:1.7.0',
                                  'sha256': 'f9e5f1c8a20073347c88941d43e8c64ae6810afe0a61cbfe9c2f4efffe72808b'},
                                 {'coordinates': 'io.prometheus:prometheus-metrics-model:1.7.0',
                                  'sha256': 'e6d94538f8735c4161c36a660298f3a0fa8e4b281ceaf209723aaf9e212d292d'},
                                 {'coordinates': 'io.prometheus:prometheus-metrics-config:1.7.0',
                                  'sha256': 'bc9455f938df76ec4add13fe31903a5bb583c605679a16a779d6a6c2b21218f2'},
                                 {'coordinates': 'io.prometheus:prometheus-metrics-exposition-textformats:1.7.0',
                                  'sha256': '7e49065895a35181c57f2c3c6d07b7b3f9b5754cd6422e0a7bd793f20a29c28a'}],
                        'states': ['serving']}],
         'thresholds': {'jvm_gc_time_percent': {'value': 10,
                                                'unit': '% of time',
                                                'desc': 'GC time warning: % of wall-clock time the '
                                                        'busiest JVM of the tenant (per cluster) '
                                                        'spends in GC pauses, averaged over 5m '
                                                        '(#4116). Per JVM, never summed over JVMs: '
                                                        'ten JVMs at 7.5% each read 7.5',
                                                'metric_class': 'latency'},
                        'jvm_memory': {'value': 80,
                                       'unit': '%',
                                       'desc': 'Heap memory warning: the fullest long-lived heap '
                                               'space as % of its max, fullest JVM (#3976: per '
                                               'pool, allocation pools left out)',
                                       'metric_class': 'saturation'},
                        'jvm_threads': {'value': 500,
                                        'unit': 'count',
                                        'desc': 'Active thread count warning',
                                        'metric_class': 'saturation'},
                        'jvm_gc_time_percent_critical': {'value': 25,
                                                         'unit': '% of time',
                                                         'desc': 'GC time critical: % of '
                                                                 'wall-clock time the busiest JVM '
                                                                 'spends in GC pauses (see '
                                                                 'jvm_gc_time_percent)',
                                                         'metric_class': 'latency'},
                        'jvm_memory_critical': {'value': 95,
                                                'unit': '%',
                                                'desc': 'Heap memory critical',
                                                'metric_class': 'saturation'},
                        'jvm_threads_critical': {'value': 800,
                                                 'unit': 'count',
                                                 'desc': 'Thread count critical',
                                                 'metric_class': 'saturation'}}},
 'nginx': {'display': 'Nginx (nginx-prometheus-exporter)',
           'exporter': 'nginx/nginx-prometheus-exporter',
           'default_on': False,
           'rule_pack_file': 'rule-packs/rule-pack-nginx.yaml',
           'presence': ['nginx_up'],
           'metric_prefixes': ['nginx_'],
           'exporters': [{'name': 'nginx/nginx-prometheus-exporter',
                          'image': 'nginx/nginx-prometheus-exporter',
                          'tag': '1.5.3',
                          'digest': 'sha256:85666e7fde7e253f1c6d978f9a961245df4c9cdb7677e1866d9bb28e8f9ee41d',
                          'flags': [],
                          'server': {'image': 'nginx',
                                     'tag': '1.30.6',
                                     'digest': 'sha256:42c68eab6f7e22611786a9fe1d1c019e275c50185bd54b8f75dc2b9184322703'},
                          'states': ['serving']}],
           'thresholds': {'nginx_connections': {'value': 1000,
                                                'unit': 'count',
                                                'desc': 'Active connections warning',
                                                'metric_class': 'saturation'},
                          'nginx_request_rate': {'value': 5000,
                                                 'unit': 'req/s',
                                                 'desc': 'Request rate warning',
                                                 'metric_class': 'throughput'},
                          'nginx_waiting': {'value': 200,
                                            'unit': 'count',
                                            'desc': 'Waiting connections (backlog) warning',
                                            'metric_class': 'saturation'},
                          'nginx_connections_critical': {'value': 2000,
                                                         'unit': 'count',
                                                         'desc': 'Active connections critical',
                                                         'metric_class': 'saturation'},
                          'nginx_request_rate_critical': {'value': 10000,
                                                          'unit': 'req/s',
                                                          'desc': 'Request rate critical',
                                                          'metric_class': 'throughput'},
                          'nginx_waiting_critical': {'value': 500,
                                                     'unit': 'count',
                                                     'desc': 'Waiting connections critical',
                                                     'metric_class': 'saturation'}}},
 'blackbox': {'display': 'Blackbox (blackbox_exporter)',
              'exporter': 'prometheus/blackbox_exporter',
              'default_on': False,
              'rule_pack_file': 'rule-packs/rule-pack-blackbox.yaml',
              'presence': ['probe_success'],
              'metric_prefixes': ['probe_'],
              'exporters': [{'name': 'prometheus/blackbox_exporter',
                             'image': 'prom/blackbox-exporter',
                             'tag': 'v0.30.0',
                             'digest': 'sha256:a4b19cef2800d1ab47dd77f7feb9cd9295d45419b0354339f45c912358b5286e',
                             'flags': [],
                             'server': {'image': 'nginx',
                                        'tag': '1.30.6',
                                        'digest': 'sha256:42c68eab6f7e22611786a9fe1d1c019e275c50185bd54b8f75dc2b9184322703'},
                             'states': ['serving']}],
              'thresholds': {'blackbox_cert_expiry_days': {'value': 14,
                                                           'unit': 'days',
                                                           'desc': 'Days before the served '
                                                                   'certificate chain expires '
                                                                   '(fires below it)',
                                                           'metric_class': 'capacity'},
                             'blackbox_probe_duration_seconds': {'value': 1,
                                                                 'unit': 'seconds',
                                                                 'desc': 'Average probe duration '
                                                                         'warning',
                                                                 'metric_class': 'latency'},
                             'blackbox_probe_duration_seconds_critical': {'value': 3,
                                                                          'unit': 'seconds',
                                                                          'desc': 'Average probe '
                                                                                  'duration '
                                                                                  'critical',
                                                                          'metric_class': 'latency'}}}}

BUILTIN_DEFAULT_KEYS = frozenset({'blackbox_cert_expiry_days', 'container_cpu', 'container_cpu_throttle', 'container_memory', 'db2_log_usage_percent', 'db2_storage_path_used_percent', 'db2_tablespace_used_percent', 'es_disk_usage_percent', 'es_heap_usage_percent', 'kafka_under_replicated_partitions', 'mongodb_replication_lag', 'mysql_connection_usage_percent', 'mysql_replication_lag', 'oracle_process_usage_percent', 'oracle_tablespace_used_percent', 'pg_connections', 'pg_replication_lag', 'quota_usage_percent', 'rabbitmq_node_mem_percent', 'volume_usage_percent'})

EXPECTED_EXPORTER_KINDS = ('blackbox', 'clickhouse', 'db2', 'elasticsearch', 'jvm', 'kafka', 'mariadb', 'mongodb', 'nginx', 'oracle', 'postgresql', 'rabbitmq', 'redis',)

JOB_KIND_MAP = {
    'mysql': 'mariadb',
    'mariadb': 'mariadb',
    'mysqld': 'mariadb',
    'mysqld_exporter': 'mariadb',
    'mysql_exporter': 'mariadb',
    'postgres': 'postgresql',
    'postgresql': 'postgresql',
    'pg': 'postgresql',
    'postgres_exporter': 'postgresql',
    'redis': 'redis',
    'redis_exporter': 'redis',
    'mongo': 'mongodb',
    'mongodb': 'mongodb',
    'mongodb_exporter': 'mongodb',
    'elasticsearch': 'elasticsearch',
    'elastic': 'elasticsearch',
    'es': 'elasticsearch',
    'oracle': 'oracle',
    'oracledb': 'oracle',
    'oracledb_exporter': 'oracle',
    'db2': 'db2',
    'clickhouse': 'clickhouse',
    'kafka': 'kafka',
    'kafka_exporter': 'kafka',
    'rabbitmq': 'rabbitmq',
    'rabbit': 'rabbitmq',
}

SHIPPED_METRIC_GROUPS = frozenset({
    'blackbox_probe_duration_seconds',
    'clickhouse_active_connections',
    'clickhouse_disk_usage_percent',
    'clickhouse_keeper',
    'container_cpu',
    'container_cpu_throttle',
    'container_memory',
    'container_oom_killed',
    'db2_connections_active',
    'db2_lock_wait_time',
    'elasticsearch_liveness',
    'es_disk_usage_percent',
    'es_heap_usage_percent',
    'es_pending_tasks',
    'es_search_latency_ms',
    'jvm_gc_time_percent',
    'jvm_memory',
    'jvm_threads',
    'kafka_consumer_lag',
    'kafka_under_replicated_partitions',
    'mariadb_liveness',
    'mongodb_connections_current',
    'mongodb_liveness',
    'mongodb_replication_lag',
    'mysql_connection_usage_percent',
    'mysql_galera_ready',
    'mysql_replication_lag',
    'mysql_threads_running',
    'nginx_connections',
    'nginx_liveness',
    'nginx_request_rate',
    'nginx_waiting',
    'oracle_sessions_active',
    'oracle_tablespace_used_percent',
    'pg_connections',
    'pg_replication_lag',
    'pg_xid_age',
    'postgresql_liveness',
    'rabbitmq_connections',
    'rabbitmq_node_mem_percent',
    'rabbitmq_queue_messages',
    'rabbitmq_unacked_messages',
    'redis_cluster_state',
    'redis_connected_clients',
    'redis_liveness',
    'redis_memory_used_bytes',
    'redis_replication_lag',
    'volume_usage_percent',
})

SHIPPED_RULE_GROUPS = frozenset({
    'blackbox-alerts',
    'blackbox-normalization',
    'blackbox-threshold-normalization',
    'blackbox-unset-thresholds',
    'builtin-defaults-alignment',
    'clickhouse-alerts',
    'clickhouse-normalization',
    'clickhouse-threshold-normalization',
    'clickhouse-unset-thresholds',
    'custom-alerts',
    'custom-alerts-info',
    'custom-alerts-normalization',
    'db2-alerts',
    'db2-normalization',
    'db2-threshold-normalization',
    'db2-unset-thresholds',
    'elasticsearch-alerts',
    'elasticsearch-normalization',
    'elasticsearch-threshold-normalization',
    'elasticsearch-unset-thresholds',
    'federation-audit',
    'jvm-alerts',
    'jvm-normalization',
    'jvm-threshold-normalization',
    'jvm-unset-thresholds',
    'kafka-alerts',
    'kafka-normalization',
    'kafka-threshold-normalization',
    'kafka-unset-thresholds',
    'kubernetes-container-alerts',
    'kubernetes-container-normalization',
    'kubernetes-custom-disk-recipe-sentinel',
    'kubernetes-ha-replicas',
    'kubernetes-metric-source-sentinels',
    'kubernetes-node-health',
    'kubernetes-oom-normalization',
    'kubernetes-pod-state-alerts',
    'kubernetes-restart-normalization',
    'kubernetes-state-matching',
    'kubernetes-tenant-scope-alerts',
    'kubernetes-tenant-scope-normalization',
    'kubernetes-threshold-normalization',
    'kubernetes-version-aware-sentinel',
    'kubernetes-workload-alerts',
    'kubernetes-workload-state',
    'mariadb-alerts',
    'mariadb-normalization',
    'mariadb-threshold-normalization',
    'mariadb-unset-thresholds',
    'mongodb-alerts',
    'mongodb-normalization',
    'mongodb-threshold-normalization',
    'mongodb-unset-thresholds',
    'nginx-alerts',
    'nginx-normalization',
    'nginx-threshold-normalization',
    'nginx-unset-thresholds',
    'operational-mode-sentinel',
    'oracle-alerts',
    'oracle-normalization',
    'oracle-threshold-normalization',
    'oracle-unset-thresholds',
    'partition-owner',
    'platform-self-monitoring',
    'postgresql-alerts',
    'postgresql-normalization',
    'postgresql-threshold-normalization',
    'postgresql-unset-thresholds',
    'rabbitmq-alerts',
    'rabbitmq-normalization',
    'rabbitmq-threshold-normalization',
    'rabbitmq-unset-thresholds',
    'redis-alerts',
    'redis-normalization',
    'redis-threshold-normalization',
    'redis-unset-thresholds',
    'tenant-liveness',
})

SHIPS_WITH = (
    'rule-packs/rule-pack-blackbox.yaml',
    'rule-packs/rule-pack-clickhouse.yaml',
    'rule-packs/rule-pack-db2.yaml',
    'rule-packs/rule-pack-elasticsearch.yaml',
    'rule-packs/rule-pack-jvm.yaml',
    'rule-packs/rule-pack-kafka.yaml',
    'rule-packs/rule-pack-kubernetes.yaml',
    'rule-packs/rule-pack-mariadb.yaml',
    'rule-packs/rule-pack-mongodb.yaml',
    'rule-packs/rule-pack-nginx.yaml',
    'rule-packs/rule-pack-oracle.yaml',
    'rule-packs/rule-pack-postgresql.yaml',
    'rule-packs/rule-pack-rabbitmq.yaml',
    'rule-packs/rule-pack-redis.yaml',
)
