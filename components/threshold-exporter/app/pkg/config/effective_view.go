//config:layer merge

package config

import (
	"strconv"
	"strings"
)

// The effective config the walker REPORTS (#2115 F1 / F4): /effective and
// `da-guard effective` print EffectiveConfig.EffectiveConfig, /simulate
// returns the same for its request tree (SimulateEffective), and since
// #2414 / #2433 the walker's answer is meant to be what /metrics serves.
// The leaf-by-leaf merge (mergeInto over every layer, which da-guard's main
// gate reads as EffectiveConfig.MergedConfig) is not that in two shapes, both
// measured on main fc5438c4:
//
//   - F1, one threshold under two spellings across layers. Root
//     `mysql_threads_running` at 30, subtree `_defaults.yaml` the retired
//     spelling at 40: the merge kept both keys (40 and 30) while /metrics
//     serves 40 — applySubtreeDefaults hands the deeper level down per
//     threshold, and the tenant side beats the chain per threshold too
//     (tenantAuthoredThreshold). A tenant writing the retired spelling at
//     "60" over a root 80 was the same: both keys, /metrics 60.
//   - F4, a schedule merged leaf by leaf. Subtree `{default: "150",
//     overrides: [22:00-06:00 → 300]}`, tenant `{default: "160"}`: the merge
//     gave {default: "160", overrides: [...]}, while /metrics takes the
//     tenant's map whole (scheduledValueFromRaw of the one value its layer
//     wrote) and serves 160 at 23:00. A deeper subtree level writing a
//     schedule over a shallower one is the same shape (/metrics:
//     `overrides[key] = value`).
//
// effectiveView is that answer: each layer — chain level by level (root
// first), then the tenant side (tenant file + platform `tenants:` + profile,
// already one map: effectiveParts.override) — first deduplicated the way
// /metrics dedups one layer (both spellings written → the canonical one
// stays, as the decode folds them), then laid over the layers
// below PER THRESHOLD: a threshold key (a key not starting with `_`) whose
// value is a scalar, a list or a schedule replaces whatever the lower layers
// hold under ANY of its spellings, whole. The winning layer's own spelling
// is kept — the dropShallowerSpellings / mergeOverSpellings convention — so
// key_sources still names a key that layer wrote. Reserved (`_`) keys, and a
// mapping that is not a schedule (mappingNotSchedule), go through mergeInto
// exactly as before.
//
// merged_hash's input lays the same layers by the same step (layerOver,
// merged_hash.go), so it has one value per threshold too, but it hashes
// every value as written: none of the view's readings below of what
// /metrics serves (a subtree level's uncarried reserved keys, a reserved
// key's null schedule, a reserved schedule's `default`) is applied to it.
// da-guard's main gate (schema / required fields, cardinality) keeps judging
// the leaf-by-leaf merge (EffectiveConfig.MergedConfig): resolvePath reads
// no alias, so the view would report a required canonical key missing where
// the subtree writes the retired spelling.
//
// A threshold written as null, or as a schedule that writes nothing
// (`{default: null}`, nullThreshold), writes nothing here either, as in
// mergeInto: the value below shows through.
//
// A reserved key a subtree `_defaults.yaml` does not carry
// (subtreeReservedUnsupported) is not laid from that level at all
// (chainViewOf): /metrics applies none of them, so neither does the view. A reserved key the tenant side writes as null
// (reservedNull — `~`, a bare `key:`, `{default: null}`) deletes the value
// below, as on /metrics (reservedNullMarker).
//
// A reserved key written with a schedule is shown as the `default`
// it wrote — what every reader of it reads (withRawServedValues, the
// walker's form of servedValue) — once the layers are laid, so a schedule
// merged leaf by leaf across layers is judged as the one value it became.
// merged_hash keeps the schedule.
//
// The built-in layer, when the chain lays it (chainView.builtin), is the
// bottom of the view, under every level.
func effectiveView(chain chainView, override map[string]any) map[string]any {
	view := make(map[string]any)
	if chain.builtin {
		fillBuiltinUnder(view)
	}
	for _, block := range chain.blocks {
		view = layerPerThreshold(view, block)
	}
	return withRawServedValues(layerPerThreshold(view, override))
}

// tenantAnswer is one tenant's answer from its records (answerTenant): the
// effective parts and the view laid from the same levels and the same
// tenant side.
type tenantAnswer struct {
	parts effectiveParts
	// levels is the chain's levels, each read once (level): what
	// guardMerges merges for a caller that asks for the guard's maps.
	levels []ChainDefaults
	// chain is the same levels as the view lays them (chainViewOf);
	// keySources attributes the view's keys to its blocks.
	chain chainView
	// view is EffectiveConfig.EffectiveConfig (effectiveView).
	view map[string]any
}

