package main

// effective_view_gate_test.go — /effective's effective config is laid per
// threshold (pkg/config effectiveView: one spelling per threshold), while
// da-guard's main gate — schema / required fields — judges the leaf-by-leaf
// merge (EffectiveConfig.MergedConfig). (Cardinality reads neither: it
// counts the rows the exporter produces.)
//
// The tree below tells the two apart: the tenant writes the threshold whole
// over a subtree schedule, so the view carries the tenant's line alone while
// the merge keeps the subtree's `overrides:` beside it. A gate fed the view
// would report `--required-fields mysql_threads_running.overrides` missing
// (rc 1). Judged on the merge it is rc 0, no findings.

import (
	"fmt"
	"path/filepath"
	"strconv"
	"strings"
	"testing"

	"github.com/vencil/threshold-exporter/internal/testutil"
	"github.com/vencil/threshold-exporter/pkg/config"
)

// effectiveViewGateTree: root number, subtree schedule, tenant line with a
// default of its own, and its `_critical`. /metrics serves tx 2 series of its
// own, plus one per built-in key with a value.
var effectiveViewGateTree = map[string]string{
	"conf.d/_defaults.yaml": "defaults:\n  mysql_threads_running: 30\n",
	"conf.d/sub/_defaults.yaml": "defaults:\n  mysql_threads_running:\n    default: \"40\"\n" +
		"    overrides: [{window: \"01:00-02:00\", value: \"45\"}]\n",
	"conf.d/sub/tx.yaml": "tenants:\n  tx:\n    mysql_threads_running: {default: \"50\"}\n    mysql_threads_running_critical: \"90\"\n",
}

const scheduleField = "mysql_threads_running.overrides"

func TestMainGate_RequiredFieldsJudgeTheMergeNotTheView(t *testing.T) {
	t.Parallel()
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, effectiveViewGateTree)
	dir := filepath.Join(tmp, "conf.d")

	code, stdout, stderr := runOnce(t, "--config-dir", dir, "--required-fields", scheduleField, "--format", "md")
	if code != exitOK {
		t.Errorf("exit = %d, want %d (the merge carries the subtree's overrides). stdout=%q stderr=%q", code, exitOK, stdout, stderr)
	}
	if !strings.Contains(stdout, "No findings") {
		t.Errorf("want no findings: %q", stdout)
	}

	// Must-trigger control: a key neither the merge nor the view carries is
	// still reported missing, so the green above is not a gate that stopped
	// looking. Not a default-armed key: the built-in layer would
	// carry that one into both.
	code, stdout, _ = runOnce(t, "--config-dir", dir, "--required-fields", "redis_connected_clients", "--format", "md")
	if code != exitFindings || !strings.Contains(stdout, "missing_required") {
		t.Errorf("control: exit = %d, want %d with missing_required: %q", code, exitFindings, stdout)
	}
}

// The cardinality check counts neither the merge's keys nor the
// view's: it counts the user_threshold rows the exporter produces — here the
// threshold and its `_critical`.
func TestMainGate_CardinalityCountsWhatMetricsServes(t *testing.T) {
	t.Parallel()
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, effectiveViewGateTree)
	dir := filepath.Join(tmp, "conf.d")
	// Every built-in key adds one row of tx; the limit moves with it.
	n := len(config.BuiltinDefaults())
	if served := metricsRows(t, loadTree(t, dir), fixedNow, "tx", true); served != 2+n {
		t.Fatalf("control: /metrics serves %d series of tx, want %d", served, 2+n)
	}

	code, stdout, stderr := runOnce(t, "--config-dir", dir, "--cardinality-limit", strconv.Itoa(1+n), "--format", "md")
	if code != exitFindings {
		t.Errorf("exit = %d, want %d. stdout=%q stderr=%q", code, exitFindings, stdout, stderr)
	}
	if want := fmt.Sprintf("would produce %d user_threshold rows", 2+n); !strings.Contains(stdout, want) {
		t.Errorf("want /metrics' count (%d) over the limit: %q", 2+n, stdout)
	}
}
