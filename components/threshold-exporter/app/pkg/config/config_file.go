//config:layer scan

package config

import (
	"crypto/sha256"
	"fmt"
	"sort"
	"unicode/utf8"

	"gopkg.in/yaml.v3"
)

// ParseConfigFile is the ONE decode of a conf.d file's bytes into a
// ThresholdConfig. Every plane that asks "is this file valid, and
// which tenants does it declare" asks it here:
//
//   - the conf.d walker (ScanDirTree → parseTenantDecls): a file this
//     rejects declares NO tenants, so it is absent from Tenants / Locate and
//     therefore from ResolveEffective (tenant-api /effective), ScopeEffective
//     (da-guard) and the exporter's hierarchy plane;
//   - the exporter's flat plane (package main's parsePartialConfig, and the
//     decoded partials the walker hands over in TreeScan.Partials), which
//     builds /metrics.
//
// ⛔ WHY ONE FUNCTION. If the walker decoded only the shape it needed
// (`tenants:` into map[string]yaml.Node) while the flat plane decoded the
// whole ThresholdConfig, the two would disagree on every file the lenient
// decode accepted and the full one rejected: a tenant whose body is a scalar,
// or a sibling `defaults:` / `max_metrics_per_tenant:` block of the wrong
// shape. Such a tenant resolved through /effective while /metrics never
// served it, and the exporter's divergence gauge (cause "a", removed by
// #1957) existed to report it after the fact. With one decode the same file
// content gets the same verdict on every plane.
//
// ⚠️ THAT IS A STATEMENT ABOUT ONE FILE'S BYTES, NOT "THE PLANES ALWAYS HOLD
// THE SAME TENANTS". One known exception, pre-existing and tracked (a second,
// the exporter's incremental tenant-only reload keeping a now-rejected file's
// last good values, was removed by #1980 — package main's
// TestOneTenantSet_IncrementalDropsABrokenFileLikeTheStatelessReaders pins
// that it agrees with ResolveEffective / ScopeEffective now):
//   - a `_`-prefixed platform file declaring `tenants:` is never parsed for
//     tenants by the walker, but the flat plane merges its `tenants:` block,
//     so /metrics serves a tenant /effective does not know — #1982.
//
// Semantics are a plain yaml.Unmarshal into ThresholdConfig — the flat
// plane's historical decode — pinned against that oracle over a variant
// corpus by config_file_test.go, with FOUR post-decode steps: a reserved
// key's mapping is kept whole even when it has a `default` key
// (keepReservedMappings), a value written
// as null is no write (dropNullThresholds, #2518 — a `defaults:` key, and a
// threshold key of a `tenants:` / `profiles:` body), inside `defaults:`
// a spelling that writes nothing beside one that does is dropped
// (foldRootSpellings), and a reserved key written with a
// schedule keeps only its `default` — the part its readers read
// (stripScheduledReserved, #3269; recorded in ScheduledReservedEntries). The
// tenant set of a file is the key set of the returned Tenants. It also
// records, without changing any value, which entries write `_metadata` as a
// string (StringMetadataEntries).
//
// ⚠️ A TENANT FILE ASKS ParseTenantFile, NOT THIS. This accepts a tenant id
// that is not valid UTF-8, and a document only the typed decode accepts.
// A `_`-prefixed platform file keeps both (see ParseTenantFile);
// a file that DECLARES tenants must not.
//
// ⛔ parse-tree's verdict first (ADR-036 step 6, #3206; parse_verdict.go): a
// file parsetree.Parse refuses is refused here, before either decode, with an
// *UnreadableFileError naming its kind — so its error text is parse-tree's,
// also for what yaml.v3 refuses on its own (a syntax error, a repeated key).
// The tests' parseConfigFile (testonly_test.go) is the decode alone.
func ParseConfigFile(data []byte) (ThresholdConfig, error) {
	doc, err := judgeConfDoc(data)
	if err != nil {
		return ThresholdConfig{}, err
	}
	return parseConfigFileDoc(data, doc, false)
}

