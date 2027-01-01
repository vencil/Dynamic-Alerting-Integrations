package main

// A retired threshold key on the scrape plane. Judging the key is the
// shared key verdict's job (da-guard, tenant-api); what the exporter owes is
// that such a line neither sets the key that replaced it nor appears under
// its own name.

import (
	"bytes"
	"log"
	"path/filepath"
	"strings"
	"testing"

	"github.com/vencil/threshold-exporter/pkg/config"
)

// TestARetiredThresholdKeyServesNoSeries: a tenant that writes mysql_cpu
// (plain, `_critical` and dimensional) gets no mysql row from it, and the
// tenant beside it that writes mysql_threads_running gets its own. The unread
// lines are logged as unconsumed.
func TestARetiredThresholdKeyServesNoSeries(t *testing.T) {
	t.Parallel()
	const retired = "mysql_cpu"
	if config.RetiredThresholdHint(retired) == "" {
		t.Fatalf("premise: %s is not in the registry's retired_keys", retired)
	}
	dir := t.TempDir()
	writeTestYAML(t, filepath.Join(dir, "_defaults.yaml"), "defaults: {}\n")
	writeTestYAML(t, filepath.Join(dir, "tx.yaml"), "tenants:\n  tx:\n    "+retired+": \"40\"\n    "+
		retired+"_critical: \"60\"\n    '"+retired+"{env=\"prod\"}': \"45\"\n")
	writeTestYAML(t, filepath.Join(dir, "ty.yaml"), "tenants:\n  ty:\n    mysql_threads_running: \"40\"\n")

	fresh, reg := freshMetrics(t)
	var logBuf bytes.Buffer
	m := NewConfigManager(dir)
	m.SetMetrics(fresh)
	m.SetLogger(log.New(&logBuf, "", 0))
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}
	reg.MustRegister(NewThresholdCollector(m))
	mfs, err := reg.Gather()
	if err != nil {
		t.Fatalf("Gather: %v", err)
	}
	var mysql []string
	for _, mf := range mfs {
		if mf.GetName() != "user_threshold" {
			continue
		}
		for _, mt := range mf.GetMetric() {
			l := map[string]string{}
			for _, p := range mt.GetLabel() {
				l[p.GetName()] = p.GetValue()
			}
			if l["component"] == "mysql" && (l["metric"] == "cpu" || l["metric"] == "threads_running") {
				mysql = append(mysql, l["tenant"]+"/"+l["metric"]+"/"+l["severity"])
			}
		}
	}
	if got := strings.Join(mysql, " "); got != "ty/threads_running/warning" {
		t.Errorf("mysql cpu / threads_running series = %q, want only ty/threads_running/warning", got)
	}
	lines := logLinesWith(logBuf.String(), keysUnreadLogPrefix)
	if len(lines) != 1 || !strings.Contains(lines[0], `tenant="tx" key="`+retired+`" reason=unconsumed`) {
		t.Errorf("unread lines %q, want one naming tx's %s unconsumed", lines, retired)
	}
}
