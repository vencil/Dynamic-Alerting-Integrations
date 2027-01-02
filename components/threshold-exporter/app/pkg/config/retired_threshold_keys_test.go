package config

// retired_threshold_keys_test.go — the lookup over the registry's
// `retired_keys:`, on fixture tables, the generated table pinned to the registry,
// and what a retired key gets on the committed table (mysql_cpu).

import (
	"reflect"
	"sort"
	"strings"
	"testing"
)

var retiredFixtureTable = []retiredThresholdKey{
	{"fixture_old_conns", "fixture_new_conns", 3829, "fixture hint"},
	{"fixture_gone", "", 3829, "nothing replaces it"},
}

func TestRetiredThresholdIn_MatchesTheHeadExactly(t *testing.T) {
	t.Parallel()
	for key, want := range map[string]bool{
		"fixture_old_conns":                        true,
		`fixture_old_conns{db="a"}`:                true,
		"fixture_old_conns_critical":               true, // derived
		`fixture_old_conns_critical{d="a"}`:        true,
		"fixture_old_conns_critical_x":             false,
		"fixture_old_conns_x":                      false,
		"fixture_old":                              false,
		"fixture_new_conns":                        false,
		`fixture_new_conns{fixture_old_conns="x"}`: false,
	} {
		if _, got := retiredThresholdIn(retiredFixtureTable, key); got != want {
			t.Errorf("%q: retired=%v, want %v", key, got, want)
		}
	}
}

// `<old>_critical` is retired with `<old>` — naming `<replaced_by>_critical`, or nothing when nothing replaces the base.
// An entry for the `_critical` key itself wins.
func TestRetiredThresholdIn_CarriesABaseToItsCriticalTier(t *testing.T) {
	t.Parallel()
	r, ok := retiredThresholdIn(retiredFixtureTable, "fixture_old_conns_critical")
	if !ok || r.key != "fixture_old_conns_critical" || r.replacedBy != "fixture_new_conns_critical" {
		t.Fatalf("derived %+v %v", r, ok)
	}
	if r, ok := retiredThresholdIn(retiredFixtureTable, "fixture_gone_critical"); !ok || r.replacedBy != "" {
		t.Fatalf("derived without replacement %+v %v", r, ok)
	}
	own := append([]retiredThresholdKey{{"fixture_old_conns_critical", "other_key", 7, "own"}}, retiredFixtureTable...)
	if r, _ := retiredThresholdIn(own, "fixture_old_conns_critical"); r.replacedBy != "other_key" || r.tracking != 7 {
		t.Fatalf("own entry lost to the derived one: %+v", r)
	}
}

func TestRetiredThresholdText_NamesTheReplacement(t *testing.T) {
	t.Parallel()
	r, _ := retiredThresholdIn(retiredFixtureTable, "fixture_old_conns")
	if got := r.text(); !strings.Contains(got, "`fixture_new_conns`") || !strings.Contains(got, "#3829") ||
		!strings.Contains(got, "fixture hint") {
		t.Fatalf("text %q", got)
	}
	r, _ = retiredThresholdIn(retiredFixtureTable, "fixture_gone")
	if got := r.text(); !strings.Contains(got, "no replacement") || !strings.Contains(got, "nothing replaces it") {
		t.Fatalf("text %q", got)
	}
}

func TestParseRetiredFixture(t *testing.T) {
	t.Parallel()
	got := parseRetiredFixture("a_old:a_new:12,b_old::34")
	want := []retiredThresholdKey{{"a_old", "a_new", 12, "test fixture entry"}, {"b_old", "", 34, "test fixture entry"}}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %+v", got)
	}
	if parseRetiredFixture("") != nil {
		t.Fatal("empty fixture adds entries")
	}
	for _, bad := range []string{"a_old:a_new", "a_old:a_new:x", ":a_new:1", "a_old:a_new:0"} {
		func() {
			defer func() {
				if recover() == nil {
					t.Errorf("%q: no panic", bad)
				}
			}()
			parseRetiredFixture(bad)
		}()
	}
}

// TestRetiredThresholdKeysPinnedToRegistry: the generated table equals the
// registry's `retired_keys:` (check_threshold_registry.py --ci checks the
// file's bytes; this checks what the package reads, a hand edit included).
func TestRetiredThresholdKeysPinnedToRegistry(t *testing.T) {
	t.Parallel()
	doc := loadRegistryDoc(t)
	var want []retiredThresholdKey
	for k, e := range doc.RetiredKeys {
		r := retiredThresholdKey{key: k, tracking: e.Tracking, hint: e.Hint}
		if e.ReplacedBy != nil {
			r.replacedBy = *e.ReplacedBy
		}
		want = append(want, r)
	}
	got := append([]retiredThresholdKey(nil), retiredThresholdKeys...)
	for _, s := range [][]retiredThresholdKey{want, got} {
		sort.Slice(s, func(i, j int) bool { return s[i].key < s[j].key })
	}
	if len(want) == 0 && len(got) == 0 {
		return
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("retiredThresholdKeys (generated) != registry retired_keys\n  Go      : %+v\n  registry: %+v\n"+
			"fix: python3 scripts/tools/lint/check_threshold_registry.py --regen", got, want)
	}
}

