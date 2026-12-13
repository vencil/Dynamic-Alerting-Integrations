package config

// Readings of this package that only its tests take, kept out of the
// production build (tests/ops/test_exporter_deadcode_ratchet.py: no function
// a main does not reach). Each is the production function or table it names,
// read the way the tests need; none is a second implementation.

import (
	"crypto/sha256"
	"encoding/hex"
	"log"
	"sort"
	"strconv"
	"strings"
	"testing"
	"time"
)

// CollectDefaultsChain walks from leafDir up to (and including) root,
// picking at each level the carrier SelectDefaultsCarriers chooses, and
// returns the chain root-first (chain[0] is L0).
//
// `defaults` is the walker's defaults set (TreeScan.Defaults: case-folded
// membership, values unused). ⚠️ The set and the chain read one rule, so
// `_DEFAULTS.YAML`, classified a carrier, is in the chain too — not only the
// two exact lower-case names.
//
// Convenience for one leaf: it selects over the whole set on every call.
// Callers that walk many directories (TreeScan.InheritanceGraph,
// ResolveEffective, ScanFromConfigSource) select once and call
// chainFromCarriers.
func CollectDefaultsChain(leafDir, root string, defaults map[string]bool) []string {
	return chainFromCarriers(leafDir, root, selectDefaultsCarriers(defaults, nativePathOps).ByDir, nativePathOps)
}

// CollectDefaultsChainPOSIX is CollectDefaultsChain over POSIX paths
// (posixPathOps; why the two exist: pathOps).
func CollectDefaultsChainPOSIX(leafDir, root string, defaults map[string]bool) []string {
	return chainFromCarriers(leafDir, root, selectDefaultsCarriers(defaults, posixPathOps).ByDir, posixPathOps)
}

// ComputeMergedHashFromChain is ComputeMergedHash over the tenant file's
// bytes.
func ComputeMergedHashFromChain(
	tenantYAMLBytes []byte,
	tenantID string,
	defaultsChain []ChainDefaults,
	layers TenantLayers,
) (string, error) {
	return ComputeMergedHash(ParseTenantDoc(tenantYAMLBytes), tenantID, defaultsChain, layers)
}

// mergeTenantBytes is LoadRootPlatform(configDir) merged with the
// exporter's decode of tenantData, as tenant-api's GET merges a tenant file.
func mergeTenantBytes(configDir string, tenantData []byte, at time.Time) TenantMerge {
	return mergeBytesOver(LoadRootPlatform(configDir), tenantData, at)
}

// mergeBytesOver is root merged with DecodeTenantBody(tenantData) — its
// zero value on a decode error, which contributes no overrides.
func mergeBytesOver(root RootPlatform, tenantData []byte, at time.Time) TenantMerge {
	body, _ := DecodeTenantBody(tenantData)
	return root.Merge(body, at)
}

// computeEffectiveConfigBytesDetailed is computeEffectiveConfigDocDetailed
// over a tenant file's bytes.
func computeEffectiveConfigBytesDetailed(
	tenantYAMLBytes []byte,
	tenantID string,
	defaultsChainYAML [][]byte,
	overlay []PlatformBlock,
	profiles *PlatformProfiles,
	builtin bool,
) (effectiveParts, error) {
	return computeEffectiveConfigDocDetailed(ParseTenantDoc(tenantYAMLBytes), tenantID, defaultsChainYAML, overlay, profiles, builtin)
}

// computeEffectiveConfigDocDetailed is computeEffectiveConfigChainAt over a
// parsed tenant file and the chain's bytes, each level parsed by
// ParseChainDefaults as it is asked for.
func computeEffectiveConfigDocDetailed(
	tenantDoc *TenantDoc,
	tenantID string,
	defaultsChainYAML [][]byte,
	overlay []PlatformBlock,
	profiles *PlatformProfiles,
	builtin bool,
) (effectiveParts, error) {
	return computeEffectiveConfigChainAt(tenantDoc, tenantID, len(defaultsChainYAML),
		func(i int) ChainDefaults { return ParseChainDefaults(defaultsChainYAML[i]) },
		overlay, profiles, builtin)
}

// effectiveMergedHash is the merged_hash of the byte-input merge /effective
// takes (computeEffectiveConfigChainAt, via computeEffectiveConfigBytesDetailed):
// the path the parity tests hold ComputeMergedHash to.
func effectiveMergedHash(
	tenantYAMLBytes []byte,
	tenantID string,
	defaultsChainYAML [][]byte,
	layers TenantLayers,
) (string, error) {
	return effectiveMergedHashDoc(ParseTenantDoc(tenantYAMLBytes), tenantID, defaultsChainYAML, layers)
}

// effectiveMergedHashDoc is effectiveMergedHash over a parsed tenant file.
func effectiveMergedHashDoc(
	tenantDoc *TenantDoc,
	tenantID string,
	defaultsChainYAML [][]byte,
	layers TenantLayers,
) (string, error) {
	parts, err := computeEffectiveConfigDocDetailed(tenantDoc, tenantID, defaultsChainYAML, layers.Overlay, layers.Profiles, !layers.WithholdBuiltin)
	if err != nil {
		return "", err
	}
	return mergedHashOf(parts.hashed)
}

