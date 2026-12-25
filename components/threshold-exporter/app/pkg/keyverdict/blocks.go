package keyverdict

// blocks.go — what the gates refuse (ADR-205 §4, §6, §7): the
// one place that says which severity blocks, which keys a whole-tree gate
// refuses, and when a write makes something new. validate-config, the route
// generator's `--validate` (through `da-guard key-verdict`'s `blocks`) and
// `da-guard write` all read it; none restates it.

import (
	"slices"
	"sort"

	"github.com/vencil/threshold-exporter/pkg/config"
)

// Blocking reports whether a finding of severity blocks: an error does; a
// warning (a noop `disable`) and a notice (an undeclared state filter) are
// reported only.
func Blocking(severity string) bool { return severity == SeverityError }

// Block is one thing a gate refuses: a blocking finding, once per tenant it
// names (Tenant ""  for one that names none, a profile no tenant binds).
type Block struct {
	Kind   string
	Key    string
	File   string // the finding's file; "" when it has none
	Tenant string
	Reason string
	// Hint: a retired key's hint (Finding's): what replaces it, or to
	// delete it; "" for any other block.
	Hint string
	// SameSeriesAs: a series_collision's other keys (Finding's); nil for any
	// other block.
	SameSeriesAs []string
	// Own: File is where the tenant's own entry writes Key (its tenant file,
	// or its entry under a root platform file's `tenants:`) — not a profile
	// or a defaults file it inherits Key from.
	Own bool
	// reading: a value_unread's value as its reader reads it (Finding's);
	// "" for any other kind. Part of what makes two Blocks the same one, so
	// a write replacing one unread value with another makes a new one.
	reading string
}

// own is what makes two Blocks about a tenant's own entry the same one: the
// tenant and the key, wherever the entry is, so moving a tenant
// to another file is no new block.
func (b Block) own() string { return b.Tenant + "\x00" + b.Key + "\x00" + b.reading }

// at is a Block's place: its file and its key — a finding's own unit, for
// a finding on a file is one per file and key.
func (b Block) at() string { return b.File + "\x00" + b.Key + "\x00" + b.reading }

// seriesKeys is a series_collision's keys in one spelling, retired names and
// `{…}` parts (quotes, label order) alike: respelling a key is no new
// collision.
func (b Block) seriesKeys() map[string]bool {
	out := map[string]bool{}
	for _, k := range append([]string{b.Key}, b.SameSeriesAs...) {
		out[config.CanonicalDimensionalKey(canonicalSpelling(k))] = true
	}
	return out
}

func holdsAll(set, keys map[string]bool) bool {
	for k := range keys {
		if !set[k] {
			return false
		}
	}
	return true
}

// ownEntry reports whether file is where tenant's own entry writes key.
func ownEntry(t Tree, tenant, key, file string) bool {
	for _, v := range t.Keys[tenant] {
		if v.Key == key && deref(v.File) == file && v.Layer != nil &&
			(*v.Layer == config.KeyLayerTenant || *v.Layer == config.KeyLayerPlatform) {
			return true
		}
	}
	return false
}

// Blocks is every Block of t, sorted by file, tenant, key.
func Blocks(t Tree) []Block {
	var out []Block
	for _, f := range t.Findings {
		if !f.Blocks {
			continue
		}
		b := Block{Kind: f.Kind, Key: f.Key, File: deref(f.File), Reason: deref(f.Reason), Hint: deref(f.Hint),
			SameSeriesAs: f.SameSeriesAs,
			reading:      f.reading}
		if len(f.Tenants) == 0 {
			out = append(out, b)
			continue
		}
		for _, tenant := range f.Tenants {
			b.Tenant, b.Own = tenant, f.own || ownEntry(t, tenant, f.Key, b.File)
			out = append(out, b)
		}
	}
	sort.SliceStable(out, func(i, j int) bool {
		a, b := out[i], out[j]
		if a.File != b.File {
			return a.File < b.File
		}
		if a.Tenant != b.Tenant {
			return a.Tenant < b.Tenant
		}
		return a.Key < b.Key
	})
	return out
}

// NewBlocks is the Blocks of after that a write adds (decision 6): those in
// a file the write writes (written) that before did not have. One the tree
// already had is not the write's: it can fix the tree, never make it worse.
//
// A Block about a tenant's own entry is old when before had one about that
// tenant and key — in its own entry in any file (the tenant moved), or in
// the same file whatever the entry (a finding merged from a profile and a
// tenant entry in one root platform file reads as either). Any other Block
// (a key a tenant inherits, or one naming no tenant) is old when before had
// one at the same file and key — the unit of a finding on a file, whoever it
// names, so unbinding a profile's last tenant is no new block.
//
// A series_collision is judged on the tenant's keys, not on a file: a write
// makes one new when before had no collision of that tenant holding all of its
// keys. So dropping one of three such keys is not new, nor is writing in the
// tenant's file a value for a key that already collided from a profile; and
// one the write makes out of a file it does not write (binding a profile that
// holds both keys) is.
func NewBlocks(before, after Tree, written func(file string) bool) []Block {
	hadAt, hadOwn, hadTenantAt := map[string]bool{}, map[string]bool{}, map[string]bool{}
	hadSeries := map[string][]map[string]bool{}
	for _, b := range Blocks(before) {
		if b.Kind == KindSeriesCollision {
			hadSeries[b.Tenant] = append(hadSeries[b.Tenant], b.seriesKeys())
			continue
		}
		hadAt[b.at()] = true
		hadTenantAt[b.Tenant+"\x00"+b.at()] = true
		if b.Own {
			hadOwn[b.own()] = true
		}
	}
	var out []Block
	for _, b := range Blocks(after) {
		if b.Kind == KindSeriesCollision {
			keys := b.seriesKeys()
			if !slices.ContainsFunc(hadSeries[b.Tenant], func(had map[string]bool) bool { return holdsAll(had, keys) }) {
				out = append(out, b)
			}
			continue
		}
		if b.File == "" || !written(b.File) {
			continue
		}
		old := hadAt[b.at()]
		if b.Own {
			old = hadOwn[b.own()] || hadTenantAt[b.Tenant+"\x00"+b.at()]
		}
		if !old {
			out = append(out, b)
		}
	}
	return out
}
