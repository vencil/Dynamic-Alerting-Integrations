package config

// threshold_rows_test.go — 一個門檻的值怎麼變成列：基本鍵與維度鍵的值、
// `:severity` 後綴、disable、expires，以及根層拒收的值。

import (
	"reflect"
	"strconv"
	"strings"
	"testing"
)

// threadsRows is the mysql_threads_running rows tenant tx is served.
func threadsRows(cfg *ThresholdConfig) string {
	var out []string
	for _, r := range offRows(cfg, "tx", "mysql", fixedNow) {
		if strings.HasPrefix(r, "mysql_threads_running") {
			out = append(out, r)
		}
	}
	return strings.Join(out, "|")
}

func TestThresholdRows_BaseKeyValueShapes(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct{ name, tenant, want string }{
		{"defaults only", "_metadata: {owner: x}", "mysql_threads_running warning 30"},
		{"override", `mysql_threads_running: "45"`, "mysql_threads_running warning 45"},
		{"severity suffix", `mysql_threads_running: "45:critical"`, "mysql_threads_running critical 45"},
		{"disable", "mysql_threads_running: disable", ""},
		{"not a number", `mysql_threads_running: "abc"`, "mysql_threads_running warning 30"},
		{"expired", `mysql_threads_running: {default: "90", expires: "2020-01-01T00:00:00Z"}`, "mysql_threads_running warning 30"},
		{"not yet expired", `mysql_threads_running: {default: "90", expires: "2999-01-01T00:00:00Z"}`, "mysql_threads_running warning 90"},
	} {
		cfg := loadTree(t, map[string]string{
			"_defaults.yaml": "defaults:\n  mysql_threads_running: 30\n",
			"t.yaml":         "tenants:\n  tx:\n    " + tc.tenant + "\n",
		})
		if got := threadsRows(cfg); got != tc.want {
			t.Errorf("%s: %q, want %q", tc.name, got, tc.want)
		}
	}
}

// A root value the root refuses is no line of it: nothing is served for the
// key, whatever the value looks like.
func TestThresholdRows_ARefusedRootValueServesNothing(t *testing.T) {
	t.Parallel()
	for value, want := range map[string]string{
		"abc": "", ".nan": "", ".inf": "", "-.inf": "", "null": "", `"off"`: "", "0x10": "",
		"9": "mysql_threads_running warning 9",
	} {
		cfg := loadTree(t, map[string]string{
			"_defaults.yaml": "defaults:\n  mysql_threads_running: " + value + "\n",
			"t.yaml":         "tenants:\n  tx:\n    _metadata: {owner: x}\n",
		})
		if got := threadsRows(cfg); got != want {
			t.Errorf("root %s: %q, want %q", value, got, want)
		}
	}
}

// 維度鍵：標籤照寫的送出，`:severity` 後綴與 disable 同基本鍵；名稱只是
// 以某個鍵為前綴的另一個鍵，自己一列。
func TestThresholdRows_DimensionalKeyValueShapes(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		key, value string
		want       []string
	}{
		{`mysql_threads_running{env="prod"}`, "70", []string{"mysql/threads_running/warning{env=prod}=70"}},
		{`mysql_threads_running{env="prod"}`, "70:critical", []string{"mysql/threads_running/critical{env=prod}=70"}},
		{`mysql_threads_running{env="prod"}`, "disable", nil},
		{`mysql_threads_running_extra{env="prod"}`, "70", []string{"mysql/threads_running_extra/warning{env=prod}=70"}},
	} {
		cfg := &ThresholdConfig{
			Dimensions: map[string][]string{"mysql_threads_running": {"env"}, "mysql_threads_running_extra": {"env"}},
			// ADR-205 §11: the base is named, so the dimensional key is served.
			OptionalOverrides: []string{"mysql_threads_running", "mysql_threads_running_extra"},
			Tenants:           map[string]map[string]ScheduledValue{"tx": {tc.key: {Default: tc.value}}},
		}
		var got []string
		for _, r := range cfg.ResolveAt(fixedNow) {
			got = append(got, r.Component+"/"+r.Metric+"/"+r.Severity+"{"+
				canonicalLabelKey(r.CustomLabels, r.RegexLabels)+"}="+strconv.FormatFloat(r.Value, 'g', -1, 64))
		}
		if !reflect.DeepEqual(got, tc.want) {
			t.Errorf("%s: %s: rows %v, want %v", tc.key, tc.value, got, tc.want)
		}
	}
}
