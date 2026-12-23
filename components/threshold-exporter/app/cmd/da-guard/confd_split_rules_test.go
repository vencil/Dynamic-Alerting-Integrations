package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"sigs.k8s.io/yaml"

	"github.com/vencil/threshold-exporter/pkg/config"
)

const splitRulesTenant = `tenants:
  t1:
    cpu_pct: "80"
    _custom_alerts:
      - recipe: threshold
        name: conns_high
        metric: app_conns
        op: ">"
        window: 5m
        threshold: "150:warning"
`

const splitRulesAlert = "Custom_threshold__app_conns__gt__w5m__for1m"

var withRules = []string{"--" + customAlertRulesFlag, customAlertRulesCM}

func readRules(t *testing.T, out string) rulesConfigMap {
	t.Helper()
	b, err := os.ReadFile(filepath.Join(out, splitRulesFile))
	if err != nil {
		t.Fatal(err)
	}
	var cm rulesConfigMap
	if err := yaml.UnmarshalStrict(b, &cm); err != nil {
		t.Fatal(err)
	}
	return cm
}

// The rules leave the same command as the shards, only when asked for, and
// asking changes nothing about the shards.
func TestConfdSplitRules_WrittenBesideTheShardsOnlyWhenAsked(t *testing.T) {
	files := map[string]string{"t1.yaml": splitRulesTenant}
	rc, plain, errOut, plainOut := splitRun(t, writeTree(t, files))
	if rc != exitOK || plain.Rules != "" {
		t.Fatalf("default: rc=%d rules=%q stderr=%q", rc, plain.Rules, errOut)
	}
	// Rules of an earlier run stay, and are named.
	stale := filepath.Join(plainOut, splitRulesFile)
	defer func() {
		if err := os.WriteFile(stale, []byte("old"), 0o600); err != nil {
			t.Fatal(err)
		}
		rc, _, errOut := runCmd(t, "", confdSplitCmd, "--config-dir", writeTree(t, files), "--out-dir", plainOut)
		if b, _ := os.ReadFile(stale); rc != exitOK || string(b) != "old" || !strings.Contains(errOut, "earlier run") {
			t.Errorf("stale rules: rc=%d stderr=%q", rc, errOut)
		}
	}()
	if _, err := os.Stat(stale); !os.IsNotExist(err) {
		t.Fatalf("default wrote %s: %v", splitRulesFile, err)
	}
	rc, got, errOut, out := splitRun(t, writeTree(t, files), withRules...)
	if rc != exitOK || errOut != "" || got.Rules != filepath.ToSlash(filepath.Join(out, splitRulesFile)) {
		t.Fatalf("rc=%d rules=%q stderr=%q", rc, got.Rules, errOut)
	}
	if strings.Join(got.ConfigMaps, ",") != strings.Join(plain.ConfigMaps, ",") {
		t.Fatalf("shards differ: %v != %v", got.ConfigMaps, plain.ConfigMaps)
	}
	cm := readRules(t, out)
	if cm.Kind != "ConfigMap" || cm.Metadata.Name != "prometheus-rules-custom-alerts" || len(cm.Data) != 1 ||
		cm.Metadata.Annotations["argocd.argoproj.io/sync-options"] != "ServerSideApply=true" {
		t.Fatalf("object: %+v", cm.Metadata)
	}
	if text := cm.Data["custom-alerts.yml"]; !strings.Contains(text, "alert: "+splitRulesAlert+"\n") {
		t.Fatalf("no alert in %s", text)
	}
}

// Applying the object of a tree without custom alerts removes earlier rules.
func TestConfdSplitRules_ATreeWithoutCustomAlertsGivesEmptyRules(t *testing.T) {
	rc, _, errOut, out := splitRun(t, writeTree(t, map[string]string{"t1.yaml": tenantFile("t1")}), withRules...)
	if rc != exitOK || errOut != "" {
		t.Fatalf("rc=%d stderr=%q", rc, errOut)
	}
	if text := readRules(t, out).Data[rulesConfigMapKey]; !strings.HasSuffix(text, "\n"+config.EmptyRulesYAML) {
		t.Fatalf("got %q", text)
	}
}

// One tenant's bad entry is named and does not hold back the others' rules.
func TestConfdSplitRules_AnEntryTheExporterDoesNotServeIsNamedNotFatal(t *testing.T) {
	bad := strings.NewReplacer("t1:", "t2:", "conns_high", "broken", "recipe: threshold", "recipe: nope").Replace(splitRulesTenant)
	block := "tenants:\n  t3:\n    cpu_pct: \"80\"\n    _custom_alerts: \"- recipe: threshold\"\n"
	rc, _, errOut, out := splitRun(t, writeTree(t, map[string]string{
		"t1.yaml": splitRulesTenant, "t2.yaml": bad, "t3.yaml": block}), withRules...)
	if rc != exitOK {
		t.Fatalf("rc=%d stderr=%q", rc, errOut)
	}
	for _, want := range []string{`tenant "t2"`, `"broken"`, `tenant "t3"`} {
		if !strings.Contains(errOut, want) {
			t.Errorf("stderr misses %s: %q", want, errOut)
		}
	}
	if text := readRules(t, out).Data[rulesConfigMapKey]; !strings.Contains(text, splitRulesAlert) {
		t.Fatalf("t1's alert is missing: %s", text)
	}
}

