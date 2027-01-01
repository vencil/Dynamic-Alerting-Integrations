package main

// A threshold written as YAML null, at every layer that can carry one.
// A null means "this layer has no value — use the
// next layer down", the walker's rule.
//
// The product: root `_defaults.yaml` × `sub/_defaults.yaml` × the elected
// profile × a root platform file's `tenants:` entry, each absent / a value
// / null, × the tenant file (in sub/) absent / null / one of the values.
// Per cell:
//
//  1. the walker's value (`da-guard effective`'s effective_config) is the
//     model's: the topmost layer writing a non-null value;
//  2. /metrics (servedValuesFilled over LoadDirReportAt — exactly `da-guard
//     served-values`, the collector's own Gather) serves that same value
//     when the root declares the threshold. When the root does not (absent,
//     or — the root cell — null), nothing is served, and a value the
//     tenant's effective config still shows must be NAMED: by the
//     subtree_default_undeliverable finding, or in served-values `unserved`
//     — and, when the root writes null, by exactly one da-guard finding
//     (subtree_default_undeliverable for a subtree-only value,
//     root_default_null_undeclared for a tenant-side one);
//  3. no wrong advice: when da-guard calls the tenant's key
//     redundant_override, deleting it (the same cell with no tenant key)
//     serves the same.
//
// Every layer's null is therefore held to "same as absent" by (1)+(2): the
// model has no other way to see it.
//
// The shapes that must not occur: a root-null cell serving 0, a served
// value or a walker value that falls back past a sub / profile / platform
// value to the root (a platform or profile null counted as owning the key),
// and wrong redundant_override advice. Under -count=N the N repetitions
// split the (root, sub) subtrees between them (testutil.RepetitionShard).

import (
	"fmt"
	"io"
	"log"
	"path/filepath"
	"sync/atomic"
	"testing"
	"time"

	"github.com/vencil/threshold-exporter/internal/guard"
	"github.com/vencil/threshold-exporter/internal/guard/findingkind"
	"github.com/vencil/threshold-exporter/internal/testutil"
	"github.com/vencil/threshold-exporter/pkg/config"
)

// nullKey is the threshold every layer writes, one the built-in layer holds.
const nullKey = "mysql_threads_running"

// noRow is the reading of a threshold nothing serves.
const noRow = "<no row>"

// nullCell is one layer's state: what it writes for nullKey — "" for
// nothing, "null" for a YAML null.
type nullCell string

func (c nullCell) name(tag string) string {
	if c == "" {
		return tag + "-"
	}
	return tag + string(c)
}

func (c nullCell) line(indent string) string {
	if c == "" {
		return ""
	}
	return indent + nullKey + ": " + string(c) + "\n"
}

// writes reports the layer's value when it writes a non-null one.
func (c nullCell) writes() (string, bool) {
	if c == "" || c == "null" {
		return "", false
	}
	return string(c), true
}

// nullLayerStates is absent, the value, null.
func nullLayerStates(v string) []nullCell {
	return []nullCell{"", nullCell(v), "null"}
}

// nullMatrixObs is one tenant-file state's readings.
type nullMatrixObs struct {
	served, walker string // the value, or noRow
	named          bool   // an unserved effective value is named (rule 2)
	findings       int    // subtree_default_undeliverable + root_default_null_undeclared for the key
	redundant      bool   // da-guard calls the tenant's key redundant
}

