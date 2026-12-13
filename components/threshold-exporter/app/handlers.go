package main

// HTTP handlers for the read-only API surface (`/health`, `/ready`,
// `/api/v1/config`). The simulate handler lives in handler_simulate.go;
// metrics scraping goes through ThresholdCollector.MetricsHandler().
//
// Handler signatures are pinned by main_test.go:
//
//   - healthHandler — bare http.HandlerFunc shape, called directly
//   - readyHandler(*ConfigManager) — closure, captures the manager
//   - configViewHandler(*ConfigManager) — closure, captures the manager,
//     and reads the query the route table (routes.go) judged and handed it
//
// Keeping these in their own file isolates the transport layer from
// boot wiring (main.go) and config logic (config*.go).

import (
	"fmt"
	"net/http"
	"net/url"
	"regexp"
	"sort"
	"strings"
	"time"

	"github.com/vencil/threshold-exporter/pkg/config"
	"github.com/vencil/threshold-exporter/pkg/strictquery"
)

// healthHandler answers the K8s liveness probe. Always 200 once the
// process has started — readiness is the gate that depends on config
// load state, not liveness.
func healthHandler(w http.ResponseWriter, r *http.Request) {
	w.WriteHeader(http.StatusOK)
	fmt.Fprintln(w, "ok")
}

// readyHandler returns 503 until the first Load() succeeds. K8s
// readiness probes use this to gate Service endpoint inclusion — a Pod
// without loaded config would emit an empty /metrics, which would
// look like every threshold suddenly disappeared from the platform.
func readyHandler(manager *ConfigManager) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		if manager.IsLoaded() {
			w.WriteHeader(http.StatusOK)
			fmt.Fprintln(w, "ready")
		} else {
			w.WriteHeader(http.StatusServiceUnavailable)
			fmt.Fprintln(w, "config not loaded")
		}
	}
}

// configViewHandler dumps the resolved config + tenant list as a
// human-readable text/plain page. Used for ad-hoc debugging — the
// machine-consumable shape lives at /api/v1/tenants/simulate (POST).
//
// `?at=<RFC3339>` overrides the resolve clock for inspecting future
// scheduled-override windows without waiting wall-clock time. Without it
// the page resolves at the manager's clock, the one /metrics reads.
// Both the silent modes and the thresholds are read at that one instant.
func configViewHandler(manager *ConfigManager) func(http.ResponseWriter, *http.Request, url.Values) {
	return func(w http.ResponseWriter, r *http.Request, q url.Values) {
		// ?at= is judged before the first write: a time that does not
		// parse (empty included) is a 400, not a page resolved at now.
		resolveTime, overridden := manager.Now(), false
		if v, ok := q["at"]; ok { // one value: the route refused two
			parsed, err := parseRFC3339(v[0])
			if err != nil {
				http.Error(w, fmt.Sprintf("query parameter \"at\" must be an RFC 3339 time, e.g. 2006-01-02T15:04:05Z (got %q)", strictquery.Echo(v[0])), http.StatusBadRequest)
				return
			}
			resolveTime, overridden = parsed, true
		}

		w.Header().Set("Content-Type", "text/plain")
		fmt.Fprintf(w, "Config loaded: %v\n", manager.IsLoaded())
		fmt.Fprintf(w, "Last reload:   %s\n", manager.LastReload().Format(time.RFC3339))
		fmt.Fprintf(w, "Config mode:   %s\n", manager.Mode())

		cfg := manager.GetConfig()
		if cfg == nil {
			fmt.Fprintln(w, "No config loaded")
			return
		}

		if overridden {
			fmt.Fprintf(w, "Resolve at:    %s (overridden)\n", resolveTime.Format(time.RFC3339))
		}

		// The built-in layer's off value (a key the platform ships no
		// value for) is no default a reader of this page can act on: not
		// listed, as a key the root does not write was not before.
		valued := 0
		for _, v := range cfg.Defaults {
			if !config.BuiltinOffDefault(v) {
				valued++
			}
		}
		fmt.Fprintf(w, "\nDefaults (%d metrics):\n", valued)
		for k, v := range cfg.Defaults {
			if config.BuiltinOffDefault(v) {
				continue
			}
			fmt.Fprintf(w, "  %s: %.0f\n", k, v)
		}

		fmt.Fprintf(w, "\nTenants (%d):\n", len(cfg.Tenants))
		for tenant, metrics := range cfg.Tenants {
			fmt.Fprintf(w, "  %s:\n", tenant)
			for k, v := range metrics {
				if len(v.Overrides) > 0 {
					fmt.Fprintf(w, "    %s: %s (+ %d time overrides)\n", k, v.Default, len(v.Overrides))
				} else {
					fmt.Fprintf(w, "    %s: %s\n", k, v.Default)
				}
			}
		}

		// Show silent mode status
		silentModes := cfg.ResolveSilentModesAt(resolveTime)
		if len(silentModes) > 0 {
			fmt.Fprintf(w, "\nSilent modes (%d):\n", len(silentModes))
			for _, sm := range silentModes {
				fmt.Fprintf(w, "  tenant=%s target_severity=%s\n", sm.Tenant, sm.TargetSeverity)
			}
		}

		// Show resolved state at the determined time
		fmt.Fprintf(w, "\nResolved thresholds:\n")
		resolved := cfg.ResolveAt(resolveTime)
		for _, t := range resolved {
			// Format label pairs for display (exact + regex)
			var pairs []string
			if len(t.CustomLabels) > 0 {
				keys := make([]string, 0, len(t.CustomLabels))
				for k := range t.CustomLabels {
					keys = append(keys, k)
				}
				sort.Strings(keys)
				for _, k := range keys {
					pairs = append(pairs, fmt.Sprintf("%s=%q", k, t.CustomLabels[k]))
				}
			}
			if len(t.RegexLabels) > 0 {
				keys := make([]string, 0, len(t.RegexLabels))
				for k := range t.RegexLabels {
					keys = append(keys, k)
				}
				sort.Strings(keys)
				for _, k := range keys {
					pairs = append(pairs, fmt.Sprintf("%s=~%q", k, t.RegexLabels[k]))
				}
			}
			if len(pairs) > 0 {
				fmt.Fprintf(w, "  tenant=%s metric=%s{%s} value=%.0f severity=%s component=%s\n",
					t.Tenant, t.Metric, strings.Join(pairs, ", "), t.Value, t.Severity, t.Component)
			} else {
				fmt.Fprintf(w, "  tenant=%s metric=%s value=%.0f severity=%s component=%s\n",
					t.Tenant, t.Metric, t.Value, t.Severity, t.Component)
			}
		}
	}
}

// rfc3339DateTime is RFC 3339 §5.6 date-time, letter for letter. The shape
// is judged here because time.Parse(time.RFC3339, ...) is wider than the
// RFC: it takes a one-digit hour, a comma before the fraction of a second,
// and a +24:00 offset.
var rfc3339DateTime = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]([01]\d|2[0-3]):[0-5]\d)$`)

// parseRFC3339 reads an RFC 3339 date-time. The shape is the regexp's; the
// ranges (month 13, hour 24, second 60) are time.Parse's. time.Time cannot
// hold a leap second, so :60 is refused too.
func parseRFC3339(s string) (time.Time, error) {
	if !rfc3339DateTime.MatchString(s) {
		return time.Time{}, fmt.Errorf("%q is not an RFC 3339 date-time", s)
	}
	// RFC 3339 lets T and Z be lower case; time.Parse does not.
	return time.Parse(time.RFC3339, strings.ToUpper(s))
}
