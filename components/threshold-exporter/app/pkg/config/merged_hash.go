//config:layer merge

package config

// merged_hash.go — what merged_hash is a hash of.
//
// merged_hash is a tenant's reload identity: the exporter compares it across
// reloads to tell a defaults edit that changes a tenant from one that does
// not (no-op, shadowed, cosmetic), and /effective, /simulate and
// `da-guard effective` print it so an operator can check a tree against a
// snapshot (`tenant-verify --expect-merged-hash`). It is
// SHA-256(canonicalJSON(input))[:16], and the input is built here, once, for
// every one of those callers (ComputeMergedHash, computeEffectiveConfigChainAt):
//
//   - the layers are the ones /metrics reads, lowest first: the built-in
//     layer (unless withheld), each defaults level root-first, then the
//     tenant side as one layer (the root platform files' `tenants.<id>`
//     entries, the elected profile and the tenant file, as walkTenantSide
//     lays them);
//   - one value per threshold: a layer's threshold value (a key not starting
//     with `_`) that is a scalar, a list or a schedule replaces what the
//     layers below hold under any spelling of that threshold, whole — the
//     shape /metrics serves (layerPerThreshold). A schedule is the one layer's
//     schedule, never merged leaf by leaf with the one below;
//   - the key is spelled as the winning layer wrote it (mergedAsWritten);
//   - every other key — a reserved (`_`) key, a mapping that is not a
//     schedule (mappingNotSchedule) — merges leaf by leaf (mergeInto), a null
//     deleting a reserved key, `_metadata` never inherited;
//   - the values are the ones written, in the kind the file wrote them in:
//     `80`, `"80"` and `80.0` hash apart, and `0x1F`, `.nan` or `true` keep
//     the text the threshold leaf reader gives them (withThresholdLeaves). A
//     value /metrics does not serve is still hashed as written: a refused
//     root value, a root key the typed decode does not read, a reserved key a
//     subtree level does not carry, a mapping that is not a schedule;
//   - `expires:` is not read: an expired value is hashed like any other, so
//     the hash does not change when an instant passes with no file edited.
//
// The leaf-by-leaf merge (guardMerges) is built only for da-guard's main
// gate (EffectiveConfig.MergedConfig); merged_hash does not read it.

// writtenChain is the tenant's defaults chain laid for merged_hash: the
// built-in layer at the bottom when builtin, then each level over it per
// threshold (layerWritten). A level that did not parse ends it with
// `parse defaults[i]: …` (chainParseError), the error
// computeEffectiveConfigChainAt gives for it.
func writtenChain(chain []ChainDefaults, builtin bool) (map[string]any, error) {
	laid := make(map[string]any, len(builtinDefaults))
	if builtin {
		fillBuiltinUnder(laid)
	}
	for i, pd := range chain {
		if pd.err != nil {
			return nil, &chainParseError{index: i, err: pd.err}
		}
		laid = layerWritten(laid, pd.block)
	}
	return laid, nil
}

// mergedHashInput is what merged_hash hashes for a tenant: the tenant side
// (tenant.side.own) laid over the tenant's written chain (writtenChain) per
// threshold, every key spelled as the layer that supplied its value wrote it
// (mergedAsWritten over the chain's parses, the tenant's own spellings and
// the overlays). chain is the caller's and is written: the result may be it.
func mergedHashInput(chain map[string]any, parsed []ChainDefaults, tenantSpell *keySpellings,
	tenant tenantWalk, overlay []PlatformBlock, profiles *PlatformProfiles,
) map[string]any {
	return mergedAsWritten(layerWritten(chain, tenant.side.own), parsed, tenantSpell, tenant, overlay, profiles)
}

// layerWritten is one step of the hash's layering: layerPerThreshold
// without the view's reading of a reserved key's null schedule — a reserved
// key merges as mergeInto merges it, so a reserved `{default: null}` stays a
// mapping here, where the view (and /metrics) read it as a null.
func layerWritten(base, over map[string]any) map[string]any {
	return layerOver(base, over, nil)
}
