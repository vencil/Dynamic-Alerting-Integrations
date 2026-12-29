package main

import (
	"reflect"
	"testing"

	"github.com/vencil/threshold-exporter/internal/guard/findingkind"
)

// `kind@cluster` is judged by the whole tree's `clusters:`, for the tenants in
// scope, wherever the entry was written.
func TestGuard_ExpectedExporterClusterUndeclared(t *testing.T) {
	t.Parallel()
	const root = "defaults:\n  mysql_connections: 80\n"
	tree := func(clusters string) map[string]string {
		return map[string]string{
			"_defaults.yaml": root + clusters,
			"_profiles.yaml": "profiles:\n  std:\n    _expected_exporters: [redis@wset]\n",
			"a/shop.yaml":    "tenants:\n  shop:\n    _expected_exporters: [mariadb@east, mariadb@wset]\n",
			"a/pay.yaml":     "tenants:\n  pay:\n    _profile: std\n",
			"b/out.yaml":     "tenants:\n  out:\n    _expected_exporters: [mariadb@nowhere]\n",
		}
	}
	for name, tc := range map[string]struct {
		clusters string
		code     int
		want     map[string]int
	}{
		"no list":      {"", exitOK, map[string]int{}},
		"empty list":   {"clusters: []\n", exitOK, map[string]int{}},
		"off the list": {"clusters: [east, west]\n", exitFindings, map[string]int{"shop": 1, "pay": 1}},
		"on the list":  {"clusters: [east, wset]\n", exitOK, map[string]int{}},
	} {
		code, fs := guardFindingsOf(t, tree(tc.clusters), "--scope", "a")
		got := map[string]int{}
		for _, f := range fs {
			if f.Kind == findingkind.FindingExpectedExporterClusterUndeclared.String() {
				got[f.TenantID]++
			}
		}
		if code != tc.code || !reflect.DeepEqual(got, tc.want) {
			t.Errorf("%s: exit %d, findings %v; want exit %d, %v", name, code, got, tc.code, tc.want)
		}
	}
}
