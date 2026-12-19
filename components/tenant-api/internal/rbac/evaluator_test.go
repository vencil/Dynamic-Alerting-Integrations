package rbac

import (
	"fmt"
	"testing"
)

// evaluatorConfig adds an org-scoped rule and a metadata-restricted org rule to
// equivConfig, so every scope axis takes part.
func evaluatorConfig() *RBACConfig {
	cfg := equivConfig()
	cfg.Groups = append(cfg.Groups,
		GroupRule{Name: "org-ops", Tenants: []string{"*"}, Permissions: []Permission{PermWrite}, OrgScope: "org"},
		GroupRule{Name: "org-prod", Tenants: []string{"db-*"}, Permissions: []Permission{PermRead},
			OrgScope: "org", Environments: []string{"production"}},
	)
	return cfg
}

// manyGroups is a caller list longer than groupSetThreshold, so subjectFor
// indexes it instead of scanning.
func manyGroups(last ...string) []string {
	out := make([]string, 0, groupSetThreshold+1+len(last))
	for i := 0; i <= groupSetThreshold; i++ {
		out = append(out, fmt.Sprintf("filler-%d", i))
	}
	return append(out, last...)
}

// TestSubjectFor_IndexedAndScannedAgree pins that a group list long enough to
// be indexed matches the same rules as the same groups scanned.
func TestSubjectFor_IndexedAndScannedAgree(t *testing.T) {
	t.Parallel()
	groups := manyGroups("db-ops", "viewers")
	indexed := subjectFor(&VerifiedPrincipal{Groups: groups})
	if indexed.groupSet == nil {
		t.Fatalf("a list of %d groups was not indexed (groupSetThreshold %d)", len(groups), groupSetThreshold)
	}
	scanned := matchSubject{groups: groups}
	cfg := evaluatorConfig()
	for i := range cfg.Groups {
		rule := &cfg.Groups[i]
		if a, b := indexed.ruleMatches(rule), scanned.ruleMatches(rule); a != b {
			t.Errorf("rule %q: indexed=%v, scanned=%v", rule.Name, a, b)
		}
	}
}
