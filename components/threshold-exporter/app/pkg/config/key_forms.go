//config:layer value

package config

// The parts of a threshold key and of the row it serves that every layer
// reads: the `_critical` suffix, the head before a `{`, the declared-key set,
// and one layer's map with its dimensional keys in one spelling
// (dimensional_key.go has the spelling rule itself).

import (
	"sort"
	"strings"
)

const criticalSuffix = "_critical"

// splitKeyHead splits a key at its first `{` (a dimensional key's label
// part, kept as written); a key with none, or starting with one, is all head.
func splitKeyHead(key string) (head, rest string) {
	if i := strings.IndexByte(key, '{'); i > 0 {
		return key[:i], key[i:]
	}
	return key, ""
}

// declaredSet is the platform's declared-without-value key list
// (`optional_overrides:`) as a membership set.
//
// ⚠️ Nothing validates the list's contents: an entry that is a typo, carries
// stray whitespace, names a key no rule pack consumes, or is written in a
// `_critical` / dimensional spelling the cascade never looks up whole is a
// silently inert member. The membership matrix records those rows as known
// gaps (tests/shared/optional_overrides_membership_matrix.json).
//
// ⚠️ It runs per scrape (Resolve), so the empty-list fast path is
// load-bearing: with nothing declared it must not allocate on the hot path.
// A nil map still answers `_, ok := m[k]` correctly.
func declaredSet(keys []string) map[string]struct{} {
	if len(keys) == 0 {
		return nil
	}
	out := make(map[string]struct{}, len(keys))
	for _, k := range keys {
		out[k] = struct{}{}
	}
	return out
}

// keySpellings is what one layer's map wrote beside the canonical spelling of
// a dimensional key. nil (the steady state) when it wrote every key
// canonically and no threshold twice.
type keySpellings struct {
	// written: canonical key → the spelling the layer wrote, for the keys
	// it did not write canonically.
	written map[string]string
	// dups: the key the layer serves → the other spellings of the same
	// threshold the layer also wrote (as written, sorted). /metrics does not
	// serve them.
	dups map[string][]string
}

func (s *keySpellings) addDup(served, loser string) {
	if s.dups == nil {
		s.dups = make(map[string][]string)
	}
	d := append(s.dups[served], loser)
	sort.Strings(d)
	s.dups[served] = d
}

// tenantDups is the tenant layer's dups (keySpellings), nil when none.
func tenantDups(s *keySpellings) map[string][]string {
	if s == nil {
		return nil
	}
	return s.dups
}

// normalizeKeys is one layer's map with every dimensional key in its
// canonical spelling, and what that changed (nil: nothing). m itself, with
// no allocation, when no key needs re-spelling — the steady state.
//
// Two spellings of one threshold in the same map: the spelling that already
// is canonical wins, else the smallest text; a spelling that writes nothing
// (null, nullThreshold) never wins over one that writes, and is not a
// duplicate either (#2418's rule: a null beside another spelling writes
// nothing). The losers are recorded in dups.
func normalizeKeys[V any](m map[string]V) (map[string]V, *keySpellings) {
	out := m
	var s *keySpellings
	respell := false
	for k := range m {
		if c, ok := canonicalDimensionalKey(k); ok && c != k {
			respell = true
			break
		}
	}
	if respell {
		groups := make(map[string][]string, len(m))
		for k := range m {
			c, _ := canonicalDimensionalKey(k)
			groups[c] = append(groups[c], k)
		}
		out = make(map[string]V, len(groups))
		s = &keySpellings{}
		for c, ks := range groups {
			win := ks[0]
			if len(ks) > 1 {
				win = spellingWinner(c, ks, m)
				for _, k := range ks {
					if k != win && !nullThreshold(c, any(m[k])) {
						s.addDup(c, k)
					}
				}
			}
			out[c] = m[win]
			if win != c {
				if s.written == nil {
					s.written = make(map[string]string)
				}
				s.written[c] = win
			}
		}
	}
	return out, s
}

// spellingWinner picks which of ks — spellings of canonical key c in m —
// the layer serves (see normalizeKeys).
func spellingWinner[V any](c string, ks []string, m map[string]V) string {
	win := ""
	winWrites := false
	for _, k := range ks {
		writes := !nullThreshold(c, any(m[k]))
		switch {
		case win == "":
		case writes != winWrites:
			if !writes {
				continue
			}
		case win == c:
			continue
		case k != c && k > win:
			continue
		}
		win, winWrites = k, writes
	}
	return win
}

// rowSink is told, for a threshold row a resolve phase produces, the
// canonical tenant-config key the row serves and the metric key the
// row's component / metric labels were parsed from ("" for a
// custom-alert row). nil on the public resolve path, so the phases skip the
// reporting entirely.
type rowSink func(key, metricKey string, row ResolvedThreshold)

// appendRow appends row and, when sink is not nil, tells it the tenant-config
// key the row serves (servedKey) and the metric key its component / metric
// labels were parsed from (metricKey: no `_critical` suffix, no `{labels}`).
func appendRow(rows []ResolvedThreshold, metricKey string, row ResolvedThreshold, sink rowSink, servedKey string) []ResolvedThreshold {
	if sink != nil {
		sink(servedKey, metricKey, row)
	}
	return append(rows, row)
}
