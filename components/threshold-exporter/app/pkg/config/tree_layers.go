//config:layer merge

package config

// tree_layers.go — the tree's written values, layer by layer, and the typed
// config projected from them.
//
// The per-file decodes are read into a treeLayers once per build: the
// platform sections merged, each file's `tenants:` and `profiles:` bodies
// held by layer, and the subtree chain's levels. The merged ThresholdConfig
// the collector serves is a projection of it (project), and the order the
// projection lays the layers in is the precedence of the whole merge, lowest
// first:
//
//	built-in < root `defaults:` < subtree levels (root-first, the deeper wins)
//	  < the tenant's profile < root platform `tenants.<id>` entries < tenant files
//
// The two lowest live in the platform sections (the root `defaults:` with
// the built-in layer under it), which the resolver falls back to; every
// other layer is laid into the tenant's own map, from the top down: the
// file layers overlaid in order (projectFiles), then the profile and the
// subtree chain each filling only what the layers above left unset
// (applyProfiles, applySubtreeDefaults).
//
// `expires:` is decided over the projections: an expired value is left out
// where the projection reads its layer (keep), so the merge is the one
// definition of what a value gives way to, and the files are read once
// however many instants the build projects (decide).

import "time"

// treeLayers is the tree's written values, as the typed build reads them from
// the per-file decodes. Its bodies and levels are the decodes' own maps,
// never written: a projection builds its tenants' maps afresh.
type treeLayers struct {
	// platform is the files' platform sections merged (mergePartialInto, in
	// sortFlatMergeOrder) with the built-in layer under `defaults:` unless it
	// is withheld; Tenants and Profiles are nil. Every projection shares its
	// maps: nothing that reads a projection writes them.
	platform ThresholdConfig
	// seeded is the keys the built-in layer added (seedBuiltinDefaults).
	seeded []string
	// platformFiles and tenantFiles are the bodies of the root platform files
	// and of the tenant files, each by file name: the layer of a root
	// platform file's `tenants.<id>` entry, and the one above it. A platform
	// file's entry for a tenant the scan does not declare is not held.
	platformFiles, tenantFiles []fileBodies
	// tenantCap sizes a projection's tenant map.
	tenantCap int
	// chain is the subtree layer; zero for a tree that is merged without
	// one.
	chain subtreeChain
}

// fileBodies is one file's `tenants:` and `profiles:` bodies.
type fileBodies struct {
	tenants, profiles map[string]map[string]ScheduledValue
}

// subtreeChain is the subtree layer of a tree: each tenant's chain of
// defaults files (absolute, root-first; InheritanceGraph.TenantDefaults), the
// level each file holds (ChainDefaults.level), and the conf.d root the global
// defaults file is told apart by.
type subtreeChain struct {
	root           string
	tenantDefaults map[string][]string
	levels         map[string]map[string]levelValue
}

// newTreeLayers reads configs, the per-file decodes keyed by scan key, into
// a treeLayers. exists is the tenants the scan declares (tenantExistenceFor;
// nil = every tenant a body names). builtin lays the built-in layer under
// the root `defaults:`. scan, when not nil, is passed every `tenants:`,
// `profiles:` and level value the merge could leave out for its `expires:`,
// as the projection's filter reads them — an entry the scan does not declare
// included — so it knows whether the tree holds a time-boxed value and the
// instants they fall at before any projection.
func newTreeLayers(configs map[string]ThresholdConfig, exists map[string]struct{}, builtin bool, chain subtreeChain, scan *expiryScan) *treeLayers {
	defaultCap, platformBodies, tenantBodies := 0, 0, 0
	names := make([]string, 0, len(configs))
	l := &treeLayers{chain: chain}
	for name, partial := range configs {
		names = append(names, name)
		l.tenantCap += len(partial.Tenants)
		if len(partial.Defaults) > defaultCap {
			defaultCap = len(partial.Defaults)
		}
		if len(partial.Tenants) > 0 || len(partial.Profiles) > 0 {
			if isPlatformKey(name) {
				platformBodies++
			} else {
				tenantBodies++
			}
		}
		if scan != nil {
			filterBodies(partial.Tenants, scan.keep)
			filterBodies(partial.Profiles, scan.keep)
		}
	}
	if scan != nil {
		filterLevels(chain.levels, scan.keep)
	}
	sortFlatMergeOrder(names)
	l.platformFiles = make([]fileBodies, 0, platformBodies)
	l.tenantFiles = make([]fileBodies, 0, tenantBodies)
	l.platform = ThresholdConfig{
		Defaults:     make(map[string]float64, defaultCap),
		StateFilters: make(map[string]StateFilter),
	}
	for _, name := range names {
		partial := configs[name]
		mergePartialInto(&l.platform, partial)
		if len(partial.Tenants) == 0 && len(partial.Profiles) == 0 {
			continue
		}
		bodies := fileBodies{tenants: partial.Tenants, profiles: partial.Profiles}
		if !isPlatformKey(name) {
			l.tenantFiles = append(l.tenantFiles, bodies)
			continue
		}
		if exists != nil && len(bodies.tenants) > 0 {
			// A platform file cannot create a tenant (reportPlatformOrphans
			// says so). Filtered into a new map: the partial is the cache's,
			// and keeps every entry, so a tenant file added later picks the
			// platform's values up without the platform file being re-read.
			kept := make(map[string]map[string]ScheduledValue, len(bodies.tenants))
			for tid, ov := range bodies.tenants {
				if _, ok := exists[tid]; ok {
					kept[tid] = ov
				}
			}
			bodies.tenants = kept
		}
		l.platformFiles = append(l.platformFiles, bodies)
	}
	if builtin {
		l.seeded = seedBuiltinDefaults(l.platform.Defaults)
	}
	return l
}