func TestConfdSplitRules_RulesOverOneConfigMapAreRefused(t *testing.T) {
	var b strings.Builder
	files := map[string]string{}
	for i := 0; i < 40; i++ {
		id := "t" + strings.Repeat("x", i)
		b.Reset()
		b.WriteString("tenants:\n  " + id + ":\n    cpu_pct: \"80\"\n    _custom_alerts:\n")
		for j := 0; j < 10; j++ {
			m := "app_" + strings.Repeat("m", 150) + strings.Repeat("a", i) + strings.Repeat("b", j)
			b.WriteString("      - {recipe: threshold, name: n" + strings.Repeat("b", j) + ", metric: " + m +
				", op: \">\", window: 5m, threshold: \"1:warning\"}\n")
		}
		files[id+".yaml"] = b.String()
	}
	rc, _, errOut, out := splitRun(t, writeTree(t, files), withRules...)
	if rc != exitFindings || !strings.Contains(errOut, "over the") {
		t.Fatalf("rc=%d stderr=%q", rc, errOut)
	}
	if _, err := os.Stat(out); !os.IsNotExist(err) {
		t.Fatalf("something was written: %v", err)
	}
}

func TestConfdSplitRules_CallerErrors(t *testing.T) {
	root := writeTree(t, map[string]string{"t1.yaml": splitRulesTenant})
	if rc, _, errOut, _ := splitRun(t, root, "--"+customAlertRulesFlag, "yes"); rc != exitCallerErr || !strings.Contains(errOut, customAlertRulesFlag) {
		t.Fatalf("unknown value: rc=%d stderr=%q", rc, errOut)
	}
	rc, _, errOut := runCmd(t, "", append([]string{confdSplitCmd, "--render-config", "x.yaml", "--print", "name"}, withRules...)...)
	if rc != exitCallerErr || !strings.Contains(errOut, customAlertRulesFlag) {
		t.Fatalf("--print: rc=%d stderr=%q", rc, errOut)
	}
}

// One tenant naming a PromQL keyword as its metric does not reach the rule
// file: the entry is refused by name and the other tenant's rules ship.
func TestConfdSplitRules_AKeywordMetricDoesNotBreakTheFile(t *testing.T) {
	dir, out := t.TempDir(), filepath.Join(t.TempDir(), "out")
	bad := strings.NewReplacer("t1:", "t2:", "app_conns", "bool").Replace(splitRulesTenant)
	if bad == splitRulesTenant || !strings.Contains(bad, "metric: bool") {
		t.Fatalf("fixture: %s", bad)
	}
	for name, text := range map[string]string{"t1.yaml": splitRulesTenant, "t2.yaml": bad} {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(text), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	rc, _, errOut := runCmd(t, "", append([]string{confdSplitCmd, "--config-dir", dir, "--out-dir", out}, withRules...)...)
	if rc != exitOK || !strings.Contains(errOut, `tenant "t2"`) || !strings.Contains(errOut, "PromQL keyword") {
		t.Fatalf("rc=%d stderr=%q", rc, errOut)
	}
	raw, err := os.ReadFile(filepath.Join(out, splitRulesFile))
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(raw), "app_conns") || strings.Contains(string(raw), "bool") {
		t.Fatalf("rules:\n%s", raw)
	}
}

// The render config asks for the rules with a key of its own; the out-dir then
// holds exactly the split it asks for, so turning it off removes the file.
func TestConfdSplitRules_TheRenderConfigDecides(t *testing.T) {
	repo := t.TempDir()
	conf := filepath.Join(repo, "conf.d")
	if err := os.Mkdir(conf, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(conf, "t1.yaml"), []byte(splitRulesTenant), 0o644); err != nil {
		t.Fatal(err)
	}
	cfg := filepath.Join(repo, "da-render.yaml")
	rules := filepath.Join(repo, filepath.FromSlash(renderOutDirRel), splitRulesFile)
	run := func(key string, extra ...string) (int, string, string) {
		t.Helper()
		if err := os.WriteFile(cfg, []byte("namespace: mon\nname: shards\n"+key), 0o644); err != nil {
			t.Fatal(err)
		}
		args := append([]string{confdSplitCmd, "--render-config", cfg}, extra...)
		return runCmd(t, "", args...)
	}
	for _, tc := range []struct {
		key  string
		want bool
	}{{"custom_alert_rules: configmap\n", true}, {"", false}, {"custom_alert_rules: configmap\n", true}, {"custom_alert_rules: none\n", false}} {
		if rc, _, errOut := run(tc.key, "--config-dir", conf); rc != exitOK {
			t.Fatalf("%q: rc=%d stderr=%q", tc.key, rc, errOut)
		}
		if _, err := os.Stat(rules); (err == nil) != tc.want {
			t.Fatalf("%q: rules file: %v", tc.key, err)
		}
	}
	if rc, out, _ := run("custom_alert_rules: configmap\n", "--print", "custom_alert_rules"); rc != exitOK || out != "configmap\n" {
		t.Fatalf("--print: rc=%d %q", rc, out)
	}
	for _, bad := range []string{"custom_alert_rules: yes please\n", "custom_alert_rules: true\n"} {
		if rc, _, errOut := run(bad, "--config-dir", conf); rc != exitCallerErr || !strings.Contains(errOut, "custom_alert_rules") {
			t.Fatalf("%q: rc=%d stderr=%q", bad, rc, errOut)
		}
	}
	if rc, _, errOut := run("", append([]string{"--config-dir", conf}, withRules...)...); rc != exitCallerErr {
		t.Fatalf("flag beside the render config: rc=%d stderr=%q", rc, errOut)
	}
}
