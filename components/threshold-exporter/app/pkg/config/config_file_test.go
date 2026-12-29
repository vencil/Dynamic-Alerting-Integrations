package config

// config_file_test.go — the differential pin for ParseConfigFile, the ONE
// decode of a conf.d file.
//
// Two claims, over one variant corpus:
//
//  1. ParseConfigFile is parse-tree's verdict (ADR-203 step 6: a file
//     parsetree.Parse refuses is refused with its kind, whatever yaml.v3
//     would answer), then a plain yaml.Unmarshal into ThresholdConfig — the
//     flat plane's historical decode — for accept/reject AND for the decoded
//     content, with TWO listed exceptions: a value written as null is no
//     write (a `defaults:` key, and a threshold key of a `tenants:` /
//     `profiles:` body), and a `defaults:` spelling that the file does not
//     write (±Inf, NaN) beside another spelling of the same threshold that
//     it does write is dropped. And one rule for every row:
//     a `defaults:` value is its text through parseThresholdNumber, not
//     yaml.v3's float64 — a value it refuses is refusedDefault(its reason), and no
//     longer the whole file's error (oracleDefaults). The oracle is written out here rather
//     than calling ParseConfigFile twice, so the SSOT cannot drift from it
//     quietly; the exceptions are the explicit per-row list decodeDrops, not
//     a call into the code under test.
//  2. The walker (ScanDirTree) judges each file by that decode: ParseFailed
//     iff the oracle errors, TenantIDs == the sorted keys of the oracle's
//     Tenants, and TreeScan.Partials holds exactly the oracle's value.
//
// ⛔ Claim 2 is the one with detection power. Putting the walker back on its
// pre-decode (`tenants:` into map[string]yaml.Node) reddens every row in
// lighterDecodeWouldAccept below — and that set is itself pinned, so the corpus
// cannot quietly lose the rows that tell the two decodes apart.

import (
	"errors"
	"io"
	"log"
	"math"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"testing"
	"time"

	"github.com/vencil/threshold-exporter/pkg/parsetree"
	"gopkg.in/yaml.v3"
)

