package logprojection

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/testutil"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

const ledger = "schema_version: v1\nnext_account_id: 1003\nallocations:\n  t1: 1000\n  t2: 1001\n  t3: 1002\n"

func writeTree(t *testing.T, files map[string]string) *cfg.ThresholdConfig {
	t.Helper()
	dir := t.TempDir()
	files["_defaults.yaml"] = "defaults:\n  cpu: 80\n"
	for name, text := range files {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(text), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	c, failed, err := cfg.LoadDirAt(dir, nil, fixedLoadAt)
	if err != nil || len(failed) > 0 {
		t.Fatalf("LoadDirAt: %v %v", err, failed)
	}
	return c
}

func tenantFile(id, flag string) string {
	s := "tenants:\n  " + id + ":\n    cpu: 70\n"
	if flag != "" {
		s += "    _log_projection: " + flag + "\n"
	}
	return s
}

func ids(ps []Projection) map[string]uint32 {
	out := map[string]uint32{}
	for _, p := range ps {
		out[p.TenantID] = p.AccountID
	}
	return out
}

func TestFlagOf(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		val    string
		on, ok bool
	}{{"enable", true, true}, {"disable", false, true}, {"", false, true},
		{"Enable", false, false}, {"true", false, false}, {"yes", false, false}, {" enable", false, false}} {
		on, ok := FlagOf(cfg.ScheduledValue{Default: tc.val})
		if on != tc.on || ok != tc.ok {
			t.Errorf("FlagOf(%q) = %v,%v; want %v,%v", tc.val, on, ok, tc.on, tc.ok)
		}
	}
}

// TestFlagWordsMatchTheSchema: the schema's enum and FlagOf say the same.
func TestFlagWordsMatchTheSchema(t *testing.T) {
	t.Parallel()
	for _, rel := range []string{"tenant-config.schema.json", "platform-defaults.schema.json"} {
		raw, err := os.ReadFile(filepath.Join(testutil.RepoRoot(t), "docs", "schemas", rel))
		if err != nil {
			t.Fatal(err)
		}
		var enum []any
		var find func(any)
		find = func(v any) {
			switch m := v.(type) {
			case map[string]any:
				if e, ok := m[FlagKey].(map[string]any); ok && enum == nil {
					enum, _ = e["enum"].([]any)
				}
				for _, c := range m {
					find(c)
				}
			case []any:
				for _, c := range m {
					find(c)
				}
			}
		}
		var doc any
		if err := json.Unmarshal(raw, &doc); err != nil {
			t.Fatal(err)
		}
		find(doc)
		want := []any{FlagEnable, FlagDisable, nil}
		if !reflect.DeepEqual(enum, want) {
			t.Errorf("%s: %s enum %v, FlagOf reads %v", rel, FlagKey, enum, want)
		}
	}
}

func TestCompute_ProjectsFlaggedTenantsWithAnAccount(t *testing.T) {
	t.Parallel()
	c := writeTree(t, map[string]string{
		"t1.yaml": tenantFile("t1", "enable"),
		"t2.yaml": tenantFile("t2", "disable"),
		"t3.yaml": tenantFile("t3", ""),
		"t4.yaml": tenantFile("t4", "enable"), // no account
		"t5.yaml": tenantFile("t5", "on"),     // a word FlagOf does not read
	})
	res, err := Compute(map[string][]byte{"_account_registry.yaml": []byte(ledger)}, c)
	if err != nil {
		t.Fatal(err)
	}
	if got := ids(res.Projections); !reflect.DeepEqual(got, map[string]uint32{"t1": 1000}) {
		t.Errorf("projections %v", got)
	}
	want := []Finding{{"t4", ReasonNoAccount}, {"t5", ReasonFlagUnread}}
	if !reflect.DeepEqual(res.Findings, want) {
		t.Errorf("findings %v, want %v", res.Findings, want)
	}
}

