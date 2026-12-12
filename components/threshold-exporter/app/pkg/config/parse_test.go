package config

// Unit tests of parse.go's helpers, and the two test-only readings of them:
// matchTimeWindow (the at-instant window reader, the oracle of
// schedule_dead_test.go) and clampDuration (clampDurationLogf with log.Printf).

import (
	"log"
	"strings"
	"testing"
	"time"
)

// matchTimeWindow reports whether now falls in the UTC "HH:MM-HH:MM" window,
// one window at a time. ⛔ It is parseTimeWindow + windowContains, the two
// functions entryAtMinute (what /metrics serves) and ScheduledValue.DaySegments
// read a schedule with, so it reads a window as they do.
func matchTimeWindow(window string, now time.Time) bool {
	start, end, ok := parseTimeWindow(window, nil)
	if !ok {
		return false
	}
	utcNow := now.UTC()
	return windowContains(start, end, utcNow.Hour()*60+utcNow.Minute())
}

// clampDuration is clampDurationLogf with log.Printf as its sink.
func clampDuration(value, param, tenant string) string {
	return clampDurationLogf(value, param, tenant, log.Printf)
}

func TestMatchTimeWindow(t *testing.T) {
	t.Parallel()
	tests := []struct {
		window string
		hour   int
		minute int
		want   bool
	}{
		// Same-day window 01:00-09:00
		{"01:00-09:00", 0, 30, false}, // before
		{"01:00-09:00", 1, 0, true},   // start (inclusive)
		{"01:00-09:00", 5, 30, true},  // middle
		{"01:00-09:00", 8, 59, true},  // just before end
		{"01:00-09:00", 9, 0, false},  // end (exclusive)
		{"01:00-09:00", 12, 0, false}, // after

		// Cross-midnight window 22:00-06:00
		{"22:00-06:00", 21, 59, false}, // before
		{"22:00-06:00", 22, 0, true},   // start (inclusive)
		{"22:00-06:00", 23, 30, true},  // late night
		{"22:00-06:00", 0, 0, true},    // midnight
		{"22:00-06:00", 3, 0, true},    // early morning
		{"22:00-06:00", 5, 59, true},   // just before end
		{"22:00-06:00", 6, 0, false},   // end (exclusive)
		{"22:00-06:00", 12, 0, false},  // midday

		// Edge: full day (should never match if start==end)
		{"00:00-00:00", 12, 0, false},

		// Edge: minute precision
		{"08:30-09:15", 8, 29, false},
		{"08:30-09:15", 8, 30, true},
		{"08:30-09:15", 9, 14, true},
		{"08:30-09:15", 9, 15, false},
	}

	for _, tt := range tests {
		now := time.Date(2026, 1, 15, tt.hour, tt.minute, 0, 0, time.UTC)
		got := matchTimeWindow(tt.window, now)
		if got != tt.want {
			t.Errorf("matchTimeWindow(%q, %02d:%02d) = %v, want %v", tt.window, tt.hour, tt.minute, got, tt.want)
		}
	}
}

func TestMatchTimeWindow_NonUTCInput(t *testing.T) {
	t.Parallel()
	// Input in JST (+9), window is UTC. 03:00 JST = 18:00 UTC
	jst := time.FixedZone("JST", 9*3600)
	now := time.Date(2026, 1, 15, 3, 0, 0, 0, jst) // 18:00 UTC

	// Window 01:00-09:00 UTC — 18:00 UTC should NOT match
	if matchTimeWindow("01:00-09:00", now) {
		t.Error("expected false: 18:00 UTC is outside 01:00-09:00 UTC")
	}

	// Window 17:00-20:00 UTC — 18:00 UTC should match
	if !matchTimeWindow("17:00-20:00", now) {
		t.Error("expected true: 18:00 UTC is inside 17:00-20:00 UTC")
	}
}

