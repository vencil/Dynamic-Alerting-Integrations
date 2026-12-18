package config

// unregistered_underscore_test.go — the resolver behind /metrics
// produces no row for a `_` key — one the reserved-key registry does not
// list, or one it lists, none of which is a threshold — in any layer and any
// shape (base, `_critical`, dimensional), the root `defaults:` included; and
// the expiry event and the write check follow it. cmd/da-guard's unregistered_underscore_test.go
// measures the same through served-values and effective.

import (
	"strings"
	"testing"
	"time"
)

func TestIsUnregisteredUnderscoreKey(t *testing.T) {
	t.Parallel()
	for k, want := range map[string]bool{
		"_myth": true, "_myth_critical": true, `_myth{x="a"}`: true, "_silent_bogus": true, "_routng": true,
		"_silent_mode": false, "_metadata": false, "_state_x": false, "_routing_x": false,
		"_routing_receiver_type": false, // retired, under the `_routing` prefix
		"_namespaces":            false, // retired, under no prefix
		"_policies":              false, // a registry key no tenant writes
		"mysql_connections":      false, "": false,
	} {
		if got := IsUnregisteredUnderscoreKey(k); got != want {
			t.Errorf("IsUnregisteredUnderscoreKey(%q) = %v, want %v", k, got, want)
		}
	}
}

func TestResolve_UnregisteredUnderscoreKeyServesNoRow(t *testing.T) {
	t.Parallel()
	dir := writeUndeliverableTree(t, map[string]string{
		// The registered and retired `_` keys too (`_policies`, `_namespaces`, …): no
		// `_` key is a threshold, wherever it is declared (baseRowsSkipKey).
		"_defaults.yaml": "defaults:\n  cpu: 80\n  _myth: 5\n  _myth_critical: 9\n" +
			"  _myth{x=\"a\"}: 4\n  _mprof: 1\n  _mplat: 1\n  _msub: 1\n" +
			"  _namespaces: 5\n  _namespaces_critical: 9\n  _namespaces{x=\"a\"}: 4\n  _policies: 6\n" +
			"  _custom_alerts: 1\n  _routing_x: 2\n  _routing_x_critical: 8\n",
		"_profiles.yaml":      "profiles:\n  p1:\n    _mprof: 2\n",
		"_platform.yaml":      "tenants:\n  ta:\n    _mplat: 3\n",
		"team/_defaults.yaml": "defaults:\n  _msub: 7\n",
		"team/ta.yaml": "tenants:\n  ta:\n    _profile: p1\n    cpu: 70\n    _myth: \"7\"\n" +
			"    _myth_critical: 8\n    _myth{y=\"b\"}: 6\n    _policies: \"6\"\n    _routing_x_critical: 8\n",
		"tb.yaml": "tenants:\n  tb: {}\n",
	})
	cfg, failed, err := LoadDirAt(dir, discardLogger, fixedNow)
	if err != nil || len(failed) > 0 {
		t.Fatalf("LoadDirAt: err %v, parse failed %v", err, failed)
	}
	rows := cfg.ResolveAt(time.Date(2026, 10, 1, 0, 0, 0, 0, time.UTC))
	cpu := map[string]float64{}
	for _, r := range rows {
		if strings.HasPrefix(r.Metric, "_") {
			t.Errorf("tenant %s: a row for %q (component %q, value %v, severity %s)",
				r.Tenant, r.Metric, r.Component, r.Value, r.Severity)
		}
		// Not the built-in container_cpu, whose metric is cpu too.
		if _, builtin := builtinDefaults[r.Component+"_"+r.Metric]; r.Metric == "cpu" && !builtin {
			cpu[r.Tenant] = r.Value
		}
	}
	if cpu["ta"] != 70 || cpu["tb"] != 80 {
		t.Errorf("control: cpu rows = %v, want ta 70, tb 80", cpu)
	}
}

// No `da_config_event{event="threshold_expired"}` for a `_` key: it serves
// no row, so nothing reverts (the event's own promise).
func TestThresholdExpiries_UnderscoreKeyHasNone(t *testing.T) {
	t.Parallel()
	past := &ExpiryMeta{Expires: "2026-01-01T00:00:00Z"}
	c := &ThresholdConfig{
		Defaults: map[string]float64{"cpu": 80, "_myth": 5, "_namespaces": 5},
		Tenants: map[string]map[string]ScheduledValue{"ta": {
			"cpu":         {Default: "70", Expiry: past},
			"_myth":       {Default: "7", Expiry: past},
			"_namespaces": {Default: "7", Expiry: past},
		}},
	}
	var got []string
	for _, e := range c.ResolveThresholdExpiriesAt(time.Date(2026, 10, 1, 0, 0, 0, 0, time.UTC)) {
		got = append(got, e.MetricKey)
	}
	if strings.Join(got, ",") != "cpu" {
		t.Errorf("expiry events for %v, want cpu only", got)
	}
}

// A `_` key nothing reads: unregistered, or retired outside every prefix
// (`_namespaces`). A retired key under a prefix stays reserved.
func TestIsUnreadUnderscoreKey(t *testing.T) {
	t.Parallel()
	for k, want := range map[string]bool{
		"_myth": true, "_namespaces": true,
		"_routing_receiver_type": false, "_silent_mode": false, "_policies": false,
		"mysql_connections": false,
	} {
		if got := IsUnreadUnderscoreKey(k); got != want {
			t.Errorf("IsUnreadUnderscoreKey(%q) = %v, want %v", k, got, want)
		}
	}
}

// A retired key is no threshold: the exporter's value checks say nothing
// about it ("write a finite number" would be wrong advice). The shared key
// verdict refuses it as `retired`, with the registry's hint.
func TestValidateTenantKeys_RetiredKeyIsNotJudgedAsAThreshold(t *testing.T) {
	t.Parallel()
	c := &ThresholdConfig{
		Defaults: map[string]float64{"cpu": 80},
		Tenants: map[string]map[string]ScheduledValue{"ta": {
			"_namespaces": {Default: `["ns-a"]`, Expiry: &ExpiryMeta{Expires: "2026-01-01T00:00:00Z"}},
		}},
	}
	if kv := c.ValidateTenantKeys(); len(kv.Errors) != 0 || len(kv.Values) != 0 {
		t.Errorf("errors = %q, values = %+v; want none (the key verdict's)", kv.Errors, kv.Values)
	}
}

// `expires:` on a registered `_` key a `defaults:` declares is out of scope
// for the write check like on any key with no base row: the expiry event
// skips it, so accepting it would be a silent no-op. The one error is the reserved key's schedule finding (a ValueFinding,
// so the ratchet applies), not the threshold `expires:` message.
func TestValidateTenantKeys_ExpiresOnUnderscoreKeyIsOutOfScope(t *testing.T) {
	t.Parallel()
	c := &ThresholdConfig{
		Defaults: map[string]float64{"cpu": 80, "_routing_profile": 5},
		Tenants: map[string]map[string]ScheduledValue{"ta": {
			"_routing_profile": {Default: "p1", Expiry: &ExpiryMeta{Expires: "2026-01-01T00:00:00Z"}},
		}},
	}
	kv := c.ValidateTenantKeys()
	errs := kv.Errors
	if len(errs) != 1 || !strings.Contains(errs[0], "_routing_profile writes `expires:`") {
		t.Errorf("errors = %q, want one `expires:` error on _routing_profile", errs)
	}
	if len(kv.Values) != 1 || kv.Values[0].Message != errs[0] {
		t.Errorf("values = %+v, want the error as the one value finding", kv.Values)
	}
}
