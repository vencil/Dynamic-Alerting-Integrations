package handler

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"sync"
	"testing"

	"github.com/vencil/tenant-api/internal/federation/fedpolicy"
	"github.com/vencil/tenant-api/internal/testutil"
)

// fakeVersionProm answers the prober's instant queries by which recording
// (or user_threshold) the query names, and records every query so tenant
// isolation can be asserted.
type fakeVersionProm struct {
	thresholds []map[string]string // user_threshold rows
	vlabeled   []map[string]string // tenant_version:*:vlabeled rows
	podInfo    bool
	podLabels  bool
	fail       bool

	mu      sync.Mutex
	queries []string
}

func (f *fakeVersionProm) serve(t *testing.T) *httptest.Server {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query().Get("query")
		f.mu.Lock()
		f.queries = append(f.queries, q)
		f.mu.Unlock()
		if f.fail {
			http.Error(w, "boom", http.StatusInternalServerError)
			return
		}
		var rows []map[string]string
		switch {
		case strings.Contains(q, "user_threshold"):
			rows = f.thresholds
		case strings.Contains(q, ":vlabeled"):
			rows = f.vlabeled
		case strings.Contains(q, fedpolicy.RecordPodInfoCount):
			if f.podInfo {
				rows = []map[string]string{{}}
			}
		case strings.Contains(q, fedpolicy.RecordPodLabelsCount):
			if f.podLabels {
				rows = []map[string]string{{}}
			}
		default:
			t.Errorf("unexpected query %q", q)
		}
		result := make([]map[string]any, 0, len(rows))
		for _, m := range rows {
			result = append(result, map[string]any{"metric": m, "value": []any{0, "1"}})
		}
		_ = json.NewEncoder(w).Encode(map[string]any{
			"status": "success",
			"data":   map[string]any{"resultType": "vector", "result": result},
		})
	}))
	t.Cleanup(srv.Close)
	return srv
}

func getVersions(t *testing.T, d *Deps, tenant string) (int, TenantVersionsResponse, string) {
	t.Helper()
	req := testutil.ChiRequest("GET", "/api/v1/tenants/"+tenant+"/versions", "id", tenant, nil)
	w := httptest.NewRecorder()
	WithQuery(NoQuery, TenantVersions(d)).ServeHTTP(w, req)
	var resp TenantVersionsResponse
	if w.Code == http.StatusOK {
		if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
			t.Fatalf("unmarshal: %v; body: %s", err, w.Body.String())
		}
	}
	return w.Code, resp, w.Body.String()
}

func cpuThreshold(version string) map[string]string {
	return map[string]string{"component": "container", "metric": "cpu", "version": version}
}

func TestTenantVersions_DisabledReturns503(t *testing.T) {
	t.Parallel()
	code, _, body := getVersions(t, &Deps{}, "db-a")
	if code != http.StatusServiceUnavailable {
		t.Fatalf("status = %d, want 503 with no Prometheus configured; body: %s", code, body)
	}
}

// Prometheus down: a 200 with an explicit reason, never a 502, and every
// list empty (not judged).
func TestTenantVersions_PrometheusDownDegrades(t *testing.T) {
	t.Parallel()
	f := &fakeVersionProm{fail: true}
	srv := f.serve(t)
	code, resp, body := getVersions(t, &Deps{VersionProber: fedpolicy.NewVersionProber(srv.URL)}, "db-a")
	if code != http.StatusOK {
		t.Fatalf("status = %d, want 200 (degraded, not 502); body: %s", code, body)
	}
	if resp.VersionData != "prometheus_unavailable" {
		t.Errorf("version_data = %q, want prometheus_unavailable", resp.VersionData)
	}
	for name, l := range map[string][]string{"metrics": resp.Metrics, "declared": resp.Declared, "observed": resp.Observed, "orphaned": resp.Orphaned, "missing": resp.Missing} {
		if l == nil || len(l) != 0 {
			t.Errorf("%s = %#v, want [] (non-null) when Prometheus is unavailable", name, l)
		}
	}
	// A backend that cannot even be connected to is the same answer.
	srv.Close()
	code, resp, _ = getVersions(t, &Deps{VersionProber: fedpolicy.NewVersionProber(srv.URL)}, "db-a")
	if code != http.StatusOK || resp.VersionData != "prometheus_unavailable" {
		t.Errorf("unreachable backend: status %d version_data %q, want 200 prometheus_unavailable", code, resp.VersionData)
	}
}

// Zero data: a declared threshold, but nothing about pods — no_pods, and
// the declared version is NOT reported as an orphan (that needs data).
func TestTenantVersions_ZeroDataIsNoPodsNotOrphan(t *testing.T) {
	t.Parallel()
	f := &fakeVersionProm{thresholds: []map[string]string{cpuThreshold("v2")}}
	srv := f.serve(t)
	_, resp, _ := getVersions(t, &Deps{VersionProber: fedpolicy.NewVersionProber(srv.URL)}, "db-a")
	if resp.VersionData != "no_pods" {
		t.Errorf("version_data = %q, want no_pods", resp.VersionData)
	}
	if !reflect.DeepEqual(resp.Declared, []string{"v2"}) || len(resp.Orphaned) != 0 {
		t.Errorf("declared = %v orphaned = %v, want [v2] and [] (not judged without data)", resp.Declared, resp.Orphaned)
	}
}