// The root platform file's `tenants:` entry is a layer the flag is read from;
// the tenant file wins over it.
func TestCompute_ReadsThePlatformTenantsLayer(t *testing.T) {
	t.Parallel()
	c := writeTree(t, map[string]string{
		"_platform.yaml": "tenants:\n  t1:\n    _log_projection: enable\n  t2:\n    _log_projection: enable\n",
		"t1.yaml":        tenantFile("t1", ""),
		"t2.yaml":        tenantFile("t2", "disable"),
	})
	res, err := Compute(map[string][]byte{"_account_registry.yaml": []byte(ledger)}, c)
	if err != nil {
		t.Fatal(err)
	}
	if got := ids(res.Projections); !reflect.DeepEqual(got, map[string]uint32{"t1": 1000}) {
		t.Errorf("projections %v", got)
	}
}

// A profile a tenant names is a layer too (the exporter's reading of the
// tenant holds it); the tenant's own value wins over it.
func TestCompute_ReadsTheProfileLayer(t *testing.T) {
	t.Parallel()
	c := writeTree(t, map[string]string{
		"_profiles.yaml": "profiles:\n  logs:\n    _log_projection: enable\n",
		"t1.yaml":        "tenants:\n  t1:\n    cpu: 70\n    _profile: logs\n",
		"t2.yaml":        "tenants:\n  t2:\n    cpu: 70\n    _profile: logs\n    _log_projection: disable\n",
	})
	res, err := Compute(map[string][]byte{"_account_registry.yaml": []byte(ledger)}, c)
	if err != nil {
		t.Fatal(err)
	}
	if got := ids(res.Projections); !reflect.DeepEqual(got, map[string]uint32{"t1": 1000}) {
		t.Errorf("projections %v", got)
	}
}

func TestCompute_ADamagedRecordIsAnError(t *testing.T) {
	t.Parallel()
	c := writeTree(t, map[string]string{"t1.yaml": tenantFile("t1", "enable")})
	for name, state := range map[string]map[string][]byte{
		"ledger two tenants one id": {"_account_registry.yaml": []byte(
			"schema_version: v1\nnext_account_id: 1002\nallocations:\n  t1: 1000\n  t2: 1000\n")},
		"ledger newer schema": {"_account_registry.yaml": []byte("schema_version: v2\nnext_account_id: 1001\nallocations: {t1: 1000}\n")},
		"visibility no fields key": {"_account_registry.yaml": []byte(ledger),
			"_log_visibility.t1.yaml": []byte("other: 1\n")},
		"visibility unknown field": {"_account_registry.yaml": []byte(ledger),
			"_log_visibility.t1.yaml": []byte("fields: [upstream]\n")},
	} {
		if _, err := Compute(state, c); !errors.Is(err, ErrInput) {
			t.Errorf("%s: err %v, want ErrInput", name, err)
		}
	}
}

func TestCompute_CarriesTheVisibilitySelection(t *testing.T) {
	t.Parallel()
	c := writeTree(t, map[string]string{"t1.yaml": tenantFile("t1", "enable"), "t2.yaml": tenantFile("t2", "enable")})
	res, err := Compute(map[string][]byte{"_account_registry.yaml": []byte(ledger),
		"_log_visibility.t2.yaml": []byte("fields: [status]\n"),
		"_log_visibility.t1.yaml": []byte("fields: null\n")}, c)
	if err != nil {
		t.Fatal(err)
	}
	if res.Projections[0].VisibleFields != nil {
		t.Errorf("t1 made no selection, got %v", *res.Projections[0].VisibleFields)
	}
	if v := res.Projections[1].VisibleFields; v == nil || !reflect.DeepEqual(*v, []string{"status"}) {
		t.Errorf("t2 selection %v", v)
	}
}

func TestConflicts(t *testing.T) {
	t.Parallel()
	seen := map[string]uint32{"t1": 1000, "t2": 1001}
	next := []Projection{{TenantID: "t1", AccountID: 1000}, {TenantID: "t2", AccountID: 1005},
		{TenantID: "t3", AccountID: 1002}, {TenantID: "t4", AccountID: 1000}}
	want := []string{"AccountID 1000 belonged to tenant t1, now t4", "tenant t2 had AccountID 1001, now 1005"}
	if got := Conflicts(seen, next); !reflect.DeepEqual(got, want) {
		t.Errorf("%v", got)
	}
	if got := Conflicts(nil, next); got != nil {
		t.Errorf("%v", got)
	}
}

