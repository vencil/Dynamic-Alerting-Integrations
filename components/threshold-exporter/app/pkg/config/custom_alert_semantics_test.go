package config

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"testing"
)

// customAlertSemanticsFingerprints pairs each custom-alert semantics level
// with the fingerprint of what this compiler emits for semanticsProbe at that
// level. It is what makes CustomAlertSemantics a decision rather than a
// number nobody remembers to move: a change to the compiled rules turns
// TestCustomAlertSemanticsIsDecidedForTheCompiledRules red, and the author
// has to say which kind of change it is.
//
//   - The same recipe_id now fires on different series or at different
//     times (`<` / `<=` thresholds per instance): bump
//     CustomAlertSemantics and add the new level's fingerprint here. A pack
//     compiled below the new level is then named stale by
//     compile_custom_alerts.py --check.
//   - The rules read differently but mean the same (a rename of a recording
//     rule, a reformatted expression): replace the current level's
//     fingerprint, and say in the PR why the meaning is unchanged.
var customAlertSemanticsFingerprints = map[int]string{
	1: "46799ccbadd4957be758f1bf9ce4b4d5cd4128597f0663bc89b271ef6ea85645",
	2: "41575c33ba39fff26f494c20de3397741580c8fc4fc51a60265d874634e32340",
	3: "7663791b3a8c355a14070c6e9e446e92aa482c36d7aaa380427690325496ead9",
	4: "502f426e4b2027924b1980aafc96ce2cd4ccadbad591c09cf04f20cb011773ff",
	5: "f8966c025d742010f433e33f39a37f2c30e6d9f5fc5c6c667f14f63c1ec3d45e",
	6: "ca62b6a6e8cbe48690c83d793ce45585d2b805c5c20e16e48457f8501cb7613e",
	7: "0e183e65002b7a970c48ac7bafc1406487bb339256b9a3759be186f54fefc15b",
}

// semanticsProbe is one entry per recipe and per operator family whose
// meaning a compiler change could move, so the fingerprint covers every rule
// shape the compiler emits: every recipe in every instances mode of the
// contract (TestSemanticsProbeCoversEveryRecipeMode), threshold's `==` core,
// a non-instant reduce, and change's two measures (one with min_base) on a
// namespace-keyed metric and a tenant-labelled one.
var semanticsProbe = []string{
	`- {recipe: threshold, name: a, metric: kube_pod_container_status_restarts_total, op: ">", window: 5m, threshold: "1"}`,
	`- {recipe: threshold, name: b, metric: kube_pod_container_status_ready, op: "<", window: 5m, threshold: "1"}`,
	`- {recipe: rate, name: c, metric: container_fs_reads_total, window: 5m, threshold: "1"}`,
	`- {recipe: ratio, name: d, metric: container_fs_reads_total, denominator_metric: container_fs_writes_total, window: 5m, threshold: "0.1"}`,
	`- {recipe: absence, name: e, metric: kube_pod_info, window: 5m, threshold: "1"}`,
	`- {recipe: forecast, name: f, metric: kubelet_volume_stats_available_bytes, horizon: 4h, capacity_metric: kubelet_volume_stats_capacity_bytes, threshold: "0.1", selectors: {persistentvolumeclaim: data}}`,
	`- {recipe: forecast, name: g, metric: m_raw, op: "<", horizon: 4h, threshold: "10"}`,
	`- {recipe: p99_latency, name: h, metric: kubelet_http_requests_duration_seconds, window: 5m, threshold: "1"}`,
	`- {recipe: slo_burn_rate, name: i, metric: container_fs_reads_total, denominator_metric: container_fs_writes_total, objective: "99.9"}`,
	`- {recipe: threshold, name: j, metric: m_code, op: "==", window: 5m, threshold: "3"}`,
	`- {recipe: threshold, name: k, metric: m_level, op: ">", window: 5m, reduce: avg, threshold: "1"}`,
	`- {recipe: gauge_ratio, name: l, metric: kubelet_volume_stats_used_bytes, denominator_metric: kubelet_volume_stats_capacity_bytes, threshold: "0.9", group_by: [persistentvolumeclaim]}`,
	`- {recipe: gauge_ratio, name: m, metric: m_active, denominator_metric: m_max, op: "<", threshold: "0.1"}`,
	`- {recipe: gauge_ratio, name: n, metric: m_active, denominator_metric: m_max, instances: tenant_total, threshold: "0.9"}`,
	`- {recipe: change, name: o, metric: kube_deployment_status_replicas_available, op: "<", window: 1h, threshold: "-2", group_by: [persistentvolumeclaim]}`,
	`- {recipe: change, name: p, metric: m_level, op: "<", window: 6h, measure: percent, min_base: "100", instances: per_instance_any, threshold: "-0.3", for: 15m}`,
	`- {recipe: change, name: q, metric: m_level, op: ">", window: 30m, instances: per_instance_any, threshold: "5"}`,
	`- {recipe: change, name: r, metric: m_level, op: ">=", window: 24h, measure: percent, threshold: "0.5"}`,
}

