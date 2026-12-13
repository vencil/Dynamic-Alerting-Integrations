//config:layer value

package config

// tenant_doc.go — a tenant file's tenants as written: the generic decode
// merged_hash, /effective and da-guard read (TenantDoc), and the helpers it
// is built from. In the value layer because the typed decode records it
// beside the values it serves (ThresholdConfig.written, set by
// ParseTenantFile from the same parse), so a reader that holds the decoded
// file does not parse it a second time.

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"

	"gopkg.in/yaml.v3"
)

// TenantDoc is one tenant file taken through the first half of the tenant
// merge — yaml.Unmarshal and normalizeYAMLToJSON — once, so a caller merging
// every tenant a file declares parses the file once instead of once per
// tenant (a file declaring T tenants was parsed T times per cold load
// and per reload, each parse also paying yaml.v3's duplicate-key check over
// the whole `tenants:` mapping — quadratic in T). Every merge takes the
// tenant file as a TenantDoc (ComputeMergedHash, the effective resolver), so a
// file parsed once for all its tenants and a file parsed per tenant cannot
// drift: same merged result, same errors.
//
// ⛔ Isolation between the tenants sharing one TenantDoc — chosen: COPY, not
// a read-only promise. tenantRaw hands each merge a deep copy of its own
// `tenants.<id>` subtree; the shared document is written by nothing after
// ParseTenantDoc returns. A read-only promise would have to hold for every
// reader of effectiveParts.tenantRaw (EffectiveConfig.TenantOverridesRaw is
// exported, and the guard reads it), which this package cannot enforce;
// the copy costs one walk of that tenant's own block, not of the file.
//
// A syntax error is kept, not returned: every tenant merged from the file
// gets it as its own `parse tenant: …` (*tenantParseError), at the same
// point of its merge (after the defaults chain) as a per-tenant parse gave.
// Safe to share across goroutines: built complete by ParseTenantDoc (or
// ParseTenantFile, which keeps one as its record) and only read afterwards.
type TenantDoc struct {
	doc any   // normalizeYAMLToJSON of the document; nil when err != nil
	err error // the yaml.Unmarshal error, unwrapped
	// spell is, per tenant id, what normalizeKeys changed in its block.
	// nil: nothing, for every tenant.
	spell map[string]*keySpellings
	// source is the SHA-256 of the bytes a record was decoded from
	// (ThresholdConfig.written): what a reader matches against the bytes it
	// holds before it reads the record in their place. Zero for
	// ParseTenantDoc's result, which its caller holds with its bytes.
	source [sha256.Size]byte
}

// TenantRaw is tenantID's override block from the parsed file — a fresh
// deep copy — or an error (the file did not parse, has no `tenants:`
// mapping, or does not declare tenantID). For the exporter's reload-side
// readers that need one tenant's own block: reading it through here
// keys the tenant the way the merge does.
func (d *TenantDoc) TenantRaw(tenantID string) (map[string]any, error) {
	return d.tenantRaw(tenantID)
}

// decodeTenantFile is yaml.Unmarshal into `any` + normalizeYAMLToJSON — the
// same parse, the same errors — except that the keys of the top-level
// `tenants:` mapping are the tenant ids the flat plane serves.
//
// The flat plane decodes `tenants:` into a map[string] (ParseConfigFile, and
// simulate's tenant enumeration in source.go), so a key is its scalar TEXT
// as yaml.v3 decodes it into a string: bare `010` is tenant "010". The
// generic decode types the same key as int 8, and normalizeYAMLToJSON can
// only re-spell the decoded value ("8"), so the walker looked "010" up and
// answered `not in file` — /effective 404, da-guard failing the whole scope,
// the exporter skipping the tenant's merged_hash — for a tenant /metrics
// serves. Likewise `0x1`, `007`, `1.0`, `2024-01-01`, `+1`, `.inf`.
//
// ⛔ Only the `tenants:` keys are re-keyed; normalizeYAMLToJSON's general
// rule for every other mapping (a key inside a tenant's block, `defaults:`)
// is unchanged. A file whose `tenants:` keys are all strings — every file
// but the ones this fixes — pays one walk over the keys and nothing more;
// a file with a non-string key re-decodes each tenant's body from its own
// node, so two keys the generic decode collapses (`010` and `8` are both
// int 8) keep their own bodies, as they do on the flat plane.
//
// It does NOT ask parse-tree; ParseTenantDoc, its one caller, does first.
func decodeTenantFile(b []byte) (any, error) {
	var root yaml.Node
	if err := yaml.Unmarshal(b, &root); err != nil {
		return nil, err
	}
	if root.Kind == 0 {
		// Empty input: yaml.Unmarshal leaves `any` nil, no error.
		return nil, nil
	}
	var raw any
	if err := root.Decode(&raw); err != nil {
		return nil, err
	}
	return writtenTenantFile(&root, raw), nil
}