// configFileCorpus is one file's bytes per row. Tenant "tx" is the subject
// wherever a row declares one.
var configFileCorpus = map[string]string{
	"plain tenant":                        "tenants:\n  tx:\n    cpu: \"80\"\n",
	"tenant body is a scalar":             "tenants:\n  tx: \"80\"\n",
	"tenant body is a list":               "tenants:\n  tx:\n    - a\n    - b\n",
	"tenant body is null":                 "tenants:\n  tx:\n",
	"tenants is a scalar":                 "tenants: nope\n",
	"tenants is a list":                   "tenants:\n  - tx\n",
	"tenants is null":                     "tenants:\n",
	"defaults value is a string":          "defaults:\n  cpu: \"high\"\ntenants:\n  tx:\n    cpu: \"80\"\n",
	"defaults value is a quoted number":   "defaults:\n  cpu: \"80\"\ntenants:\n  tx:\n    cpu: \"80\"\n",
	"defaults value is a mapping (M5)":    "defaults:\n  cpu:\n    nested: map\ntenants:\n  tx:\n    cpu: \"66\"\n",
	"defaults value in schedule form":     "defaults:\n  cpu:\n    default: \"90\"\ntenants:\n  tx: {}\n",
	"max_metrics_per_tenant non-int":      "max_metrics_per_tenant: lots\ntenants:\n  tx:\n    cpu: \"80\"\n",
	"max_metrics_per_tenant float":        "max_metrics_per_tenant: 1.5\ntenants:\n  tx:\n    cpu: \"80\"\n",
	"state_filters is a scalar":           "state_filters: nope\ntenants:\n  tx:\n    cpu: \"80\"\n",
	"state_filters is a list":             "state_filters:\n  - a\ntenants:\n  tx:\n    cpu: \"80\"\n",
	"profiles is a scalar":                "profiles: nope\ntenants:\n  tx:\n    cpu: \"80\"\n",
	"profiles is a list":                  "profiles:\n  - gold\ntenants:\n  tx:\n    cpu: \"80\"\n",
	"optional_overrides is a mapping":     "optional_overrides:\n  a: b\ntenants:\n  tx:\n    cpu: \"80\"\n",
	"optional_overrides is a scalar":      "optional_overrides: a\ntenants:\n  tx:\n    cpu: \"80\"\n",
	"scheduled value":                     "tenants:\n  tx:\n    cpu:\n      default: \"80\"\n      overrides:\n        - window: \"22:00-06:00\"\n          value: \"95\"\n",
	"scheduled value, overrides a scalar": "tenants:\n  tx:\n    cpu:\n      default: \"80\"\n      overrides: nope\n",
	"scheduled value, default a list":     "tenants:\n  tx:\n    cpu:\n      default: [1, 2]\n",
	"arbitrary mapping value":             "tenants:\n  tx:\n    _routing:\n      receiver: x\n      group_wait: 30s\n",
	"list value":                          "tenants:\n  tx:\n    _custom_alerts:\n      - recipe: r\n",
	"empty file":                          "",
	"comments only":                       "# nothing here\n# tenants:\n",
	"multi-document":                      "tenants:\n  tx:\n    cpu: \"80\"\n---\ntenants:\n  ty:\n    cpu: \"90\"\n",
	"unknown top-level keys":              "whatever: 1\ntenants:\n  tx:\n    cpu: \"80\"\n",
	"syntax error":                        "tenants:\n  tx:\n    cpu: [80\n",
	"top level is a list":                 "- a\n- b\n",
	"alias":                               "base: &b\n  cpu: \"80\"\ntenants:\n  tx: *b\n",
	"merge key":                           "base: &b\n  cpu: \"80\"\ntenants:\n  tx:\n    <<: *b\n    mem: \"70\"\n",
	"duplicate tenant key":                "tenants:\n  tx:\n    cpu: \"80\"\n  tx:\n    cpu: \"90\"\n",
	"duplicate metric key":                "tenants:\n  tx:\n    cpu: \"80\"\n    cpu: \"90\"\n",
	"integer tenant key":                  "tenants:\n  123:\n    cpu: \"80\"\n",
	// The exceptions to "plain decode" (decodeDrops): a spelling that writes
	// nothing beside the other spelling's value is dropped …
	"defaults canonical null beside legacy value": "defaults:\n  mysql_threads_running: null\n  " + legacyThreadsRunning + ": 30\ntenants:\n  tx: {}\n",
	"defaults canonical .inf beside legacy value": "defaults:\n  mysql_threads_running: .inf\n  " + legacyThreadsRunning + ": 30\ntenants:\n  tx: {}\n",
	// … and a null is no write, with or without a twin, at every layer.
	"defaults both spellings null": "defaults:\n  mysql_threads_running: null\n  " + legacyThreadsRunning + ": null\ntenants:\n  tx: {}\n",
	"defaults null alone":          "defaults:\n  cpu: ~\n  mem: 80\ntenants:\n  tx: {}\n",
	"tenant threshold null":        "tenants:\n  tx:\n    cpu: null\n    cpu{env=\"a\"}: ~\n    cpu_critical:\n    mem: \"80\"\n",
	"profile threshold null":       "profiles:\n  std:\n    cpu: null\n    mem: \"70\"\ntenants:\n  tx: {}\n",
	// A reserved key's null deletes an inherited value (ADR-201): kept, as
	// reservedNullMarker (decodeNullMarks). Not an exception: an
	// empty string is a written value.
	"tenant reserved key null":   "tenants:\n  tx:\n    _state_maintenance: null\n    cpu: \"80\"\n",
	"tenant threshold empty str": "tenants:\n  tx:\n    cpu: \"\"\n",
}

// legacyThreadsRunning is the retired spelling of mysql_threads_running.
const legacyThreadsRunning = "mysql_cpu"

// decodeDrops is the ONE place the oracle departs from yaml.Unmarshal: per
// corpus row, the entries ParseConfigFile drops, as "defaults/<key>" or
// "<tenants|profiles>/<id>/<key>".
var decodeDrops = map[string][]string{
	"defaults canonical null beside legacy value": {"defaults/mysql_threads_running"},
	"defaults canonical .inf beside legacy value": {"defaults/mysql_threads_running"},
	"defaults both spellings null":                {"defaults/mysql_threads_running", "defaults/" + legacyThreadsRunning},
	"defaults null alone":                         {"defaults/cpu"},
	"tenant threshold null":                       {"tenants/tx/cpu", "tenants/tx/cpu{env=\"a\"}", "tenants/tx/cpu_critical"},
	"profile threshold null":                      {"profiles/std/cpu"},
}

