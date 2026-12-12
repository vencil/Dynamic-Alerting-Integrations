package main

import (
	"encoding/json"
	"io"
	"strings"
	"testing"
	"time"
)

// --config-facts' document must not change with the instant the run loads
// at, even when the tree holds `expires:`: on a threshold (cut once it
// lapses), including a tenant whose only threshold lapses, and on the
// reserved keys the document reports (whose `expires:` the readers ignore).
func TestServedConfigFacts_SameDocumentEitherSideOfAnExpiry(t *testing.T) {
	t.Parallel()
	const lapse = "2026-06-01T00:00:00Z"
	dir := writeParityTree(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_connections: 80\n",
		"ta.yaml": "tenants:\n  ta:\n    mysql_connections: {default: \"5\", expires: \"" + lapse + "\"}\n" +
			"    _metadata:\n      owner: team-a\n    _expected_exporters: [mariadb]\n" +
			"    _severity_dedup: {default: enable, expires: \"" + lapse + "\"}\n" +
			"    _routing:\n      receiver:\n        type: webhook\n        url: \"https://hooks.example.com/ta\"\n" +
			"    _custom_alerts:\n      - recipe: threshold\n        name: q_high\n        metric: q_high_depth\n" +
			"        op: \">\"\n        window: 5m\n        threshold: \"1000:warning\"\n",
		"tz.yaml": "tenants:\n  tz:\n    mysql_connections: {default: \"7\", expires: \"" + lapse + "\"}\n",
	})
	doc := func(at time.Time) string {
		cfg, rep, _, _, ok := loadJSONTree(testCtx(servedValuesCmd, nil, io.Discard, io.Discard), dir, at, true)
		if !ok {
			t.Fatalf("load at %v failed", at)
		}
		problems, schedules := severityDedupReport(rep)
		b, err := json.Marshal(struct {
			Facts     map[string]servedTenantFacts
			Problems  []severityDedupProblem
			Schedules []severityDedupSchedule
		}{servedConfigFacts(cfg), problems, schedules})
		if err != nil {
			t.Fatal(err)
		}
		return string(b)
	}
	before := doc(time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC))
	after := doc(time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC))
	if !strings.Contains(after, `"tz":`) {
		t.Errorf("tenant tz, whose only threshold lapsed, is missing from the document: %s", after)
	}
	if before != after {
		t.Errorf("--config-facts differs across the expiry:\nbefore: %s\nafter:  %s", before, after)
	}
	// Premise: the threshold does lapse between the two instants.
	at := func(ts time.Time) bool {
		cfg, _, _, _, _ := loadJSONTree(testCtx(servedValuesCmd, nil, io.Discard, io.Discard), dir, ts, true)
		_, ok := cfg.Tenants["ta"]["mysql_connections"]
		return ok
	}
	if !at(time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)) || at(time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)) {
		t.Fatalf("premise: ta's mysql_connections should be loaded before %s and cut after", lapse)
	}
}