// parseRootPlatformFile is ParseConfigFile for a root platform file
// (rootPlatformKeys): the same verdict and the same decode, which also
// records the file's `tenants:` and `profiles:` bodies as written from its
// own parse (fileNotes.platform), so the platform overlay and the
// profile expansion read them without decoding the bytes again. A file it
// refuses has no record: it contributes nothing to either, as on /metrics,
// which drops it whole.
func parseRootPlatformFile(data []byte) (ThresholdConfig, error) {
	parsed, err := judgeConfDoc(data)
	if err != nil {
		return ThresholdConfig{}, err
	}
	doc, err := parsedOrUnmarshal(data, parsed)
	if err != nil {
		return ThresholdConfig{}, err
	}
	cfg, err := parseConfigFileDoc(data, doc, false)
	if err == nil {
		if cfg.notes == nil {
			cfg.notes = &fileNotes{}
		}
		cfg.notes.platform = platformWrittenOf(doc, cfg.OptionalOverrides, data)
	}
	return cfg, err
}

// parseConfigFileDoc is ParseConfigFile after the verdict: the decode of
// data, reading doc, the verdict's parse of data, when there is one
// (judgeConfDoc; nil: data is parsed here). generic additionally requires the
// generic decode of the same parsed node to succeed (ParseTenantFile),
// before the post-decode steps run.
func parseConfigFileDoc(data []byte, doc *yaml.Node, generic bool) (ThresholdConfig, error) {
	cfg, err := decodeConfigFile(data, doc, generic)
	if err == nil {
		// A reserved key's schedule is read by no one; what every
		// reader of this decode sees is its `default` alone, and where the
		// file wrote one is recorded for the load's WARN.
		if sr := append(stripScheduledReserved("tenants", cfg.Tenants),
			stripScheduledReserved("profiles", cfg.Profiles)...); sr != nil {
			if cfg.notes == nil {
				cfg.notes = &fileNotes{}
			}
			cfg.notes.scheduledReserved = sr
		}
	}
	return cfg, err
}

// decodeConfigFile is parseConfigFileDoc before its last step: the reserved
// keys' schedules are still in the values, as written. For the one reader
// that judges what a tenant wrote rather than what is served —
// RootPlatform.Merge's tenant layer (DecodeTenantBody), which its ValidateTenantKeys
// judges as the write gate judges a body.
//
// It decodes parsed — the verdict's parse of data (judgeConfDoc), handed over
// so the file is parsed once per decode entry — or, when nil,
// yaml.Unmarshal's node of data: the same node from the same parser
// (TestJudgeDocumentIsUnmarshalsNode), so the result does not depend on
// which. parsed is read, never written: what splitRootDefaults returns is a
// shallow copy.
func decodeConfigFile(data []byte, parsed *yaml.Node, generic bool) (ThresholdConfig, error) {
	var cfg ThresholdConfig
	// Through a yaml.Node rather than straight into cfg: yaml.Unmarshal builds
	// that node anyway, so the typed decode costs the same, and the node still
	// shows what the typed decode erases — whether `_metadata` was written as
	// a string (stringMetadataEntries).
	docp, err := parsedOrUnmarshal(data, parsed)
	doc := *docp
	// written: the generic decode as decodeTenantFile gives it, which a
	// tenant file's record keeps (ThresholdConfig.written); nil for an
	// empty document, as there.
	var written any
	if err == nil && doc.Kind != 0 {
		// `defaults:` is read value by value as text
		// (readRootDefaults), not by the typed decode into float64.
		rest, defaults := splitRootDefaults(&doc)
		err = rest.Decode(&cfg)
		if err == nil && defaults != nil {
			cfg.Defaults, _, err = readRootDefaults(defaults)
		}
		if err == nil && generic {
			// The typed decode's error, when there is one, is the message:
			// this runs only on a node the typed decode accepted.
			var raw any
			if err = doc.Decode(&raw); err != nil {
				return ThresholdConfig{}, err
			}
			written = writtenTenantFile(&doc, raw)
		}
	}
	if err == nil {
		if generic {
			cfg.written = newTenantDoc(written)
			cfg.written.source = sha256.Sum256(data)
		}
		if sm := stringMetadataEntries(&doc); sm != nil {
			cfg.notes = &fileNotes{stringMetadata: sm}
		}
		keepReservedMappings(&cfg, data)
		dropNullThresholds(&cfg, data)
		normalizeConfigKeys(&cfg)
		// After the dimensional re-spelling: two spellings of one threshold
		// whose labels are written differently are one threshold to the fold.
		twins := foldConfigSpellings(&cfg)
		cfg.spelled = cfg.spelled || twins
	}
	return cfg, err
}

