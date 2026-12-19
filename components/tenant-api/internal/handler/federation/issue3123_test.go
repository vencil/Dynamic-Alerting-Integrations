package federation

import (
	"bytes"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/testutil"
)

// #3123 item 4: the refusal to revoke another org's token named the token's
// tenant ("admin permission required on tenant <id>"), so any authenticated
// caller could resolve a token id to its tenant. The refusal must be the
// missing-token 404, byte for byte.
func TestIssue3123_DeleteFederationToken_RefusalIsTheMissingToken404(t *testing.T) {
	t.Parallel()
	rbacMgr := newFedOrgEnforceRBAC(t)
	fed := newTestFederation(t)
	_, rec, err := fed.Issue(fedOrgTenant, "seed@example.com", "seed")
	if err != nil {
		t.Fatalf("Issue: %v", err)
	}
	del := func(d *handler.Deps) *httptest.ResponseRecorder {
		req := testutil.ChiRequest("DELETE", "/api/v1/federation/tokens/"+rec.TokenID, "id", rec.TokenID, nil)
		req = fedOrgIdentity(req, fedOrgOutsider)
		w := httptest.NewRecorder()
		wrapWithRBACMiddleware(DeleteFederationToken(d), rbacMgr, rbac.PermRead, nil).ServeHTTP(w, req)
		return w
	}
	refused := del(&handler.Deps{RBAC: rbacMgr, TenantOrg: newFedOrgTenantOrg(), Federation: fed})
	missing := del(&handler.Deps{RBAC: rbacMgr, TenantOrg: newFedOrgTenantOrg(), Federation: newTestFederation(t)})

	if missing.Code != 404 {
		t.Fatalf("control: missing token = %d %s, want 404", missing.Code, missing.Body.String())
	}
	if refused.Code != missing.Code || refused.Body.String() != missing.Body.String() {
		t.Errorf("refusal differs from the missing-token answer:\n refused: %d %s\n missing: %d %s",
			refused.Code, refused.Body.String(), missing.Code, missing.Body.String())
	}
	if recs, _ := fed.List(fedOrgTenant); len(recs) != 1 {
		t.Errorf("refused revocation removed the record")
	}
}

// #3123 review F4: "batch" is reserved on the tenant WRITE plane only; the
// cleanup path for an existing tenant of that name — revoking its federation
// tokens during offboarding — keeps working.
func TestIssue3123_ReservedTenantTokenStillRevocable(t *testing.T) {
	t.Parallel()
	rbacMgr := newRBACManager(t, fedAdminRBAC)
	fed := newTestFederation(t)
	_, rec, err := fed.Issue("batch", "ops@example.com", "")
	if err != nil {
		t.Fatalf("Issue: %v", err)
	}
	d := &handler.Deps{RBAC: rbacMgr, Federation: fed}
	req := testutil.ChiRequest("DELETE", "/api/v1/federation/tokens/"+rec.TokenID, "id", rec.TokenID, nil)
	req.Header.Set("X-Forwarded-Email", "ops@example.com")
	req.Header.Set("X-Forwarded-Groups", "fed-admins")
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(DeleteFederationToken(d), rbacMgr, rbac.PermRead, nil).ServeHTTP(w, req)
	if w.Code != 200 {
		t.Fatalf("revoking a token of tenant \"batch\" = %d %s, want 200", w.Code, w.Body.String())
	}
}

// #3123 review round 2: no NEW token is issued for the reserved id.
func TestIssue3123_ReservedTenantGetsNoNewToken(t *testing.T) {
	t.Parallel()
	rbacMgr := newRBACManager(t, fedAdminRBAC)
	fed := newTestFederation(t)
	d := &handler.Deps{RBAC: rbacMgr, Federation: fed}
	req := httptest.NewRequest("POST", "/api/v1/federation/tokens",
		bytes.NewBufferString(`{"tenant_id":"batch","description":"x"}`))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Forwarded-Email", "ops@example.com")
	req.Header.Set("X-Forwarded-Groups", "fed-admins")
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(CreateFederationToken(d), rbacMgr, rbac.PermRead, nil).ServeHTTP(w, req)
	if w.Code != 400 || !strings.Contains(w.Body.String(), "reserved") {
		t.Errorf("issuing a token for tenant \"batch\" = %d %s, want 400 naming the reservation", w.Code, w.Body.String())
	}
	if recs, _ := fed.List("batch"); len(recs) != 0 {
		t.Errorf("a token was stored for the reserved id: %d record(s)", len(recs))
	}
}