// writtenTenantFile is decodeTenantFile after the decode: raw is root's
// generic decode, root the parsed document. ParseTenantFile hands it the
// generic decode it makes of its own parse, so the record it keeps
// (ThresholdConfig.written) is what decodeTenantFile gives for the same
// bytes, without parsing them again.
func writtenTenantFile(root *yaml.Node, raw any) any {
	doc := normalizeDecoded(raw)
	m, ok := doc.(map[string]any)
	if !ok {
		return doc
	}
	if block, ok := tenantsBlockByKeyText(root); ok {
		m["tenants"] = block
	}
	if block, ok := m["tenants"].(map[string]any); ok {
		withTenantThresholdLeaves(block, mappingValue(documentMapping(root), "tenants")) // #3250
	}
	// A scalar `_profile` is its text, as on the flat plane: bare
	// `010` names profile "010", not int 8.
	if block, ok := m["tenants"].(map[string]any); ok && tenantsWriteProfile(block) {
		texts := profileTexts(root.Decode)
		for tid, body := range block {
			if b, ok := body.(map[string]any); ok {
				withProfileText(b, texts, tid)
			}
		}
	}
	return doc
}

// newTenantDoc is the TenantDoc of doc, a decodeTenantFile result: each
// tenant's block keyed by the canonical dimensional spelling, before any
// merge reads it (normalizeKeys). doc is re-keyed here, once, and owned by
// the result from then on; tenantRaw copies from it.
func newTenantDoc(doc any) *TenantDoc {
	d := &TenantDoc{doc: doc}
	if m, ok := doc.(map[string]any); ok {
		if block, ok := m["tenants"].(map[string]any); ok {
			for tid, body := range block {
				b, ok := body.(map[string]any)
				if !ok {
					continue
				}
				// Re-keyed even with nothing to record: a lone retired
				// spelling is folded too.
				nb, s := normalizeKeysTaking(b, levelTakes) // #2031, #4253
				block[tid] = nb
				if s == nil {
					continue
				}
				if d.spell == nil {
					d.spell = make(map[string]*keySpellings)
				}
				d.spell[tid] = s
			}
		}
	}
	return d
}

// tenantsBlockByKeyText rebuilds the top-level `tenants:` mapping of the
// parsed document keyed by each key's string decode (see decodeTenantFile).
// ok=false — keep the generic decode — when there is no such mapping, every
// key already is a string, or a key is not a plain scalar (a merge key
// `<<`, an alias): shapes the flat plane's typed decode does not key by
// text either, left exactly as before.
func tenantsBlockByKeyText(root *yaml.Node) (map[string]any, bool) {
	n := root
	if n.Kind == yaml.DocumentNode && len(n.Content) == 1 {
		n = n.Content[0]
	}
	if n.Kind != yaml.MappingNode {
		return nil, false
	}
	var tn *yaml.Node
	for i := 0; i+1 < len(n.Content); i += 2 {
		if k := n.Content[i]; k.Kind == yaml.ScalarNode && k.ShortTag() == "!!str" && k.Value == "tenants" {
			tn = n.Content[i+1]
		}
	}
	if tn != nil && tn.Kind == yaml.AliasNode {
		tn = tn.Alias
	}
	if tn == nil || tn.Kind != yaml.MappingNode {
		return nil, false
	}
	retype := false
	for i := 0; i+1 < len(tn.Content); i += 2 {
		k := tn.Content[i]
		if k.Kind != yaml.ScalarNode || k.ShortTag() == "!!merge" {
			return nil, false
		}
		if k.ShortTag() != "!!str" {
			retype = true
		}
	}
	if !retype {
		return nil, false
	}
	block := make(map[string]any, len(tn.Content)/2)
	for i := 0; i+1 < len(tn.Content); i += 2 {
		var id string
		if err := tn.Content[i].Decode(&id); err != nil {
			return nil, false
		}
		var body any
		if err := tn.Content[i+1].Decode(&body); err != nil {
			return nil, false
		}
		block[id] = normalizeDecoded(body)
	}
	return block, true
}