// decodeFolds is where the oracle moves a retired spelling into its
// canonical key, as the root decode folds it (foldSpellings) — after
// decodeDrops, in decodeDrops' notation (the retired key's ref).
var decodeFolds = map[string][]string{
	"defaults canonical null beside legacy value": {"defaults/" + legacyThreadsRunning},
	"defaults canonical .inf beside legacy value": {"defaults/" + legacyThreadsRunning},
}

// decodeNullMarks is the other place the oracle departs from yaml.Unmarshal:
// per corpus row, the reserved entries written as null that ParseConfigFile
// keeps as reservedNullMarker, in decodeDrops' notation.
var decodeNullMarks = map[string][]string{
	"tenant reserved key null": {"tenants/tx/_state_maintenance"},
}

// dropRef applies (drop=true) or checks the presence of one decodeDrops
// entry in cfg.
func dropRef(cfg *ThresholdConfig, ref string, drop bool) bool {
	parts := strings.SplitN(ref, "/", 3)
	var present bool
	switch parts[0] {
	case "defaults":
		_, present = cfg.Defaults[parts[1]]
		if drop {
			delete(cfg.Defaults, parts[1])
		}
	case "tenants", "profiles":
		m := cfg.Tenants
		if parts[0] == "profiles" {
			m = cfg.Profiles
		}
		_, present = m[parts[1]][parts[2]]
		if drop {
			delete(m[parts[1]], parts[2])
		}
	}
	return present
}

// lighterDecodeWouldAccept is the set of rows the walker's PRE-decode
// (`tenants:` into map[string]yaml.Node) accepted while the full decode
// rejects them — i.e. every row where judging by the pre-decode would change
// which tenants /effective, da-guard and tenant-api see. Pinned so a corpus edit cannot drop the rows
// that give claim 2 its detection power.
var lighterDecodeWouldAccept = []string{
	"defaults value in schedule form",
	"defaults value is a mapping (M5)",
	"duplicate metric key",
	"max_metrics_per_tenant non-int",
	"multi-document", // parse-tree's multiple_documents, since ADR-203 step 6
	"optional_overrides is a mapping",
	"optional_overrides is a scalar",
	"profiles is a list",
	"profiles is a scalar",
	"scheduled value, default a list",
	"scheduled value, overrides a scalar",
	"state_filters is a list",
	"state_filters is a scalar",
	"tenant body is a list",
	"tenant body is a scalar",
}

// oracleDecode is the flat plane's historical decode, spelled out, plus the
// listed drops (decodeDrops) for corpus row name.
func oracleDecode(name string, data []byte) (ThresholdConfig, error) {
	// ADR-203 step 6: parse-tree's verdict comes first — the
	// package that defines it, called directly, not ParseConfigFile.
	if _, bad := parsetree.Parse(data); bad != nil {
		return ThresholdConfig{}, &UnreadableFileError{Kind: bad.Kind, Message: bad.Message()}
	}
	var shape oracleShape
	err := yaml.Unmarshal(data, &shape)
	var cfg ThresholdConfig
	if err == nil {
		cfg = ThresholdConfig{OptionalOverrides: shape.OptionalOverrides, StateFilters: shape.StateFilters,
			Tenants: shape.Tenants, Profiles: shape.Profiles, MaxMetricsPerTenant: shape.MaxMetricsPerTenant}
		cfg.Defaults, err = oracleDefaults(&shape.Defaults)
	}
	if err != nil {
		return ThresholdConfig{}, err
	}
	for _, ref := range decodeDrops[name] {
		dropRef(&cfg, ref, true)
	}
	for _, ref := range decodeNullMarks[name] {
		parts := strings.SplitN(ref, "/", 3)
		cfg.Tenants[parts[1]][parts[2]] = reservedNullMarker
	}
	for _, ref := range decodeFolds[name] {
		key := strings.TrimPrefix(ref, "defaults/")
		canon, _ := canonicalKeyFor(key)
		cfg.Defaults[canon] = cfg.Defaults[key]
		delete(cfg.Defaults, key)
	}
	return cfg, nil
}

