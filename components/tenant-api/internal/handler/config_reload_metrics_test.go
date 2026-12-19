package handler

import (
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/configwatcher"
)

// testReloadComponents stands in for the labels of main's config managers
// (cmd/server configManagers), which this package cannot import.
var testReloadComponents = []string{"RBAC", "tenantorg", "federation-policy", "groups", "views"}

// The observer returned by NewConfigReloadObserver satisfies the configwatcher
// sink, drives BOTH families (failure counter + last-reload-successful gauge),
// and becomes the instance /metrics renders.
func TestConfigReloadObserver_RecordAndExposition(t *testing.T) {
	// NOT t.Parallel: mutates the package-level activeConfigReloadMetrics
	// pointer that MetricsHandler reads. Kept serial so the exposition
	// assertion below reads this test's own store.
	obs := NewConfigReloadObserver(testReloadComponents)
	obs.RecordReload("RBAC", false)              // failure: counter 1, gauge 0
	obs.RecordReload("RBAC", false)              // failure: counter 2, gauge 0
	obs.RecordReload("groups", false)            // single failure: counter 1, gauge 0
	obs.RecordReload("tenantorg", true)          // success: counter 0, gauge 1
	obs.RecordReload("garbage-component", false) // unknown component → no-op

	req := httptest.NewRequest("GET", "/metrics", nil)
	w := httptest.NewRecorder()
	MetricsHandler(w, req)
	body := w.Body.String()

	for _, want := range []string{
		// --- failure counter ---
		`# TYPE tenant_api_config_reload_failures_total counter`,
		`tenant_api_config_reload_failures_total{component="RBAC"} 2`,
		`tenant_api_config_reload_failures_total{component="groups"} 1`,
		`tenant_api_config_reload_failures_total{component="views"} 0`,
		// --- current-state gauge (starts 0; success → 1, a single failure → 0) ---
		`# TYPE tenant_api_config_last_reload_successful gauge`,
		`tenant_api_config_last_reload_successful{component="RBAC"} 0`,
		// groups: ONE failure flips the gauge to 0 even though the counter (1) is
		// below any rate threshold — the gauge does not wait for retries to add
		// up.
		`tenant_api_config_last_reload_successful{component="groups"} 0`,
		`tenant_api_config_last_reload_successful{component="tenantorg"} 1`,
		// views: nothing reported — stays at the "not yet confirmed" 0 (#1073).
		`tenant_api_config_last_reload_successful{component="views"} 0`,
	} {
		if !strings.Contains(body, want) {
			t.Errorf("/metrics missing line:\n  %s\n--- body ---\n%s", want, body)
		}
	}
}

// A failed reload flips the gauge to 0; a LATER successful reload flips it back
// to 1 (recovery), while the monotonic counter stays at its accumulated value.
func TestConfigReloadObserver_GaugeRecovers(t *testing.T) {
	t.Parallel()
	m := newConfigReloadMetrics(testReloadComponents)
	var _ configwatcher.ReloadObserver = m
	// gauge starts at the zero value (0), as it does from NewConfigReloadObserver;
	// here we exercise the transitions directly.
	m.RecordReload("groups", false)
	if m.StateSnapshot()["groups"] != 0 {
		t.Fatalf("after failure, state[groups] = %d, want 0", m.StateSnapshot()["groups"])
	}
	if m.Snapshot()["groups"] != 1 {
		t.Fatalf("after failure, counter[groups] = %d, want 1", m.Snapshot()["groups"])
	}
	m.RecordReload("groups", true) // recovery
	if m.StateSnapshot()["groups"] != 1 {
		t.Errorf("after recovery, state[groups] = %d, want 1", m.StateSnapshot()["groups"])
	}
	if m.Snapshot()["groups"] != 1 {
		t.Errorf("counter must not decrement on recovery: counter[groups] = %d, want 1",
			m.Snapshot()["groups"])
	}
}

// The store directly satisfies configwatcher.ReloadObserver; Snapshot /
// StateSnapshot cover every known component (stable metric shape).
func TestConfigReloadMetrics_Snapshots(t *testing.T) {
	t.Parallel()
	m := newConfigReloadMetrics(append(testReloadComponents, "views")) // a duplicate label is one component
	m.RecordReload("views", false)
	m.RecordReload("views", false)
	if m.Snapshot()["views"] != 2 {
		t.Errorf("snapshot[views] = %d, want 2", m.Snapshot()["views"])
	}
	for _, snap := range []map[string]int64{m.Snapshot(), m.StateSnapshot()} {
		if len(snap) != len(testReloadComponents) {
			t.Errorf("snapshot has %d keys, want %d (one per component)",
				len(snap), len(testReloadComponents))
		}
	}
}

// With no store installed — a state only before main's startup wiring, which
// runs before the server serves — both families render their header and no
// series: the component set comes from the store.
func TestConfigReloadMetrics_NoStoreRendersHeadersOnly(t *testing.T) {
	activeConfigReloadMetrics.Store(nil)
	req := httptest.NewRequest("GET", "/metrics", nil)
	w := httptest.NewRecorder()
	MetricsHandler(w, req)
	body := w.Body.String()
	for _, want := range []string{
		`# TYPE tenant_api_config_reload_failures_total counter`,
		`# TYPE tenant_api_config_last_reload_successful gauge`,
	} {
		if !strings.Contains(body, want) {
			t.Errorf("/metrics with store unwired missing:\n  %s\n--- body ---\n%s", want, body)
		}
	}
	for _, series := range []string{`tenant_api_config_reload_failures_total{`, `tenant_api_config_last_reload_successful{`} {
		if strings.Contains(body, series) {
			t.Errorf("/metrics with store unwired renders a %s… series; want none", series)
		}
	}
}

// #1073: a fresh observer starts every last-reload-successful gauge at 0 ("not
// yet confirmed"). Wiring a manager replays its initial-load outcome, so only a
// component no manager reported for — one main forgot to wire — keeps reading
// 0, which is what makes TenantApiConfigReloadStale (== 0) fire for it. Were the
// starting value 1, an unwired component would read 1 for ever: a false green.
func TestNewConfigReloadObserver_UnwiredComponentReadsZero(t *testing.T) {
	// NOT t.Parallel: NewConfigReloadObserver installs the package-level store.
	m := NewConfigReloadObserver(testReloadComponents).(*ConfigReloadMetrics)
	for c, v := range m.StateSnapshot() {
		if v != 0 {
			t.Errorf("fresh observer: last_reload_successful{component=%q} = %d, want 0", c, v)
		}
	}
	// Every component but one reports a successful (replayed) load; the one left
	// out must still read 0.
	comps := m.Components()
	unwired := comps[len(comps)-1]
	for _, c := range comps[:len(comps)-1] {
		m.RecordReload(c, true)
	}
	snap := m.StateSnapshot()
	if snap[unwired] != 0 {
		t.Errorf("unwired component %q reads %d, want 0", unwired, snap[unwired])
	}
	for _, c := range comps[:len(comps)-1] {
		if snap[c] != 1 {
			t.Errorf("wired component %q reads %d, want 1", c, snap[c])
		}
	}
}