// tenantRaw is tenantID's override block — a fresh deep copy, see TenantDoc —
// or the error the per-tenant parse + extractTenantRaw gave: a fresh
// *tenantParseError per call (errors.As / DecodeError attribution unchanged).
func (d *TenantDoc) tenantRaw(tenantID string) (map[string]any, error) {
	if d.err != nil {
		return nil, &tenantParseError{err: d.err}
	}
	raw, err := extractTenantRaw(d.doc, tenantID)
	if err != nil {
		return nil, err
	}
	// A threshold written as null is no write: taken out here, so
	// the platform overlay and the profile fill see the key as absent and
	// the layer below shows through, as on /metrics (ParseConfigFile).
	return withoutNullThresholds(deepCopyMap(raw)), nil
}

func deepCopyMap(m map[string]any) map[string]any {
	if m == nil {
		return make(map[string]any)
	}
	out := make(map[string]any, len(m))
	for k, v := range m {
		out[k] = deepCopyValue(v)
	}
	return out
}

func deepCopyValue(v any) any {
	switch t := v.(type) {
	case map[string]any:
		return deepCopyMap(t)
	case []any:
		arr := make([]any, len(t))
		for i := range t {
			arr[i] = deepCopyValue(t[i])
		}
		return arr
	default:
		return v
	}
}

// normalizeDecoded is normalizeYAMLToJSON over a value its caller owns,
// fresh from a generic decode: a map with string keys and a sequence are
// rewritten in place rather than copied; a map with other keys is replaced,
// as there. Same result; yaml.v3 decodes each use of an anchor afresh, so no
// two places of the value share a map.
func normalizeDecoded(v any) any {
	switch t := v.(type) {
	case map[any]any:
		out := make(map[string]any, len(t))
		for k, val := range t {
			ks, ok := k.(string)
			if !ok {
				ks = fmt.Sprintf("%v", k)
			}
			out[ks] = normalizeDecoded(val)
		}
		return out
	case map[string]any:
		for k, val := range t {
			t[k] = normalizeDecoded(val)
		}
		return t
	case []any:
		for i := range t {
			t[i] = normalizeDecoded(t[i])
		}
		return t
	default:
		return v
	}
}

func extractTenantRaw(doc any, tenantID string) (map[string]any, error) {
	m, ok := doc.(map[string]any)
	if !ok {
		return nil, fmt.Errorf("tenant file has non-dict root")
	}
	tenantsBlock, ok := m["tenants"].(map[string]any)
	if !ok {
		return nil, fmt.Errorf("tenant file missing 'tenants' key")
	}
	val, present := tenantsBlock[tenantID]
	if present && val == nil {
		// `tenants:\n  t1:\n` — a tenant declared with a null (empty) body.
		// The walker counts it and the exporter's flat plane serves it with
		// the inherited defaults, so the merge must too: an empty override,
		// not "not in file" (#1677 F2). Before this, /effective 500'd on it,
		// da-guard failed the whole scope, and the exporter's own merged hash
		// for the tenant was skipped. describe_tenant.py maps the same body
		// to `{}` at ingest. A non-mapping, non-null body (`t1: 5`) still
		// errors below.
		return map[string]any{}, nil
	}
	raw, ok := val.(map[string]any)
	if !ok {
		return nil, fmt.Errorf("tenant %q not in file", tenantID)
	}
	return raw, nil
}