// oracleShape is ThresholdConfig's yaml shape with `defaults:` kept as
// nodes (TestOracleShape_MatchesThresholdConfig pins the two together).
type oracleShape struct {
	Defaults            yaml.Node                            `yaml:"defaults"`
	OptionalOverrides   []string                             `yaml:"optional_overrides"`
	Dimensions          map[string][]string                  `yaml:"dimensions"`
	NamespaceTenants    map[string]string                    `yaml:"namespace_tenants"`
	Clusters            []string                             `yaml:"clusters"`
	StateFilters        map[string]StateFilter               `yaml:"state_filters"`
	Tenants             map[string]map[string]ScheduledValue `yaml:"tenants"`
	Profiles            map[string]map[string]ScheduledValue `yaml:"profiles"`
	MaxMetricsPerTenant int                                  `yaml:"max_metrics_per_tenant"`
}

// oracleDefaults is the reading of a `defaults:` node, spelled out: each
// scalar's text through parseThresholdNumber, refusedDefault(its reason) when it
// refuses, a null a present 0 (decodeDrops takes it out); anything else is
// yaml.v3's error for decoding it into a float64, as before.
func oracleDefaults(n *yaml.Node) (map[string]float64, error) {
	if n.Kind == 0 || n.Tag == "!!null" {
		return nil, nil
	}
	if n.Kind != yaml.MappingNode {
		var m map[string]float64
		return nil, n.Decode(&m)
	}
	out := map[string]float64{}
	for i := 0; i+1 < len(n.Content); i += 2 {
		k, v := n.Content[i].Value, n.Content[i+1]
		if v.Kind == yaml.AliasNode {
			v = v.Alias
		}
		switch {
		case v.Kind != yaml.ScalarNode:
			var f float64
			return nil, v.Decode(&f)
		case v.Tag == "!!null":
			out[k] = 0
		default:
			if f, ok := parseThresholdNumber(strings.TrimSpace(v.Value)); ok {
				out[k] = f
			} else {
				out[k] = refusedDefault(refusedReason(v.Value))
			}
		}
	}
	return out, nil
}

// TestOracleShape_MatchesThresholdConfig: oracleShape has ThresholdConfig's
// yaml keys, so the oracle decodes every field the decode under test does.
func TestOracleShape_MatchesThresholdConfig(t *testing.T) {
	t.Parallel()
	tags := func(v any) []string {
		var out []string
		rt := reflect.TypeOf(v)
		for i := 0; i < rt.NumField(); i++ {
			if tag := rt.Field(i).Tag.Get("yaml"); tag != "" && tag != "-" {
				out = append(out, tag)
			}
		}
		sort.Strings(out)
		return out
	}
	if got, want := tags(oracleShape{}), tags(ThresholdConfig{}); !reflect.DeepEqual(got, want) {
		t.Errorf("oracleShape yaml keys = %v, want ThresholdConfig's %v", got, want)
	}
}

// sameConfig is reflect.DeepEqual with each refused root default compared by
// its bits: a NaN is never == itself, and the bits are the verdict
// (refusedDefault).
func sameConfig(a, b ThresholdConfig) bool {
	if len(a.Defaults) != len(b.Defaults) {
		return false
	}
	for k, av := range a.Defaults {
		bv, ok := b.Defaults[k]
		if !ok || math.Float64bits(av) != math.Float64bits(bv) {
			return false
		}
	}
	// rootFolds and spelled are the decode's record of what it folded and
	// re-spelled, not content: the
	// folds themselves are decodeFolds' (the record is pinned by
	// spelling_fold_test.go).
	a.Defaults, b.Defaults = nil, nil
	a.rootFolds, b.rootFolds = nil, nil
	a.spelled, b.spelled = false, false
	// written is a tenant file's record of the same parse, not content
	// (pinned by TestTheTypedDecodeRecordsWhatParseTenantDocReads).
	a.written, b.written = nil, nil
	return reflect.DeepEqual(a, b)
}