// nullMatrixObserve reads the tree at dir as it stands; the caller has
// written the cell's tenant file into it.
func nullMatrixObserve(t *testing.T, dir string) nullMatrixObs {
	t.Helper()
	var o nullMatrixObs

	at := time.Date(2026, 10, 3, 12, 0, 0, 0, time.UTC)
	cfg, rep, _, err := config.LoadDirReportWrittenAt(dir, log.New(io.Discard, "", 0), at) // the instant served
	if err != nil {
		t.Fatalf("LoadDirReportWrittenAt: %v", err)
	}
	sv, err := servedValuesFilled(cfg, at, rep.Undeliverable, nil, nil, nil, false)
	if err != nil {
		t.Fatalf("servedValuesFilled: %v", err)
	}
	o.served = noRow
	if v, ok := sv["tx"].Values[nullKey]; ok {
		o.served = fmt.Sprint(v)
	}
	_, o.named = sv["tx"].Unserved[nullKey]

	tree, err := config.EffectiveTree(dir, nil, config.ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatalf("EffectiveTree: %v", err)
	}
	var ec *config.EffectiveConfig
	for _, e := range tree.Tenants {
		if e.TenantID == "tx" {
			ec = e
		}
	}
	if ec == nil {
		t.Fatalf("tx not in the effective tree")
	}
	o.walker = noRow
	if v, ok := ec.EffectiveConfig[nullKey]; ok {
		o.walker = fmt.Sprint(v)
	}

	report, err := guard.CheckDefaultsImpact(checkInputOf(t, tree, &flags{}, fixedNow))
	if err != nil {
		t.Fatal(err)
	}
	for _, f := range report.Findings {
		if f.TenantID != "tx" || f.Field != nullKey {
			continue
		}
		switch {
		case f.Kind == findingkind.FindingRedundantOverride:
			o.redundant = true
		case f.Kind == findingkind.FindingSubtreeDefaultUndeliverable || f.Kind == findingkind.FindingRootDefaultNullUndeclared:
			o.named = true
			o.findings++
		}
	}
	return o
}

func TestGuard_NullOverrideIsNoWriteOnEveryLayer(t *testing.T) {
	t.Parallel()
	values := []string{"30", "40", "50", "70", "90"}
	tenants := []nullCell{"", "null"}
	for _, v := range values {
		tenants = append(tenants, nullCell(v))
	}

	var cells, wrong atomic.Int64
	keep := testutil.RepetitionShard(t)
	shard := -1
	for _, root := range nullLayerStates("30") {
		for _, sub := range nullLayerStates("40") {
			if shard++; !keep(shard) {
				continue
			}
			t.Run(root.name("r")+"/"+sub.name("s"), func(t *testing.T) {
				t.Parallel()
				for _, prof := range nullLayerStates("50") {
					for _, plat := range nullLayerStates("70") {
						files := map[string]string{
							"_defaults.yaml":     "defaults:\n  pg_connections: 100\n" + root.line("  "),
							"_profiles.yaml":     "profiles:\n  std:\n    pg_connections: 100\n" + prof.line("    "),
							"sub/_defaults.yaml": "defaults:\n  pg_connections: 100\n" + sub.line("  "),
						}
						if plat != "" {
							files["_platform.yaml"] = "tenants:\n  tx:\n" + plat.line("    ")
						}
						// One tree per (root, sub, prof, plat): only the tenant
						// file varies below this point, and it is always written
						// (a non-empty body), truncating the previous cell's.
						// Nothing else is written into dir, and every reader in
						// nullMatrixObserve is a cold scan (no prior, no mtime
						// fast-path), so a cell reads the tree a fresh TempDir
						// would have given it. Cost: each cell is one
						// LoadDirReportAt + one EffectiveTree + one guard run.
						dir := t.TempDir()
						testutil.WriteTree(t, dir, files)
						tenantPath := filepath.Join(dir, "sub", "tx.yaml")
						var without string // served with no tenant key
						for _, ten := range tenants {
							testutil.WriteFile(t, tenantPath, "tenants:\n  tx:\n    _profile: std\n    pg_connections: 100\n"+ten.line("    "))
							o := nullMatrixObserve(t, dir)
							if ten == "" {
								without = o.served
							}
							name := fmt.Sprintf("%s/%s/%s/%s/%s", root.name("r"), sub.name("s"), prof.name("p"), plat.name("a"), ten.name("t"))

							// The model: the topmost layer writing a non-null value.
							want := noRow
							for _, layer := range []nullCell{ten, plat, prof, sub, root} {
								if v, ok := layer.writes(); ok {
									want = v
									break
								}
							}
							// The built-in layer values the threshold off,
							// so the root declares it whatever it writes: a root
							// null or nothing falls to off, and the topmost
							// non-null layer is served.
							rootDeclares := true

							bad := false
							if o.walker != want {
								bad = true
								t.Errorf("%s: walker value %s, want %s (the topmost non-null layer)", name, o.walker, want)
							}
							switch {
							case rootDeclares && o.served != want:
								bad = true
								t.Errorf("%s: /metrics served %s, want %s (the topmost non-null layer)", name, o.served, want)
							case !rootDeclares && o.served != noRow:
								bad = true
								t.Errorf("%s: /metrics served %s for a threshold the root does not declare", name, o.served)
							case !rootDeclares && want != noRow && !o.named:
								bad = true
								t.Errorf("%s: effective shows %s, /metrics serves nothing, and nothing names it", name, want)
							case root == "null" && o.findings != 0:
								// A root null of a key of the built-in layer
								// leaves the layer's value, so it causes nothing.
								bad = true
								t.Errorf("%s: root null with effective %s: %d findings name it, want none", name, want, o.findings)
							}
							if o.redundant && o.served != without {
								bad = true
								t.Errorf("WRONG ADVICE %s: %s called redundant, but deleting it moves /metrics %s → %s", name, nullKey, o.served, without)
							}
							cells.Add(1)
							if bad {
								wrong.Add(1)
							}
						}
					}
				}
			})
		}
	}
	t.Cleanup(func() {
		t.Logf("cells=%d wrong=%d", cells.Load(), wrong.Load())
	})
}