// projectFiles is the merged config of the file layers alone: the platform
// sections, each profile's values, and each tenant's map with the root
// platform files' entries laid first and the tenant files' over them — a
// later body wins per threshold, across its spellings, and `_metadata` per
// key (overlayTenantLayer). keep leaves out the `tenants:` and `profiles:`
// values it refuses (filterBodies); nil keeps every value.
func (l *treeLayers) projectFiles(keep expiryKeep) ThresholdConfig {
	cfg := l.platform
	cfg.Tenants = make(map[string]map[string]ScheduledValue, l.tenantCap)
	cfg.Profiles = make(map[string]map[string]ScheduledValue)
	for _, layer := range [...][]fileBodies{l.platformFiles, l.tenantFiles} {
		for _, f := range layer {
			tenants, profiles := f.tenants, f.profiles
			if keep != nil {
				tenants, _ = filterBodies(tenants, keep)
				profiles, _ = filterBodies(profiles, keep)
			}
			for name, values := range profiles {
				if cfg.Profiles[name] == nil {
					cfg.Profiles[name] = make(map[string]ScheduledValue)
				}
				for k, v := range values {
					cfg.Profiles[name][k] = v
				}
			}
			for tenant, body := range tenants {
				if cfg.Tenants[tenant] == nil {
					cfg.Tenants[tenant] = make(map[string]ScheduledValue, len(body))
				}
				overlayTenantLayer(cfg.Tenants[tenant], body)
			}
		}
	}
	return cfg
}

// projection is the merged config of every layer, with what the subtree
// layer reported on the way (applySubtreeDefaults).
type projection struct {
	cfg         ThresholdConfig
	filled      int
	unreachable map[string]map[string]ScheduledValue
	rejected    chainRejections
}

// project is the merged config of every layer, keep leaving out the values
// it refuses wherever their layer is read (nil keeps every value): the file
// layers (projectFiles), then the tenant's profile filling what they leave
// unset, then its subtree chain filling what is still unset. logf receives
// the profile WARNs; nil = silent.
func (l *treeLayers) project(keep expiryKeep, logf func(string, ...any)) projection {
	p := projection{cfg: l.projectFiles(keep)}
	p.cfg.applyProfiles(logf)
	levels := l.chain.levels
	if keep != nil {
		levels = filterLevels(levels, keep)
	}
	p.filled, p.unreachable, p.rejected = applySubtreeDefaults(&p.cfg, l.chain.root, l.chain.tenantDefaults, levels)
	return p
}

// decide is the projection answering for timed's instant, with the tree's
// `expires:` decided (decideExpiry): the projection with what expired left
// out and, when the tree holds a time-boxed value, the whole tree's and the
// one with every time-boxed value left out beside it. timed must have
// scanned the layers (newTreeLayers); the projection's filter asks it again
// of the same values, which moves none of what it recorded. logf receives
// the profile WARNs of the projection returned; nil = silent.
func (l *treeLayers) decide(timed *expiryScan, logf func(string, ...any)) projection {
	now := l.project(timed.keep, logf)
	if !timed.any {
		now.cfg.expiry = &expiryState{} // nothing time-boxed: the same answer at every instant
		return now
	}
	full := l.project(nil, nil)
	untimed := l.project(keepUntimed, nil)
	decideExpiry(timed.at, &full.cfg, &now.cfg, &untimed.cfg, timed.last, timed.next)
	return now
}

// MergeFlatAt is package main's flat merge (MergePartialConfigs, the
// built-in layer unless withheld, the profiles) answering for at, with the
// tree's `expires:` decided as BuildFlatConfig decides them. It
// returns the merged config and the built-in keys seeded. The profiles' WARNs
// are not logged here: the caller's ApplyProfiles, a no-op fill over the
// result, logs them once.
func MergeFlatAt(configs map[string]ThresholdConfig, exists map[string]struct{}, withheld bool, at time.Time) (ThresholdConfig, []string) {
	timed := expiryScan{at: mustAt(at)}
	l := newTreeLayers(configs, exists, !withheld, subtreeChain{}, &timed)
	return l.decide(&timed, nil).cfg, l.seeded
}
