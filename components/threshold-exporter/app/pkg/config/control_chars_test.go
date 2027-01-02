package config

import (
	"bytes"
	"fmt"
	"log"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

func controlCharLines(t *testing.T, doc string) []string {
	t.Helper()
	var out []string
	for _, c := range controlCharsIn([]byte(doc)) {
		out = append(out, fmt.Sprintf("%s %U key=%v", c.Path, c.Char, c.InKey))
	}
	return out
}

// Every refused character, in an unmarked field and in a marked one.
func TestRefusedChar_EveryCodePoint(t *testing.T) {
	t.Parallel()
	breaks := map[rune]bool{'\t': true, '\n': true, '\r': true, 0x85: true, 0x2028: true, 0x2029: true}
	for r := rune(0); r <= 0x2100; r++ {
		control := r < 0x20 || (r >= 0x7f && r <= 0x9f) || r == 0x2028 || r == 0x2029
		s := "a" + string(r) + "b"
		if got, bad := refusedChar(s, false); bad != control || (bad && got != r) {
			t.Errorf("unmarked %U: got %U, %v; want refused=%v", r, got, bad, control)
		}
		if _, bad := refusedChar(s, true); bad != (control && !breaks[r]) {
			t.Errorf("marked %U: refused=%v, want %v", r, bad, control && !breaks[r])
		}
	}
}

func TestControlCharsIn(t *testing.T) {
	t.Parallel()
	for name, tc := range map[string]struct {
		doc  string
		want []string
	}{
		"threshold value": {"tenants:\n  tx:\n    cpu: \"70\\n\"\n", []string{"tenants.tx.cpu U+000A key=false"}},
		"threshold key":   {"tenants:\n  tx:\n    \"cpu\\nFAKE\": 1\n", []string{`tenants.tx.cpu\u000aFAKE U+000A key=true`}},
		"tenant id":       {"tenants:\n  \"t\\u2028x\": {}\n", []string{`tenants.t\u2028x U+2028 key=true`}},
		"metadata block scalar": {"tenants:\n  tx:\n    _metadata:\n      owner: |\n        a\n",
			[]string{"tenants.tx._metadata.owner U+000A key=false"}},
		"schedule window": {"tenants:\n  tx:\n    cpu: {default: 1, overrides: [{window: \"a\\tb\", value: 2}]}\n",
			[]string{"tenants.tx.cpu.overrides[0].window U+0009 key=false"}},
		"marked template and PEM": {"tenants:\n  tx:\n    _routing:\n      receiver:\n        type: slack\n        text: |\n          a\n          b\n" +
			"        http_config: {tls_config: {ca: \"x\\ny\\n\"}}\n      routes:\n      - receiver: {description: \"a\\nb\"}\n", nil},
		"marked field still refuses ESC": {"_routing_defaults: {receiver: {text: \"a\\eb\\n\"}}\n",
			[]string{"_routing_defaults.receiver.text U+001B key=false"}},
		"unmarked field of a receiver": {"_routing_defaults: {receiver: {channel: \"a\\nb\"}}\n",
			[]string{"_routing_defaults.receiver.channel U+000A key=false"}},
		"marked name elsewhere": {"tenants: {tx: {_metadata: {text: \"a\\nb\"}}}\n",
			[]string{"tenants.tx._metadata.text U+000A key=false"}},
		"below a marked field": {"_routing_defaults: {receiver: {http_config: {tls_config: {key: {secret: {key: \"a\\nb\"}}}}}}\n",
			[]string{"_routing_defaults.receiver.http_config.tls_config.key.secret.key U+000A key=false"}},
		// Judged where it is used: the anchor sits in a marked field.
		"alias of a marked value": {"tenants: {tx: {_routing: {receiver: {text: &m \"a\\nb\"}}, _metadata: {owner: *m}}}\n",
			[]string{"tenants.tx._metadata.owner U+000A key=false"}},
		"every use of an alias": {"tenants: {tx: {_metadata: {a: &z \"a\\nb\", b: *z, c: *z}}}\n",
			[]string{"tenants.tx._metadata.a U+000A key=false", "tenants.tx._metadata.b U+000A key=false", "tenants.tx._metadata.c U+000A key=false"}},
		"merge keeps the field": {"tenants: {tx: {_routing: {receiver: &r {text: \"a\\nb\"}, routes: [{receiver: {<<: *r, title: x}}]}}}\n", nil},
		"merge into another field": {"tenants: {tx: {_routing: {receiver: &r {text: \"a\\nb\"}}, _metadata: {<<: [*r]}}}\n",
			[]string{"tenants.tx._metadata.text U+000A key=false"}},
		"domain policies":  {"domain_policies: {fin: {description: \"a\\nb\"}}\n", nil},
		"folded and plain": {"tenants:\n  tx:\n    _metadata:\n      owner: a\n        b\n      note: >-\n        a\n        b\n      zh: 值班\n", nil},
		"empty":            {"", nil},
	} {
		if got := controlCharLines(t, tc.doc); !reflect.DeepEqual(got, tc.want) {
			t.Errorf("%s:\n got %q\nwant %q", name, got, tc.want)
		}
	}
}

// Nested aliases do not multiply one bad value without end.
func TestControlCharsIn_AliasFanOutIsBounded(t *testing.T) {
	t.Parallel()
	doc := "a0: &a0 [\"x\\n\"]\n"
	for i := 1; i < 40; i++ {
		doc += fmt.Sprintf("a%d: &a%d [*a%d, *a%d]\n", i, i, i-1, i-1)
	}
	if got := controlCharsIn([]byte(doc)); len(got) == 0 || len(got) > 2*maxAliasedHits {
		t.Fatalf("%d hits", len(got))
	}
}

func TestControlCharProblem_NamesNoValue(t *testing.T) {
	t.Parallel()
	got := controlCharsIn([]byte("tenants: {tx: {_routing: {receiver: {auth_password: \"s3cret\\n\"}}}}\n"))
	if len(got) != 1 {
		t.Fatalf("hits = %+v", got)
	}
	if p := got[0].Problem(); strings.Contains(p, "s3cret") || strings.Contains(p, "\n") || !strings.Contains(p, "U+000A") {
		t.Errorf("Problem = %q", p)
	}
}

func TestControlCharWrites_LeavesCarriedValues(t *testing.T) {
	t.Parallel()
	doc := func(owner, cpu string) []byte {
		return []byte(fmt.Sprintf("tenants: {tx: {_metadata: {owner: %q}, cpu: %q}}\n", owner, cpu))
	}
	aliased := func(b string) []byte {
		return []byte("tenants: {tx: {a: &o \"5\\n\", b: " + b + ", c: *o}}\n")
	}
	list := func(items string) []byte {
		return []byte("tenants: {tx: {_custom_alerts: [" + items + "]}}\n")
	}
	paths := func(cc []ControlChar) (out []string) {
		for _, c := range cc {
			out = append(out, c.Path)
		}
		return out
	}
	old := doc("a\nb", "70")
	for name, tc := range map[string]struct {
		body, carried []byte
		want          []string
	}{
		"kept as it was":               {doc("a\nb", "80"), old, nil},
		"changed, still broken":        {doc("a\nc", "70"), old, []string{"tenants.tx._metadata.owner"}},
		"another key":                  {doc("a\nb", "7\n"), old, []string{"tenants.tx.cpu"}},
		"one use of an alias replaced": {aliased("6"), aliased("*o"), nil},
		"item before it deleted":       {list(`{db: "a\nb"}`), list(`{db: ok}, {db: "a\nb"}`), nil},
		"one more copy of an item":     {list(`{db: "a\nb"}, {db: "a\nb"}`), list(`{db: "a\nb"}`), []string{"tenants.tx._custom_alerts[1].db"}},
		"nothing carried":              {doc("a\nb", "70"), nil, []string{"tenants.tx._metadata.owner"}},
		"carried unreadable":           {doc("a\nb", "70"), []byte("a: [\n"), []string{"tenants.tx._metadata.owner"}},
	} {
		if got := paths(ControlCharWrites(tc.body, tc.carried)); !reflect.DeepEqual(got, tc.want) {
			t.Errorf("%s: got %q, want %q", name, got, tc.want)
		}
	}
}

// Which files and tenants a scope judges.
func TestScopeControlChars(t *testing.T) {
	t.Parallel()
	root := t.TempDir()
	const v = "\"1\\n\""
	writeFiles(t, root, map[string]string{
		"_defaults.yaml":              "defaults:\n  cpu: " + v + "\n",
		"_defaults.yml":               "defaults:\n  mem: " + v + "\n", // not selected
		"_platform.yaml":              "tenants:\n  tx:\n    cpu: " + v + "\n  ty:\n    cpu: " + v + "\n",
		"team/_defaults.yaml":         "defaults:\n  cpu: " + v + "\n",
		"team/_routing_profiles.yaml": "routing_profiles:\n  p:\n    group_by: [" + v + "]\n",
		"team/_notes.yaml":            "a: " + v + "\n", // read by no one
		"team/tx.yaml":                "tenants:\n  tx:\n    cpu: " + v + "\n",
		"other/ty.yaml":               "tenants:\n  ty:\n    cpu: " + v + "\n",
		"other/_defaults.yaml":        "defaults:\n  cpu: " + v + "\n",
	})
	team := []string{
		"_defaults.yaml:defaults.cpu:", "_platform.yaml:tenants.tx.cpu:tx",
		"team/_defaults.yaml:defaults.cpu:", "team/_routing_profiles.yaml:routing_profiles.p.group_by[0]:",
		"team/tx.yaml:tenants.tx.cpu:tx",
	}
	whole := []string{
		"_defaults.yaml:defaults.cpu:", "_platform.yaml:tenants.tx.cpu:tx", "_platform.yaml:tenants.ty.cpu:ty",
		"other/_defaults.yaml:defaults.cpu:", "other/ty.yaml:tenants.ty.cpu:ty",
		"team/_defaults.yaml:defaults.cpu:", "team/_routing_profiles.yaml:routing_profiles.p.group_by[0]:",
		"team/tx.yaml:tenants.tx.cpu:tx",
	}
	for scope, want := range map[string][]string{"": whole, "team": team} {
		scoped, err := ScopeEffective(root, filepath.Join(root, scope), ScanOptions{}, fixedNow)
		if err != nil {
			t.Fatal(err)
		}
		var got []string
		for _, c := range scoped.ControlChars {
			got = append(got, c.File+":"+c.Path+":"+c.Tenant)
		}
		if !reflect.DeepEqual(got, want) {
			t.Errorf("scope %q:\n got %q\nwant %q", scope, got, want)
		}
	}
}

// A `_` file below the root is no partial: its WARN is logged at its read.
func TestNestedPlatformFile_WarnsControlChars(t *testing.T) {
	t.Parallel()
	for name, want := range map[string]bool{"_defaults.yaml": true, "_routing_profiles.yaml": true, "_notes.yaml": false} {
		var buf bytes.Buffer
		reportUnparseableNestedPlatformFile("/c/team/"+name, []byte("a: \"x\\n\"\n"), nil, log.New(&buf, "", 0))
		if got := strings.Contains(buf.String(), "a: its value holds U+000A"); got != want {
			t.Errorf("%s: log %q, want named=%v", name, buf.String(), want)
		}
	}
}
