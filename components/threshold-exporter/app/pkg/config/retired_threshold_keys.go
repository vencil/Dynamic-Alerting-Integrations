//config:layer value

package config

// retired_threshold_keys.go — threshold keys retired from the contract.
//
// A retired threshold key is one no rule pack reads any more, recorded in the
// threshold registry's `retired_keys:` section (rule-packs/threshold-registry.yaml)
// with the key that replaces it (or none), the issue that retired it and a
// hint. The table is GENERATED from that section into
// retired_threshold_keys_gen.go by `check_threshold_registry.py --regen`;
// `--ci` fails while it is stale. This file is the lookup over it.
//
// ⛔ WHY A TABLE AND NOT A READER CHECK. The exporter serves a row for any
// numeric key a `defaults:` declares, so a retired key the deployment's own
// root `_defaults.yaml` still writes is "read" by the exporter, and only the
// advisory `no_alert` row said nothing alerts on it (ADR-205 §10:
// the deployment's own rules may read such a key, which the platform cannot
// see). The registry is what knows the key was retired, so the shared key
// verdict refuses it from this table, in every layer, whatever reads it.
//
// Lookup contract: the key's head (the part before `{`), exactly or with a
// `_critical` suffix — so retiring a key also retires its critical tier. A
// derived `<old>_critical` names `<replaced_by>_critical` as its replacement.
// An entry written for the `_critical` key itself wins over the derived one.
// ⛔ Never a prefix match: `<old>_x` is not retired.

import (
	"cmp"
	"fmt"
	"strconv"
	"strings"
	"sync"
)

// retiredThresholdKey is one entry of the registry's `retired_keys:`.
type retiredThresholdKey struct {
	key        string
	replacedBy string // "" when nothing replaces it
	tracking   int
	hint       string
}

// retiredThresholdKeysFixture is empty in every shipped binary. A test build
// of da-guard sets it with `-ldflags -X` (tests/_go_build.py ldflags_x) to
// add entries the committed registry does not have, as
// `<key>:<replaced_by>:<tracking>[,…]` (replaced_by may be empty) — so the
// tools that judge through da-guard can be measured on a retired key while
// the registry has none. ⛔ A test seam, read once at init; the generated
// table is the contract.
var retiredThresholdKeysFixture string

func init() {
	retiredThresholdKeys = append(retiredThresholdKeys, parseRetiredFixture(retiredThresholdKeysFixture)...)
}

// parseRetiredFixture reads retiredThresholdKeysFixture's format; a malformed
// entry panics: only a test build sets it, and a fixture that silently adds
// nothing would make that test pass for the wrong reason.
func parseRetiredFixture(s string) []retiredThresholdKey {
	if s == "" {
		return nil
	}
	var out []retiredThresholdKey
	for _, e := range strings.Split(s, ",") {
		f := strings.Split(e, ":")
		if len(f) != 3 || f[0] == "" {
			panic(fmt.Sprintf("retiredThresholdKeysFixture: %q is not <key>:<replaced_by>:<tracking>", e))
		}
		n, err := strconv.Atoi(f[2])
		if err != nil || n < 1 {
			panic(fmt.Sprintf("retiredThresholdKeysFixture: %q: tracking is not an issue number", e))
		}
		out = append(out, retiredThresholdKey{key: f[0], replacedBy: f[1], tracking: n,
			hint: "test fixture entry"})
	}
	return out
}

// retiredThresholdIn is table's entry for key's head, if any: the head's
// own entry, else — for a `<base>_critical` head — base's entry carried to
// the critical tier (the file comment's lookup contract).
func retiredThresholdIn(table []retiredThresholdKey, key string) (retiredThresholdKey, bool) {
	head, _ := splitKeyHead(key)
	if r, ok := retiredExact(table, head); ok {
		return r, true
	}
	if base, found := strings.CutSuffix(head, criticalSuffix); found {
		if r, ok := retiredExact(table, base); ok {
			r.key = head
			if r.replacedBy != "" {
				r.replacedBy += criticalSuffix
			}
			return r, true
		}
	}
	return retiredThresholdKey{}, false
}

func retiredExact(table []retiredThresholdKey, head string) (retiredThresholdKey, bool) {
	for _, r := range table {
		if r.key == head {
			return r, true
		}
	}
	return retiredThresholdKey{}, false
}

// text is the hint printed for a retired threshold key: it names the key
// that replaces it (or says none does), the issue, and the registry's hint.
func (r retiredThresholdKey) text() string {
	if r.replacedBy != "" {
		return fmt.Sprintf("retired threshold key (#%d): write `%s` instead; %s", r.tracking, r.replacedBy, r.hint)
	}
	return fmt.Sprintf("retired threshold key (#%d) with no replacement: remove it; %s", r.tracking, r.hint)
}

