---
title: "Several Clusters: Manage Alerts Centrally"
tags: [federation, multi-cluster]
audience: [platform-engineer]
lang: en
---
# Several Clusters: Manage Alerts Centrally

> **Language / 語言：** [中文](./federation-integration.md) | **English (Current)**

You have several Kubernetes clusters, each with its own Prometheus, and want one set of thresholds and routes for all alerts. Each **edge cluster** keeps scraping its own metrics and sends them to one **central cluster**. threshold-exporter, the alerting rules and Alertmanager run only on central.

```mermaid
graph LR
    subgraph Edge["Edge cluster ×N"]
        DB["Database exporters"] --> EP["Prometheus"]
    end
    subgraph Central["Central cluster"]
        TE["threshold-exporter"] --> CP["Prometheus<br/>rule packs"]
        CP --> AM["Alertmanager"]
    end
    EP -->|"series with tenant"| CP
    CP -->|"tenant list"| EP
```

With a single cluster, see [Connect Your Own Prometheus](byo-prometheus-integration.en.md). To let **tenants pull their own metrics out**, see [Tenants: Read Back Your Own Metrics and Logs](tenant-federation.en.md): a different feature, in the opposite direction.

## Pick an approach

Both send every alert from central. They differ in where the recording rules run (the rules that turn raw metrics into the values the alerts use):

| | Central evaluation (recommended) | Edge evaluation |
|---|---|---|
| Where recording rules run | On central; only the Kubernetes pack's run on the edges | All on the edges |
| Where you deploy rules | Central, plus one file per edge | Central and every edge, updated in order |
| Fits | Most cases | The central Prometheus cannot keep up, or custom alerts read `kube_*` |

