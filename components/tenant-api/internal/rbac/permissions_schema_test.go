package rbac

import (
	"encoding/json"
	"os"
	"path/filepath"
	"slices"
	"testing"
)

// TestKnownPermissions_MatchSchemaEnum pins the two places that define which
// permission values a rule may hold: KnownPermissions (enforced by
// validateRule at load) and the `permissions` item enum in
// docs/schemas/rbac.schema.json (the authoring check). It also pins the
// schema's refusal of an absent, null or empty list (required, non-null,
// minItems 1), the same rule validateRule enforces. Either side drifting
// turns this red.
func TestKnownPermissions_MatchSchemaEnum(t *testing.T) {
	path := filepath.Join(moduleRootForGuard(t), "..", "..", "docs", "schemas", "rbac.schema.json")
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read schema: %v", err)
	}
	var schema struct {
		Definitions struct {
			GroupRule struct {
				Required   []string `json:"required"`
				Properties struct {
					Permissions struct {
						Type     any  `json:"type"`
						MinItems *int `json:"minItems"`
						Items    struct {
							Enum []string `json:"enum"`
						} `json:"items"`
					} `json:"permissions"`
				} `json:"properties"`
			} `json:"groupRule"`
		} `json:"definitions"`
	}
	if err := json.Unmarshal(raw, &schema); err != nil {
		t.Fatalf("decode schema: %v", err)
	}
	perm := schema.Definitions.GroupRule.Properties.Permissions

	var goSide []string
	for _, p := range KnownPermissions {
		goSide = append(goSide, string(p))
	}
	schemaSide := slices.Clone(perm.Items.Enum)
	slices.Sort(goSide)
	slices.Sort(schemaSide)
	if !slices.Equal(goSide, schemaSide) {
		t.Errorf("permission sets differ: KnownPermissions=%v, schema enum=%v", goSide, schemaSide)
	}

	if typ, ok := perm.Type.(string); !ok || typ != "array" {
		t.Errorf("schema permissions type = %v, want \"array\" (null is a load error)", perm.Type)
	}
	if !slices.Contains(schema.Definitions.GroupRule.Required, "permissions") {
		t.Errorf("schema groupRule.required = %v, want it to list \"permissions\" (an absent list is a load error)", schema.Definitions.GroupRule.Required)
	}
	if perm.MinItems == nil || *perm.MinItems != 1 {
		t.Errorf("schema permissions minItems = %v, want 1 (an empty list is a load error)", perm.MinItems)
	}

	// Every value the schema allows must load.
	for _, v := range schemaSide {
		y := "groups:\n  - name: r\n    tenants: [\"*\"]\n    permissions: [" + v + "]\n"
		if _, err := parseConfig([]byte(y), nil); err != nil {
			t.Errorf("schema-allowed permission %q is refused at load: %v", v, err)
		}
	}
}
