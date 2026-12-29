package main

// served_next_expiry_test.go — served-values --schedules-only's
// `next_expiry`: following it from one document to the next visits every
// instant at which the tree changes, and ends.
//
// Seams: none — t.TempDir() trees through runOnce.

import (
	"encoding/json"
	"fmt"
	"math/rand"
	"reflect"
	"strings"
	"testing"
)

// TestServedValues_NextExpiryWalksTheTree: tx's own time-box gives way to its
// profile's, which is time-boxed itself; a sub-second instant is not rounded
// (a rounded one would read the state before it and name it again for ever);
// one past the year 9999 in UTC, which --at cannot take, is none to come;
// the profile's never lapses to a root value (nothing else serves the key), and
// tx's own giving way to it is still named.
func TestServedValues_NextExpiryWalksTheTree(t *testing.T) {
	const key = "mysql_connections"
	box := func(value, expires string) string {
		return "    " + key + ":\n      default: \"" + value + "\"\n      expires: \"" + expires + "\"\n"
	}
	dir := writeTree(t, map[string]string{
		"_defaults.yaml": "defaults: {}\nprofiles:\n  gold:\n" + box("72", "2030-06-01T08:00:00.5+08:00"),
		"tx.yaml":        "tenants:\n  tx:\n    _profile: gold\n" + box("70", "2030-03-01T00:00:00Z"),
		"ty.yaml":        "tenants:\n  ty:\n    _profile: gold\n",
		"tz.yaml":        "tenants:\n  tz:\n" + box("70", "9999-12-31T23:59:59-08:00"),
	})
	var got []nextExpiry
	at := "2030-01-01T00:00:00Z"
	for range 5 {
		code, out, errOut := runOnce(t, "served-values", "--config-dir", dir, "--schedules-only", "--at", at)
		if code != 0 {
			t.Fatalf("exit %d: %s", code, errOut)
		}
		var doc struct {
			NextExpiry *nextExpiry `json:"next_expiry"`
		}
		if err := json.Unmarshal([]byte(out), &doc); err != nil {
			t.Fatal(err)
		}
		if doc.NextExpiry == nil {
			t.Fatal("no next_expiry in a --schedules-only document")
		}
		got = append(got, *doc.NextExpiry)
		if at = doc.NextExpiry.At; at == "" {
			break
		}
	}
	want := []nextExpiry{{"2030-03-01T00:00:00Z", []string{"tx"}}, {"2030-06-01T00:00:00.5Z", []string{"tx", "ty"}}, {"", []string{}}}
	if !reflect.DeepEqual(got, want) {
		t.Errorf("next_expiry walk = %q, want %q", got, want)
	}
}

// TestServedValues_NextExpirySeesBeneathAValuePutBack: tx's own value has
// expired and is served still, its profile's being no number; the profile's
// ending is what brings the root's in, so it is named though no map of tx
// shows it.
func TestServedValues_NextExpirySeesBeneathAValuePutBack(t *testing.T) {
	const key = `'redis_connected_clients{db="a"}'`
	box := func(value, expires string) string {
		return "    " + key + ":\n      default: \"" + value + "\"\n      expires: \"" + expires + "\"\n"
	}
	dir := writeTree(t, map[string]string{
		"_defaults.yaml": "defaults:\n  " + key + ": 50\nprofiles:\n  gold:\n" + box("abc", "2031-01-01T00:00:00Z"),
		"tx.yaml":        "tenants:\n  tx:\n    _profile: gold\n" + box("5", "2029-01-01T00:00:00Z"),
	})
	read := func(at string) (served string, next nextExpiry) {
		code, out, errOut := runOnce(t, "served-values", "--config-dir", dir, "--schedules-only", "--at", at)
		mustOK(t, code, errOut)
		var doc struct {
			Tenants    map[string]json.RawMessage `json:"tenants"`
			NextExpiry nextExpiry                 `json:"next_expiry"`
		}
		if err := json.Unmarshal([]byte(out), &doc); err != nil {
			t.Fatal(err)
		}
		return string(doc.Tenants["tx"]), doc.NextExpiry
	}
	before, next := read("2029-01-01T00:00:00Z")
	if want := (nextExpiry{"2031-01-01T00:00:00Z", []string{"tx"}}); !reflect.DeepEqual(next, want) {
		t.Errorf("next_expiry = %q, want %q", next, want)
	}
	after, last := read("2031-01-01T00:00:00Z")
	if before == after || last.At != "" {
		t.Errorf("tx did not change there, or the walk does not end:\n%s\n%s\n%q", before, after, last)
	}
}

