package fedpolicy

// Version reconciliation (ADR-102 §3, #716) — the read-only "are my
// version-aware thresholds actually in effect?" probe behind
// GET /api/v1/tenants/{id}/versions.
//
// A version threshold (`container_cpu{version="v2"}: "60"`) only bites when
// the tenant's pods carry `app.kubernetes.io/version` AND kube-state-metrics
// exports that pod label (`--metric-labels-allowlist`). A pod without the
// label falls back to the `default` threshold; with no allowlist at all the
// container CPU / memory alerts do not fire for anyone. The platform sees the
// allowlist case through the VersionAwareThresholdInert sentinel; a tenant
// sees nothing. This probe answers it per tenant, plus the two
// reconciliation sets of the v2.9.0 plan: versions with a threshold but no
// running pod (orphaned), and running versions with no threshold of their
// own (missing).
//
// Every input is read from what the alert itself reads, not re-derived:
//
//   - declared: the `version` label of the tenant's `user_threshold` series —
//     the rows threshold-exporter actually serves and the rule joins. A key
//     written in conf.d that the exporter refuses (no `version` dimension in
//     the registry, a rejected value) is not in effect, and
//     /tenants/{id}/effective's not_served already says why; re-parsing
//     dimensional keys here would be a second copy of the exporter's parser.
//   - observed: the `version` label of the rule pack's own
//     `tenant_version:<…>:vlabeled` recordings — the exact series the
//     version-aware alert compares, with an unlabelled pod normalised to
//     `default` by the pack. Matched by the `:vlabeled` name pattern, so a
//     metric the registry opens to `version` later is covered without a code
//     change.
//   - why observed is empty: the pack's `tenant:kube_pod_info:count` (pods
//     running at all) and `tenant:kube_pod_labels:count` (kube-state-metrics
//     sends pod labels at all) — the same two recordings the platform
//     sentinel reads.
//
// The recording-rule names are pinned against rule-packs/ by
// TestVersionProbeRecordingsExist, so a rename there turns that test red
// instead of turning this probe silently into "no pods".
//
// Query discipline (as discovery.go): the tenant matcher is force-built
// server-side with an escaped value, so the result only ever holds the path
// tenant's series; each call is an INSTANT query (current state, a handful of
// series), bounded by a context timeout and an io.LimitReader cap, and every
// returned set is capped at MaxVersionValues.

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"sort"
	"strings"

	"github.com/vencil/tenant-api/internal/platform"
)

// The rule-pack recordings the probe reads (rule-pack-kubernetes.yaml).
const (
	// RecordPodInfoCount is count by(tenant, da_cluster)(kube_pod_info).
	RecordPodInfoCount = "tenant:kube_pod_info:count"
	// RecordPodLabelsCount is count by(tenant, da_cluster)(kube_pod_labels).
	RecordPodLabelsCount = "tenant:kube_pod_labels:count"
	// VlabeledNamePattern matches every per-version app-metric recording the
	// version-aware alerts compare (tenant_version:<metric>:vlabeled).
	VlabeledNamePattern = "tenant_version:.+:vlabeled"
	// defaultVersion is the pack's fallback value for an unlabelled pod; it
	// is never a version of its own (tenant-api refuses it as a key label).
	defaultVersion = "default"
)

// MaxVersionValues caps every set the probe returns. Versions are a handful
// per tenant; a backend answering thousands is a misconfiguration, and the
// response says so through Truncated rather than growing unbounded.
const MaxVersionValues = 100

// VersionData is the closed set of answers to "can observed be judged".
type VersionData string

const (
	// VersionDataPresent: at least one pod carries a version label;
	// orphaned / missing are meaningful.
	VersionDataPresent VersionData = "present"
	// VersionDataNoPods: no pod series for the tenant at all.
	VersionDataNoPods VersionData = "no_pods"
	// VersionDataPodLabelsAbsent: pods run, but kube-state-metrics sends no
	// kube_pod_labels for them (its --metric-labels-allowlist is off).
	VersionDataPodLabelsAbsent VersionData = "pod_labels_absent"
	// VersionDataPodsUnversioned: pod labels arrive, but no pod carries
	// app.kubernetes.io/version (or the allowlist leaves that label out).
	VersionDataPodsUnversioned VersionData = "pods_unversioned"
	// VersionDataPrometheusUnavailable: a query failed; nothing is known.
	VersionDataPrometheusUnavailable VersionData = "prometheus_unavailable"
)

// VersionReport is the probe's answer for one tenant.
type VersionReport struct {
	Metrics     []string
	Declared    []string
	Observed    []string
	Orphaned    []string
	Missing     []string
	VersionData VersionData
	Truncated   bool
}

// VersionProber runs the reconciliation queries. A nil *VersionProber means
// no Prometheus backend is configured.
type VersionProber struct {
	baseURL string
	http    *http.Client
}

// NewVersionProber builds a prober querying prometheusURL; an empty URL
// returns nil (disabled), like NewMetricDiscoverer.
func NewVersionProber(prometheusURL string) *VersionProber {
	if strings.TrimSpace(prometheusURL) == "" {
		return nil
	}
	return &VersionProber{
		baseURL: strings.TrimRight(prometheusURL, "/"),
		http:    platform.NewHTTPClient(defaultQueryTimeout),
	}
}