// scopedTenant is ScopeEffective over files (root-relative slash path →
// body) written to a fresh temp dir, the whole tree in scope, and tenantID's
// answer in it — nil when the scope holds no such tenant. ScopeEffective's
// error is returned as is.
func scopedTenant(t *testing.T, files map[string]string, tenantID string) (*ScopedTenants, *EffectiveConfig, error) {
	t.Helper()
	dir := writePlatformTree(t, files)
	scoped, err := ScopeEffective(dir, dir, ScanOptions{}, fixedNow)
	if err != nil {
		return scoped, nil, err
	}
	for _, ec := range scoped.Tenants {
		if ec.TenantID == tenantID {
			return scoped, ec, nil
		}
	}
	return scoped, nil, nil
}

// DeadEntryReasons is the closed set of DeadEntry.Reason, in the order a
// reader lists them.
func DeadEntryReasons() []string {
	return []string{DeadEntryDefaultCovered, DeadEntryWindowCovered}
}

// NotServedReasons is a copy of the closed set of NotServedKey.Reason —
// what a reader of `da-guard effective`'s not_served may meet, and refuses
// anything else (scripts/tools/_lib_tenant_values.py NOT_SERVED_REASONS,
// pinned to this list by TestNotServedReasons_PythonReaderIsThisList).
func NotServedReasons() []string {
	out := make([]string, len(notServedReasonTable))
	for i, r := range notServedReasonTable {
		out[i] = r.reason
	}
	return out
}

// refusedThresholdWrites is, sorted by key, the thresholdRefusal of every
// threshold key of overrides (not `_`-prefixed) that has one. For tests: ValidateTenantKeys
// asks thresholdRefusalIn key by key.
func refusedThresholdWrites(overrides map[string]ScheduledValue) []thresholdRefusal {
	var out []thresholdRefusal
	for key, sv := range overrides {
		if baseRowsSkipKey(key) {
			continue
		}
		canon, _ := CanonicalKeyFor(key)
		if r, ok := thresholdRefusalIn(canon, sv); ok {
			out = append(out, r)
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Key < out[j].Key })
	return out
}

// ValueShape is k's registry value shape (Shape*), or "" when k is not a
// registered key or declares none.
func ValueShape(k string) string { return reservedValueShapes[k] }

// ProfileRoutingKeys is ProfileRoutingKeys over the WHOLE tree's build —
// every routing-layer key a threshold profile writes, in every profile source
// the exporter reads, whatever the scope and whether or not a tenant elects
// the profile. nil when there is none, or when the tree has no file.
func (s *ScopedTenants) ProfileRoutingKeys() []ProfileRoutingKey {
	if s == nil || s.built == nil {
		return nil
	}
	return ProfileRoutingKeys(s.built.FileConfigs)
}

// builtinDefaultsDigestOf is the digest of a layer: the first 12 hex digits
// of the SHA-256 of its `key=value` lines, sorted by key, each ended by a
// newline — one line per key of table, and `key=off` per key of off
// (the two never share a key). A value is written without a fraction when it
// is integral (`80`), otherwise in the shortest form that reads back as the
// same number (`0.5`) — the text the generator writes, so the generated
// constant and this function agree on every layer
// (TestBuiltinDefaultsDigest_IsOfTheTable).
func builtinDefaultsDigestOf(table map[string]float64, off []string) string {
	text := make(map[string]string, len(table)+len(off))
	for k, v := range table {
		if v == 0 {
			v = 0 // a negative zero is written as the generator writes it: `0`
		}
		text[k] = strconv.FormatFloat(v, 'f', -1, 64)
	}
	for _, k := range off {
		text[k] = "off"
	}
	keys := make([]string, 0, len(text))
	for k := range text {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	var b strings.Builder
	for _, k := range keys {
		b.WriteString(k)
		b.WriteByte('=')
		b.WriteString(text[k])
		b.WriteByte('\n')
	}
	sum := sha256.Sum256([]byte(b.String()))
	return hex.EncodeToString(sum[:])[:12]
}

// parseConfigFile is parseConfigFileDoc parsing data itself. It does NOT ask
// parse-tree (ParseConfigFile and ParseTenantFile do, first).
func parseConfigFile(data []byte, generic bool) (ThresholdConfig, error) {
	return parseConfigFileDoc(data, nil, generic)
}

// parseTenantFileDecode is parseTenantFileDecodeDoc parsing data itself.
func parseTenantFileDecode(data []byte) (ThresholdConfig, error) {
	return parseTenantFileDecodeDoc(data, nil)
}

// resolveTenantCustomAlerts is resolveTenantCustomAlertsLogf with log.Printf.
func resolveTenantCustomAlerts(tenant string, overrides map[string]ScheduledValue) ([]ResolvedThreshold, []ResolvedSloObjective, int) {
	return resolveTenantCustomAlertsLogf(tenant, overrides, log.Printf)
}

// reset empties the cache (benchmarks measuring the uncached cost).
func (c *platformParseCache) reset() {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.entries = nil
	c.order = nil
}

// judge is judgeConfFile over this cache.
func (c *verdictCache) judge(data []byte) error {
	_, err := c.judgeDoc(data)
	return err
}