// normalizeConfigKeys re-keys every threshold map of one file's decode to the
// canonical dimensional spelling (normalizeKeys) — after the null
// drops above, which look keys up by the text the file wrote. The maps keep
// their identity when nothing is re-spelled.
func normalizeConfigKeys(cfg *ThresholdConfig) {
	var s *keySpellings
	cfg.Defaults, s = normalizeKeys(cfg.Defaults)
	tenants, profiles := normalizeBodies(cfg.Tenants), normalizeBodies(cfg.Profiles)
	cfg.spelled = s != nil || tenants || profiles
}

// normalizeBodies is normalizeKeys over each body of m, in place; it reports
// whether any body was re-spelled.
func normalizeBodies(m map[string]map[string]ScheduledValue) bool {
	spelled := false
	for name, body := range m {
		nb, s := normalizeKeys(body)
		if s != nil {
			m[name], spelled = nb, true
		}
	}
	return spelled
}

// foldConfigSpellings is the decode's fold (foldSpellings):
// after it no map of cfg holds a retired spelling. Every decode runs it; a
// config assembled by hand (a test's) runs it to be one a decode produced.
// It reports whether some map wrote one threshold under both spellings —
// the second is a duplicate the spelling readers name (cfg.spelled).
func foldConfigSpellings(cfg *ThresholdConfig) bool {
	twins := foldRootSpellings(cfg)
	twins = foldBodies(cfg.Tenants) || twins
	return foldBodies(cfg.Profiles) || twins
}

// foldRootSpellings folds the root `defaults:` map's retired #1231
// spellings into their canonical keys (foldSpellings). A line the root
// takes is a number it serves or its `disable`; a refused value (`abc`,
// `"off"`, `0x10`, ±Inf, NaN — readRootDefault) is a line it does not take,
// so beside the other spelling's value that value is the threshold's, the
// same whatever the refused text looks like. (A null never reaches here:
// dropNullThresholds runs first.) The folds are kept in cfg.rootFolds.
func foldRootSpellings(cfg *ThresholdConfig) bool {
	cfg.Defaults, cfg.rootFolds = foldSpellings(cfg.Defaults, func(_ string, v float64) bool { return rootTakes(v) })
	return anyTwin(cfg.rootFolds)
}

// rootTakes reports whether a decoded root `defaults:` value is one the root
// serves: a finite number, or its `disable`.
func rootTakes(v float64) bool { return finiteThreshold(v) || RootDisabledDefault(v) }