// Probe answers the reconciliation for tenant. It returns an error only for
// a backend failure; the caller degrades that to
// VersionDataPrometheusUnavailable instead of failing the request.
//
// A nil prober (no backend configured) answers that error rather than
// panicking, so the nil-means-disabled contract holds for every caller, not
// only for the one that checks first.
func (p *VersionProber) Probe(ctx context.Context, tenant string) (VersionReport, error) {
	rep := VersionReport{
		Metrics: []string{}, Declared: []string{}, Observed: []string{},
		Orphaned: []string{}, Missing: []string{},
	}
	if p == nil {
		rep.VersionData = VersionDataPrometheusUnavailable
		return rep, errors.New("version prober is not configured")
	}
	sel := tenantLabel + `="` + escapeSelectorValue(tenant) + `"`

	thresholds, err := p.instant(ctx, `group by(component, metric, version) (user_threshold{`+sel+`, version!=""})`)
	if err != nil {
		return rep, err
	}
	metrics := map[string]bool{}
	declared := map[string]bool{}
	for _, s := range thresholds {
		if s["component"] != "" && s["metric"] != "" {
			// The exporter splits a threshold key at its first "_" into
			// component and metric; joining them back names the key.
			metrics[s["component"]+"_"+s["metric"]] = true
		}
		declared[s["version"]] = true
	}

	observedRows, err := p.instant(ctx, `group by(version) ({__name__=~"`+VlabeledNamePattern+`", `+sel+`, version!="`+defaultVersion+`"})`)
	if err != nil {
		return rep, err
	}
	observed := map[string]bool{}
	for _, s := range observedRows {
		if v := s["version"]; v != "" {
			observed[v] = true
		}
	}

	switch {
	case len(observed) > 0:
		rep.VersionData = VersionDataPresent
	default:
		pods, err := p.instant(ctx, `group(`+RecordPodInfoCount+`{`+sel+`})`)
		if err != nil {
			return rep, err
		}
		if len(pods) == 0 {
			rep.VersionData = VersionDataNoPods
			break
		}
		labels, err := p.instant(ctx, `group(`+RecordPodLabelsCount+`{`+sel+`})`)
		if err != nil {
			return rep, err
		}
		if len(labels) == 0 {
			rep.VersionData = VersionDataPodLabelsAbsent
		} else {
			rep.VersionData = VersionDataPodsUnversioned
		}
	}

	var t bool
	rep.Metrics, t = capSorted(metrics)
	rep.Truncated = rep.Truncated || t
	rep.Declared, t = capSorted(declared)
	rep.Truncated = rep.Truncated || t
	rep.Observed, t = capSorted(observed)
	rep.Truncated = rep.Truncated || t
	if rep.VersionData == VersionDataPresent {
		// Only with version data present is "declared but not running" an
		// orphan; otherwise every declared version would read as one.
		rep.Orphaned, _ = capSorted(minus(declared, observed))
		// A tenant with no version threshold at all compares every version
		// against its default on purpose: nothing is missing then.
		if len(declared) > 0 {
			rep.Missing, _ = capSorted(minus(observed, declared))
		}
	}
	return rep, nil
}

func minus(a, b map[string]bool) map[string]bool {
	out := map[string]bool{}
	for k := range a {
		if !b[k] {
			out[k] = true
		}
	}
	return out
}

// capSorted returns the sorted keys, at most MaxVersionValues of them, and
// whether any were dropped.
func capSorted(set map[string]bool) ([]string, bool) {
	out := make([]string, 0, len(set))
	for k := range set {
		out = append(out, k)
	}
	sort.Strings(out)
	if len(out) > MaxVersionValues {
		return out[:MaxVersionValues], true
	}
	return out, false
}

// instant runs one PromQL instant query and returns each result series'
// label set. Only vector results are accepted.
func (p *VersionProber) instant(ctx context.Context, query string) ([]map[string]string, error) {
	u, err := url.Parse(p.baseURL + "/api/v1/query")
	if err != nil {
		return nil, fmt.Errorf("bad prometheus URL: %w", err)
	}
	u.RawQuery = url.Values{"query": {query}}.Encode()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, u.String(), nil)
	if err != nil {
		return nil, err
	}
	resp, err := p.http.Do(req)
	if err != nil {
		return nil, err
	}
	defer func() { _ = resp.Body.Close() }()
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("prometheus /api/v1/query: HTTP %d", resp.StatusCode)
	}
	body, err := io.ReadAll(io.LimitReader(resp.Body, maxResponseBytes))
	if err != nil {
		return nil, err
	}
	if len(body) >= maxResponseBytes {
		return nil, fmt.Errorf("prometheus query response exceeded the %d-byte cap", maxResponseBytes)
	}
	var qr struct {
		Status string `json:"status"`
		Data   struct {
			ResultType string `json:"resultType"`
			Result     []struct {
				Metric map[string]string `json:"metric"`
			} `json:"result"`
		} `json:"data"`
	}
	if err := json.Unmarshal(body, &qr); err != nil {
		return nil, fmt.Errorf("parse query response: %w", err)
	}
	if qr.Status != "success" {
		return nil, fmt.Errorf("prometheus query returned status %q", qr.Status)
	}
	if qr.Data.ResultType != "vector" {
		return nil, fmt.Errorf("prometheus query returned %q, want vector", qr.Data.ResultType)
	}
	out := make([]map[string]string, 0, len(qr.Data.Result))
	for _, r := range qr.Data.Result {
		out = append(out, r.Metric)
	}
	return out, nil
}
