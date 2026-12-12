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

// config.PatchTenants carries prev's spelled, notes and rootFolds (it
// rebuilds only patchRebuiltFields). That is the full merge's answer only
// while these hold on the config the patch branch starts from: spelled and
// notes are a single file's decode and zero on any merge; rootFolds follows
// Defaults, which a tenant-only change does not move. The tree below gives
// each of them something to record in the files' own decodes — twin
// spellings and a string `_metadata` in a tenant file, a retired spelling in
// a platform file's `defaults:` — and the fields are read on the published
// config before and after the patch, and on a full load of the patched tree.
func TestPatchTenants_CarriedDecodeFieldsMatchTheFullMerge(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	write := func(n, body string) {
		if err := os.WriteFile(filepath.Join(dir, n), []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	retired := "mysql_" + "cpu" // the retired spelling of mysql_threads_running
	write("_profiles.yaml", "defaults:\n  "+retired+": 7\nprofiles:\n  p:\n    redis_connected_clients: \"70\"\n")
	write("t.yaml", "tenants:\n  tx:\n    _metadata: \"environment: production\"\n    "+retired+": 5\n    mysql_threads_running: 6\n")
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
	// files' own decodes carry all three.
	recorded := map[string]bool{}
	for _, c := range m.flat.configs {
		c := c
		recorded["spelled"] = recorded["spelled"] || decodeField(&c, "spelled").Bool()
		recorded["notes"] = recorded["notes"] || !decodeField(&c, "notes").IsNil()
		recorded["rootFolds"] = recorded["rootFolds"] || decodeField(&c, "rootFolds").Len() > 0
	}
	prev := m.GetConfig()
	for _, name := range []string{"spelled", "notes", "rootFolds"} {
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
	for _, name := range []string{"spelled", "notes", "rootFolds"} {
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