// TestConfigFileCorpus_ExceptionRowsDifferFromThePlainDecode keeps the
// exceptions honest: every decodeDrops / decodeNullMarks row names an entry
// the plain decode DOES produce, so the lists cannot hide a row where
// nothing is dropped or marked.
func TestConfigFileCorpus_ExceptionRowsDifferFromThePlainDecode(t *testing.T) {
	t.Parallel()
	exceptions := map[string][]string{}
	for name, refs := range decodeDrops {
		exceptions[name] = append(exceptions[name], refs...)
	}
	for name, refs := range decodeNullMarks {
		exceptions[name] = append(exceptions[name], refs...)
	}
	for name, refs := range decodeFolds {
		exceptions[name] = append(exceptions[name], refs...)
	}
	for name, refs := range exceptions {
		body, ok := configFileCorpus[name]
		if !ok {
			t.Fatalf("decodeDrops row %q is not in the corpus", name)
		}
		var plain ThresholdConfig
		if err := yaml.Unmarshal([]byte(body), &plain); err != nil {
			t.Fatalf("%s: %v", name, err)
		}
		for _, ref := range refs {
			if !dropRef(&plain, ref, false) {
				t.Errorf("%s: the plain decode has no %q to drop", name, ref)
			}
		}
	}
}

func TestParseConfigFile_IsThePlainDecode(t *testing.T) {
	t.Parallel()
	for name, body := range configFileCorpus {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			want, wantErr := oracleDecode(name, []byte(body))
			got, gotErr := ParseConfigFile([]byte(body))
			if (gotErr == nil) != (wantErr == nil) {
				t.Fatalf("accept/reject differs: ParseConfigFile err=%v, yaml.Unmarshal err=%v", gotErr, wantErr)
			}
			if gotErr != nil {
				if gotErr.Error() != wantErr.Error() {
					t.Errorf("error text differs:\n got  %v\n want %v", gotErr, wantErr)
				}
				return
			}
			if !sameConfig(got, want) {
				t.Errorf("decoded content differs:\n got  %#v\n want %#v", got, want)
			}
		})
	}
}

// TestParseTenantFile_OnlyAddsTheUTF8Rejection pins the split between the two
// decodes: over the
// corpus (all UTF-8 ids) the tenant-file decode IS the one decode, and a
// non-UTF-8 tenant id is rejected by it — with nothing decoded, so a caller
// that drops the error still sees no tenant — while ParseConfigFile, which a
// `_` platform file is decoded with, still accepts those bytes.
func TestParseTenantFile_OnlyAddsTheUTF8Rejection(t *testing.T) {
	t.Parallel()
	for name, body := range configFileCorpus {
		want, wantErr := ParseConfigFile([]byte(body))
		got, gotErr := ParseTenantFile([]byte(body))
		if (gotErr == nil) != (wantErr == nil) || !sameConfig(got, want) {
			t.Errorf("%s: ParseTenantFile = (%#v, %v), ParseConfigFile = (%#v, %v)", name, got, gotErr, want, wantErr)
		}
	}
	// Since ADR-203 step 6 both public entries refuse a `!!binary`
	// key first (parse-tree's tag_not_allowed), so the split is the
	// decode alone: parseConfigFile, with and without the generic decode.
	data := []byte("tenants:\n  !!binary dP8=:\n    cpu: \"80\"\n  tx:\n    cpu: \"80\"\n")
	for _, parse := range []func([]byte) (ThresholdConfig, error){ParseConfigFile, ParseTenantFile} {
		if _, err := parse(data); err == nil {
			t.Errorf("a !!binary key was accepted; want parse-tree's refusal")
		} else if kind, _ := UnreadableKindOf(err); kind != parsetree.KindTagNotAllowed {
			t.Errorf("err = %v, want parse-tree's tag_not_allowed", err)
		}
	}
	if cfg, err := parseConfigFile(data, false); err != nil || len(cfg.Tenants) != 2 {
		t.Errorf("the typed decode = (%d tenants, %v), want both entries accepted", len(cfg.Tenants), err)
	}
	cfg, err := parseTenantFileDecode(data)
	if err == nil || err.Error() != `tenant id "t\xff" is not valid UTF-8` {
		t.Errorf("ParseTenantFile error = %v, want the non-UTF-8 tenant id rejection", err)
	}
	if !reflect.DeepEqual(cfg, ThresholdConfig{}) {
		t.Errorf("a rejected tenant file decoded to %#v, want nothing", cfg)
	}
}