Start with central evaluation; you can [move to edge evaluation](#moving-from-central-to-edge-evaluation) later. [ADR-401](../adr/401-multi-cluster-deployment.en.md) has the architectural trade-offs.

## Step 1: Set up each edge cluster

An edge does not need threshold-exporter. On each edge Prometheus:

**1. Name the cluster.** One name per cluster, never repeated, the same value in both labels:

```yaml
global:
  external_labels:
    cluster: "edge-asia-1"
    da_cluster: "edge-asia-1"   # the rules compute per cluster with this label
```

⛔ Do not put `tenant` here: it makes platform alerts look like one tenant's.

**2. Scrape the tenants' exporters.** Follow [step 1 of Connect Your Own Prometheus](byo-prometheus-integration.en.md#step-1-scrape-the-tenants-exporters).

**3. Scrape the Kubernetes metrics.** Only needed for alerts on CPU, memory, Pod state and the like. Follow [the same page](byo-prometheus-integration.en.md#kubernetes-metrics).

## Step 2: Set up the central cluster

Follow [Connect Your Own Prometheus](byo-prometheus-integration.en.md): name the cluster, step 2 (scrape threshold-exporter) and step 3 (load the rule packs). Every tenant's settings go in central's `conf.d`, whatever cluster it runs in.

Do not mount the `kubernetes` pack yet; [step 4](#step-4-split-the-kubernetes-pack-onto-the-edges) covers it.

## Step 3: Send the data to central

Pick one way. With a few edges that central can reach, use federation. With many edges, an unreliable network, or edges that can only connect outwards, use remote write.

⛔ Neither Prometheus' `/federate` nor its remote-write receiver authenticates callers by default. Across the internet, add TLS and authentication, or use a VPN.

### Option 1: Central pulls (federation)

Add one job per edge to the central Prometheus:

```yaml
scrape_configs:
  - job_name: "federation-edge-asia-1"
    honor_labels: true                 # keep the tenant and da_cluster the edge sends
    metrics_path: "/federate"
    params:
      "match[]":
        # series with a tenant; the six excluded names may only come from central itself
        - '{tenant!="", __name__!~"da_partition_owner|da_tenant_namespace|tenant:exporter_namespace:info|tenant_metadata_info|user_state_filter|user_threshold"}'
        # container and disk series of the tenant namespaces: only custom alerts read them, drop this if unused
        - '{__name__=~"(container|kubelet)_.+", namespace=~"shop|payments|db-a"}'   # ← your tenant namespaces
    static_configs:
      - targets: ["prometheus-edge-asia-1.example.com:9090"]
    scrape_interval: 30s
    scrape_timeout: 25s
```

With kube-prometheus-stack, put this job in `prometheus.prometheusSpec.additionalScrapeConfigs`.

**Data arrives late.** A new value is up to one `scrape_interval` late. A series that **disappears** at the edge takes longer: central still sees it for up to about 5 more minutes, so an alert that resolves when it goes away resolves about 5 minutes late, and a "no data" alert fires that much later. Use remote write if you need either sooner.

⛔ Do not turn on `track_timestamps_staleness` to shorten those 5 minutes. With it on, a single failed scrape resolves that edge's firing alerts (except those with `keep_firing_for`), and they start counting again once it recovers. Prometheus before 2.48 does not know the setting either, and refuses to load the whole configuration file.

**Set an alert for failed scrapes.** When central cannot reach an edge, that cluster's data is gone after about 5 minutes. Load this rule in central:

```yaml
groups:
  - name: federation-scrape
    rules:
      - alert: FederationEdgeUnreachable
        expr: up{job=~"federation-edge-.+"} == 0
        for: 2m
        labels:
          severity: critical
          alert_source: platform
        annotations:
          summary: "Central cannot scrape {{ $labels.job }} ({{ $labels.instance }}); do not trust that cluster's alerts"
```

### Option 2: Edges push (remote write)

Start the central Prometheus with `--web.enable-remote-write-receiver`, and add this on each edge:

```yaml
remote_write:
  - url: "https://central-prometheus.example.com/api/v1/write"
    write_relabel_configs:
      # sends the same series as option 1
      - source_labels: [tenant, __name__, namespace]
        regex: ".+;.*;.*|;(container|kubelet)_.+;(shop|payments|db-a)"   # ← your tenant namespaces
        action: keep
      - source_labels: [__name__]
        regex: "da_partition_owner|da_tenant_namespace|tenant:exporter_namespace:info|tenant_metadata_info|user_state_filter|user_threshold"
        action: drop
    tls_config:
      cert_file: /etc/certs/client.crt
      key_file: /etc/certs/client.key
```

Neither option sends kube-state-metrics' `kube_*` series: there are too many. A custom alert that reads `kube_*` therefore never fires under central evaluation.

## Step 4: Split the Kubernetes pack onto the edges

The Kubernetes alerts read `kube_*`, which does not reach central, so their recording rules have to run on the edges. ⛔ With the whole pack mounted on central, the CPU, memory and restart alerts never fire, and every tenant gets a `PodStateMetricsMissing`.

**1. Split it in two.** Put only this pack in the directory:

```bash
mkdir k8s-pack && cp rule-packs/rule-pack-kubernetes.yaml k8s-pack/
da-tools rule-pack-split --rule-packs-dir k8s-pack/ --output-dir k8s-split/
```

**2. Load it.** Create a ConfigMap of the same name on every edge and on central, then mount it in Prometheus ([how](byo-prometheus-integration.en.md#step-3-load-the-rule-packs)). Name the key `.yml`: the `rule_files` on that page reads only that extension:

```bash
# on each edge cluster
kubectl create configmap prometheus-rules-kubernetes -n monitoring --dry-run=client -o yaml \
  --from-file=kubernetes.yml=k8s-split/edge-rules/rule-pack-kubernetes.yaml | kubectl apply -f -
# on the central cluster
kubectl create configmap prometheus-rules-kubernetes -n monitoring --dry-run=client -o yaml \
  --from-file=kubernetes.yml=k8s-split/central-rules/rule-pack-kubernetes.yaml | kubectl apply -f -
```

**3. Tell the edges which tenants exist.** These rules only cover the tenants declared in `conf.d`. That list is on central, so each edge pulls it from there:

```yaml
scrape_configs:
  - job_name: "federation-central-inputs"
    honor_labels: true
    metrics_path: "/federate"
    params:
      "match[]":
        - '{__name__=~"da_tenant_namespace|tenant_metadata_info"}'
    static_configs:
      - targets: ["prometheus-central.example.com:9090"]
    scrape_interval: 30s
    scrape_timeout: 25s
```

Without this job, no Kubernetes alert fires for that cluster; central's `KubernetesTenantScopeMissing` names the cluster.

After `namespace_tenants:` gives a namespace to another tenant, the edge's Prometheus keeps the old mapping for about 5 minutes before it switches; nothing needs doing. What happens at the switch depends on your choice in step 3:

- **Federation**: central also keeps the old results for about 5 minutes, so the former tenant keeps getting that namespace's Kubernetes alerts until about 10 minutes after the change, overlapping with the new one.
- **Remote write**: no overlap. For alerts caused by that namespace, the former tenant's stop at once and the new tenant's wait out their `for:` again (2 minutes for CPU and memory); neither gets them in between, so make the change while there is no incident. CPU and memory alerts are grouped by tenant, cluster and pod version: within one group, the former tenant's keep firing if another of its namespaces is over the threshold, and the new tenant's do not wait again if they were firing already.

## Verify

Run these in order, moving on once a step passes:

```bash
# each edge: cluster name, tenant label, /federate
da-tools federation-check edge --prometheus http://edge-asia:9090

# central: edge data arrives, recording rules have results, alerting rules are loaded
da-tools federation-check central --prometheus http://central:9090

# everything, plus: each edge loaded the split rules and pulled the tenant list
da-tools federation-check e2e --prometheus http://central:9090 \
  --edge-urls http://edge-asia:9090,http://edge-europe:9090 \
  --edge-rules k8s-split/edge-rules/
```

⛔ Exit code 0 is not enough: a `warn` does not fail it, so read every item. It also does not check that each edge's data reaches central; one edge is enough to pass. Query central for that:

```promql
count by(da_cluster) ({tenant!="", da_cluster!=""})
```

Every edge's name has to appear; a missing one is not arriving. Finally, look at one tenant:

```bash
da-tools diagnose <tenant> --prometheus http://central:9090
```

### Get an alert when an edge goes silent

⛔ When a whole edge stops or cannot send its data, that cluster's firing alerts resolve by themselves after about 5 minutes, which looks like a recovery. To be told, list every cluster in the root `_defaults.yaml` of `conf.d`, using each one's `da_cluster`, and load the platform pack (`rule-pack-platform.yaml`) on central:

```yaml
clusters: [edge-asia-1, edge-europe-1]
```

- **`ExpectedClusterAbsent` (critical)**: no tenant exporter data from a listed cluster reaches central. It fires 5–10 minutes after the edge goes silent, until the cluster is back or is taken off the list.
- **`ClusterUndeclared` (warning)**: tenant exporter data arrives from a cluster that is not on the list; a cluster that sends only other metrics does not count. Without `clusters:`, neither alert fires.

With federation, also load `FederationEdgeUnreachable` from [Option 1](#option-1-central-pulls-federation): it fires about 2 minutes after central stops reaching an edge, which is faster, but it does not notice an edge that answers and has no tenant exporter data. With remote write that rule never fires; rely on the list above.

When you list clusters:

- Do not list a cluster that has no tenant exporter, or the alert fires forever.
- If central itself also scrapes tenant exporters, that job needs central's own `da_cluster` label before central can be listed.
- It does not fire when the exporters are still scrape targets but all down (`up` is 0); that is covered by what the tenants declare.

The list covers whole clusters only. To be told when one cluster lacks one kind of exporter, the tenant declares `kind@cluster`:

```yaml
tenants:
  shop:
    _expected_exporters: [mariadb@edge-asia-1]
```

`TenantExporterAbsent` then fires and carries the cluster name. With plain `mariadb` it does not fire while the tenant still has an exporter of that kind in another cluster. Nor does it fire when central itself scrapes an exporter of that kind for the tenant in a job without `da_cluster`. See [Declaring exporters](../design/tenant-reserved-keys.en.md#declaring-exporters).

## Edge evaluation

The recording rules of every pack run on the edges; central keeps the threshold comparison and the alerts. Central's rules still read some raw series (whether an exporter is alive, for example), so this does not reduce what you send to central.

### Splitting

```bash
# with custom alerts: compile them into the same directory first
da-tools compile-custom-alerts --config-dir conf.d/ --out rule-packs/rule-pack-custom-alerts.yaml

da-tools rule-pack-split --rule-packs-dir rule-packs/ --output-dir split-output/
```

- `edge-rules/`: deploy to every edge.
- `central-rules/`: deploy to central, in place of the original packs.
- `validation-report.json`: the split and its checks. The exit code is 1 when central needs a result no edge computes.

The platform pack (`rule-pack-platform.yaml`) is not split; keep it on central as it is. For PrometheusRule output and other options, see the [CLI reference](../cli-reference.en.md#rule-pack-split).

### Series the edges pull from central

Some recording rules need data that exists only on central. For each pack an edge loads, add its series to the `federation-central-inputs` job of step 4:

| Pack | Series | Without it |
|---|---|---|
| kubernetes | `da_tenant_namespace`, `tenant_metadata_info` | No Kubernetes alert fires for that cluster; without only the first, `namespace_tenants:` has no effect there |
| custom alerts | `user_threshold`, `user_state_filter` | Custom alerts do not fire; without only `user_state_filter`, tenants in maintenance still get them. `absence` is unaffected |
| oracle, db2 | `da_partition_owner` | Tablespaces handed to another tenant still count against the owner. No effect if nobody uses `_partition_owners` |

If you use all of them:

```yaml
      "match[]":
        - '{__name__=~"da_partition_owner|da_tenant_namespace|tenant:exporter_namespace:info|tenant_metadata_info|user_state_filter|user_threshold"}'
```

- `rule-pack-split` prints what your packs need on the lines starting with `NOTE`.
- Pull whole series; do not narrow them with `tenant=~`. `federation-check e2e` compares the tenants on both sides and fails if any are missing.
- A short restart of central's threshold-exporter has no effect. After 5 minutes down, every edge's tenant list empties and central fires `ThresholdExporterAbsent`.

### Custom alerts with `absence`

`absence` asks whether a tenant has data in any cluster. Only central sees them all, so central decides; an edge only reports whether it has any.

- ⛔ Whenever you recompile the custom alerts, **update every edge first, then central**. If central goes first, every tenant gets a false alert.
- A `WARN` about `absence` while splitting means an older da-tools compiled the rules: recompile them first.
- When an edge is cut off from central for more than about 5 minutes, tenants that run only in that cluster get the alert, however long `window` is.

### Moving from central to edge evaluation

Prepare the edges one at a time, then switch central in one go. While central still computes the results itself, receiving the edges' results of the same name would fire each alert twice, so block them first.

Finish [step 4](#step-4-split-the-kubernetes-pack-onto-the-edges) beforehand, and switch at a time with no incident and nobody changing `_partition_owners`.

1. **Block the edges' results.** List the names the edges will compute (except Kubernetes', which are already in use):

    ```bash
    ls split-output/edge-rules/*.yaml | grep -v kubernetes | xargs grep -h 'record:' \
      | awk '{print $NF}' | sort -u | paste -sd'|' -
    ```

    Add the output to the names step 3 excludes: with federation, the `__name__!~` of central's first `match[]`; with remote write, the `regex` of the `action: drop` on every edge.
2. **Update the edges one by one.** Load `edge-rules/` and pull the series in the table above. Central's original rules still decide the alerts.
3. **Check every edge.** `edge_rules_loaded` and `edge_central_inputs` have to be pass for each one:

    ```bash
    da-tools federation-check e2e --prometheus http://central:9090 \
      --edge-urls http://edge-asia:9090,http://edge-europe:9090 \
      --edge-rules split-output/edge-rules/
    ```

4. **Switch central.**
    - Federation: in one change, replace the packs with `central-rules/` and set `match[]` back to step 3's.
    - Remote write: remove the names you added in item 1 from each edge, confirm everything arrives (below), then replace central's packs. An alert may fire twice in between. Do not reverse the order: a cluster whose results are still blocked would have no alerts.

To confirm arrival with remote write, run the first query on central. The number for each `cluster` has to equal what the second query returns on that edge.

```promql
count by(cluster) (count by(cluster, tenant, __name__) ({__name__=~".+:.+", __name__!~"tenant:container_loop(_unmuted)?:by_container", tenant!="", cluster!=""}))
```

```promql
count(count by(tenant, __name__) ({__name__=~".+:.+", tenant!=""}))
```

At the switch, firing alerts resolve and wait out their `for:` again before firing (how long: the [alert reference](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/rule-packs/ALERT-REFERENCE.en.md)). To go back, restore central's packs and item 1's exclusion **together**.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `federation-check edge` fails | Unreachable, no `da_cluster`, `tenant` in `external_labels`, or no `metric_relabel_configs` on the job that scrapes the tenants' exporters |
| `edge` warns on `edge_tenant_label` | The tenants' exporters are not scraped; see step 1 |
| `federation-check central` fails | `match[]` or `write_relabel_configs` drops the data, or threshold-exporter is not scraped |
| `edge_rules_loaded` fails | The rule files are not loaded. Check first that the extension matches `rule_files` |
| Every tenant gets `PodStateMetricsMissing` | Central has the whole Kubernetes pack; see step 4 |
| `KubernetesTenantScopeMissing` fires | That cluster does not pull the tenant list from central, or did not load the `edge-rules/` file; see step 4 |
| `KubernetesTenantScopeStale` fires | That cluster's namespace mapping differs from the conf.d, mostly because it does not pull `da_tenant_namespace` from central; see step 4 |
| `ExpectedClusterAbsent` fires, or all alerts of one cluster resolve but the problem is still there | That edge may have stopped or cannot send its data; see [Get an alert when an edge goes silent](#get-an-alert-when-an-edge-goes-silent) |
| The same alert fires twice | Central and an edge compute the same pack |
| Every check passes but no alert arrives | The tenant is silenced or in maintenance, or its route is wrong: `da-tools diagnose <tenant>` |
| The central Prometheus' memory keeps growing | Series grow with the number of clusters. Watch `prometheus_tsdb_head_series`, and check that only series with `tenant` are sent |