// ParseTenantFile is ParseConfigFile for a file that declares tenants — a
// non-`_` conf.d file (the walker's parseTenantDecls) or the single config
// file of file mode — plus two rejections: a tenant id that is not valid
// UTF-8 (YAML can spell one with `!!binary`), and a document whose
// generic decode fails. The non-UTF-8 error names every such id,
// sorted, so the message is the same on every run.
//
// ⛔ WHY THE GENERIC DECODE. The typed decode is not the strictest
// reader of a tenant file. ScheduledValue's scalar branch keeps the scalar's
// text and never resolves its tag, and a top-level key ThresholdConfig has no
// field for is skipped unread, so `mysql_connection_usage_percent: !!int zzleak42` — an
// explicit tag the text does not satisfy — decoded fine here while every
// other reader of the same bytes refused it: the merge plane's
// decodeTenantFile (merged_hash, /effective, da-guard), customalerts.Extract
// (tenant-api), and the route generator (int() of the text). The file was
// then served on /metrics with the threshold at its default and nowhere
// else. The judgement added here is decodeTenantFile's own — the same
// yaml.Node decoded into `any` — not a third one (a per-scalar tag check
// would cover the scalar branch and still miss the skipped top-level key).
//
// So the criterion is "the generic decode fails", and the mismatched tag is
// only its commonest case. Everything else the generic decode refuses and
// the typed decode lets through is rejected too, most of it inside a
// top-level key with no field (which the typed decode never visits): a
// duplicate key under an `x-anchors:` helper block, an unhashable key there,
// a merge of a scalar (`<<: 5`), a broken tag (`!!float abc`,
// `!!bool maybe`, `!!binary '@@@'`), a self-referencing alias
// (`extra: &a {b: *a}`). A file whose generic decode succeeds — a tag the
// text satisfies (`!!int 5`, `!!str 5`, `!!float 1.5`, `!!bool true`)
// included — is accepted as before.
//
// The whole file is rejected, not the one tenant whose block holds the
// scalar: decodeTenantFile fails for the whole document, so the merge plane
// has no tenant of it either, and rejecting the file keeps both planes on
// the same tenant set.
//
// Cost: one more decode of the node yaml.Unmarshal already built — no second
// parse of the bytes. It is paid where a tenant file is judged: the walker
// (a file whose bytes changed; every file on a cold scan) and tenant-api's
// tenantConfigError / loadAllTenants — never on the /metrics scrape.
//
// ⚠️ A `_` platform file keeps ParseConfigFile's verdict (WHY NOT IN
// ParseConfigFile below): rejecting one drops every tenant's defaults, a
// different decision from this one, which #3063 did not take.
//
// ⛔ WHY REJECT THE FILE, NOT THE TENANT. A declared tenant id becomes a
// Prometheus label value, and client_golang's WithLabelValues panics on
// non-UTF-8 — on the scrape goroutine, which has no recover, so the whole
// exporter died. Rejecting the file gives it the verdict every other bad
// tenant file gets (skipped whole, WARN, da_config_parse_failure_total), and
// since the walker's verdict is the flat plane's too, on every plane.
//
// ⛔ WHY NOT IN ParseConfigFile. A `_` platform file's `tenants:` entry names
// a tenant; it never declares one — the merge keeps an entry only for a
// tenant some tenant file declares (declaredTenantIDs), and the platform
// overlay is looked up by declared id. A non-UTF-8 key there therefore can
// never reach a label (every declared id passed this check) and is dropped
// and WARNed as an orphan (reportPlatformOrphans). Rejecting the whole
// platform file instead dropped every tenant's defaults with it (#2266
// blind review, F1).
//
// ⛔ parse-tree's verdict first, as in ParseConfigFile (ADR-036 step 6).
// It refuses everything the generic decode refuses (parse-tree decodes
// the whole document into `any` too) and more — a second document, a tag
// outside its allowed set (`!custom` included, which both decodes read as a
// string), a byte order mark past the start, a null key — so the decode
// below now refuses nothing parse-tree lets through; it stays as the decode
// this function's verdict was built on.
func ParseTenantFile(data []byte) (ThresholdConfig, error) {
	doc, err := judgeConfDoc(data)
	if err != nil {
		return ThresholdConfig{}, err
	}
	return parseTenantFileDecodeDoc(data, doc)
}

// parseTenantFileDecodeDoc is ParseTenantFile without parse-tree's verdict:
// the typed and generic decodes and the non-UTF-8 id rejection, decoding doc
// when the verdict handed one over (parseConfigFileDoc).
func parseTenantFileDecodeDoc(data []byte, doc *yaml.Node) (ThresholdConfig, error) {
	cfg, err := parseConfigFileDoc(data, doc, true)
	if err != nil {
		return cfg, err
	}
	var bad []string
	for tid := range cfg.Tenants {
		if !utf8.ValidString(tid) {
			bad = append(bad, tid)
		}
	}
	if len(bad) > 0 {
		sort.Strings(bad)
		if len(bad) > 1 {
			return ThresholdConfig{}, fmt.Errorf("tenant ids %q are not valid UTF-8", bad)
		}
		return ThresholdConfig{}, fmt.Errorf("tenant id %q is not valid UTF-8", bad[0])
	}
	return cfg, nil
}

// keepReservedMappings undoes ScheduledValue's structured decode for reserved
// keys. ScheduledValue.UnmarshalYAML cannot see the key its value sits
// under, so a mapping with a `default` key is decoded as a scheduled
// threshold — {default, overrides, expires, reason} — and every other key is
// dropped. For a threshold that is the format; for a reserved key such as
// `_metadata: {default: x, environment: production}` it threw environment
// away, while the same mapping without `default` kept it. A reserved key's
// mapping is never a scheduled value, so it is stored the way every other
// mapping is: re-serialized whole into Default (the arbitrary-mapping branch).
//
// Only the reserved keys whose value is a mapping by schema
// (mappingReservedKeys). A name reference such as `_profile` keeps its
// `{default: <name>}` form, which elects that name, and keys whose
// schema admits a string or a mapping keep their decode.
//
// The bytes are re-read generically, as dropNullThresholds does, and only
// when the typed decode shows a candidate (mayHaveStructuredReserved): a
// second decode of every file doubled the cost of a cold scan.
func keepReservedMappings(cfg *ThresholdConfig, data []byte) {
	if !mayHaveStructuredReserved(cfg.Tenants) && !mayHaveStructuredReserved(cfg.Profiles) {
		return
	}
	var raw struct {
		Tenants  map[string]map[string]any `yaml:"tenants"`
		Profiles map[string]map[string]any `yaml:"profiles"`
	}
	if yaml.Unmarshal(data, &raw) != nil {
		// Cannot happen for a tenant file: ParseTenantFile's generic decode
		// of the same node succeeded first. A file read through
		// ParseConfigFile alone can get here — a scalar in a body whose
		// explicit tag its text does not satisfy (the typed decode never
		// resolves it) — and keeps the typed decode, as before.
		return
	}
	keepReservedBodies(cfg.Tenants, raw.Tenants)
	keepReservedBodies(cfg.Profiles, raw.Profiles)
}