// TestServedValues_NextExpiryNamesEveryTenantThatChanges: over random trees
// with time-boxes at every layer (tenant, profile, subtree defaults, a root
// platform file's entry; disables, values no number and both spellings of a tier included), the
// schedules read by following next_expiry — only its tenants, at its instant —
// are at every moment those of a reading of the whole tree. No tree holds two
// keys giving one series, which hides every schedule.
func TestServedValues_NextExpiryNamesEveryTenantThatChanges(t *testing.T) {
	t.Parallel()
	rng := rand.New(rand.NewSource(3802))
	month := func(m int) string { return fmt.Sprintf("2030-%02d-01T00:00:00Z", m) }
	body := func(indent string) string {
		var b strings.Builder
		for _, key := range []string{"mysql_connections", "mysql_connections_critical", "redis_evicted_keys"} {
			switch value := []string{"70", "90", "disable", "abc"}[rng.Intn(4)]; rng.Intn(4) {
			case 0:
				fmt.Fprintf(&b, "%s%s: \"%s\"\n", indent, key, value)
			case 1, 2:
				fmt.Fprintf(&b, "%s%s:\n%s  default: \"%s\"\n%s  expires: \"%s\"\n", indent, key, indent, value, indent, month(2+rng.Intn(9)))
			}
		}
		if b.Len() == 0 {
			return indent + "_silent_mode: disable\n"
		}
		return b.String()
	}
	read := func(dir, at string, tenants []string) (map[string]json.RawMessage, nextExpiry) {
		args := []string{servedValuesCmd, "--config-dir", dir, "--schedules-only", "--at", at}
		for _, tenant := range tenants {
			args = append(args, "--tenant", tenant)
		}
		code, stdout, stderr := runOnce(t, args...)
		mustOK(t, code, stderr)
		var doc struct {
			Tenants map[string]struct {
				Schedules map[string]struct {
					Segments json.RawMessage `json:"segments"`
				} `json:"schedules"`
			} `json:"tenants"`
			NextExpiry nextExpiry `json:"next_expiry"`
		}
		if err := json.Unmarshal([]byte(stdout), &doc); err != nil {
			t.Fatal(err)
		}
		out := map[string]json.RawMessage{}
		for tenant, day := range doc.Tenants {
			served := map[string]json.RawMessage{}
			for key, sch := range day.Schedules {
				if strings.Contains(string(sch.Segments), `"value":null`) && !strings.Contains(string(sch.Segments), `"value":"`) {
					continue // served nothing: listed only while its line is
				}
				served[key] = sch.Segments
			}
			raw, err := json.Marshal(served)
			if err != nil {
				t.Fatal(err)
			}
			out[tenant] = raw
		}
		return out, doc.NextExpiry
	}
	changes := 0
	for n := range 60 {
		files := map[string]string{
			"_defaults.yaml":     "defaults:\n  mysql_connections: 80\nprofiles:\n  gold:\n" + body("    "),
			"_platform.yaml":     "tenants:\n  ta:\n" + body("    "),
			"sub/_defaults.yaml": "defaults:\n" + body("  "),
			"ta.yaml":            "tenants:\n  ta:\n" + body("    "),
			"tb.yaml":            "tenants:\n  tb:\n    _profile: gold\n" + body("    "),
			"sub/tc.yaml":        "tenants:\n  tc:\n    _profile: gold\n" + body("    "),
		}
		dir := writeConfD(t, files)
		state, next := read(dir, month(1), nil)
		for m := 1; m <= 12; m++ {
			for next.At != "" && next.At <= month(m) {
				var changed map[string]json.RawMessage
				changed, next = read(dir, next.At, next.Tenants)
				for tenant, day := range changed {
					state[tenant] = day
					changes++
				}
			}
			whole, _ := read(dir, month(m), nil)
			if !reflect.DeepEqual(state, whole) {
				t.Fatalf("tree %d at %s:\nfollowed %s\nwhole    %s\n%v", n, month(m), state, whole, files)
			}
		}
	}
	if changes < 60 {
		t.Fatalf("only %d tenant states changed over all the trees: nothing was tested", changes)
	}
}
