package guard

import (
	"testing"

	"github.com/vencil/threshold-exporter/pkg/config"
)

// A platform file's `tenants:` entry no tenant file declares is an error, but
// not one of the tenants passed_tenant_count subtracts from.
func TestCheckControlChars_UndeclaredTenantIsNotCountedAsFailed(t *testing.T) {
	t.Parallel()
	report, err := CheckDefaultsImpact(CheckInput{
		EffectiveConfigs: map[string]map[string]any{"tx": {}},
		ControlChars: []config.ControlChar{
			{File: "team/_defaults.yaml", Path: "tenants.ghost.cpu", Tenant: "ghost", Char: '\n'},
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	if s := report.Summary; s.Errors != 1 || s.TotalTenants != 1 || s.PassedTenantCount != 1 {
		t.Errorf("summary = %+v, want 1 error and the 1 tenant passed", s)
	}
}
