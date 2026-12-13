package main

import "testing"

// ?at= promises RFC 3339 §5.6 date-time. time.Parse(time.RFC3339, ...) is
// wider; each "refused" row below is one it takes.
func TestParseRFC3339(t *testing.T) {
	for _, tc := range []struct {
		in string
		ok bool
	}{
		{"2026-01-02T03:04:05Z", true},
		{"2026-01-02T03:04:05.123456789Z", true},
		{"2026-01-02T03:04:05+08:00", true},
		{"2026-01-02T03:04:05-23:59", true},
		{"2026-01-02t03:04:05z", true},       // RFC 3339 lets T and Z be lower case
		{"2026-01-02T3:04:05Z", false},       // one-digit hour: time.Parse takes it
		{"2026-01-02T03:04:05,1Z", false},    // comma fraction: time.Parse takes it
		{"2026-01-02T03:04:05+24:00", false}, // offset hour 24: time.Parse takes it
		{"2026-01-02T03:04:05+08:60", false},
		{"2026-01-02 03:04:05Z", false},
		{"2026-01-02T03:04:05", false},
		{"2026-13-02T03:04:05Z", false}, // shape right, range wrong
		{"2026-01-02T03:04:60Z", false}, // a leap second: time.Time cannot hold one
		{"", false},
		{"2026-01-02T03:04:05Z\n", false},
	} {
		_, err := parseRFC3339(tc.in)
		if (err == nil) != tc.ok {
			t.Errorf("parseRFC3339(%q): err=%v, want ok=%v", tc.in, err, tc.ok)
		}
	}
}
