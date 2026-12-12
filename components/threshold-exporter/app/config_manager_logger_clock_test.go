package main

// A manager's single-file Load writes through the manager's logger, and its
// reload stamp reads the manager's clock — never the process-global log or
// the wall clock.

import (
	"io"
	"log"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/jonboulle/clockwork"
)

func TestLoad_SingleFile_ProfileWarnGoesToTheManagersLogger(t *testing.T) {
	t.Parallel()
	path := filepath.Join(t.TempDir(), "config.yaml")
	writeTestYAML(t, path, "defaults:\n  mysql_connections: 80\n"+
		"profiles:\n  strict:\n    mysql_connections: \"5\"\n"+
		"tenants:\n  t-a:\n    _profile: nosuch\n")

	var buf syncBuffer
	m := NewConfigManager(path, WithDebounce(0))
	m.SetLogger(log.New(&buf, "", 0))
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}
	if !strings.Contains(buf.String(), `references unknown profile "nosuch"`) {
		t.Errorf("the unknown-profile WARN did not reach the manager's logger: %q", buf.String())
	}
}

func TestLoad_LastReloadReadsTheManagersClock(t *testing.T) {
	t.Parallel()
	path := filepath.Join(t.TempDir(), "config.yaml")
	writeTestYAML(t, path, "defaults:\n  mysql_connections: 80\ntenants:\n  t-a:\n    mysql_connections: \"5\"\n")

	at := time.Date(2031, 5, 6, 7, 8, 9, 0, time.UTC)
	m := NewConfigManager(path, WithDebounce(0))
	m.SetClock(clockwork.NewFakeClockAt(at))
	m.SetLogger(log.New(io.Discard, "", 0))
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}
	if got := m.LastReload(); !got.Equal(at) {
		t.Errorf("LastReload = %v, want the manager's clock %v", got, at)
	}
}
