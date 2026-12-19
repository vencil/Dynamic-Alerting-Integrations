package handler

// ADR-027 §9 item 7: `config check --kind scope` predicts what the server
// does. For every rule × tenant, the offline listing reports an environment,
// domain or organization gap exactly when the server's scope axes deny that
// rule's subject — on the list plane (filterTenantsByRBAC: ScopeAllowed, or
// ScopeAllowedUnknownMetadata for a tenant whose metadata cannot be read;
// the derived plane uses the latter too) and on the write plane (OrgAllowed
// with WriteScopeMeta, which reads an unusable file as unlabeled). A change
// to one side that the other does not follow turns this red.

import (
	"errors"
	"os"
	"path/filepath"
	"testing"

	"github.com/vencil/tenant-api/internal/configwatcher"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/tenantorg"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// adr-check: ADR-027/9.7b
func TestScopeGapsMatchEveryPlane(t *testing.T) {
	t.Parallel()
	// Every rule's allow-lists include the labeled tenant's labels, so a
	// denial here is a missing or unknown label, never a label outside the
	// allow-list (which the gap listing deliberately does not judge).
	const rules = `groups:
  - name: g-none
    tenants: ["*"]
    permissions: [read, write]
  - name: g-env
    tenants: ["*"]
    permissions: [read, write]
    environments: [production]
  - name: g-dom
    tenants: ["*"]
    permissions: [read, write]
    domains: [finance]
  - name: g-both
    tenants: ["t-*"]
    permissions: [read, write]
    environments: [production]
    domains: [finance]
  - name: g-elsewhere
    tenants: ["x-*"]
    permissions: [read, write]
    environments: [production]
  - name: g-org
    tenants: ["*"]
    permissions: [read, write]
    org-scope: org
`
	// The org axis: g-org's subject carries org=acme, so a tenant mapped to
	// acme passes and one with no organization is the gap. t-broken is mapped
	// too, so "metadata unknown" and "no organization" stay apart (the org
	// axis does not read the tenant file).
	const orgClaim = "org"
	tenantOrgs := map[string][]string{"t-labeled": {"acme"}, "t-broken": {"acme"}}
	dir := t.TempDir()
	for name, body := range map[string]string{
		"t-labeled.yaml":   "tenants:\n  t-labeled:\n    _metadata:\n      environment: production\n      domain: finance\n",
		"t-unlabeled.yaml": "tenants:\n  t-unlabeled: {}\n",
		"t-broken.yaml":    "tenants:\n  t-broken: [unclosed\n",
		"t-idmis.yaml":     "tenants:\n  t-declared:\n    _metadata:\n      environment: production\n",
		// #4628, the label precedence (labelOriginOf) on every plane:
		// no root file — the declaring file's labels;
		"team/sub.yaml": "tenants:\n  t-sub:\n    _metadata:\n      environment: production\n      domain: finance\n",
		// a root shell — the declaring file's labels;
		"t-shell.yaml":       "tenants: {}\n",
		"team/shell-of.yaml": "tenants:\n  t-shell:\n    _metadata:\n      environment: production\n      domain: finance\n",
		// a broken root file — unknown, never another file's labels (the
		// walk skips the broken file, so team/shadow.yaml is the only
		// declaring file: lending its labels would let its author scope
		// t-shadow);
		"t-shadow.yaml":    "tenants:\n  t-shadow: [unclosed\n",
		"team/shadow.yaml": "tenants:\n  t-shadow:\n    _metadata:\n      environment: production\n      domain: finance\n",
		// a root file that declares it, beside another that does too — the
		// root file's labels (the other's are outside every allow-list, so
		// reading them would deny where the listing sees no gap).
		"t-dup.yaml":    "tenants:\n  t-dup:\n    _metadata:\n      environment: production\n      domain: finance\n",
		"team/dup.yaml": "tenants:\n  t-dup:\n    _metadata:\n      environment: staging\n      domain: retail\n",
	} {
		if err := os.MkdirAll(filepath.Dir(filepath.Join(dir, name)), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(dir, name), []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	mgr := newRBACManagerWithClaims(t, rules, map[string]string{orgClaim: "X-Auth-Request-Org"})
	orgs := &tenantorg.Manager{Watcher: configwatcher.NewForTest("tenantorg", &tenantorg.Config{TenantOrgs: tenantOrgs})}

	rows, err := LoadTenantScopeLabels(dir)
	if err != nil {
		t.Fatal(err)
	}
	labels := make([]rbac.TenantLabels, 0, len(rows))
	for _, r := range rows {
		labels = append(labels, rbac.TenantLabels{ID: r.ID, Environment: r.Environment, Domain: r.Domain,
			MetadataUnknown: r.MetadataUnknown(), Orgs: tenantOrgs[r.ID]})
	}
	cfg := mgr.Get()
	type key struct{ rule, tenant string }
	gap := map[key]bool{}
	reasons := map[string]int{}
	axes := map[rbac.ScopeAxis]int{}
	for _, g := range cfg.UnlabeledScopeGaps(labels) {
		gap[key{g.Rule, g.Tenant}] = true
		reasons[g.Reason]++
		axes[g.Axis]++
	}
	// Vacuity guards: both reasons and all three axes occur, the org rule
	// also passes somewhere, and the fixture has every kind of row.
	if reasons[rbac.GapReasonUnlabeled] == 0 || reasons[rbac.GapReasonMetadataUnknown] == 0 {
		t.Fatalf("gap reasons %v: the fixture must produce both", reasons)
	}
	for _, axis := range []rbac.ScopeAxis{rbac.ScopeAxisEnvironment, rbac.ScopeAxisDomain, rbac.ScopeAxisOrg} {
		if axes[axis] == 0 {
			t.Fatalf("gap axes %v: the fixture must produce a gap on %s", axes, axis)
		}
	}
	if gap[key{"g-org", "t-labeled"}] || gap[key{"g-org", "t-broken"}] {
		t.Fatalf("g-org has a gap on a tenant mapped to acme: the fixture lost its passing org rows")
	}
	unknown := 0
	for _, r := range rows {
		if r.MetadataUnknown() {
			unknown++
		}
	}
	// Seven root files, t-declared (t-idmis.yaml declares it, #4623: a
	// tenant with no file of its own name is a row, labeled by its block)
	// and t-sub; unknown: t-broken, t-idmis and t-shadow.
	if len(rows) != 9 || unknown != 3 {
		t.Fatalf("rows %d (unknown %d), want 9 (3)", len(rows), unknown)
	}

	for _, rule := range cfg.Groups {
		p := &rbac.VerifiedPrincipal{Email: "u@example.com", Subject: "u@example.com", Groups: []string{rule.Name},
			Claims: map[string]string{orgClaim: "acme"}}
		for _, r := range rows {
			// g-elsewhere's x-* matches no fixture tenant; every other rule
			// matches every one (named here rather than re-implementing the
			// rbac package's pattern matcher).
			if rule.Name == "g-elsewhere" {
				if gap[key{rule.Name, r.ID}] {
					t.Errorf("%s × %s: a gap for a rule that does not apply", rule.Name, r.ID)
				}
				continue
			}
			// As tenant_list.go does: the org axis from the tenant's org list.
			rowOrgs, _ := orgs.OrgsForTenant(r.ID)
			var listAllowed bool
			if r.MetadataUnknown() {
				listAllowed = mgr.For(p).ScopeAllowedUnknownMetadata(r.ID, rowOrgs)
			} else {
				listAllowed = mgr.For(p).ScopeAllowed(r.ID, r.Environment, r.Domain, rowOrgs)
			}
			writeAllowed := OrgAllowed(mgr, orgs, p, r.ID, rbac.PermWrite, WriteScopeMeta(newTestDeps(dir)))
			g := gap[key{rule.Name, r.ID}]
			if g == listAllowed {
				t.Errorf("%s × %s: offline gap %v, list plane allowed %v", rule.Name, r.ID, g, listAllowed)
			}
			if g == writeAllowed {
				t.Errorf("%s × %s: offline gap %v, write plane allowed %v", rule.Name, r.ID, g, writeAllowed)
			}
		}
	}
}

// #4648: when only the root platform layer cannot be read, every plane reads
// every tenant's labels as unknown — the list (metadata unknown), the offline
// listing (a metadata_unknown gap), the write scope (unlabeled: a rule
// restricted on environments does not grant it, whatever the tenant file's
// own `_metadata` says), the body a write proposes (unlabeled), the fresh
// base a PR-mode write is judged on (unlabeled, judged) and the label guard
// (unknown: only a platform administrator may write over it). A tenant read
// from its own root file and one read from the file declaring it alike.
func TestScopeGapsRootPlatformUnreadableIsUnknownOnEveryPlane(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	own := "tenants:\n  t-own:\n    _metadata:\n      environment: production\n"
	if err := os.WriteFile(filepath.Join(dir, "t-own.yaml"), []byte(own), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.MkdirAll(filepath.Join(dir, "team"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "team", "shared.yaml"),
		[]byte("tenants:\n  t-sub:\n    _metadata:\n      environment: production\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	// A root `_` config file whose read fails: the root layer is unreadable.
	if err := os.Symlink("nowhere", filepath.Join(dir, "_defaults.yaml")); err != nil {
		t.Fatal(err)
	}
	mgr := newRBACManagerWithClaims(t, "groups:\n  - name: g-env\n    tenants: [\"*\"]\n    permissions: [read, write]\n    environments: [production]\n", nil)
	orgs := &tenantorg.Manager{Watcher: configwatcher.NewForTest("tenantorg", &tenantorg.Config{TenantOrgs: map[string][]string{}})}
	rows, err := LoadTenantScopeLabels(dir)
	if err != nil {
		t.Fatal(err)
	}
	unknown := map[string]bool{}
	var labels []rbac.TenantLabels
	for _, r := range rows {
		unknown[r.ID] = r.MetadataUnknown()
		labels = append(labels, rbac.TenantLabels{ID: r.ID, MetadataUnknown: r.MetadataUnknown()})
	}
	if len(rows) != 2 || !unknown["t-own"] || !unknown["t-sub"] {
		t.Fatalf("rows %+v: want t-own and t-sub, both with their metadata unknown", rows)
	}
	gaps := mgr.Get().UnlabeledScopeGaps(labels)
	if len(gaps) != 2 || gaps[0].Reason != rbac.GapReasonMetadataUnknown || gaps[1].Reason != rbac.GapReasonMetadataUnknown {
		t.Fatalf("gaps %+v: want one metadata_unknown gap per tenant", gaps)
	}
	p := &rbac.VerifiedPrincipal{Email: "u@example.com", Subject: "u@example.com", Groups: []string{"g-env"}}
	write := WriteScopeMeta(newTestDeps(dir))
	for _, id := range []string{"t-own", "t-sub"} {
		if mgr.For(p).ScopeAllowedUnknownMetadata(id, nil) {
			t.Errorf("list plane shows %s to g-env; the offline gap says it does not", id)
		}
		if OrgAllowed(mgr, orgs, p, id, rbac.PermWrite, write) {
			t.Errorf("write plane grants %s to g-env from the tenant's own _metadata; "+
				"the list and the offline gap read its labels as unknown", id)
		}
		if got := scopeLabelsOnTree(dir, id); got.known {
			t.Errorf("label guard reads %s's labels as %+v; want unknown", id, got)
		}
	}
	if pair := scopePairOf(proposedScopeMeta(dir, own), "t-own"); pair != (scopePair{}) {
		t.Errorf("a proposed body reads as %+v; want unlabeled", pair)
	}
	if pair, judged := freshWriteScope(&platformMetadataSource{configDir: dir}, "t-own"); pair != (scopePair{}) || !judged {
		t.Errorf("fresh base reads t-own as %+v judged=%v; want unlabeled and judged", pair, judged)
	}
}

// #4628: a tenant with no root file of its name is read by its block in the
// file that declares it on the write plane too, as the list reads it — a rule
// restricted on environments grants it where its labels match.
func TestScopeGaps_NoOwnFileWritePlaneReadsTheDeclaringFile(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	if err := os.MkdirAll(filepath.Join(dir, "team"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "team", "sub.yaml"),
		[]byte("tenants:\n  t-sub:\n    _metadata:\n      environment: production\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	mgr := newRBACManagerWithClaims(t, "groups:\n  - name: g-env\n    tenants: [\"*\"]\n    permissions: [read, write]\n    environments: [production]\n  - name: g-none\n    tenants: [\"*\"]\n    permissions: [read, write]\n", nil)
	orgs := &tenantorg.Manager{Watcher: configwatcher.NewForTest("tenantorg", &tenantorg.Config{TenantOrgs: map[string][]string{}})}
	rows, err := LoadTenantScopeLabels(dir)
	if err != nil {
		t.Fatal(err)
	}
	if len(rows) != 1 || rows[0].ID != "t-sub" || rows[0].Environment != "production" || rows[0].MetadataUnknown() {
		t.Fatalf("rows = %+v; want t-sub labeled production", rows)
	}
	for _, c := range []struct {
		group           string
		list, writePlan bool
	}{
		{"g-env", true, true},  // labels match, on both planes
		{"g-none", true, true}, // no metadata axis: both planes grant
	} {
		p := &rbac.VerifiedPrincipal{Email: "u@example.com", Subject: "u@example.com", Groups: []string{c.group}}
		list := mgr.For(p).ScopeAllowed("t-sub", rows[0].Environment, rows[0].Domain, nil)
		write := OrgAllowed(mgr, orgs, p, "t-sub", rbac.PermWrite, WriteScopeMeta(newTestDeps(dir)))
		if list != c.list || write != c.writePlan {
			t.Errorf("%s: list %v write %v; want list %v write %v", c.group, list, write, c.list, c.writePlan)
		}
	}
}

// #4628: the write plane's declaring files come from ONE walk per resolver,
// taken only when a tenant has no root file declaring it: a group or batch
// over 2500 members must not walk conf.d per member.
func TestWriteScopeMeta_WalksOncePerResolverAndOnlyWhenNeeded(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	for name, body := range map[string]string{
		"t-own.yaml":  "tenants:\n  t-own:\n    _metadata:\n      environment: production\n",
		"team/a.yaml": "tenants:\n  t-a:\n    _metadata:\n      environment: production\n  t-b:\n    _metadata:\n      environment: staging\n",
	} {
		p := filepath.Join(dir, name)
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	walks := 0
	lookup := newDeclaringLookup(dir, newTestWriter(dir))
	scan := lookup.tenants
	lookup.tenants = func() (cfg.TenantSet, error) { walks++; return scan() }
	meta := writeScopeMetaWith(&platformMetadataSource{configDir: dir}, lookup)

	if env, _ := meta("t-own"); env != "production" || walks != 0 {
		t.Fatalf("t-own: env %q after %d walks; want production after 0 (its root file declares it)", env, walks)
	}
	for id, want := range map[string]string{"t-a": "production", "t-b": "staging", "t-none": ""} {
		if env, _ := meta(id); env != want {
			t.Errorf("%s: env %q, want %q", id, env, want)
		}
	}
	if walks != 1 {
		t.Errorf("walks = %d, want 1 for the whole resolver", walks)
	}
}

// #4628: a walk that fails reads as no declaring file — unlabeled, the
// fail-closed answer — and is not retried per tenant.
func TestWriteScopeMeta_FailedWalkReadsAsUnlabeled(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	walks := 0
	lookup := newDeclaringLookup(dir, newTestWriter(dir))
	lookup.tenants = func() (cfg.TenantSet, error) { walks++; return cfg.TenantSet{}, errors.New("walk stuck") }
	meta := writeScopeMetaWith(&platformMetadataSource{configDir: dir}, lookup)
	for _, id := range []string{"t-a", "t-b"} {
		if env, dm := meta(id); env != "" || dm != "" {
			t.Errorf("%s: (%q, %q), want unlabeled", id, env, dm)
		}
	}
	if walks != 1 {
		t.Errorf("walks = %d, want 1", walks)
	}
}