// mysql_cpu 已退役：每一種寫法都由登錄表點名新鍵，新鍵本身不是退役鍵。
func TestRetiredThresholdHint_MysqlCPUNamesThreadsRunning(t *testing.T) {
	t.Parallel()
	for key, want := range map[string]string{
		"mysql_cpu":                  "`mysql_threads_running`",
		`mysql_cpu{db="a"}`:          "`mysql_threads_running`",
		"mysql_cpu_critical":         "`mysql_threads_running_critical`",
		`mysql_cpu_critical{db="a"}`: "`mysql_threads_running_critical`",
	} {
		if got := RetiredThresholdHint(key); !strings.Contains(got, want) || !strings.Contains(got, "#1231") {
			t.Errorf("RetiredThresholdHint(%q) = %q, want it to name %s and #1231", key, got, want)
		}
	}
	for _, key := range []string{"mysql_threads_running", "mysql_threads_running_critical", "mysql_cpu_util"} {
		if got := RetiredThresholdHint(key); got != "" {
			t.Errorf("RetiredThresholdHint(%q) = %q, want none: not a retired key", key, got)
		}
	}
}

// 租戶、平台 `tenants:`、profile、子目錄層寫的 mysql_cpu（含 _critical 與維度）
// 一列都不送，也不改到 mysql_threads_running 的值：租戶拿到的仍是根層的 30。
func TestRetiredKey_MysqlCPUIsServedByNothing(t *testing.T) {
	t.Parallel()
	const root = "dimensions:\n  mysql_threads_running: [db]\ndefaults:\n  mysql_threads_running: 30\n"
	body := func(indent string) string {
		return indent + "mysql_cpu: 40\n" + indent + "mysql_cpu_critical: 90\n" +
			indent + "'mysql_cpu{db=\"a\"}': 50\n" + indent + "'mysql_cpu_critical{db=\"a\"}': 95\n"
	}
	const bare = "tenants:\n  tx: {}\n"
	for name, files := range map[string]map[string]string{
		"tenant":   {"_defaults.yaml": root, "t.yaml": "tenants:\n  tx:\n" + body("    ")},
		"platform": {"_defaults.yaml": root, "_platform.yaml": "tenants:\n  tx:\n" + body("    "), "t.yaml": bare},
		"profile": {"_defaults.yaml": root, "_profiles.yaml": "profiles:\n  p:\n" + body("    "),
			"t.yaml": "tenants:\n  tx:\n    _profile: p\n"},
		"subtree": {"_defaults.yaml": root, "sub/_defaults.yaml": "defaults:\n" + body("  "), "sub/t.yaml": bare},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			var got []string
			for _, r := range offRows(loadTree(t, files), "tx", "mysql", fixedNow) {
				if strings.HasPrefix(r, "mysql_cpu") || strings.HasPrefix(r, "mysql_threads_running") {
					got = append(got, r)
				}
			}
			if want := []string{"mysql_threads_running warning 30"}; !reflect.DeepEqual(got, want) {
				t.Errorf("rows %v, want %v", got, want)
			}
		})
	}
}

// TestRetiredThresholdKeyOf_AgreesWithTheHint: the metric's lookup and the
// verdict's pick the same keys, and name an entry of the closed set.
func TestRetiredThresholdKeyOf_AgreesWithTheHint(t *testing.T) {
	t.Parallel()
	known := map[string]bool{}
	for _, k := range RetiredThresholdKeys() {
		known[k] = true
	}
	for k := range known {
		for _, spelled := range []string{k, k + "_critical", k + `{queue="a"}`, k + "_x", "x" + k} {
			got := RetiredThresholdKeyOf(spelled)
			if (got != "") != (RetiredThresholdHint(spelled) != "") {
				t.Errorf("RetiredThresholdKeyOf(%q) = %q, hint %q: the two disagree", spelled, got, RetiredThresholdHint(spelled))
			}
		}
		want := k
		if known[k+"_critical"] {
			want = k + "_critical"
		}
		if got := RetiredThresholdKeyOf(k + "_critical"); got != want {
			t.Errorf("RetiredThresholdKeyOf(%q) = %q, want %q", k+"_critical", got, want)
		}
	}
}
