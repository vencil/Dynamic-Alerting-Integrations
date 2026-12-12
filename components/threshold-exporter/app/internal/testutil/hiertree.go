package testutil

import (
	_ "embed" // the tree's file templates
	"fmt"
	"os"
	"path/filepath"
	"testing"
)

// CapacityTenants is the supported-scale target the capacity benchmarks run
// at; CapacityTenantsShort is their size under -short.
const (
	CapacityTenants      = 2500
	CapacityTenantsShort = 500
)

// CapacitySize is CapacityTenants, or CapacityTenantsShort under -short.
func CapacitySize() int {
	if testing.Short() {
		return CapacityTenantsShort
	}
	return CapacityTenants
}

// The synthetic tree's levels: <root>/<domain>/<region>/<env>, each with a
// `_defaults.yaml`, tenants spread round-robin over the leaves.
var (
	HierDomains = []string{"finance", "logistics", "healthcare", "retail", "media", "infra", "analytics", "iot"}
	HierRegions = []string{"us-east", "us-west", "eu-central", "eu-west", "ap-northeast", "ap-southeast"}
	HierEnvs    = []string{"prod", "staging", "dev"}
)

// HierTreeOptions selects optional content of WriteHierarchicalTree.
type HierTreeOptions struct {
	// CustomAlerts gives every tenant one valid `_custom_alerts` entry.
	CustomAlerts bool
}

// HierRootDefaults is the root `_defaults.yaml` WriteHierarchicalTree writes.
//
//go:embed testdata/hiertree/root_defaults.tmpl
var HierRootDefaults string

// fmt formats of the other files, in the order their verbs are filled below.
var (
	//go:embed testdata/hiertree/domain_defaults.tmpl
	domainDefaultsFmt string
	//go:embed testdata/hiertree/region_defaults.tmpl
	regionDefaultsFmt string
	//go:embed testdata/hiertree/env_defaults.tmpl
	envDefaultsFmt string
	//go:embed testdata/hiertree/tenant.tmpl
	tenantFmt string
)

const customAlertFmt = `    _custom_alerts:
      - {recipe: threshold, name: queue_high, metric: queue_depth, op: ">", window: 5m, threshold: "%d:warning"}
`

// hierTenantDir is the leaf directory, relative to the root, that tenant i
// is written to.
func hierTenantDir(i int) string {
	leafIdx := i % (len(HierDomains) * len(HierRegions) * len(HierEnvs))
	envIdx := leafIdx % len(HierEnvs)
	regionIdx := (leafIdx / len(HierEnvs)) % len(HierRegions)
	domainIdx := leafIdx / (len(HierEnvs) * len(HierRegions))
	return filepath.Join(HierDomains[domainIdx], HierRegions[regionIdx], HierEnvs[envIdx])
}

// WriteHierarchicalTree writes a domain/region/env conf.d tree with
// numTenants tenant files `tenant-NNNN.yaml` under root. Every value is
// threshold-shaped. The region level sets `region_alert_schedule`, which no
// tenant overrides, so a region defaults edit reaches the tenants' merged
// hashes instead of being shadowed.
func WriteHierarchicalTree(root string, numTenants int, opts HierTreeOptions) error {
	if err := writeFile(filepath.Join(root, "_defaults.yaml"), HierRootDefaults); err != nil {
		return fmt.Errorf("L0 defaults: %w", err)
	}
	for _, domain := range HierDomains {
		dDir := filepath.Join(root, domain)
		if err := os.MkdirAll(dDir, 0o755); err != nil {
			return fmt.Errorf("mkdir %s: %w", dDir, err)
		}
		if err := writeFile(filepath.Join(dDir, "_defaults.yaml"),
			fmt.Sprintf(domainDefaultsFmt, 75+len(domain)%10, 70+len(domain)%20)); err != nil {
			return fmt.Errorf("L1 %s defaults: %w", domain, err)
		}
		for _, region := range HierRegions {
			rDir := filepath.Join(dDir, region)
			if err := os.MkdirAll(rDir, 0o755); err != nil {
				return fmt.Errorf("mkdir %s: %w", rDir, err)
			}
			if err := writeFile(filepath.Join(rDir, "_defaults.yaml"),
				fmt.Sprintf(regionDefaultsFmt, 80+len(region)%10, len(region))); err != nil {
				return fmt.Errorf("L2 %s/%s defaults: %w", domain, region, err)
			}
			for _, env := range HierEnvs {
				eDir := filepath.Join(rDir, env)
				if err := os.MkdirAll(eDir, 0o755); err != nil {
					return fmt.Errorf("mkdir %s: %w", eDir, err)
				}
				if err := writeFile(filepath.Join(eDir, "_defaults.yaml"),
					fmt.Sprintf(envDefaultsFmt, 150+len(env)%50)); err != nil {
					return fmt.Errorf("L3 %s/%s/%s defaults: %w", domain, region, env, err)
				}
			}
		}
	}

	for i := 0; i < numTenants; i++ {
		tenantName := fmt.Sprintf("tenant-%04d", i)
		content := fmt.Sprintf(tenantFmt, tenantName,
			50+i%100, 60+i%40, 70+i%30, 80+i%15, 100+i%200, 75+i%20, 100+i%150, 90+i%9)
		if opts.CustomAlerts {
			content += fmt.Sprintf(customAlertFmt, 100+i%50)
		}
		if err := writeFile(filepath.Join(root, hierTenantDir(i), tenantName+".yaml"), content); err != nil {
			return fmt.Errorf("tenant %s: %w", tenantName, err)
		}
	}
	return nil
}

func writeFile(path, content string) error {
	return os.WriteFile(path, []byte(content), 0o600)
}
