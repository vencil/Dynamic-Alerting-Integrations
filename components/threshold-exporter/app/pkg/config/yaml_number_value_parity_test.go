package config

// yaml_number_value_parity_test.go — Go's half of
// tests/shared/yaml_number_value_matrix.json.
//
// yaml.v3 types an unquoted scalar by YAML 1.2's core schema (plus its own
// leniencies: `1_000`, `0b101`), PyYAML by YAML 1.1: `1e3` / `0o17` are
// numbers here and strings there, `12:30:45` the reverse. describe_tenant.py
// now reads int / float values by yaml.v3's rules and writes floats as
// encoding/json does, so its merged_hash matches the exporter's; the Python
// half (tests/shared/test_yaml_number_value_parity.py) asserts that against
// the `go_json` column this test derives from the exporter's own merge.

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"slices"
	"strings"
	"testing"
)

type yamlNumberValueMatrix struct {
	Comment []string `json:"_comment"`
	Rows    []struct {
		Source      string  `json:"source"`
		GoJSON      *string `json:"go_json"`
		GoType      string  `json:"go_type"`
		PyDivergent string  `json:"py_divergent"` // Python half only
	} `json:"rows"`
}

func TestYAMLNumberValueMatrix_GoJSONIsTheExportersEffectiveConfig(t *testing.T) {
	_, thisFile, _, _ := runtime.Caller(0)
	path := filepath.Join(filepath.Dir(thisFile), "..", "..", "..", "..", "..",
		"tests", "shared", "yaml_number_value_matrix.json")
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read matrix: %v", err)
	}
	var m yamlNumberValueMatrix
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&m); err != nil {
		t.Fatalf("parse matrix: %v", err)
	}
	if len(m.Rows) == 0 {
		t.Fatal("matrix has no rows — a vacuous table passes nothing")
	}
	// The same value in the tenant file, and in the `_defaults.yaml` under an
	// empty tenant: one effective config, so one `go_json` for both.
	sides := []struct {
		name     string
		tenant   func(src string) string
		defaults func(src string) string
		refused  string // the file a refusal of the value drops
		// builtin: the built-in layer is under the merge. The exporter
		// drops a root `_defaults.yaml` writing `_x` (a `_` key the root
		// decode does not take), so the defaults side's root cannot be
		// read and the layer is withheld there, as /metrics withholds it.
		builtin bool
	}{
		{"tenant", func(src string) string {
			return "tenants:\n  t1:\n    _x:\n      v: " + src + "\n"
		}, func(string) string {
			return "defaults:\n  mysql_connections: 50\n"
		}, "t1.yaml", true},
		{"defaults", func(string) string {
			return "tenants:\n  t1: {}\n"
		}, func(src string) string {
			return "defaults:\n  mysql_connections: 50\n  _x:\n    v: " + src + "\n"
		}, "_defaults.yaml", false},
	}
	for _, row := range m.Rows {
		for _, side := range sides {
			t.Run(side.name+"/"+row.Source, func(t *testing.T) {
				tenant, defaults := side.tenant(row.Source), side.defaults(row.Source)
				// The tenant's leaf-by-leaf merge as the exporter's tree
				// reader hands it to da-guard (EffectiveConfig.MergedConfig)
				// over the tree written to disk.
				scoped, ec, err := scopedTenant(t, map[string]string{"_defaults.yaml": defaults, "t1.yaml": tenant}, "t1")
				if row.GoJSON == nil {
					// A refused tenant file is dropped and holds no
					// tenant; a refused `_defaults.yaml` fails t1's merge.
					switch {
					case side.refused == "t1.yaml" && (err != nil || ec != nil || !slices.Contains(scoped.ParseFailed, side.refused)):
						t.Errorf("table says yaml.v3 refuses %q: want t1.yaml dropped and t1 unanswered, got err %v, t1 %v",
							row.Source, err, ec)
					case side.refused == "_defaults.yaml" && (err == nil || !strings.Contains(err.Error(), "parse defaults[0]")):
						t.Errorf("table says yaml.v3 refuses %q: want t1's merge to fail on defaults[0], got err %v", row.Source, err)
					}
					return
				}
				if err != nil {
					t.Fatalf("ScopeEffective over %q: %v", row.Source, err)
				}
				if ec == nil {
					t.Fatalf("t1 missing from the scope over %q (ParseFailed %q)", row.Source, scoped.ParseFailed)
				}
				// The table is the value's rendering, not the layering: the
				// built-in layer, where the root puts it under the merge, is
				// checked to add its own keys and is set aside.
				eff := make(map[string]any, len(ec.MergedConfig))
				for k, v := range ec.MergedConfig {
					eff[k] = v
				}
				for k, v := range builtinDefaults {
					got, ok := eff[k]
					switch {
					case side.builtin && got != v:
						t.Errorf("built-in %s = %v, want %v", k, got, v)
					case !side.builtin && ok:
						t.Errorf("built-in %s = %v under a root the exporter drops", k, got)
					}
					delete(eff, k)
				}
				// Compared as canonical JSON: a NaN is not DeepEqual to
				// itself. A built-in layer changing a key of its own tree is
				// red here too.
				got, err := CanonicalJSON(eff)
				if err != nil {
					t.Fatalf("CanonicalJSON: %v", err)
				}
				if string(got) != *row.GoJSON {
					t.Errorf("canonical JSON of %q (built-in keys set aside):\n got %s\nwant %s", row.Source, got, *row.GoJSON)
				}
				x, _ := eff["_x"].(map[string]any)
				if gotType := fmt.Sprintf("%T", x["v"]); gotType != row.GoType {
					t.Errorf("type of %q: got %s, table says %s", row.Source, gotType, row.GoType)
				}
				bare := TenantLayers{WithholdBuiltin: true}
				hash, err := effectiveMergedHash([]byte(tenant), "t1", [][]byte{[]byte(defaults)}, bare)
				if err != nil {
					t.Fatalf("ComputeMergedHash: %v", err)
				}
				sum := sha256.Sum256([]byte(*row.GoJSON))
				if want := hex.EncodeToString(sum[:])[:16]; hash != want {
					t.Errorf("merged_hash of %q: got %s, sha256(go_json)[:16] is %s", row.Source, hash, want)
				}
			})
		}
	}
}
