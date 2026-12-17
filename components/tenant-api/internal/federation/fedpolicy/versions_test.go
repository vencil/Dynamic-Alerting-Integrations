package fedpolicy

import (
	"context"
	"os"
	"path/filepath"
	"regexp"
	"testing"

	"github.com/vencil/tenant-api/internal/testutil"
)

// TestVersionProbeRecordingsExist pins the probe's inputs to the rule pack
// that records them. The probe reads those recordings by name; were one
// renamed in rule-packs/ and not here, the probe would not error — it would
// read "no series" and answer no_pods / pod_labels_absent / pods_unversioned
// for every tenant. This turns that silent drift into a red test.
func TestVersionProbeRecordingsExist(t *testing.T) {
	t.Parallel()
	path := filepath.Join(testutil.RepoRoot(t), "rule-packs", "rule-pack-kubernetes.yaml")
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read %s: %v", path, err)
	}
	src := string(raw)
	for _, rec := range []string{RecordPodInfoCount, RecordPodLabelsCount} {
		if !regexp.MustCompile(`(?m)^\s*-\s*record:\s*` + regexp.QuoteMeta(rec) + `\s*$`).MatchString(src) {
			t.Errorf("rule-pack-kubernetes.yaml records no %q, which the version probe reads", rec)
		}
	}
	vl := regexp.MustCompile(`(?m)^\s*-\s*record:\s*(`+VlabeledNamePattern+`)\s*$`).FindAllStringSubmatch(src, -1)
	if len(vl) == 0 {
		t.Fatalf("rule-pack-kubernetes.yaml records nothing matching %q, which the version probe reads as observed", VlabeledNamePattern)
	}
	// The probe drops version="default" as "unlabelled pod"; that only holds
	// while the pack normalises an empty version to that literal.
	if !regexp.MustCompile(`"version",\s*"` + defaultVersion + `",\s*"version",\s*"\^\$"`).MatchString(src) {
		t.Errorf(`rule-pack-kubernetes.yaml no longer normalises an empty version to %q; the probe's observed filter is stale`, defaultVersion)
	}
}

func TestNewVersionProber_EmptyURLDisables(t *testing.T) {
	t.Parallel()
	if NewVersionProber("") != nil || NewVersionProber("  ") != nil {
		t.Error("NewVersionProber(blank) should return nil (disabled)")
	}
	if NewVersionProber("http://prometheus:9090") == nil {
		t.Error("NewVersionProber(url) should return a prober")
	}
}

// TestProbe_NilProberDegradesInsteadOfPanicking: nil is the disabled prober,
// so calling it must answer prometheus_unavailable with empty lists and an
// error — never panic on the nil receiver.
func TestProbe_NilProberDegradesInsteadOfPanicking(t *testing.T) {
	t.Parallel()
	var p *VersionProber
	rep, err := p.Probe(context.Background(), "t1")
	if err == nil {
		t.Fatal("nil prober: want an error, got nil")
	}
	if rep.VersionData != VersionDataPrometheusUnavailable {
		t.Errorf("nil prober: VersionData = %q, want %q", rep.VersionData, VersionDataPrometheusUnavailable)
	}
	for name, s := range map[string][]string{"metrics": rep.Metrics, "declared": rep.Declared,
		"observed": rep.Observed, "orphaned": rep.Orphaned, "missing": rep.Missing} {
		if s == nil {
			t.Errorf("nil prober: %s is nil, want an empty list", name)
		}
	}
}

func TestCapSorted_TruncatesAtMax(t *testing.T) {
	t.Parallel()
	set := map[string]bool{}
	for i := 0; i < MaxVersionValues+5; i++ {
		set[string(rune('a'+i%26))+string(rune('a'+i/26))] = true
	}
	out, truncated := capSorted(set)
	if len(out) != MaxVersionValues || !truncated {
		t.Errorf("len %d truncated %v, want %d true", len(out), truncated, MaxVersionValues)
	}
}
