package config

import (
	"bytes"
	"io"
	"log"
	"reflect"
	"strings"
	"testing"
)

func TestClusters_OneReading(t *testing.T) {
	t.Parallel()
	for name, tc := range map[string]struct {
		yaml string
		want []string
		// bad: the indexes of the entries not read
		bad []int
	}{
		"absent":                 {yaml: "", want: nil},
		"null":                   {yaml: "clusters:\n", want: nil},
		"empty":                  {yaml: "clusters: []\n", want: nil},
		"sorted":                 {yaml: "clusters: [west, east]\n", want: []string{"east", "west"}},
		"a quoted number":        {yaml: "clusters: ['1']\n", want: []string{"1"}},
		"a number":               {yaml: "clusters: [1, east]\n", want: []string{"east"}, bad: []int{0}},
		"a null entry":           {yaml: "clusters: [east, null]\n", want: []string{"east"}, bad: []int{1}},
		"a mapping entry":        {yaml: "clusters: [{name: west}, east]\n", want: []string{"east"}, bad: []int{0}},
		"no id":                  {yaml: "clusters: [east, 'a b', '']\n", want: []string{"east"}, bad: []int{1, 2}},
		"a repeat":               {yaml: "clusters: [east, east]\n", want: []string{"east"}, bad: []int{1}},
		"a string, not a list":   {yaml: "clusters: east\n", want: nil, bad: []int{0}},
		"a mapping, not a list":  {yaml: "clusters: {east: true}\n", want: nil, bad: []int{0}},
		"the case is part of it": {yaml: "clusters: [East, east]\n", want: []string{"East", "east"}},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			c, err := ParseConfigFile([]byte("defaults:\n  mysql_connections: 80\n" + tc.yaml))
			if err != nil {
				t.Fatalf("one bad entry must not fail the file: %v", err)
			}
			if c.Defaults["mysql_connections"] != 80 {
				t.Errorf("the rest of the file is lost: %v", c.Defaults)
			}
			if got := c.DeclaredClusters(); !reflect.DeepEqual(got, tc.want) {
				t.Errorf("declared: got %v, want %v", got, tc.want)
			}
			var bad []int
			for _, p := range c.ClusterProblems() {
				bad = append(bad, p.Index)
			}
			if !reflect.DeepEqual(bad, tc.bad) {
				t.Errorf("not read: got %v, want %v", bad, tc.bad)
			}
		})
	}
}

// Only a defaults carrier may write it: a tenant that could would take its
// cluster off the list, or put one on it that never reports.
func TestClusters_PlatformScoped(t *testing.T) {
	t.Parallel()
	for name, kept := range map[string]bool{"_defaults.yaml": true, "_platform.yaml": false, "shop.yaml": false} {
		c := ThresholdConfig{Clusters: Clusters{"east"}}
		applyBoundaryRules(name, &c, log.New(io.Discard, "", 0))
		if got := len(c.DeclaredClusters()) == 1; got != kept {
			t.Errorf("%s: kept = %v, want %v", name, got, kept)
		}
	}
}

func TestUndeclaredExporterClusters(t *testing.T) {
	t.Parallel()
	const tenant = "tenants:\n  shop:\n    _expected_exporters: [mariadb@east, mariadb@wset, redis]\n"
	for name, tc := range map[string]struct {
		clusters string
		want     []string
	}{
		"no list: nothing to judge by":            {"", nil},
		"no entry of the list is read: neither":   {"clusters: [1]\n", nil},
		"a name off the list":                     {"clusters: [east, west]\n", []string{"mariadb@wset"}},
		"every name on it, the bare kind ignored": {"clusters: [east, wset]\n", nil},
	} {
		c, err := ParseConfigFile([]byte(tc.clusters + tenant))
		if err != nil {
			t.Fatalf("%s: %v", name, err)
		}
		if got := c.UndeclaredExporterClusters("shop"); !reflect.DeepEqual(got, tc.want) {
			t.Errorf("%s: got %v, want %v", name, got, tc.want)
		}
	}
}

func TestWarnClusters_NamesTheEntryNotTheValue(t *testing.T) {
	t.Parallel()
	var buf bytes.Buffer
	WarnClusters(&ThresholdConfig{Clusters: Clusters{"east", "not an id"}}, log.New(&buf, "", 0))
	if got := buf.String(); strings.Count(got, "\n") != 1 || !strings.Contains(got, "entry [1]") || strings.Contains(got, "not an id") {
		t.Errorf("got %q", got)
	}
	WarnClusters(&ThresholdConfig{Clusters: Clusters{"x y"}}, nil)
}

// The write gate's question (TenantMerge), not the exporter's: it serves the
// declaration as written, and da-guard judges the tree.
func TestValidateTenantKeys_ExporterClusterIsNotJudgedOnLoad(t *testing.T) {
	t.Parallel()
	c, err := ParseConfigFile([]byte("clusters: [east]\ntenants:\n  shop:\n    _expected_exporters: [mariadb@wset]\n"))
	if err != nil {
		t.Fatal(err)
	}
	if v := c.ValidateTenantKeys(); len(v.Errors) != 0 || len(v.Notices) != 0 {
		t.Errorf("errors %q notices %q, want none", v.Errors, v.Notices)
	}
}