// answerTenant is the one assembly behind /effective
// (effectiveResolver.resolve) and /simulate (SimulateEffective): the parts
// (computeEffectiveConfigChainAt), then the view laid from the levels those
// read and the tenant side they walked — each level asked for once, in
// order, by computeEffectiveConfigChainAt alone (level), so no caller reads
// its chain a second time to lay the view. rootLevel is the index of the
// conf.d root's own level, or -1 (chainViewOf).
func answerTenant(
	tenantDoc *TenantDoc,
	tenantID string,
	n int,
	level func(i int) ChainDefaults,
	overlay []PlatformBlock,
	profiles *PlatformProfiles,
	rootLevel int,
	builtin bool,
) (tenantAnswer, error) {
	levels := make([]ChainDefaults, n)
	parts, err := computeEffectiveConfigChainAt(tenantDoc, tenantID, n, func(i int) ChainDefaults {
		levels[i] = level(i)
		return levels[i]
	}, overlay, profiles, builtin)
	if err != nil {
		return tenantAnswer{}, err
	}
	cv := chainViewOf(levels, rootLevel, builtin)
	return tenantAnswer{parts: parts, levels: levels, chain: cv, view: effectiveView(cv, parts.tenant.side.own)}, nil
}

// layerPerThreshold is one effectiveView step: over deduplicated, then laid
// on base per threshold (see effectiveView). base is the view built so far,
// owned by the caller and written in place.
func layerPerThreshold(base, over map[string]any) map[string]any {
	return layerOver(base, over, reservedNull)
}

// layerOver lays over on base per threshold — the step effectiveView and
// merged_hash's input (layerWritten) share. A reserved key and a mapping
// that is not a schedule merge as mergeInto merges them; asNull, when not
// nil, names the ones of them merged as a null (a delete). base is the
// caller's, down to every nested map, and is written in place.
func layerOver(base, over map[string]any, asNull func(string, any) bool) map[string]any {
	if len(over) == 0 {
		return base
	}
	var leafMerged map[string]any
	var buf [2]string
	for k, v := range over {
		if strings.HasPrefix(k, "_") || mappingNotSchedule(v) {
			if leafMerged == nil {
				leafMerged = make(map[string]any)
			}
			if asNull != nil && asNull(k, v) {
				v = nil // mergeInto's delete: `{default: null}` is a null too
			}
			leafMerged[k] = v
			continue
		}
		if !writesThreshold(k, v) || shadowedInLayer(over, k) {
			continue
		}
		for _, s := range otherSpellings(k, &buf) {
			delete(base, s)
		}
		base[k] = deepCopyValue(v)
	}
	mergeInto(base, leafMerged)
	return base
}

// mappingNotSchedule reports whether v is a mapping /metrics does not take as
// one threshold value (scheduledValueFromRaw + isThresholdShaped, the test
// applySubtreeDefaults hands a level's value down by) — the golden fixtures'
// `threshold: {cpu: 85}` shape, or an `overrides:`-only mapping. No layer
// serves such a value whole, so it keeps mergeInto's leaf-by-leaf merge,
// unchanged by #2115. A schedule mapping is laid whole.
func mappingNotSchedule(v any) bool {
	m, isMap := v.(map[string]any)
	if !isMap {
		return false
	}
	if shaped, decided := scheduleShapedFast(m); decided {
		return !shaped
	}
	sv, ok := scheduledValueFromRaw(v)
	return !ok || !isThresholdShaped(sv)
}

// scheduleShapedFast answers isThresholdShaped(scheduledValueFromRaw(m))
// without the YAML round-trip, for the common schedule shape only: a
// `default:` and optional `overrides:` / `expires:` / `reason:`, every leaf
// a string, int or int64 (the types whose rendering scheduledValueFromRaw's
// scalar fast path vetted). Anything else is undecided and takes the
// round-trip. layerOver asks this once per mapping per layer per tenant on
// the merged_hash path, where the round-trip cost ~25% of a reload's bytes.
// TestScheduleShapedFastMatchesTheRoundTrip pins the two to one answer.
func scheduleShapedFast(m map[string]any) (shaped, decided bool) {
	def, hasDefault := m["default"]
	if !hasDefault {
		return false, false
	}
	for k, v := range m {
		switch k {
		case "default", "expires", "reason":
			if _, ok := scalarText(v); !ok {
				return false, false
			}
		case "overrides":
		default:
			return false, false
		}
	}
	text, _ := scalarText(def)
	shaped = thresholdScalar(text)
	if raw, has := m["overrides"]; has {
		windows, ok := raw.([]any)
		if !ok {
			return false, false
		}
		for _, w := range windows {
			wm, ok := w.(map[string]any)
			if !ok {
				return false, false
			}
			for k, v := range wm {
				if k != "window" && k != "value" {
					return false, false
				}
				if _, ok := scalarText(v); !ok {
					return false, false
				}
			}
			value, _ := scalarText(wm["value"])
			shaped = shaped || thresholdScalar(value)
		}
	}
	return shaped, true
}

