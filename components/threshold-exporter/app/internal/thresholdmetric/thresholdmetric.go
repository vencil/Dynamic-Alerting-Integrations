// Package thresholdmetric builds the user_threshold series the exporter's
// /metrics serves. It is the collector's own code, moved out of package main
// so `da-guard served-values` can run the very same code over a
// private registry and read what /metrics would actually carry — instead of
// re-deriving which rows client_golang accepts.
package thresholdmetric

import (
	"log"
	"sort"
	"strconv"
	"strings"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/vencil/threshold-exporter/pkg/config"
)

// Emit sends the user_threshold gauge for every resolved threshold (Scenario
// A numeric, optionally dimensional) to ch. Custom labels are appended sorted;
// regex labels get the _re suffix for PromQL matching. A row whose metric
// cannot be built is logged and dropped.
//
// report is nil on the exporter's path, where a dropped row is logged (WARN,
// the process-global logger). When non-nil it is told, for each row i of
// resolved, either the metric built and sent, or the error that dropped the
// row — and the drop is left to it, not logged: a caller outside the exporter
// (da-guard) reports it in its own output instead of the process's log.
func Emit(ch chan<- prometheus.Metric, resolved []config.ResolvedThreshold, report func(i int, m prometheus.Metric, err error)) {
	// One Desc per label-name set, built on the first row that has it: a
	// Desc is a function of its name, help and label names alone (an
	// invalid label name included, which it carries as its error).
	descs := make(map[string]*prometheus.Desc)
	var key strings.Builder
	for i, t := range resolved {
		labelNames := []string{"tenant", "metric", "component", "severity"}
		labelValues := []string{t.Tenant, t.Metric, t.Component, t.Severity}

		// Append custom labels in sorted order for deterministic output
		if len(t.CustomLabels) > 0 {
			keys := make([]string, 0, len(t.CustomLabels))
			for k := range t.CustomLabels {
				keys = append(keys, k)
			}
			sort.Strings(keys)
			for _, k := range keys {
				labelNames = append(labelNames, k)
				labelValues = append(labelValues, t.CustomLabels[k])
			}
		}

		// Append regex labels with _re suffix for PromQL matching.
		// Exporter outputs the regex pattern as a label value; recording rules
		// use label_replace + =~ to match actual metrics at query time.
		if len(t.RegexLabels) > 0 {
			keys := make([]string, 0, len(t.RegexLabels))
			for k := range t.RegexLabels {
				keys = append(keys, k)
			}
			sort.Strings(keys)
			for _, k := range keys {
				labelNames = append(labelNames, k+config.RegexLabelSuffix)
				labelValues = append(labelValues, t.RegexLabels[k])
			}
		}

		key.Reset()
		for _, n := range labelNames { // length-prefixed: no name can run into the next
			key.WriteString(strconv.Itoa(len(n)))
			key.WriteByte(':')
			key.WriteString(n)
		}
		desc, ok := descs[key.String()]
		if !ok {
			desc = newDesc(labelNames)
			descs[key.String()] = desc
		}
		m, err := prometheus.NewConstMetric(desc, prometheus.GaugeValue, t.Value, labelValues...)
		if err != nil {
			if report != nil {
				report(i, nil, err)
			} else {
				log.Printf("WARN: failed to create user_threshold metric for tenant=%s metric=%s: %v", t.Tenant, t.Metric, err)
			}
			continue
		}
		if report != nil {
			report(i, m, nil)
		}
		ch <- m
	}
}

// newDesc is the user_threshold Desc with labelNames.
func newDesc(labelNames []string) *prometheus.Desc {
	return prometheus.NewDesc(
		"user_threshold",
		// ⚠️ "else the default" holds only for keys the platform gives a
		// value; a declared key (optional_overrides) has none, so the HELP
		// says it has no series until the tenant writes one (#1321).
		"A threshold this exporter serves: the value the alert rules compare a tenant's metric with. Labels: tenant, component, metric and severity, plus one per dimension the key names (label=~ is served as <label>_re); component is custom for a tenant's own custom alerts. The tenant's value wins, else the inherited default is served; a key set to disable has no series, and neither has a key the platform gives no value until the tenant writes one.",
		labelNames,
		nil,
	)
}
