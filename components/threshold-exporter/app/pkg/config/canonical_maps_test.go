package config

import (
	"strings"
	"testing"
)

// #4413: the typed config holds every threshold under its canonical key —
// the decode folds a layer's #1231 retired spelling (#4253), the subtree
// overlay writes canonically (applySubtreeDefaults), and the spelling a layer
// wrote rides on the value (ScheduledValue.fold). Every reader downstream may
// therefore look a threshold up by its canonical key alone. loadTree and
// loadTreeAt assert it on every tree they load.
func assertCanonicalMaps(t *testing.T, cfg *ThresholdConfig) {
	t.Helper()
	check := func(where, k string) {
		if canon, retired := canonicalKeyFor(k); retired {
			t.Errorf("%s holds retired key %q (want %q): the typed config must be canonical (#4413)", where, k, canon)
		}
	}
	for k := range cfg.Defaults {
		check("Defaults", k)
	}
	for tenant, m := range cfg.Tenants {
		for k := range m {
			check("Tenants["+tenant+"]", k)
		}
	}
	for name, m := range cfg.Profiles {
		for k := range m {
			check("Profiles["+name+"]", k)
		}
	}
}

// #4413: every layer that can write a retired spelling, each loaded through
// loadTree (which asserts the typed config is canonical).
func TestCanonicalMaps_EveryLayer(t *testing.T) {
	t.Parallel()
	r := "mysql_" + "cpu"
	for name, files := range map[string]map[string]string{
		"root": {
			"_defaults.yaml": "defaults:\n  " + r + ": 30\n",
			"t.yaml":         "tenants:\n  tx:\n    _metadata: {owner: x}\n",
		},
		"tenant": {
			"_defaults.yaml": "defaults:\n  mysql_threads_running: 30\n",
			"t.yaml":         "tenants:\n  tx:\n    " + r + ": \"40\"\n",
		},
		"platform tenants entry": {
			"_defaults.yaml": "defaults:\n  mysql_threads_running: 30\n",
			"_platform.yaml": "tenants:\n  tx:\n    " + r + ": \"40\"\n",
			"t.yaml":         "tenants:\n  tx:\n    _metadata: {owner: x}\n",
		},
		"profile": {
			"_defaults.yaml": "defaults:\n  mysql_threads_running: 30\n",
			"_profiles.yaml": "profiles:\n  p:\n    " + r + ": \"40\"\n",
			"t.yaml":         "tenants:\n  tx:\n    _profile: p\n",
		},
		"subtree": {
			"_defaults.yaml":     "defaults:\n  mysql_threads_running: 30\n",
			"sub/_defaults.yaml": "defaults:\n  " + r + ": 40\n  " + r + "_critical: 60\n",
			"sub/t.yaml":         "tenants:\n  tx:\n    _metadata: {owner: x}\n",
		},
		"subtree dimensional": {
			"_defaults.yaml":     "defaults:\n  mysql_threads_running: 30\n",
			"sub/_defaults.yaml": "defaults:\n  '" + r + "{db=\"a\"}': 40\n",
			"sub/t.yaml":         "tenants:\n  tx:\n    _metadata: {owner: x}\n",
		},
		"two subtree levels": {
			"_defaults.yaml":       "defaults:\n  mysql_threads_running: 30\n",
			"sub/_defaults.yaml":   "defaults:\n  mysql_threads_running: 40\n",
			"sub/a/_defaults.yaml": "defaults:\n  " + r + ": 45\n",
			"sub/a/t.yaml":         "tenants:\n  tx:\n    _metadata: {owner: x}\n",
		},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			loadTree(t, files)
		})
	}
}

// #4413: a subtree level writing the retired spelling is held canonically
// with no change outside — the tenant is told of the spelling (notice,
// deprecated count), and it is named as written; a deeper level writing the
// canonical spelling still replaces it.
func TestCanonicalMaps_SubtreeRetiredSpellingOutsideUnchanged(t *testing.T) {
	t.Parallel()
	r := "mysql_" + "cpu"
	lone := loadTree(t, map[string]string{
		"_defaults.yaml":     "defaults:\n  mysql_threads_running: 30\n",
		"sub/_defaults.yaml": "defaults:\n  " + r + ": 40\n",
		"sub/t.yaml":         "tenants:\n  tx:\n    _metadata: {owner: x}\n",
	})
	if got := threadsRows(lone); got != "mysql_threads_running warning 40" {
		t.Errorf("lone: %q, want the subtree's 40", got)
	}
	if _, st := rowsAndStats(lone.Resolve(fixedNow, ResolveOptions{})); st.PerTenantDeprecatedKeys["tx"] != 1 {
		t.Errorf("lone: deprecated keys %v, want tx 1", st.PerTenantDeprecatedKeys)
	}
	if _, named := lone.DescribedTenant("tx")[r]; !named {
		t.Errorf("lone: described %v, want the line named %s (as written)", lone.DescribedTenant("tx"), r)
	}
	if n := strings.Join(lone.ValidateTenantKeys().Notices, "\n"); !strings.Contains(n, `key "`+r+`" was renamed`) {
		t.Errorf("lone: notices lack the rename:\n%s", n)
	}
	deeper := loadTree(t, map[string]string{
		"_defaults.yaml":       "defaults:\n  mysql_threads_running: 30\n",
		"sub/_defaults.yaml":   "defaults:\n  " + r + ": 40\n",
		"sub/a/_defaults.yaml": "defaults:\n  mysql_threads_running: 45\n",
		"sub/a/t.yaml":         "tenants:\n  tx:\n    _metadata: {owner: x}\n",
	})
	if got := threadsRows(deeper); got != "mysql_threads_running warning 45" {
		t.Errorf("deeper canonical over shallower retired: %q, want the deeper 45", got)
	}
	if _, st := rowsAndStats(deeper.Resolve(fixedNow, ResolveOptions{})); st.PerTenantDeprecatedKeys["tx"] != 0 {
		t.Errorf("deeper: deprecated keys %v, want none (the line served is canonical)", st.PerTenantDeprecatedKeys)
	}
}

// #4413: GaveWay answers for a threshold whichever #1231 spelling it is
// asked by — the maps it reads are keyed canonically.
func TestCanonicalMaps_GaveWayByEitherSpelling(t *testing.T) {
	t.Parallel()
	r := "mysql_" + "cpu"
	cfg := loadTreeAt(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_threads_running: 30\n",
		"t.yaml": "tenants:\n  tx:\n    " + r + ":\n      default: \"9\"\n" +
			"      expires: \"2026-06-01T00:00:00Z\"\n",
	}, fixedNow)
	for _, k := range []string{r, "mysql_threads_running"} {
		if !cfg.GaveWay("tx", k) {
			t.Errorf("GaveWay(tx, %s) = false, want true: the expired line gave way to the root's 30", k)
		}
	}
}