func TestCustomAlertSemanticsIsDecidedForTheCompiledRules(t *testing.T) {
	t.Parallel()
	var entries []CustomAlertEntry
	for _, y := range semanticsProbe {
		entries = append(entries, caEntry(t, CustomAlertServed, []string{"warning"}, y))
	}
	p, err := CompileCustomAlertPack([]TenantCustomAlerts{{Tenant: "probe", Entries: entries}})
	if err != nil {
		t.Fatal(err)
	}
	if p.Shapes != len(semanticsProbe) {
		t.Fatalf("shapes = %d, want %d (one per probe entry)", p.Shapes, len(semanticsProbe))
	}
	b, err := json.Marshal(p.Groups)
	if err != nil {
		t.Fatal(err)
	}
	sum := sha256.Sum256(b)
	got := hex.EncodeToString(sum[:])
	want, ok := customAlertSemanticsFingerprints[CustomAlertSemantics]
	if !ok {
		t.Fatalf("CustomAlertSemantics = %d has no fingerprint; record %s for it "+
			"(see customAlertSemanticsFingerprints)", CustomAlertSemantics, got)
	}
	if got != want {
		t.Fatalf("the compiled rules changed (fingerprint %s, level %d recorded %s).\n"+
			"Decide which change this is (customAlertSemanticsFingerprints): if an unchanged "+
			"recipe_id now means something else, bump CustomAlertSemantics and record the "+
			"fingerprint under the new level; if the meaning is the same, replace level %d's "+
			"fingerprint and say why in the PR.", got, CustomAlertSemantics, want, CustomAlertSemantics)
	}
}

// A fingerprint is recorded for every level up to the current one, and none
// beyond it: a level skipped or recorded ahead is a bump nobody decided.
func TestCustomAlertSemanticsLevelsAreContiguous(t *testing.T) {
	t.Parallel()
	if CustomAlertSemantics < 1 {
		t.Fatalf("CustomAlertSemantics = %d, want >= 1 (0 means \"not recorded\" to the readers)", CustomAlertSemantics)
	}
	for level := 1; level <= CustomAlertSemantics; level++ {
		if _, ok := customAlertSemanticsFingerprints[level]; !ok {
			t.Errorf("no fingerprint for level %d", level)
		}
	}
	if len(customAlertSemanticsFingerprints) != CustomAlertSemantics {
		t.Errorf("%d fingerprints for %d levels", len(customAlertSemanticsFingerprints), CustomAlertSemantics)
	}
}

// Every recipe of the contract, in every mode its instances map declares, is
// in semanticsProbe at least once, so a new recipe or mode cannot change its
// rules unseen by the fingerprint.
func TestSemanticsProbeCoversEveryRecipeMode(t *testing.T) {
	t.Parallel()
	probed := map[[2]string]bool{}
	for _, y := range semanticsProbe {
		sh, err := recipeShape(caSpec(t, y))
		if err != nil {
			t.Fatalf("probe %s: %v", y, err)
		}
		probed[[2]string{sh.Recipe, instanceMode(sh)}] = true
	}
	for _, r := range contract.Recipes {
		for mode := range r.Instances {
			if !probed[[2]string{r.Name, mode}] {
				t.Errorf("recipe %q in instances mode %q has no semanticsProbe entry: add one "+
					"(and replace the current level's fingerprint)", r.Name, mode)
			}
		}
	}
}