// Pods run but carry no version: tell "KSM sends no pod labels" apart
// from "pods have no version label".
func TestTenantVersions_NoVersionDataReasons(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		podLabels bool
		want      string
	}{
		{false, "pod_labels_absent"},
		{true, "pods_unversioned"},
	} {
		f := &fakeVersionProm{thresholds: []map[string]string{cpuThreshold("v2")}, podInfo: true, podLabels: tc.podLabels}
		srv := f.serve(t)
		_, resp, _ := getVersions(t, &Deps{VersionProber: fedpolicy.NewVersionProber(srv.URL)}, "db-a")
		if resp.VersionData != tc.want {
			t.Errorf("podLabels=%v: version_data = %q, want %q", tc.podLabels, resp.VersionData, tc.want)
		}
		if len(resp.Orphaned) != 0 || len(resp.Missing) != 0 {
			t.Errorf("podLabels=%v: orphaned %v missing %v, want both [] (not judged)", tc.podLabels, resp.Orphaned, resp.Missing)
		}
	}
}

// Data present: the reconciliation sets, sorted, and the threshold keys.
func TestTenantVersions_PresentReconciles(t *testing.T) {
	t.Parallel()
	f := &fakeVersionProm{
		thresholds: []map[string]string{
			cpuThreshold("v2"), cpuThreshold("v3"),
			{"component": "container", "metric": "memory", "version": "v2"},
		},
		vlabeled: []map[string]string{{"version": "v2"}, {"version": "v1"}},
	}
	srv := f.serve(t)
	code, resp, body := getVersions(t, &Deps{VersionProber: fedpolicy.NewVersionProber(srv.URL)}, "db-a")
	if code != http.StatusOK {
		t.Fatalf("status = %d; body: %s", code, body)
	}
	want := TenantVersionsResponse{
		Metrics:     []string{"container_cpu", "container_memory"},
		Declared:    []string{"v2", "v3"},
		Observed:    []string{"v1", "v2"},
		Orphaned:    []string{"v3"},
		Missing:     []string{"v1"},
		VersionData: "present",
	}
	if !reflect.DeepEqual(resp, want) {
		t.Errorf("response = %+v\nwant       %+v", resp, want)
	}
	// Present short-circuits: the pod-count recordings are not queried.
	for _, q := range f.queries {
		if strings.Contains(q, fedpolicy.RecordPodInfoCount) {
			t.Errorf("queried %q although version data was present", q)
		}
	}
}

// No version dimension in use: pods run versions, but the tenant declares no
// version threshold — nothing is missing (every version uses the default on
// purpose) and nothing is orphaned.
func TestTenantVersions_NoVersionThresholds(t *testing.T) {
	t.Parallel()
	f := &fakeVersionProm{vlabeled: []map[string]string{{"version": "v1"}}}
	srv := f.serve(t)
	_, resp, _ := getVersions(t, &Deps{VersionProber: fedpolicy.NewVersionProber(srv.URL)}, "db-a")
	if len(resp.Metrics) != 0 || len(resp.Declared) != 0 {
		t.Errorf("metrics %v declared %v, want both []", resp.Metrics, resp.Declared)
	}
	if resp.VersionData != "present" || !reflect.DeepEqual(resp.Observed, []string{"v1"}) {
		t.Errorf("version_data %q observed %v, want present [v1]", resp.VersionData, resp.Observed)
	}
	if len(resp.Missing) != 0 || len(resp.Orphaned) != 0 {
		t.Errorf("missing %v orphaned %v, want [] [] with no version threshold declared", resp.Missing, resp.Orphaned)
	}
}

// Every query pins the path tenant, escaped: a crafted id cannot widen the
// selector to another tenant's series.
func TestTenantVersions_EveryQueryPinsEscapedTenant(t *testing.T) {
	t.Parallel()
	f := &fakeVersionProm{podInfo: true, podLabels: true}
	srv := f.serve(t)
	p := fedpolicy.NewVersionProber(srv.URL)
	if _, err := p.Probe(t.Context(), `x"} or {y="`); err != nil {
		t.Fatalf("Probe: %v", err)
	}
	if len(f.queries) != 4 {
		t.Fatalf("queries = %d, want 4 (threshold, vlabeled, pod info, pod labels)", len(f.queries))
	}
	for _, q := range f.queries {
		if !strings.Contains(q, `tenant="x\"} or {y=\""`) {
			t.Errorf("query %q does not carry the escaped tenant matcher", q)
		}
	}
}