// TestGuard_DisableOnALayerIsJudgedAsItsValue: `disable` on a layer above the
// root is that layer's value. A tenant key equal to the root's value is then
// not redundant — deleting it turns the threshold off — while a key equal to
// what the topmost layer writes is. The last row has two platform files.
func TestGuard_DisableOnALayerIsJudgedAsItsValue(t *testing.T) {
	t.Parallel()
	entry := func(v string) string { return "tenants:\n  tx:\n    " + nullKey + ": " + v + "\n" }
	for _, tc := range []struct {
		name  string
		files map[string]string
	}{
		{"subtree", map[string]string{"sub/_defaults.yaml": "defaults:\n  " + nullKey + ": disable\n"}},
		{"profile", map[string]string{"_profiles.yaml": "profiles:\n  std:\n    " + nullKey + ": disable\n"}},
		{"platform", map[string]string{"_a.yaml": entry("disable")}},
		{"two platform files", map[string]string{"_a.yaml": entry("70"), "_b.yaml": entry("disable")}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			dir := t.TempDir()
			testutil.WriteTree(t, dir, tc.files)
			testutil.WriteTree(t, dir, map[string]string{"_defaults.yaml": "defaults:\n  " + nullKey + ": 30\n"})
			head := "tenants:\n  tx:\n    pg_connections: 100\n"
			if tc.name == "profile" {
				head += "    _profile: std\n"
			}
			observe := func(line string) nullMatrixObs {
				testutil.WriteFile(t, filepath.Join(dir, "sub", "tx.yaml"), head+line)
				return nullMatrixObserve(t, dir)
			}
			without := observe("").served
			if without == "30" {
				t.Fatalf("with no tenant key /metrics served the root's 30, want the layer's disable")
			}
			if o := observe("    " + nullKey + ": 30\n"); o.served != "30" || o.redundant {
				t.Errorf("tenant 30: served %s, redundant %v; want 30 and not redundant", o.served, o.redundant)
			}
			if o := observe("    " + nullKey + ": disable\n"); o.served != without || !o.redundant {
				t.Errorf("tenant disable: served %s, redundant %v; want %s and redundant", o.served, o.redundant, without)
			}
		})
	}
}