func TestParseHHMM(t *testing.T) {
	t.Parallel()
	tests := []struct {
		input  string
		wantH  int
		wantM  int
		wantOK bool
	}{
		{"00:00", 0, 0, true},
		{"23:59", 23, 59, true},
		{"09:30", 9, 30, true},
		{"  01:00  ", 1, 0, true}, // whitespace trimmed
		{"24:00", 0, 0, false},    // invalid hour (above upper bound)
		{"12:60", 0, 0, false},    // invalid minute (above upper bound)
		// Lower-bound rejection — surfaced as a real test gap by the
		// Go mutation pilot (#348). Without these cases, dropping the
		// `h < 0` / `m < 0` checks in parseHHMM doesn't fail any test.
		{"-5:00", 0, 0, false}, // invalid hour (below lower bound)
		{"12:-5", 0, 0, false}, // invalid minute (below lower bound)
		{"abc", 0, 0, false},   // garbage
		{"12", 0, 0, false},    // no colon
	}
	// A value with no colon is refused as malformed by the split check
	// itself, not by an empty minute further down (#3502: SplitN became
	// strings.Cut, so dropping the check no longer panics — the Go
	// mutation pilot's "drop format split check" needs this to be killed).
	if _, _, err := parseHHMM("12"); err == nil || !strings.Contains(err.Error(), "invalid HH:MM format") {
		t.Errorf("parseHHMM(%q): error %v, want the HH:MM format error", "12", err)
	}

	for _, tt := range tests {
		h, m, err := parseHHMM(tt.input)
		if tt.wantOK {
			if err != nil {
				t.Errorf("parseHHMM(%q): unexpected error %v", tt.input, err)
			} else if h != tt.wantH || m != tt.wantM {
				t.Errorf("parseHHMM(%q) = (%d, %d), want (%d, %d)", tt.input, h, m, tt.wantH, tt.wantM)
			}
		} else {
			if err == nil {
				t.Errorf("parseHHMM(%q): expected error, got (%d, %d)", tt.input, h, m)
			}
		}
	}
}

func TestClampDuration(t *testing.T) {
	tests := []struct {
		name   string
		value  string
		param  string
		expect string
	}{
		// Within bounds — no clamping
		{"within_group_wait", "30s", "group_wait", "30s"},
		{"within_group_interval", "1m", "group_interval", "1m"},
		{"within_repeat_interval", "1h", "repeat_interval", "1h"},
		// Below minimum — clamp up
		{"below_min_group_wait", "1s", "group_wait", "5s"},
		{"below_min_repeat_interval", "10s", "repeat_interval", "1m"},
		// Above maximum — clamp down
		{"above_max_group_wait", "10m", "group_wait", "5m"},
		{"above_max_repeat_interval", "100h", "repeat_interval", "72h"},
		// Invalid value — returns empty (logged as warning, value ignored)
		{"invalid_value", "abc", "group_wait", ""},
		// #2490: Alertmanager's syntax — multi-unit in order, d/w/y, no
		// fractions, no sub-millisecond units (am_duration_matrix.json has more)
		{"multi_unit_kept", "1h30m", "repeat_interval", "1h30m"},
		{"day_unit_kept", "1d", "repeat_interval", "1d"},
		{"day_unit_clamped", "4d", "repeat_interval", "72h"},
		{"fraction_dropped", "1.5h", "repeat_interval", ""},
		{"units_out_of_order_dropped", "30m1h", "repeat_interval", ""},
		{"nanoseconds_dropped", "1ns", "group_wait", ""},
		// Unknown param — return as-is (no guardrails defined)
		{"unknown_param", "30s", "unknown_param", "30s"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			got := clampDuration(tt.value, tt.param, "test-tenant")
			if got != tt.expect {
				t.Errorf("clampDuration(%q, %q) = %q, want %q", tt.value, tt.param, got, tt.expect)
			}
		})
	}
}

// TestFormatDuration_NoDay verifies formatDuration never outputs "d" suffix
// (Prometheus/Alertmanager only supports s/m/h).
func TestFormatDuration_NoDay(t *testing.T) {
	t.Parallel()
	tests := []struct {
		input time.Duration
		want  string
	}{
		{72 * time.Hour, "72h"},
		{24 * time.Hour, "24h"},
		{48 * time.Hour, "48h"},
		{1 * time.Hour, "1h"},
		{5 * time.Minute, "5m"},
		{30 * time.Second, "30s"},
	}
	for _, tt := range tests {
		got := formatDuration(tt.input)
		if got != tt.want {
			t.Errorf("formatDuration(%v) = %q, want %q", tt.input, got, tt.want)
		}
	}
}