// scalarText is the text a YAML string field decodes v to, for the three
// types whose rendering is the identity or strconv's (see
// scheduledValueFromRaw); ok is false for any other type.
func scalarText(v any) (string, bool) {
	switch s := v.(type) {
	case string:
		return s, true
	case int:
		return strconv.Itoa(s), true
	case int64:
		return strconv.FormatInt(s, 10), true
	}
	return "", false
}

// writesThreshold reports whether a layer's value for threshold key k is a
// write — not null, not a schedule that writes nothing.
func writesThreshold(k string, v any) bool {
	return v != nil && !nullThreshold(k, v)
}

// shadowedInLayer reports whether k is a retired spelling whose canonical
// spelling the same layer also writes: /metrics serves only the canonical
// one (canonical wins inside one layer). A canonical spelling written as
// null shadows nothing — /metrics serves the retired spelling's value then,
// as levelWritesSpelling rules for the chain.
func shadowedInLayer(layer map[string]any, k string) bool {
	canon, isAlias := canonicalKeyFor(k)
	if !isAlias {
		return false
	}
	v, in := layer[canon]
	return in && writesThreshold(canon, v)
}

// chainView is a tenant's defaults chain as the view lays it (chainViewOf).
type chainView struct {
	// blocks is each level, root first, as the view lays it: the level as
	// written (ChainDefaults.block), the conf.d root's as the root decode
	// reads it (ChainDefaults.asRoot) without its built-in keys whose value
	// that decode refuses, and a subtree level's without the reserved keys a
	// subtree does not carry. keySources attributes the view's keys to them.
	blocks []map[string]any
	// spells is each level's spellings, of the reading blocks holds.
	spells []*keySpellings
	// notCarried is, per reserved key a subtree level writes but does not
	// carry (subtreeReservedUnsupported; a null writes nothing), the index
	// of the deepest level writing it (withNotCarried). nil when none.
	notCarried map[string]int
	// builtin: the built-in layer is the bottom of the view.
	builtin bool
}

// chainViewOf is levels (a tenant's chain, root first; rootLevel the index
// of the conf.d root's own `_defaults.yaml`, -1 for none) as the view lays
// them over the built-in layer (when builtin), reading each level's record
// as the typed build reads the same values:
//
//   - the root level as the root decode reads it (ChainDefaults.asRoot),
//     with a built-in key whose value that decode refuses
//     (refusedRootThresholds) taken out, so the built-in value shows
//     through as /metrics serves it (seedBuiltinDefaults);
//   - a subtree level without the reserved keys a subtree does not carry
//     (subtreeReservedUnsupported): /metrics applies none of them, and
//     not_served names the ones a level writes (levelRead, the overlay's
//     own reading of the value) and the tenant side does not set.
//
// A level is copied only when something is taken out of it; the records
// are not written.
func chainViewOf(levels []ChainDefaults, rootLevel int, builtin bool) chainView {
	cv := chainView{
		blocks:  make([]map[string]any, len(levels)),
		spells:  make([]*keySpellings, len(levels)),
		builtin: builtin,
	}
	for i, cd := range levels {
		if i == rootLevel {
			cv.blocks[i], cv.spells[i] = cd.asRoot, cd.asRootSpell
			if !builtin {
				continue
			}
			if refused := refusedRootThresholds(cd.asRoot); refused != nil {
				cv.blocks[i] = withoutKeys(cd.asRoot, func(k string) bool {
					_, isBuiltin := builtinDefaults[k]
					return isBuiltin && refused[k]
				})
			}
			continue
		}
		cv.spells[i] = cd.spell
		cv.blocks[i] = withoutKeys(cd.block, subtreeReservedUnsupported)
		for k := range cd.block {
			if !subtreeReservedUnsupported(k) {
				continue
			}
			if _, written, _ := levelRead(k, cd.level[k]); written {
				if cv.notCarried == nil {
					cv.notCarried = map[string]int{}
				}
				cv.notCarried[k] = i // root first: a deeper level overwrites
			}
		}
	}
	return cv
}

// withoutKeys is block without the keys drop names; block itself when it
// names none.
func withoutKeys(block map[string]any, drop func(string) bool) map[string]any {
	var out map[string]any
	for k := range block {
		if !drop(k) {
			continue
		}
		if out == nil {
			out = make(map[string]any, len(block))
			for k2, v2 := range block {
				if !drop(k2) {
					out[k2] = v2
				}
			}
		}
	}
	if out == nil {
		return block
	}
	return out
}