// RetiredThresholdHint is the hint for key when its head is a retired
// threshold key (the registry's `retired_keys:`), else "". A `_` key is
// never one: retired reserved keys are RetiredHint's.
func RetiredThresholdHint(key string) string {
	if r, ok := retiredThresholdIn(retiredThresholdKeys, key); ok {
		return r.text()
	}
	return ""
}

// RetiredThresholdKeys is the key of every entry of the registry's
// `retired_keys:`, in table order: the closed label set of
// da_config_retired_key{key}.
func RetiredThresholdKeys() []string {
	out := make([]string, 0, len(retiredThresholdKeys))
	for _, r := range retiredThresholdKeys {
		out = append(out, r.key)
	}
	return out
}

// RetiredThresholdKeyOf is the table entry key falls under, by the lookup
// contract above, else "": `<old>{…}` and `<old>_critical` both give `<old>`
// (the latter unless the table holds `<old>_critical` itself).
func RetiredThresholdKeyOf(key string) string {
	head, _ := splitKeyHead(key)
	index := retiredThresholdIndex()
	if index[head] {
		return head
	}
	if base, found := strings.CutSuffix(head, criticalSuffix); found && index[base] {
		return base
	}
	return ""
}

// retiredThresholdIndex is the table's keys as a set, built once: the
// exporter asks about every key of the tree on every commit. Built on first
// use, after init added the fixture.
var retiredThresholdIndex = sync.OnceValue(func() map[string]bool {
	out := make(map[string]bool, len(retiredThresholdKeys))
	for _, r := range retiredThresholdKeys {
		out[r.key] = true
	}
	return out
})

// RetiredThresholdKeyUse is one place a config file writes a retired
// threshold key. It keeps the parts and not the text: a tree can write one in
// every tenant, and the WARN prints only the first few.
type RetiredThresholdKeyUse struct {
	// Retired: the table entry (RetiredThresholdKeyOf).
	Retired string
	// File is the file that writes it, "" in single-file mode.
	File string
	// Section is the top-level block: defaults, tenants or profiles.
	Section string
	// Owner is the tenant or the profile, "" for defaults.
	Owner string
	// Key as the file writes it.
	Key string
}

// Head is the key without its dimensions: what the hint depends on, where
// `<old>_critical` and `<old>` have different replacements.
func (u RetiredThresholdKeyUse) Head() string {
	head, _ := splitKeyHead(u.Key)
	return head
}

// Place is "<section>.<key>", or "<section>.<owner>.<key>" for a tenant's or
// a profile's, after "<file>: " when the file is known.
func (u RetiredThresholdKeyUse) Place() string {
	place := u.Section + "." + u.Key
	if u.Section != "defaults" {
		place = u.Section + "." + u.Owner + "." + u.Key
	}
	if u.File != "" {
		return u.File + ": " + place
	}
	return place
}

// Compare orders uses by file, section, owner and key.
func (u RetiredThresholdKeyUse) Compare(v RetiredThresholdKeyUse) int {
	return cmp.Or(
		strings.Compare(u.File, v.File),
		strings.Compare(u.Section, v.Section),
		strings.Compare(u.Owner, v.Owner),
		strings.Compare(u.Key, v.Key),
	)
}

// AppendRetiredThresholdKeyUses appends to out every retired threshold key
// this config writes with a value — in `defaults:`, a tenant or a profile —
// in no particular order, each with File file.
//
// ⛔ Call it on one file's own decode: applying the profiles copies their keys
// into the tenants and drops expired values, so after that it is no longer
// what the file writes.
func (c *ThresholdConfig) AppendRetiredThresholdKeyUses(out []RetiredThresholdKeyUse, file string) []RetiredThresholdKeyUse {
	for key := range c.Defaults {
		if r := RetiredThresholdKeyOf(key); r != "" {
			out = append(out, RetiredThresholdKeyUse{Retired: r, File: file, Section: "defaults", Key: key})
		}
	}
	for id, keys := range c.Tenants {
		for key := range keys {
			if r := RetiredThresholdKeyOf(key); r != "" {
				out = append(out, RetiredThresholdKeyUse{Retired: r, File: file, Section: "tenants", Owner: id, Key: key})
			}
		}
	}
	for name, keys := range c.Profiles {
		for key := range keys {
			if r := RetiredThresholdKeyOf(key); r != "" {
				out = append(out, RetiredThresholdKeyUse{Retired: r, File: file, Section: "profiles", Owner: name, Key: key})
			}
		}
	}
	return out
}