func keepReservedBodies(typed map[string]map[string]ScheduledValue, raw map[string]map[string]any) {
	for name, body := range raw {
		if typed[name] == nil {
			continue
		}
		for k, v := range body {
			if !mappingReservedKeys[k] || !hasDefaultKey(v) {
				continue // not a reserved mapping the structured branch took
			}
			out, err := marshalStable(v) // #4370: a block it re-reads, as parse.go's
			if err != nil {
				continue // not reachable for a mapping decoded from YAML
			}
			typed[name][k] = ScheduledValue{Default: string(out), structured: true}
		}
	}
}

// hasDefaultKey reports whether v is a mapping with a `default` key, in
// either shape a generic decode gives a mapping.
func hasDefaultKey(v any) bool {
	switch m := v.(type) {
	case map[string]any:
		_, ok := m["default"]
		return ok
	case map[any]any:
		_, ok := m["default"]
		return ok
	}
	return false
}

// mappingReservedKeys are the reserved keys whose value is a mapping and
// only a mapping (docs/schemas/tenant-config.schema.json): the ones
// keepReservedMappings keeps whole.
var mappingReservedKeys = map[string]bool{
	"_metadata":         true,
	"_routing":          true,
	"_routing_enforced": true,
	"_routing_defaults": true,
}

// mayHaveStructuredReserved reports whether a body holds a mappingReservedKeys
// value the structured (schedule) branch decoded — ScheduledValue.scheduleForm,
// set by that branch: exact, with no second decode of a file that has none
// (#3638 replaced a text sniff that missed a `default` whose text holds `:`).
func mayHaveStructuredReserved(bodies map[string]map[string]ScheduledValue) bool {
	for _, body := range bodies {
		for k := range mappingReservedKeys {
			if sv, ok := body[k]; ok && sv.scheduleForm {
				return true
			}
		}
	}
	return false
}

// StringMetadataEntries is the file's `tenants:` / `profiles:` entries that
// write `_metadata` as a string, as "tenants.<id>" / "profiles.<name>"
// (stringMetadataEntries). Set by ParseConfigFile only; nil for a merged
// config.
func (c *ThresholdConfig) StringMetadataEntries() []string {
	if c.notes == nil {
		return nil
	}
	return c.notes.stringMetadata
}

// TenantWritesStringMetadata reports whether a tenant config document writes
// tenants.<tenantID>._metadata as a string. The write side refuses that:
// the schema says `_metadata` is a mapping, and after the decode a
// string that reads as YAML is indistinguishable from one. Bytes that do not
// parse report false; the caller's own decode is what refuses them.
func TenantWritesStringMetadata(data []byte, tenantID string) bool {
	var doc yaml.Node
	if yaml.Unmarshal(data, &doc) != nil {
		return false
	}
	want := "tenants." + tenantID
	for _, e := range stringMetadataEntries(&doc) {
		if e == want {
			return true
		}
	}
	return false
}

