//config:layer value

package config

// platform_written.go — a root platform file's `tenants:` and `profiles:`
// bodies as written: what the platform overlay (platform_overlay.go) and the
// profile expansion (profile_overlay.go) read for merged_hash, /effective and
// da-guard. In the value layer because the typed decode of the file records
// it beside the values it serves (fileNotes.platform, set by
// parseRootPlatformFile from the same parse), so a reader that holds the
// decoded file does not decode it a second time.

import (
	"crypto/sha256"
	"encoding/hex"

	"gopkg.in/yaml.v3"
)

// platformWritten is one root platform file's record: its `tenants:` entries
// and `profiles:` bodies as written, each read the walker plane's way
// (the generic decode, normalized, threshold leaves re-read from their
// nodes, re-keyed by normalizeKeys), and its `optional_overrides:` keys.
// Built once by platformWrittenOf and only read afterwards; every reader
// copies what it takes (deepMerge, overlayAcrossSpellings into a new map).
type platformWritten struct {
	// source is the SHA-256 of the bytes the record was decoded from: what
	// a reader matches against the file's hash before it reads the record
	// in place of the bytes (writtenOf).
	source [sha256.Size]byte
	// tenants is each `tenants:` entry whose body is a mapping with at
	// least one write left once its null thresholds are dropped (a null
	// threshold is no write), by tenant id. nil when there is none.
	tenants map[string]map[string]any
	// tenantSpell is, per tenant, what normalizeKeys changed in its entry;
	// nil: nothing.
	tenantSpell map[string]*keySpellings
	// profiles is each `profiles:` body by name, nil for a null body (a
	// known, empty profile). nil when the file writes no profile — and only
	// then: a file with one is listed in PlatformProfiles' merge order.
	profiles map[string]map[string]any
	// profileSpell is, per profile, what normalizeKeys changed in its body;
	// nil: nothing.
	profileSpell map[string]*keySpellings
	// declared is the canonical keys of the file's `optional_overrides:`
	// (canonicalizeOptionalOverrides); nil when it lists none. Read only
	// for a defaults carrier (PlatformProfiles.declared).
	declared map[string]struct{}
}

// platformWrittenOf is the record of a file whose typed decode accepted
// data: doc is that decode's parse (the yaml.v3 node of data, which
// yaml.Unmarshal would build), optionalOverrides its `optional_overrides:`.
// Each block is decoded generically from doc — the decode the walker plane
// reads a platform file with — so the record holds what decoding the bytes
// again gave, without parsing them.
//
// A block whose generic decode fails contributes nothing, as when the
// bytes were decoded again. Measured over the platform files the tests
// pin: the typed decode accepts no such file (parse-tree refuses first what
// the generic decode refuses), so this is a guard, not a path.
func platformWrittenOf(doc *yaml.Node, optionalOverrides []string, data []byte) *platformWritten {
	w := &platformWritten{source: sha256.Sum256(data)}
	if doc.Kind == 0 {
		return w // an empty document writes nothing
	}
	var t struct {
		Tenants map[string]any `yaml:"tenants"`
	}
	if doc.Decode(&t) == nil && len(t.Tenants) > 0 {
		w.readTenants(doc, t.Tenants)
	}
	var p struct {
		Profiles          map[string]any `yaml:"profiles"`
		OptionalOverrides []any          `yaml:"optional_overrides"`
	}
	if doc.Decode(&p) != nil {
		return w
	}
	if len(optionalOverrides) > 0 {
		w.declared = canonicalizeOptionalOverrides(optionalOverrides)
	}
	if len(p.Profiles) > 0 {
		w.readProfiles(doc, p.Profiles)
	}
	return w
}

// readTenants records the `tenants:` entries of doc, generically decoded
// as tenants. An entry whose body is not a mapping, or that writes nothing
// once its null thresholds are dropped, is not recorded.
func (w *platformWritten) readTenants(doc *yaml.Node, tenants map[string]any) {
	var nodes struct {
		Tenants map[string]yaml.Node `yaml:"tenants"`
	}
	_ = doc.Decode(&nodes)      // decoded above: cannot fail here
	var texts map[string]string // a scalar `_profile` is its text
	for tid, body := range tenants {
		m, ok := normalizeDecoded(body).(map[string]any)
		if n, has := nodes.Tenants[tid]; has && ok {
			withThresholdLeaves(m, resolveAlias(&n)) // #3250
		}
		// A threshold written as null is no write: the entry does
		// not own the key, so an earlier file's or the profile's value, or
		// the chain's, shows through — as on /metrics (ParseConfigFile).
		m = withoutNullThresholds(m)
		if !ok || len(m) == 0 {
			continue
		}
		if _, has := m["_profile"]; has {
			if texts == nil {
				texts = profileTexts(doc.Decode)
			}
			withProfileText(m, texts, tid)
		}
		if w.tenants == nil {
			w.tenants = make(map[string]map[string]any, len(tenants))
		}
		var spell *keySpellings
		if m, spell = normalizeKeysTaking(m, levelTakes); spell != nil { // #2031, #4253
			if w.tenantSpell == nil {
				w.tenantSpell = make(map[string]*keySpellings)
			}
			w.tenantSpell[tid] = spell
		}
		w.tenants[tid] = m
	}
}

// readProfiles records the `profiles:` bodies of doc, generically decoded
// as profiles.
func (w *platformWritten) readProfiles(doc *yaml.Node, profiles map[string]any) {
	var nodes struct {
		Profiles map[string]yaml.Node `yaml:"profiles"`
	}
	_ = doc.Decode(&nodes) // decoded above: cannot fail here
	w.profiles = make(map[string]map[string]any, len(profiles))
	for name, body := range profiles {
		// A null body is a known, empty profile (the typed decode
		// accepted the file, so any other body is a mapping).
		m, _ := normalizeDecoded(body).(map[string]any)
		if n, ok := nodes.Profiles[name]; ok {
			withThresholdLeaves(m, resolveAlias(&n)) // #3250
		}
		m, spell := normalizeKeysTaking(m, levelTakes) // #2031, #4253
		if spell != nil {
			if w.profileSpell == nil {
				w.profileSpell = make(map[string]*keySpellings)
			}
			w.profileSpell[name] = spell
		}
		w.profiles[name] = m
	}
}

// writtenOf is c's record when c is a root platform file's decode
// (parseRootPlatformFile) of the bytes whose SHA-256 is sum (hex,
// TreeFile.Hash's form); nil otherwise — a config decoded without a record,
// or from other bytes. A reader given nil decodes the bytes it holds.
func (c *ThresholdConfig) writtenOf(sum string) *platformWritten {
	w := c.platformRecord()
	if w == nil {
		return nil
	}
	var source [2 * sha256.Size]byte
	hex.Encode(source[:], w.source[:])
	if string(source[:]) != sum {
		return nil
	}
	return w
}

// platformRecord is c's record (fileNotes.platform), whatever bytes it was
// decoded from; nil when c has none.
func (c *ThresholdConfig) platformRecord() *platformWritten {
	if c.notes == nil {
		return nil
	}
	return c.notes.platform
}
