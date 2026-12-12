package scrape

import "strings"

// The label values of da_config_blast_radius_tenants_affected{reason, scope,
// effect}. Each set is closed: the exporter observes no other value, the
// metric's HELP is composed from these lists, and the rule packs and docs
// that match on a value are checked against them
// (TestBlastRadiusMatchersUseDeclaredValues).

// BlastReason is the change a reload tick attributed a tenant to. Package
// main's ReloadReasonSource, ReloadReasonDefaults, ReloadReasonNewTenant and
// ReloadReasonDelete are these values; its ReloadReasonForced names a
// debounce trigger, never a tenant, and is not one.
type BlastReason string

const (
	BlastReasonSource    BlastReason = "source"   // the tenant's own file changed
	BlastReasonDefaults  BlastReason = "defaults" // a file the tenant inherits from changed
	BlastReasonNewTenant BlastReason = "new"      // the tenant appeared
	BlastReasonDelete    BlastReason = "delete"   // the tenant disappeared
)

// BlastReasons is every BlastReason, in HELP order.
var BlastReasons = []BlastReason{BlastReasonSource, BlastReasonDefaults, BlastReasonNewTenant, BlastReasonDelete}

// BlastScope is how wide the change was: the conf.d level of the widest
// changed defaults file (reason defaults), or tenant.
type BlastScope string

const (
	BlastScopeGlobal  BlastScope = "global"
	BlastScopeDomain  BlastScope = "domain"
	BlastScopeRegion  BlastScope = "region"
	BlastScopeEnv     BlastScope = "env"
	BlastScopeTenant  BlastScope = "tenant"
	BlastScopeUnknown BlastScope = "unknown"
)

// BlastScopes is every BlastScope, in HELP order.
var BlastScopes = []BlastScope{BlastScopeGlobal, BlastScopeDomain, BlastScopeRegion, BlastScopeEnv, BlastScopeTenant, BlastScopeUnknown}

// BlastEffect is what the change did to the tenant's merged_hash.
type BlastEffect string

const (
	BlastEffectApplied  BlastEffect = "applied"
	BlastEffectShadowed BlastEffect = "shadowed"
	BlastEffectCosmetic BlastEffect = "cosmetic"
	BlastEffectUnknown  BlastEffect = "unknown"
)

// blastEffectTable is every BlastEffect with its meaning, in HELP order.
var blastEffectTable = []struct {
	effect  BlastEffect
	meaning string
}{
	{BlastEffectApplied, "merged_hash moved"},
	{BlastEffectShadowed, "defaults change blocked by tenant override"},
	{BlastEffectCosmetic, "no semantic key change"},
	{BlastEffectUnknown, "merged_hash steady, shadowed vs cosmetic not determinable: the tenant file or a changed defaults file has no parse"},
}

// BlastEffects is every BlastEffect, in HELP order.
func BlastEffects() []BlastEffect {
	out := make([]BlastEffect, len(blastEffectTable))
	for i, e := range blastEffectTable {
		out[i] = e.effect
	}
	return out
}

// blastRadiusLabelsHelp is the HELP's description of the three labels,
// composed from the lists above.
func blastRadiusLabelsHelp() string {
	reasons := make([]string, len(BlastReasons))
	for i, r := range BlastReasons {
		reasons[i] = string(r)
	}
	scopes := make([]string, len(BlastScopes))
	for i, s := range BlastScopes {
		scopes[i] = string(s)
	}
	effects := make([]string, 0, len(blastEffectTable))
	for i, e := range BlastEffects() {
		effects = append(effects, string(e)+" ("+blastEffectTable[i].meaning+")")
	}
	return "reason=" + strings.Join(reasons, "/") +
		"; scope=" + strings.Join(scopes, "/") +
		" (widest changed defaults level for reason=" + string(BlastReasonDefaults) +
		"; " + string(BlastScopeTenant) + " for " + string(BlastReasonSource) + "/" + string(BlastReasonNewTenant) + "/" + string(BlastReasonDelete) + ")" +
		"; effect=" + strings.Join(effects, " / ")
}