// #4212 review: a state without the ledger is not "nobody has an id".
func TestCompute_AMissingLedgerIsAnErrorWhenAFlagIsOn(t *testing.T) {
	t.Parallel()
	on := writeTree(t, map[string]string{"t1.yaml": tenantFile("t1", "enable")})
	if _, err := Compute(map[string][]byte{}, on); !errors.Is(err, ErrInput) {
		t.Errorf("err %v", err)
	}
	off := writeTree(t, map[string]string{"t1.yaml": tenantFile("t1", "disable")})
	if res, err := Compute(map[string][]byte{}, off); err != nil || len(res.Projections) != 0 {
		t.Errorf("%+v %v", res, err)
	}
}

// #4212 review: conf.d admits any `tenants:` key; one that breaks the
// tenant-id rule is never written into Vector's config.
func TestCompute_AnInvalidTenantIDIsNotProjected(t *testing.T) {
	t.Parallel()
	c := writeTree(t, map[string]string{"t1.yaml": "tenants:\n  \"a$HOME\":\n    _log_projection: enable\n"})
	res, err := Compute(map[string][]byte{"_account_registry.yaml": []byte(
		"schema_version: v1\nnext_account_id: 1001\nallocations:\n  \"a$HOME\": 1000\n")}, c)
	if err != nil {
		t.Fatal(err)
	}
	if len(res.Projections) != 0 || len(res.Findings) != 1 || res.Findings[0].Reason != ReasonTenantIDInvalid {
		t.Errorf("%+v", res)
	}
	if _, _, err := Render(template(t), []Projection{{TenantID: "a$HOME", AccountID: 1000}}); err == nil {
		t.Error("Render took an invalid tenant id")
	}
}

func template(t *testing.T) []byte {
	t.Helper()
	b, err := os.ReadFile(filepath.Join("testdata", "template.yaml"))
	if err != nil {
		t.Fatal(err)
	}
	return b
}

func TestRender_FillsEveryPlaceholder(t *testing.T) {
	t.Parallel()
	sel := []string{"status", "path"}
	out, hash, err := Render(template(t), []Projection{{TenantID: "t1", AccountID: 1000}, {TenantID: "t2", AccountID: 1001, VisibleFields: &sel}})
	if err != nil {
		t.Fatal(err)
	}
	s := string(out)
	if len(hash) != 16 || !strings.Contains(s, "config_hash: "+hash) {
		t.Errorf("hash %q not in the config:\n%s", hash, s)
	}
	for _, want := range []string{
		`account_map = {"t1":1000,"t2":1001}`,
		`visible_map = {"t2":["status","path"]}`,
		// The tenant plane is one sink whatever the tenants: the header is
		// rendered per event by Vector, not here.
		"  vl_tenant:\n", `AccountID: "0{{ account_id }}"`,
	} {
		if !strings.Contains(s, want) {
			t.Errorf("output lacks %q:\n%s", want, s)
		}
	}
	if strings.Contains(s, placeholderPrefix) {
		t.Errorf("placeholder left:\n%s", s)
	}
}

// No tenant: the map is empty and the config is otherwise the same, so
// tenant_project aborts every row and the tenant sink receives none.
func TestRender_NoTenantIsAnEmptyMap(t *testing.T) {
	t.Parallel()
	none, _, err := Render(template(t), nil)
	if err != nil {
		t.Fatal(err)
	}
	one, _, err := Render(template(t), []Projection{{TenantID: "t1", AccountID: 1000}})
	if err != nil {
		t.Fatal(err)
	}
	s := string(none)
	if !strings.Contains(s, "account_map = {}") || !strings.Contains(s, "  vl_tenant:\n") {
		t.Errorf("%s", s)
	}
	// Only the map line and the hash differ.
	diff := 0
	a, b := strings.Split(s, "\n"), strings.Split(string(one), "\n")
	if len(a) != len(b) {
		t.Fatalf("line counts %d and %d", len(a), len(b))
	}
	for i := range a {
		if a[i] != b[i] {
			diff++
		}
	}
	if diff != 2 {
		t.Errorf("%d lines differ, want 2 (the map and the hash)", diff)
	}
}