// profileTexts is each tenant's `_profile` in one document's `tenants:`
// block as the flat plane reads it — the typed decode /metrics runs
// (ScheduledValue keeps a scalar's text; merge keys and aliases resolve as
// they do there) — keyed by tenant id text. decode is that document's
// yaml decode. nil when it does not decode: the flat plane rejects such a
// file too, and the generic values are left as they were.
func profileTexts(decode func(any) error) map[string]string {
	var doc struct {
		Tenants map[string]struct {
			Profile *ScheduledValue `yaml:"_profile"`
		} `yaml:"tenants"`
	}
	if decode(&doc) != nil {
		return nil
	}
	var out map[string]string
	for tid, b := range doc.Tenants {
		if b.Profile == nil {
			continue
		}
		if out == nil {
			out = make(map[string]string)
		}
		out[tid] = b.Profile.Default
	}
	return out
}

// tenantsWriteProfile reports whether any tenant block in a generically
// decoded `tenants:` mapping writes `_profile` — the only case profileTexts'
// second decode can change anything, so a file without one skips it.
func tenantsWriteProfile(block map[string]any) bool {
	for _, body := range block {
		if b, ok := body.(map[string]any); ok {
			if _, has := b["_profile"]; has {
				return true
			}
		}
	}
	return false
}

// withProfileText replaces `_profile` in body — one tenant's generically
// decoded block — with the name /metrics elects from it, its flat-plane
// text from profileTexts:
//   - a scalar: its text (bare `010` is "010", not int 8);
//   - a mapping with a `default:` key (the scheduled-value form): its
//     default's text, which is all ApplyProfiles reads — a profile is not
//     time-windowed, so the mapping's other keys elect nothing and
//     /effective carries the elected name alone.
//
// A null, a sequence and a mapping without `default:` are left as the
// generic decode gave them. A null keeps its meaning in the overlay (see
// walkTenantSide). For the other two the planes differ in what they read:
// /metrics serialises the value to YAML text and elects that as a name —
// normally an unknown profile, with ApplyProfiles' WARN — while the walker
// elects no profile (profileNameOf). They serve the same values UNLESS a
// profile happens to be named by exactly that YAML text; then /metrics
// applies it and the walker does not. Not handled: no such name is
// expected, and the schema allows only a string here.
//
// ⚠️ The merge-key shape `_profile: {<<: {default: x}}` is the exception to
// "a mapping with `default:`": ScheduledValue checks the written keys, sees
// `<<`, and takes the arbitrary-mapping branch, so /metrics elects the YAML
// text `default: x` (unknown profile). The generic decode resolves the
// merge and sees `default`, so the walker takes that same text from
// profileTexts and shows it as `_profile` — the planes agree.
func withProfileText(body map[string]any, texts map[string]string, tenantID string) {
	text, ok := texts[tenantID]
	if !ok {
		return
	}
	switch v := body["_profile"].(type) {
	case nil, []any:
		return
	case map[string]any:
		if _, scheduled := v["default"]; !scheduled {
			return
		}
	}
	body["_profile"] = text
}

// WrittenTenantsOf is the file's tenants as written — what ParseTenantDoc
// gives for the bytes ParseTenantFile decoded, from that decode's own parse
// (ThresholdConfig.written) — when those bytes are the ones whose SHA-256
// is sum (hex, TreeFile.Hash's form); nil otherwise, and for a config
// ParseTenantFile did not produce. A reader holding bytes of that sum and
// this config reads the record instead of parsing the bytes again; on nil
// it parses them (ParseTenantDoc), as before.
func (c *ThresholdConfig) WrittenTenantsOf(sum string) *TenantDoc {
	if c.written == nil {
		return nil
	}
	var source [2 * sha256.Size]byte
	hex.Encode(source[:], c.written.source[:])
	if string(source[:]) != sum {
		return nil
	}
	return c.written
}
