//config:layer value

package config

// Key checks (ADR-205 §11): the check on a tenant's keys as written that
// the CI readers print and no longer judge themselves — a dimensional key's
// `version` label (ADR-102 §1).
// One record per finding (KeyCheck), from which both of its
// renderings come:
//
//   - Message: the whole sentence the exporter's config-load log and the
//     tenant-api write path carry in KeyValidation.Errors / Notices. It
//     quotes the key and the label as written.
//   - Reason: a constant sentence per kind, carrying nothing the author
//     wrote. da-guard hands it to the route generator, which names the key
//     itself from the record's structured fields (the generator's
//     output carries no key or label value as written — Python's
//     shown_key decides how a key is shown, not Go).

import (
	"fmt"
)

// KeyCheckKind is a KeyCheck's kind: one of KeyCheckKinds.
type KeyCheckKind string

// Key check kinds.
const (
	// KeyCheckVersionRegex: a regex matcher on the `version` label.
	KeyCheckVersionRegex KeyCheckKind = "version_label_regex"
	// KeyCheckVersionEmpty: an empty `version` label.
	KeyCheckVersionEmpty KeyCheckKind = "version_label_empty"
	// KeyCheckVersionDefault: the literal `version="default"`.
	KeyCheckVersionDefault KeyCheckKind = "version_label_default"
	// KeyCheckVersionCharset: a `version` label outside versionLabelPattern.
	KeyCheckVersionCharset KeyCheckKind = "version_label_charset"
)

// KeyCheckKinds is every KeyCheckKind, in declaration order.
func KeyCheckKinds() []KeyCheckKind {
	return []KeyCheckKind{
		KeyCheckVersionRegex, KeyCheckVersionEmpty, KeyCheckVersionDefault, KeyCheckVersionCharset,
	}
}

// keyCheckReasons is each kind's Reason: compile-time constants, with no
// key, label value or tenant — a rule's own constants only (the charset
// pattern, the ADR and issue numbers). KeyCheck.Reason panics on a kind
// missing here; TestKeyCheckEveryKind holds the two lists together.
var keyCheckReasons = map[KeyCheckKind]string{
	KeyCheckVersionRegex: "a regex matcher on the `version` label: an exact " +
		`version="..." selector is expected`,
	KeyCheckVersionEmpty: "an empty `version` label: forbidden — it collides with the " +
		"unversioned baseline",
	KeyCheckVersionDefault: "the literal `version` label \"default\" is reserved for the normalize-layer " +
		"fallback (ADR-102 §1)",
	KeyCheckVersionCharset: "the `version` label violates " + versionLabelPattern +
		" (pilot-calibratable)",
}

// KeyCheck is one key check on one tenant key.
type KeyCheck struct {
	Kind   KeyCheckKind
	Tenant string
	// Key is the key as the tenant's config writes it.
	Key string
	// Head is Key's metric name: Key before its first `{` (splitKeyHead).
	Head string
	// label is the `version` label's value or regex pattern, as the author
	// wrote it; only Message carries it.
	label string
}

// newKeyCheck is a KeyCheck on key; label is the `version` label's value or
// pattern.
func newKeyCheck(kind KeyCheckKind, tenant, key, label string) KeyCheck {
	head, _ := splitKeyHead(key)
	return KeyCheck{Kind: kind, Tenant: tenant, Key: key, Head: head, label: label}
}

// Reason is the kind's constant sentence (keyCheckReasons).
func (c KeyCheck) Reason() string {
	r, ok := keyCheckReasons[c.Kind]
	if !ok {
		panic(fmt.Sprintf("config: key check kind %q has no reason", c.Kind))
	}
	return r
}

// Message is the whole sentence KeyValidation.Errors (a `version` label
// kind) or Notices (a renamed kind) carries for c: the key and the label as
// written, quoted.
func (c KeyCheck) Message() string {
	switch c.Kind {
	case KeyCheckVersionRegex:
		return fmt.Sprintf(
			"WARN: tenant=%s: regex version matcher %q in key %q — "+
				"an exact version=\"...\" selector is expected", c.Tenant, c.label, c.Key)
	case KeyCheckVersionEmpty:
		return fmt.Sprintf(
			"WARN: tenant=%s: empty version label in key %q (empty is "+
				"forbidden — it collides with the unversioned baseline)", c.Tenant, c.Key)
	case KeyCheckVersionDefault:
		return fmt.Sprintf(
			"WARN: tenant=%s: literal version=\"default\" in key %q is reserved "+
				"for the normalize-layer fallback (ADR-102 §1)", c.Tenant, c.Key)
	case KeyCheckVersionCharset:
		return fmt.Sprintf(
			"WARN: tenant=%s: version %q in key %q violates %s "+
				"(pilot-calibratable)", c.Tenant, c.label, c.Key, versionLabelPattern)
	}
	panic(fmt.Sprintf("config: key check kind %q has no message", c.Kind))
}
