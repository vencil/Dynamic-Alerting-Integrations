package main

import (
	"bytes"
	"log/slog"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/statestore"
)

// A misspelled top-level key reads as a record without what it holds, so no
// state record may pass over one in silence (#5126): each is refused or named
// in a WARN. Not parallel: it swaps slog's default, which the parsers log to.
func TestStateRecords_UnknownKeyIsNeverSilent(t *testing.T) {
	prev := slog.Default()
	t.Cleanup(func() { slog.SetDefault(prev) })
	const typo = "grops: {}\n"
	for key, record := range map[string]string{
		statestore.KeyGroups:           typo,
		statestore.KeyViews:            typo,
		statestore.KeyFederationPolicy: typo,
		statestore.KeyAccountRegistry:  typo,
		statestore.SubsetKey("t-a"):    typo,
		// Refuses a record without `fields`, which is not the case tested.
		statestore.LogVisibilityKey("t-a"): "fields: null\n" + typo,
	} {
		var logged bytes.Buffer
		slog.SetDefault(slog.New(slog.NewTextHandler(&logged, nil)))
		_, ok, err := parseStateRecord(key, []byte(record))
		if !ok {
			t.Fatalf("%s is not a state record", key)
		}
		if err == nil && (!strings.Contains(logged.String(), "field grops") || !strings.Contains(logged.String(), "record="+key)) {
			t.Errorf("%s: unknown key neither refused nor logged with the record (log %q)", key, logged.String())
		}
	}
}
