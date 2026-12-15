package groups

// #4866: ParseConfig drops a stored member no write would accept, and a
// member listed twice, logging one line per drop.

import (
	"bytes"
	"encoding/json"
	"log/slog"
	"reflect"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/platform"
)

type droppedLine struct {
	Msg    string `json:"msg"`
	Level  string `json:"level"`
	Group  string `json:"group"`
	Member string `json:"member"`
	Index  int    `json:"index"`
	Reason string `json:"reason"`
}

// parseLogged parses data with a logger writing to a buffer of its own (no
// process-wide default is swapped, so the test may run in parallel) and
// returns the config and every log line.
func parseLogged(t *testing.T, data string) (*GroupsConfig, []droppedLine) {
	t.Helper()
	var buf bytes.Buffer
	cfg, err := parseConfig([]byte(data), slog.New(slog.NewJSONHandler(&buf, nil)))
	if err != nil {
		t.Fatalf("parseConfig: %v", err)
	}
	var lines []droppedLine
	for _, raw := range strings.Split(strings.TrimSpace(buf.String()), "\n") {
		if raw == "" {
			continue
		}
		var l droppedLine
		if err := json.Unmarshal([]byte(raw), &l); err != nil {
			t.Fatalf("log line %q: %v", raw, err)
		}
		lines = append(lines, l)
	}
	return cfg, lines
}

func TestParseConfig_DropsUnwritableAndDuplicateMembers(t *testing.T) {
	t.Parallel()
	cfg, lines := parseLogged(t, `groups:
  mixed:
    label: Mixed
    members:
      - p-ok
      - ../x
      - _defaults
      - `+platform.BatchTenantID+`
      - p-two
      - p-ok
      - Team_A
  clean:
    label: Clean
    members: [a, b]
`)
	if got, want := cfg.Groups["mixed"].Members, []string{"p-ok", "p-two"}; !reflect.DeepEqual(got, want) {
		t.Errorf("mixed members = %q, want %q (first occurrence kept, order unchanged)", got, want)
	}
	if got, want := cfg.Groups["clean"].Members, []string{"a", "b"}; !reflect.DeepEqual(got, want) {
		t.Errorf("clean members = %q, want %q", got, want)
	}

	want := []struct {
		member string
		index  int
		reason string // a substring of the logged reason
	}{
		{"../x", 1, "path separators"},
		{"_defaults", 2, "reserved control file"},
		{platform.BatchTenantID, 3, "is reserved"},
		{"p-ok", 5, "already members[0]"},
		{"Team_A", 6, "is not valid"},
	}
	if len(lines) != len(want) {
		t.Fatalf("got %d log lines, want %d: %+v", len(lines), len(want), lines)
	}
	for i, w := range want {
		l := lines[i]
		if l.Group != "mixed" || l.Member != w.member || l.Index != w.index || !strings.Contains(l.Reason, w.reason) {
			t.Errorf("line %d = %+v, want group mixed, member %q, index %d, reason containing %q",
				i, l, w.member, w.index, w.reason)
		}
		if l.Level != "WARN" || !strings.Contains(l.Msg, "dropped") {
			t.Errorf("line %d = level %q msg %q, want a WARN naming the drop", i, l.Level, l.Msg)
		}
	}
}

// A group whose every member is dropped is an empty group (the behaviour an
// empty group already has: only an unrestricted platform admin sees it).
func TestParseConfig_AllMembersInvalidLeavesAnEmptyGroup(t *testing.T) {
	t.Parallel()
	cfg, lines := parseLogged(t, `groups:
  broken:
    label: Broken
    members: ["../x", "_defaults", ""]
`)
	g, ok := cfg.Groups["broken"]
	if !ok {
		t.Fatal("group broken disappeared; want it kept, empty")
	}
	if len(g.Members) != 0 {
		t.Errorf("members = %q, want none", g.Members)
	}
	if len(lines) != 3 {
		t.Errorf("got %d log lines, want 3: %+v", len(lines), lines)
	}
	// What the next write stores: the cleaned list.
	out, err := MarshalConfig(cfg)
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(out), "../x") || strings.Contains(string(out), "_defaults") {
		t.Errorf("marshalled record still carries a dropped member:\n%s", out)
	}
}

// A clean record parses to itself and logs nothing.
func TestParseConfig_CleanRecordLogsNothing(t *testing.T) {
	t.Parallel()
	cfg, lines := parseLogged(t, sampleGroupsYAML)
	if len(lines) != 0 {
		t.Errorf("clean record logged %d lines: %+v", len(lines), lines)
	}
	if got := cfg.Groups["production-dba"].Members; !reflect.DeepEqual(got, []string{"db-a", "db-b"}) {
		t.Errorf("members = %q", got)
	}
}