func TestScanDirTree_JudgesEachFileByTheOneDecode(t *testing.T) {
	t.Parallel()
	for name, body := range configFileCorpus {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			root := t.TempDir()
			if err := os.WriteFile(filepath.Join(root, "x.yaml"), []byte(body), 0o600); err != nil {
				t.Fatal(err)
			}
			obs := &recordingObserver{}
			scan, err := scanAt(root, nil, obs, discardLogger)
			if err != nil {
				t.Fatalf("ScanDirTree: %v", err)
			}
			f := scan.Files["x.yaml"]
			if f == nil {
				t.Fatalf("x.yaml not kept by the walk")
			}
			want, wantErr := oracleDecode(name, []byte(body))

			if f.ParseFailed != (wantErr != nil) {
				t.Fatalf("walker ParseFailed=%v, but the one decode says err=%v", f.ParseFailed, wantErr)
			}
			if wantErr != nil {
				if f.TenantIDs != nil {
					t.Errorf("a rejected file declared tenants %v", f.TenantIDs)
				}
				if _, ok := scan.Partials["x.yaml"]; ok {
					t.Errorf("a rejected file has a decoded partial")
				}
				if _, err := scan.Locate("tx"); !errors.Is(err, ErrTenantNotFound) {
					t.Errorf("Locate(tx) on a rejected file = %v, want ErrTenantNotFound", err)
				}
				if len(obs.parseFailures) != 1 {
					t.Errorf("parse failures counted = %d, want 1", len(obs.parseFailures))
				}
				return
			}
			var wantIDs []string
			for tid := range want.Tenants {
				wantIDs = append(wantIDs, tid)
			}
			sort.Strings(wantIDs)
			if !reflect.DeepEqual(f.TenantIDs, wantIDs) {
				t.Errorf("walker TenantIDs = %v, want the decoded Tenants' keys %v", f.TenantIDs, wantIDs)
			}
			got, ok := scan.Partials["x.yaml"]
			if !ok {
				t.Fatalf("an accepted file has no decoded partial in TreeScan.Partials")
			}
			if !sameConfig(got, want) {
				t.Errorf("TreeScan.Partials content differs from the one decode:\n got  %#v\n want %#v", got, want)
			}
			if len(obs.parseFailures) != 0 {
				t.Errorf("an accepted file was counted as a parse failure: %v", obs.parseFailures)
			}
		})
	}
}

// TestConfigFileCorpus_KeepsTheRowsThatTellTheDecodesApart pins the corpus'
// own discriminating power (see lighterDecodeWouldAccept).
func TestConfigFileCorpus_KeepsTheRowsThatTellTheDecodesApart(t *testing.T) {
	t.Parallel()
	var got []string
	for name, body := range configFileCorpus {
		var light struct {
			Tenants map[string]yaml.Node `yaml:"tenants"`
		}
		lightOK := yaml.Unmarshal([]byte(body), &light) == nil
		_, fullErr := oracleDecode(name, []byte(body))
		if lightOK && fullErr != nil {
			got = append(got, name)
		}
	}
	sort.Strings(got)
	if !reflect.DeepEqual(got, lighterDecodeWouldAccept) {
		t.Errorf("rows the pre-#1957 decode accepted and the full decode rejects:\n got  %q\n want %q", got, lighterDecodeWouldAccept)
	}
}