func TestRender_RefusesABrokenTemplate(t *testing.T) {
	t.Parallel()
	for name, tpl := range map[string]string{
		"no account map":       "h: __DA_CONFIG_HASH__\nsinks:\n  vl_tenant: {type: blackhole}\n",
		"misspelt placeholder": "h: __DA_CONFIG_HASH__\na: '__DA_ACCOUNT_MAP__ __DA_ACOUNT_MAP__'\n",
		"not a mapping":        "- a\n",
		"alias":                "h: __DA_CONFIG_HASH__\nx: &a {k: v}\na: '__DA_ACCOUNT_MAP__'\nc: *a\n",
		"no config hash":       "a: '__DA_ACCOUNT_MAP__'\n",
		"config hash twice":    "h: __DA_CONFIG_HASH__\ng: __DA_CONFIG_HASH__\na: '__DA_ACCOUNT_MAP__'\n",
		// An older chart's per-tenant marker, in a key or in a value: such
		// a template filled here would project no tenant at all.
		"old per-tenant key":   "h: __DA_CONFIG_HASH__\na: '__DA_ACCOUNT_MAP__'\nc___DA_ACCOUNT_ID__: 1\n",
		"old per-tenant value": "h: __DA_CONFIG_HASH__\na: '__DA_ACCOUNT_MAP__'\nb: 'x == __DA_ACCOUNT_ID__'\n",
		// Vector keeps one of two same-named sinks; which one is not ours to
		// pick, so a template that names a key twice is refused.
		"duplicate sink key": "h: __DA_CONFIG_HASH__\na: '__DA_ACCOUNT_MAP__'\nsinks:\n  vl_tenant: {type: http}\n  vl_tenant: {type: blackhole}\n",
	} {
		for _, ps := range [][]Projection{
			nil,
			{{TenantID: "t1", AccountID: 1000}},
			{{TenantID: "t1", AccountID: 1000}, {TenantID: "t2", AccountID: 1001}},
		} {
			if _, _, err := Render([]byte(tpl), ps); err == nil {
				t.Errorf("%s with %d tenant(s): rendered", name, len(ps))
			}
		}
	}
}

// A template of an older chart is refused by name, so the operator reading the
// generator's log learns which side to upgrade.
func TestRender_NamesAnOlderChartsTemplate(t *testing.T) {
	t.Parallel()
	_, _, err := Render([]byte("h: __DA_CONFIG_HASH__\na: '__DA_ACCOUNT_MAP__'\nvl_tenant___DA_ACCOUNT_ID__: 1\n"),
		[]Projection{{TenantID: "t1", AccountID: 1000}})
	if err == nil || !strings.Contains(err.Error(), removedAccountID) || !strings.Contains(err.Error(), "before 0.16.0") {
		t.Errorf("err = %v", err)
	}
}

// The hash follows the config: equal inputs, equal hash; another tenant,
// another hash.
func TestRender_TheHashFollowsTheConfig(t *testing.T) {
	t.Parallel()
	ps := []Projection{{TenantID: "t1", AccountID: 1000}}
	_, h1, err1 := Render(template(t), ps)
	_, h2, err2 := Render(template(t), ps)
	_, h3, err3 := Render(template(t), append(ps, Projection{TenantID: "t2", AccountID: 1001}))
	if err1 != nil || err2 != nil || err3 != nil {
		t.Fatal(err1, err2, err3)
	}
	if h1 != h2 || h1 == h3 {
		t.Errorf("hashes %s %s %s", h1, h2, h3)
	}
}

// ── Runner ─────────────────────────────────────────────────────────────

type fakeInputs struct {
	state    map[string][]byte
	stateErr error
	c        *cfg.ThresholdConfig
}

func (f *fakeInputs) source() Source {
	return Source{
		State: func(context.Context) (map[string][]byte, error) { return f.state, f.stateErr },
		Confd: func(context.Context) (*cfg.ThresholdConfig, error) { return f.c, nil },
	}
}

// memStore is a Store in memory, with the compare-and-swap of the real one.
type memStore struct {
	cur     Stored
	version int
	getErr  error
	puts    int
	limit   int // Bytes' limit; 0: MaxBytes
}

