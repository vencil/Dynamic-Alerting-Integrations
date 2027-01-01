package main

import (
	"io"
	"log"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"
	"unsafe"

	"github.com/jonboulle/clockwork"

	"github.com/vencil/threshold-exporter/pkg/config"
)

// config.PatchTenants carries prev's spelled and notes (it rebuilds only
// patchRebuiltFields). That is the full merge's answer only while both are
// zero on the config the patch branch starts from: they are a single file's
// decode. The tree below gives each of them something to record in a tenant
// file's own decode — one dimensional key spelled twice and a string
// `_metadata` — and the fields are read on the published
// config before and after the patch, and on a full load of the patched tree.
func TestPatchTenants_CarriedDecodeFieldsMatchTheFullMerge(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	write := func(n, body string) {
		if err := os.WriteFile(filepath.Join(dir, n), []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	write("_profiles.yaml", "profiles:\n  p:\n    redis_connected_clients: \"70\"\n")
	write("t.yaml", "tenants:\n  tx:\n    _metadata: \"environment: production\"\n    'mysql_connections{db=\"x\"}': 5\n    \"mysql_connections{db='x'}\": 6\n")
	write("u.yaml", "tenants:\n  ty:\n    redis_connected_clients: \"9\"\n")

	load := func() *ConfigManager {
		m := NewConfigManager(dir, WithDebounce(0))
		t.Cleanup(m.Close)
		fresh, _ := freshMetrics(t)
		m.SetMetrics(fresh)
		m.SetClock(clockwork.NewFakeClockAt(time.Date(2026, 7, 1, 0, 0, 0, 0, time.UTC)))
		m.SetLogger(log.New(io.Discard, "", 0))
		if err := m.Load(); err != nil {
			t.Fatalf("Load: %v", err)
		}
		return m
	}
	m := load()
	// The fixture is one that gives each field something to record: the
	// files' own decodes carry both.
	recorded := map[string]bool{}
	for _, c := range m.flat.configs {
		recorded["spelled"] = recorded["spelled"] || decodeField(&c, "spelled").Bool()
		recorded["notes"] = recorded["notes"] || !decodeField(&c, "notes").IsNil()
	}
	prev := m.GetConfig()
	for _, name := range []string{"spelled", "notes"} {
		if !recorded[name] {
			t.Errorf("no file decode of the fixture records %s; the premise is not exercised", name)
		}
		if !decodeField(prev, name).IsZero() {
			t.Errorf("%s is set on the config the patch branch starts from; PatchTenants carries it", name)
		}
	}

	var logBuf syncBuffer
	m.SetLogger(log.New(&logBuf, "", 0))
	write("u.yaml", "tenants:\n  ty:\n    redis_connected_clients: \"10\"\n")
	m.tickOnce()
	if !strings.Contains(logBuf.String(), "Config reloaded (incremental, 1 changed, 0 added, 0 removed)") {
		t.Fatalf("the edit did not take the incremental patch; log:\n%s", logBuf.String())
	}
	patched, full := m.GetConfig(), load().GetConfig()
	for _, name := range []string{"spelled", "notes"} {
		if !reflect.DeepEqual(decodeField(patched, name).Interface(), decodeField(full, name).Interface()) {
			t.Errorf("%s: patch %#v, full merge %#v", name,
				decodeField(patched, name).Interface(), decodeField(full, name).Interface())
		}
	}
}

// decodeField is c's unexported field name, readable.
func decodeField(c *config.ThresholdConfig, name string) reflect.Value {
	f := reflect.ValueOf(c).Elem().FieldByName(name)
	return reflect.NewAt(f.Type(), unsafe.Pointer(f.UnsafeAddr())).Elem()
}