// stringMetadataEntries lists the `tenants:` entries, then the `profiles:`
// ones, each in document order (merged ones last, effectivePairs), of a
// decoded document whose effective `_metadata` is a non-null scalar:
// "tenants.<id>" / "profiles.<name>".
//
// WHY IT READS THE NODE. ScheduledValue stores a scalar as its text and a
// mapping as its re-serialized YAML, both in Default, so after the typed
// decode `_metadata: "environment: production"` and `_metadata:
// {environment: production}` used to be the same value. Since #3638 the
// exporter reads only the mapping (ScheduledValue.structured); this list is
// what lets it name the entries that still use the string form, which it
// does not read.
func stringMetadataEntries(doc *yaml.Node) []string {
	root := derefAlias(doc)
	if root.Kind == yaml.DocumentNode {
		if len(root.Content) == 0 {
			return nil
		}
		root = derefAlias(root.Content[0])
	}
	if root.Kind != yaml.MappingNode {
		return nil
	}
	var out []string
	for _, section := range []string{"tenants", "profiles"} {
		entries := effectiveValue(root, section, 0)
		if entries == nil || entries.Kind != yaml.MappingNode {
			continue
		}
		visit := func(name string, value *yaml.Node) {
			body := derefAlias(value)
			if body.Kind != yaml.MappingNode {
				return
			}
			if v := effectiveValue(body, "_metadata", 0); v != nil && v.Kind == yaml.ScalarNode && v.ShortTag() != "!!null" {
				out = append(out, section+"."+name)
			}
		}
		if !hasMergeKey(entries) {
			// The common shape, walked without allocating: no merge key, so
			// the effective pairs are the written ones (duplicates are a
			// decode error).
			for i := 0; i+1 < len(entries.Content); i += 2 {
				visit(entries.Content[i].Value, entries.Content[i+1])
			}
			continue
		}
		for _, e := range effectivePairs(entries, 0) {
			visit(e.key, e.value)
		}
	}
	return out
}

// maxMergeDepth bounds how deep effectivePairs follows merge keys into
// merged mappings; a real config nests one or two.
const maxMergeDepth = 16

type nodePair struct {
	key   string
	value *yaml.Node
}

// effectivePairs is mapping m's keys as the typed decode sees them:
// every explicit key, in document order, then each key a merge key
// (`<<`) brings in that no explicit key and no earlier merge source already
// set. That is yaml.v3's precedence: an explicit key wins over a merged one,
// and among the sources of `<<: [*a, *b]` the earlier wins. Without it,
// `<<: {_metadata: "owner: x"}` decoded as a string `_metadata` while this
// list did not name it.
func effectivePairs(m *yaml.Node, depth int) []nodePair {
	var out []nodePair
	seen := map[string]bool{}
	var merges []*yaml.Node
	for i := 0; i+1 < len(m.Content); i += 2 {
		k := m.Content[i]
		if isMergeKey(k) {
			merges = append(merges, m.Content[i+1])
			continue
		}
		if !seen[k.Value] {
			seen[k.Value] = true
			out = append(out, nodePair{k.Value, m.Content[i+1]})
		}
	}
	if depth >= maxMergeDepth {
		return out
	}
	for _, src := range merges {
		src = derefAlias(src)
		sources := []*yaml.Node{src}
		if src.Kind == yaml.SequenceNode {
			sources = src.Content
		}
		for _, s := range sources {
			s = derefAlias(s)
			if s.Kind != yaml.MappingNode {
				continue
			}
			for _, p := range effectivePairs(s, depth+1) {
				if !seen[p.key] {
					seen[p.key] = true
					out = append(out, p)
				}
			}
		}
	}
	return out
}

// effectiveValue is the value effectivePairs gives key in m, or nil.
func effectiveValue(m *yaml.Node, key string, depth int) *yaml.Node {
	if !hasMergeKey(m) {
		for i := 0; i+1 < len(m.Content); i += 2 {
			if m.Content[i].Value == key {
				return derefAlias(m.Content[i+1])
			}
		}
		return nil
	}
	for _, p := range effectivePairs(m, depth) {
		if p.key == key {
			return derefAlias(p.value)
		}
	}
	return nil
}

// hasMergeKey reports whether mapping m writes a merge key.
func hasMergeKey(m *yaml.Node) bool {
	for i := 0; i+1 < len(m.Content); i += 2 {
		if isMergeKey(m.Content[i]) {
			return true
		}
	}
	return false
}

// isMergeKey reports whether k is a YAML merge key: yaml.v3's isMerge
// (decode.go), restated because it is unexported — without its Tag "!" arm,
// which no parsed node reaches: yaml.v3 drops the non-specific tag when it
// builds the node, so `! "<<"` is the literal key "<<" (Tag !!str) here as in
// the typed decode. A file that writes `!` is refused by parse-tree before
// any decode anyway (non_specific_tag; ADR-036 step 8).
func isMergeKey(k *yaml.Node) bool {
	return k.Kind == yaml.ScalarNode && k.Value == "<<" &&
		(k.Tag == "" || k.Tag == "!!merge" || k.Tag == "tag:yaml.org,2002:merge")
}

func derefAlias(n *yaml.Node) *yaml.Node {
	for n.Kind == yaml.AliasNode && n.Alias != nil {
		n = n.Alias
	}
	return n
}