func (m *memStore) Bytes(_, next Stored) (int, int, error) {
	limit := m.limit
	if limit == 0 {
		limit = MaxBytes
	}
	return len(next.Config) + len(next.Accounts), limit, nil
}

func (m *memStore) Get(context.Context) (Stored, error) {
	if m.getErr != nil {
		return Stored{}, m.getErr
	}
	st := m.cur
	st.handle = m.version
	return st, nil
}

func (m *memStore) Put(_ context.Context, prev, next Stored) error {
	if prev.handle != m.version {
		return errors.New("conflict")
	}
	m.cur = Stored{Config: next.Config, Hash: next.Hash, Accounts: next.Accounts}
	m.version++
	m.puts++
	return nil
}

func newRunner(t *testing.T, in *fakeInputs) (*Runner, *memStore) {
	t.Helper()
	st := &memStore{}
	return &Runner{Source: in.source(), Template: template(t), Out: st}, st
}

func metricsText(r *Runner) string {
	var b strings.Builder
	r.WriteMetrics(&b)
	return b.String()
}

func TestRunner_KeepsTheLastResultWhenAnInputFails(t *testing.T) {
	t.Parallel()
	in := &fakeInputs{state: map[string][]byte{"_account_registry.yaml": []byte(ledger)},
		c: writeTree(t, map[string]string{"t1.yaml": tenantFile("t1", "enable")})}
	r, st := newRunner(t, in)
	if err := r.Once(context.Background()); err != nil {
		t.Fatal(err)
	}
	good := string(st.cur.Config)
	in.stateErr = errors.New("api down")
	if err := r.Once(context.Background()); err == nil {
		t.Fatal("a failed read reported success")
	}
	in.stateErr = nil
	in.state = map[string][]byte{"_account_registry.yaml": []byte("schema_version: v1\nnext_account_id: 1001\nallocations: {t1: 1000, t2: 1000}\n")}
	if err := r.Once(context.Background()); err == nil {
		t.Fatal("a damaged ledger reported success")
	}
	if got := string(st.cur.Config); got != good {
		t.Errorf("the config moved:\n%s", got)
	}
	if m := metricsText(r); !strings.Contains(m, `da_log_projection_read_failures_total{source="state"} 2`) ||
		!strings.Contains(m, `da_log_projection_config_info{config_hash="`+st.cur.Hash+`"} 1`) {
		t.Errorf("metrics:\n%s", m)
	}
}

// Only an output holding no config gets the template with no tenant; a
// config already there (a run before this process) is never replaced by it.
func TestRunner_EmptyFallback(t *testing.T) {
	t.Parallel()
	in := &fakeInputs{stateErr: errors.New("api down"), c: writeTree(t, map[string]string{"t1.yaml": tenantFile("t1", "enable")})}
	r, st := newRunner(t, in)
	_ = r.Once(context.Background())
	if s := string(st.cur.Config); !strings.Contains(s, "account_map = {}") || !strings.Contains(s, "config_hash: "+st.cur.Hash) {
		t.Errorf("no empty fallback:\n%s", s)
	}
	// Anchored on the newlines: the HELP line also holds "…empty_fallback 1".
	if m := metricsText(r); !strings.Contains(m, "\nda_log_projection_empty_fallback 1\n") {
		t.Errorf("metrics:\n%s", m)
	}
	if string(st.cur.Accounts) != "{}\n" {
		t.Errorf("the fallback wrote no record: %q", st.cur.Accounts)
	}
	// A restarted generator finds the fallback in force and still reports it.
	restarted := &Runner{Source: in.source(), Template: template(t), Out: st}
	_ = restarted.Once(context.Background())
	if m := metricsText(restarted); !strings.Contains(m, "\nda_log_projection_empty_fallback 1\n") {
		t.Errorf("after a restart:\n%s", m)
	}
	r2, st2 := newRunner(t, in)
	st2.cur = Stored{Config: []byte("kept\n"), Hash: "k", Accounts: []byte("{}\n")}
	_ = r2.Once(context.Background())
	if s := string(st2.cur.Config); s != "kept\n" || st2.puts != 0 {
		t.Errorf("an existing config was replaced:\n%s", s)
	}
	if m := metricsText(r2); !strings.Contains(m, `da_log_projection_config_info{config_hash="k"} 1`) {
		t.Errorf("the hash of the config in force is not reported:\n%s", m)
	}
	if m := metricsText(r2); !strings.Contains(m, "\nda_log_projection_empty_fallback 0\n") {
		t.Errorf("a config that is not the fallback reported as one:\n%s", m)
	}
}

