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
// The leaf-by-leaf merge (deepMerge over every layer, which da-guard's main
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
// mapping that is not a schedule (mappingNotSchedule), go through deepMerge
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
// deepMerge: the value below shows through.
//
// A reserved key a subtree `_defaults.yaml` does not carry
// (subtreeReservedUnsupported) is not laid from that level at all
// (withoutSubtreeReserved): /metrics applies none of them, so neither
// does the view. A reserved key the tenant side writes as null
// (reservedNull — `~`, a bare `key:`, `{default: null}`) deletes the value
// below, as on /metrics (reservedNullMarker).
//
// A reserved key written with a schedule is shown as the `default`
// it wrote — what every reader of it reads (withRawServedValues, the
// walker's form of servedValue) — once the layers are laid, so a schedule
// merged leaf by leaf across layers is judged as the one value it became.
// merged_hash keeps the schedule.
func effectiveView(chainBlocks []map[string]any, override map[string]any) map[string]any {
	view := make(map[string]any)
	for _, block := range chainBlocks {
		view = layerPerThreshold(view, block)
	}
	return withRawServedValues(layerPerThreshold(view, override))
}

// layerPerThreshold is one effectiveView step: over deduplicated, then laid
// on base per threshold (see effectiveView). base is the view built so far,
// owned by the caller and written in place.
func layerPerThreshold(base, over map[string]any) map[string]any {
	return layerOver(base, over, reservedNull)
}

// layerOver lays over on base per threshold — the step effectiveView and
// merged_hash's input (layerWritten) share. A reserved key and a mapping
// that is not a schedule merge as deepMerge merges them; asNull, when not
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
				v = nil // deepMerge's delete: `{default: null}` is a null too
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
// serves such a value whole, so it keeps deepMerge's leaf-by-leaf merge,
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

// withoutSubtreeReserved is blocks (a tenant's chain, root first) with every
// subtreeReservedUnsupported key taken out of each SUBTREE level — every
// level but rootLevel (-1: none is the root's) — and, per such key a subtree
// level writes (subtreeLevelRead; a null writes nothing), the index of the
// deepest level writing it. A level holding none is not copied; nil
// when no level holds one.
func withoutSubtreeReserved(blocks []map[string]any, rootLevel int) ([]map[string]any, map[string]int) {
	var out []map[string]any
	var written map[string]int
	for i, block := range blocks {
		if i == rootLevel {
			continue
		}
		var kept map[string]any
		for k, v := range block {
			if !subtreeReservedUnsupported(k) {
				continue
			}
			if kept == nil {
				kept = make(map[string]any, len(block))
				for k2, v2 := range block {
					if !subtreeReservedUnsupported(k2) {
						kept[k2] = v2
					}
				}
			}
			if _, w, _ := subtreeLevelRead(k, v); w {
				if written == nil {
					written = map[string]int{}
				}
				written[k] = i // root first: a deeper level overwrites
			}
		}
		if kept == nil {
			continue
		}
		if out == nil {
			out = append([]map[string]any(nil), blocks...)
		}
		out[i] = kept
	}
	if out == nil {
		return blocks, written
	}
	return out, written
}