func TestParseKeyWithLabels(t *testing.T) {
	t.Parallel()
	tests := []struct {
		input      string
		wantBase   string
		wantLabels map[string]string
		wantRegex  map[string]string
	}{
		// No labels
		{"redis_memory", "redis_memory", nil, nil},
		{"standalone", "standalone", nil, nil},
		// Single label (double quotes)
		{`redis_db_keys{db="db0"}`, "redis_db_keys", map[string]string{"db": "db0"}, nil},
		// Single label (single quotes)
		{`redis_db_keys{db='db0'}`, "redis_db_keys", map[string]string{"db": "db0"}, nil},
		// Multiple labels
		{`redis_queue_length{queue="tasks", priority="high"}`, "redis_queue_length", map[string]string{"queue": "tasks", "priority": "high"}, nil},
		// Spaces around equals and commas
		{`es_index_size{index = "logstash-*" , tier = "hot"}`, "es_index_size", map[string]string{"index": "logstash-*", "tier": "hot"}, nil},
		// B1: Regex label
		{`oracle_tablespace{tablespace=~"SYS.*"}`, "oracle_tablespace", nil, map[string]string{"tablespace": "SYS.*"}},
		// B1: Mixed exact + regex
		{`oracle_ts{env="prod", tablespace=~"SYS.*"}`, "oracle_ts", map[string]string{"env": "prod"}, map[string]string{"tablespace": "SYS.*"}},
	}

	for _, tt := range tests {
		base, labels, regex := parseKeyWithLabels(tt.input)
		if base != tt.wantBase {
			t.Errorf("parseKeyWithLabels(%q): base = %q, want %q", tt.input, base, tt.wantBase)
		}
		// Check exact labels
		if tt.wantLabels == nil {
			if labels != nil {
				t.Errorf("parseKeyWithLabels(%q): labels = %v, want nil", tt.input, labels)
			}
		} else {
			if len(labels) != len(tt.wantLabels) {
				t.Errorf("parseKeyWithLabels(%q): labels count = %d, want %d", tt.input, len(labels), len(tt.wantLabels))
				continue
			}
			for k, v := range tt.wantLabels {
				if labels[k] != v {
					t.Errorf("parseKeyWithLabels(%q): labels[%q] = %q, want %q", tt.input, k, labels[k], v)
				}
			}
		}
		// Check regex labels
		if tt.wantRegex == nil {
			if regex != nil {
				t.Errorf("parseKeyWithLabels(%q): regex = %v, want nil", tt.input, regex)
			}
		} else {
			if len(regex) != len(tt.wantRegex) {
				t.Errorf("parseKeyWithLabels(%q): regex count = %d, want %d", tt.input, len(regex), len(tt.wantRegex))
				continue
			}
			for k, v := range tt.wantRegex {
				if regex[k] != v {
					t.Errorf("parseKeyWithLabels(%q): regex[%q] = %q, want %q", tt.input, k, regex[k], v)
				}
			}
		}
	}
}

func TestParseLabelsStringWithOp(t *testing.T) {
	t.Parallel()
	tests := []struct {
		input     string
		wantExact map[string]string
		wantRegex map[string]string
	}{
		// Pure exact
		{`queue="tasks"`, map[string]string{"queue": "tasks"}, map[string]string{}},
		// Pure regex
		{`tablespace=~"SYS.*"`, map[string]string{}, map[string]string{"tablespace": "SYS.*"}},
		// Mixed
		{`env="prod", tablespace=~"SYS.*"`, map[string]string{"env": "prod"}, map[string]string{"tablespace": "SYS.*"}},
		// Multiple regex
		{`ns=~"db-.*", table=~"SYS.*"`, map[string]string{}, map[string]string{"ns": "db-.*", "table": "SYS.*"}},
	}

	for _, tt := range tests {
		exact, regex := parseLabelsStringWithOp(tt.input)
		for k, v := range tt.wantExact {
			if exact[k] != v {
				t.Errorf("parseLabelsStringWithOp(%q): exact[%q] = %q, want %q", tt.input, k, exact[k], v)
			}
		}
		for k, v := range tt.wantRegex {
			if regex[k] != v {
				t.Errorf("parseLabelsStringWithOp(%q): regex[%q] = %q, want %q", tt.input, k, regex[k], v)
			}
		}
	}
}