func TestRunner_RefusesAMovedAccount(t *testing.T) {
	t.Parallel()
	in := &fakeInputs{state: map[string][]byte{"_account_registry.yaml": []byte(ledger)},
		c: writeTree(t, map[string]string{"t1.yaml": tenantFile("t1", "enable")})}
	r, st := newRunner(t, in)
	if err := r.Once(context.Background()); err != nil {
		t.Fatal(err)
	}
	in.state = map[string][]byte{"_account_registry.yaml": []byte("schema_version: v1\nnext_account_id: 1010\nallocations: {t1: 1009}\n")}
	if err := r.Once(context.Background()); err == nil || !strings.Contains(err.Error(), "t1") {
		t.Fatalf("err %v", err)
	}
	if !strings.Contains(string(st.cur.Config), `"t1":1000`) {
		t.Error("the moved account was written")
	}
}

// #4212 review: the guard remembers every AccountID it wrote, across a run
// that read no ledger and across a restart: the record is in the output, so
// a new Runner on the same output still refuses.
func TestRunner_RefusesAMovedAccountAfterAGapAndARestart(t *testing.T) {
	t.Parallel()
	in := &fakeInputs{state: map[string][]byte{"_account_registry.yaml": []byte(ledger)},
		c: writeTree(t, map[string]string{"t1.yaml": tenantFile("t1", "enable")})}
	r, st := newRunner(t, in)
	if err := r.Once(context.Background()); err != nil {
		t.Fatal(err)
	}
	in.state = map[string][]byte{}
	if err := r.Once(context.Background()); err == nil {
		t.Fatal("a state without the ledger was used")
	}
	moved := map[string][]byte{"_account_registry.yaml": []byte("schema_version: v1\nnext_account_id: 1010\nallocations: {t1: 1009}\n")}
	in.state = moved
	if err := r.Once(context.Background()); err == nil {
		t.Fatal("a moved id was written after the gap")
	}
	restarted := &Runner{Source: in.source(), Template: template(t), Out: st}
	if err := restarted.Once(context.Background()); err == nil || !strings.Contains(err.Error(), "had AccountID 1000") {
		t.Fatalf("after a restart: %v", err)
	}
	if !strings.Contains(string(st.cur.Config), `"t1":1000`) {
		t.Error("the moved account was written")
	}
	// An id another tenant held is refused too.
	in.state = map[string][]byte{"_account_registry.yaml": []byte("schema_version: v1\nnext_account_id: 1002\nallocations: {t1: 1001, t2: 1000}\n")}
	in.c = writeTree(t, map[string]string{"t2.yaml": tenantFile("t2", "enable")})
	if err := restarted.Once(context.Background()); err == nil || !strings.Contains(err.Error(), "belonged to tenant t1") {
		t.Fatalf("reused id: %v", err)
	}
}

// A damaged record in the output is a read failure of the output: nothing is
// written, since the guard cannot tell what was written before.
func TestRunner_ADamagedRecordWritesNothing(t *testing.T) {
	t.Parallel()
	in := &fakeInputs{state: map[string][]byte{"_account_registry.yaml": []byte(ledger)},
		c: writeTree(t, map[string]string{"t1.yaml": tenantFile("t1", "enable")})}
	for name, rec := range map[string][]byte{
		"wrong type": []byte(`{"t1":"x"}`),
		"null":       []byte("null\n"),
		"two values": []byte(`{"t1":1000} {"t1":5}`),
		// A config with no record: the record was lost (the ConfigMap
		// replaced, the key removed), not "nothing written yet".
		"missing": nil,
	} {
		r, st := newRunner(t, in)
		st.cur = Stored{Config: []byte("kept\n"), Hash: "k", Accounts: rec}
		if err := r.Once(context.Background()); err == nil || st.puts != 0 {
			t.Errorf("%s: err %v, puts %d", name, err, st.puts)
		}
		if m := metricsText(r); !strings.Contains(m, `da_log_projection_read_failures_total{source="output"} 1`) {
			t.Errorf("%s: metrics:\n%s", name, m)
		}
	}
}