// TestTreeScan_PartialsAreLazyAndReleased pins the side map's lifetime: nil
// on a scan that parsed nothing (the quiet tick), and dropped by ReleaseData
// so a retained prior holds no decoded config.
func TestTreeScan_PartialsAreLazyAndReleased(t *testing.T) {
	t.Parallel()
	root := t.TempDir()
	p := filepath.Join(root, "a.yaml")
	if err := os.WriteFile(p, []byte("tenants:\n  ta: {}\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	old := fixedNow.Add(-time.Hour)
	if err := os.Chtimes(p, old, old); err != nil {
		t.Fatal(err)
	}
	cold, err := ScanDirTree(root, nil, nil, discardLogger)
	if err != nil {
		t.Fatal(err)
	}
	if _, ok := cold.Partials["a.yaml"]; !ok {
		t.Fatalf("cold scan: no partial for a.yaml")
	}
	cold.ReleaseData()
	if cold.Partials != nil {
		t.Errorf("ReleaseData left Partials allocated (%d entries)", len(cold.Partials))
	}
	warm, err := scanAt(root, cold, nil, discardLogger)
	if err != nil {
		t.Fatal(err)
	}
	if warm.Partials != nil {
		t.Errorf("a scan that parsed nothing allocated Partials (%d entries)", len(warm.Partials))
	}
	if !reflect.DeepEqual(warm.Files["a.yaml"].TenantIDs, []string{"ta"}) {
		t.Errorf("warm scan lost the carried declarations: %v", warm.Files["a.yaml"].TenantIDs)
	}
}

// TestParseConfigFile_NullDoesNotShadowTheOtherSpelling pins, at the decode,
// that a spelling which writes nothing does not shadow the other one: inside one `defaults:` block the canonical-wins dedup is among the
// lines the root TAKES (foldSpellings). A null or non-finite line
// beside the other spelling's value is no line, so that value is the
// threshold's — under the canonical key, as every retired spelling is folded;
// a null is dropped with no twin too (it is no write, not a 0
// threshold); every other shape decodes exactly as a plain yaml.Unmarshal
// does.
func TestParseConfigFile_NullDoesNotShadowTheOtherSpelling(t *testing.T) {
	t.Parallel()
	C, L := "mysql_threads_running", "mysql_cpu"
	cases := []struct {
		name, body string
		want       map[string]float64
	}{
		{"canonical null, legacy value", C + ": null\n  " + L + ": 30", map[string]float64{C: 30}},
		{"legacy null, canonical value", L + ": ~\n  " + C + ": 30", map[string]float64{C: 30}},
		{"critical: canonical null, legacy value", C + "_critical: null\n  " + L + "_critical: 30", map[string]float64{C + "_critical": 30}},
		// A non-finite number is no threshold either (levelWritesSpelling).
		{"canonical .inf, legacy value", C + ": .inf\n  " + L + ": 30", map[string]float64{C: 30}},
		{"canonical -.inf, legacy value", C + ": -.inf\n  " + L + ": 30", map[string]float64{C: 30}},
		{"canonical .nan, legacy value", C + ": .nan\n  " + L + ": 30", map[string]float64{C: 30}},
		// A null is no write, twin or not.
		{"both null", C + ": null\n  " + L + ": null", map[string]float64{}},
		{"canonical null alone", C + ": null", map[string]float64{}},
		{"non-aliased null", "pg_connections: null", map[string]float64{}},
		// Unchanged shapes: plain yaml.Unmarshal.
		{"both values", C + ": 40\n  " + L + ": 30", map[string]float64{C: 40}},
		{"zero is a value", C + ": 0", map[string]float64{C: 0}},
	}
	for _, tc := range cases {
		got, err := ParseConfigFile([]byte("defaults:\n  " + tc.body + "\n"))
		if err != nil {
			t.Fatalf("%s: %v", tc.name, err)
		}
		if !reflect.DeepEqual(got.Defaults, tc.want) {
			t.Errorf("%s: Defaults = %v, want %v", tc.name, got.Defaults, tc.want)
		}
	}
}

// TestLoadDir_RootNonThresholdSpellingBesideAValueServesTheValue pins the same
// rule on /metrics (LoadDirAt + Resolve) for every root spelling that writes
// nothing: null, ±Inf and NaN in the canonical spelling beside the retired
// spelling at 30 serve the 30.
func TestLoadDir_RootNonThresholdSpellingBesideAValueServesTheValue(t *testing.T) {
	t.Parallel()
	for _, canonVal := range []string{"null", ".inf", "-.inf", ".nan"} {
		root := t.TempDir()
		files := map[string]string{
			"_defaults.yaml": "defaults:\n  mysql_threads_running: " + canonVal + "\n  " + legacyThreadsRunning + ": 30\n",
			"tx.yaml":        "tenants:\n  tx:\n    redis_x: \"1\"\n",
		}
		for n, body := range files {
			if err := os.WriteFile(filepath.Join(root, n), []byte(body), 0o600); err != nil {
				t.Fatal(err)
			}
		}
		cfg, _, err := LoadDirAt(root, log.New(io.Discard, "", 0), fixedNow)
		if err != nil {
			t.Fatalf("%s: LoadDirAt: %v", canonVal, err)
		}
		var got []float64
		for _, r := range cfg.ResolveAt(fixedNow) {
			if r.Tenant == "tx" && r.Component == "mysql" && r.Metric == "threads_running" && r.Severity == "warning" {
				got = append(got, r.Value)
			}
		}
		if len(got) != 1 || got[0] != 30 {
			t.Errorf("canonical %s beside the retired spelling at 30: served %v, want [30]", canonVal, got)
		}
	}
}