// Another writer between this run's read and its write: the write is
// refused, nothing of this run lands, and the failure is counted.
func TestRunner_AWriteOverAnotherWriterIsRefused(t *testing.T) {
	t.Parallel()
	in := &fakeInputs{state: map[string][]byte{"_account_registry.yaml": []byte(ledger)},
		c: writeTree(t, map[string]string{"t1.yaml": tenantFile("t1", "enable")})}
	st := &racingStore{}
	r := &Runner{Source: in.source(), Template: template(t), Out: st}
	if err := r.Once(context.Background()); err == nil || !strings.Contains(err.Error(), "conflict") {
		t.Fatalf("err %v", err)
	}
	if string(st.cur.Config) != "theirs\n" {
		t.Errorf("the other writer's config was overwritten:\n%s", st.cur.Config)
	}
	if m := metricsText(r); !strings.Contains(m, "da_log_projection_write_failures_total 1") {
		t.Errorf("metrics:\n%s", m)
	}
}

// A result over the output's limit is never sent: the API server would
// refuse every write of it. The last result stays, the refusal is counted
// apart from failed writes, and the size is reported on every run, so the
// warning comes before the refusal.
func TestRunner_AResultOverTheOutputLimitIsRefused(t *testing.T) {
	t.Parallel()
	in := &fakeInputs{state: map[string][]byte{"_account_registry.yaml": []byte(ledger)},
		c: writeTree(t, map[string]string{"t1.yaml": tenantFile("t1", "enable")})}
	r, st := newRunner(t, in)
	if err := r.Once(context.Background()); err != nil {
		t.Fatal(err)
	}
	size := len(st.cur.Config) + len(st.cur.Accounts)
	if m := metricsText(r); !strings.Contains(m, fmt.Sprintf("da_log_projection_output_bytes %d\n", size)) ||
		!strings.Contains(m, "da_log_projection_output_limit_bytes "+fmtFloat(MaxBytes)+"\n") {
		t.Fatalf("metrics:\n%s", m)
	}
	good, puts := string(st.cur.Config), st.puts
	st.limit = size // the result in force fits exactly; one more tenant does not
	in.c = writeTree(t, map[string]string{"t1.yaml": tenantFile("t1", "enable"), "t2.yaml": tenantFile("t2", "enable")})
	err := r.Once(context.Background())
	if err == nil || !strings.Contains(err.Error(), "over its limit") {
		t.Fatalf("err %v", err)
	}
	if string(st.cur.Config) != good || st.puts != puts {
		t.Errorf("a result over the limit was written")
	}
	m := metricsText(r)
	if !strings.Contains(m, `da_log_projection_refused_total{reason="too_large"} 1`) ||
		!strings.Contains(m, "da_log_projection_write_failures_total 0") ||
		strings.Contains(m, fmt.Sprintf("da_log_projection_output_bytes %d\n", size)) {
		t.Errorf("metrics:\n%s", m)
	}
}

// racingStore lets another writer in between every Get and Put.
type racingStore struct{ memStore }

func (s *racingStore) Get(ctx context.Context) (Stored, error) {
	st, err := s.memStore.Get(ctx)
	s.cur = Stored{Config: []byte("theirs\n"), Hash: "theirs"}
	s.version++
	return st, err
}

// A run whose result is already in the output writes nothing: every write
// is a ConfigMap update every Vector pod's kubelet then syncs.
func TestRunner_AnUnchangedResultIsNotWrittenAgain(t *testing.T) {
	t.Parallel()
	in := &fakeInputs{state: map[string][]byte{"_account_registry.yaml": []byte(ledger)},
		c: writeTree(t, map[string]string{"t1.yaml": tenantFile("t1", "enable")})}
	r, st := newRunner(t, in)
	for i := 0; i < 3; i++ {
		if err := r.Once(context.Background()); err != nil {
			t.Fatal(err)
		}
	}
	if st.puts != 1 {
		t.Errorf("%d writes for one result", st.puts)
	}
}
