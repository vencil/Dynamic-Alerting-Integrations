package handler

// #1597 — end-to-end (real HTTP) harness for the WRITE-plane metadata scope
// axis. The axis already has in-process regression tests
// (rbac/metadata_write_scope_test.go, handler/metadata_write_proposed_test.go);
// what neither of them exercises is the WIRING: whether a real request, carried
// by the real middleware into the real handler, actually reaches those
// predicates with the tenant's real on-disk `_metadata` attached.
//
// That gap is not theoretical. The write plane's metadata gate lives ONLY in
// the handler: a PermWrite route's middleware authorizes through m.Allowed,
// which stays metadata-blind — pinned by
// rbac.TestAllowedStaysBlindOnBothAxes, and consistent with middleware.go's
// note that write routes keep their org gate handler-side in requireOrgWriteAt.
// So every part of this axis a deployment actually depends on — the resolver
// being handed d.ConfigDir, the handler calling the gate before any commit, the
// post-state gate running on the body — is wiring the unit tests take as given.
//
// Fixture shape (mirrors org_write_enforce_test.go, the org axis's equivalent
// harness):
//   - ONE rule carrying BOTH `environments: [production]` and
//     `domains: [finance]`, tenants ["*"], full perms, loaded through the
//     PRODUCTION path (rbac.NewManager over a real _rbac.yaml). Deliberately no
//     org-scope and a nil TenantOrg, so a failure here cannot be the org axis
//     in disguise.
//   - THREE seeded tenants isolating each half of the axis: one in scope on
//     both, one out on environment only, one out on domain only. Both halves
//     are covered on purpose — dropping `domain` from the two resolvers used to
//     leave this file (and the whole module) green, while `scopeFieldModes`
//     treats an unresolved domain as UNLABELED, which denies
//     every write a `domains:` rule covers. That is a hard false-403, so the
//     half that would cause it gets its own rows.
//   - A git-backed writer: a denied request must not merely answer 403 —
//     written() pins that NO commit happened.

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os/exec"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/gitops"
	"github.com/vencil/tenant-api/internal/groups"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/testutil"
	"github.com/vencil/tenant-api/internal/views"
)

const (
	metaEnfGroup = "meta-enf-writers"

	metaEnfTenantIn        = "tenant-meta-in"     // production / finance — in scope on both halves
	metaEnfTenantEnvOut    = "tenant-meta-envout" // dev / finance        — out on environment only
	metaEnfTenantDomainOut = "tenant-meta-domout" // production / retail  — out on domain only

	metaEnfScopedEnv     = "production"
	metaEnfOutsideEnv    = "dev"
	metaEnfScopedDomain  = "finance"
	metaEnfOutsideDomain = "retail"

	// Seeded on disk vs. sent in the body — see tenantYAMLWithMeta.
	metaEnfSeedMode = "critical"
	metaEnfPutMode  = "warning"

	// The denial string requireOrgWriteAt appends and nothing else does. The
	// bare "insufficient permissions for tenant <id>" prefix is NOT usable as
	// an assertion: rbac.writeForbidden — the MIDDLEWARE's denial, a different
	// path that never reaches the handler — emits that exact prefix with the
	// same FORBIDDEN code, so a Contains() on it passes for either path and
	// characterizes neither.
	metaEnfHandlerPreStateFrag = "(permission and organization-scope checks, ADR-305)"
)

// The rule the whole file turns on: write is granted on every tenant, but only
// in `production` AND only in `finance`. Pre-#1597 both lines bound the list
// plane only.
const metaEnfRBACYAML = `groups:
  - name: ` + metaEnfGroup + `
    tenants: ["*"]
    permissions: [read, write, admin]
    environments: ["` + metaEnfScopedEnv + `"]
    domains: ["` + metaEnfScopedDomain + `"]
`

// tenantYAMLWithMeta builds a whole tenant file — the shape PUT replaces, with
// `_metadata` inside it (which is why the post-state gate has to exist).
//
// `mode` exists so a PUT body can differ from what the fixture seeded on disk.
// It is not cosmetic: gitops.Writer commits nothing when the rendered file is
// byte-identical to the current one, so a body echoing the seed makes an
// ALLOWED write indistinguishable from a denied one by written() — the
// allow-rows below would pass while proving nothing. Seed with seedMode, PUT
// with putMode.
func tenantYAMLWithMeta(tenantID, env, domain, mode string) string {
	return "tenants:\n  " + tenantID + ":\n    _metadata:\n      environment: " + env +
		"\n      domain: " + domain +
		"\n    _silent_mode: \"" + mode + "\"\n"
}

type metaEnfFixture struct {
	configDir string
	writer    *gitops.Writer
	rbacMgr   *rbac.Manager
	base      string // main's commit the commits written() counts start after
}

// written is the number of commits on main since the fixture was built.
func (f *metaEnfFixture) written(t *testing.T) int32 {
	t.Helper()
	return commitsSince(t, f.configDir, f.base)
}

// newMetaEnfFixture builds the harness. The axis is fail-closed (ADR-305 §7:
// always enforced).
func newMetaEnfFixture(t *testing.T) *metaEnfFixture {
	t.Helper()
	return newMetaEnfFixtureWith(t, nil)
}

// newMetaEnfFixtureWith is newMetaEnfFixture with files seeded over the
// three default tenant files (a key naming one of them replaces it).
func newMetaEnfFixtureWith(t *testing.T, files map[string]string) *metaEnfFixture {
	t.Helper()
	seeded := map[string]string{
		metaEnfTenantIn + ".yaml":        tenantYAMLWithMeta(metaEnfTenantIn, metaEnfScopedEnv, metaEnfScopedDomain, metaEnfSeedMode),
		metaEnfTenantEnvOut + ".yaml":    tenantYAMLWithMeta(metaEnfTenantEnvOut, metaEnfOutsideEnv, metaEnfScopedDomain, metaEnfSeedMode),
		metaEnfTenantDomainOut + ".yaml": tenantYAMLWithMeta(metaEnfTenantDomainOut, metaEnfScopedEnv, metaEnfOutsideDomain, metaEnfSeedMode),
	}
	for k, v := range files {
		seeded[k] = v
	}
	configDir := testutil.ConfigDir(t, seeded)
	testutil.InitGitRepo(t, configDir)
	// testutil.InitGitRepo leaves the repo on the init default branch; gitops.Writer's
	// base branch is "main" — normalize (same as the org-axis harness).
	cmd := exec.Command("git", "-C", configDir, "branch", "-M", "main")
	if out, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("git branch -M main: %v\n%s", err, out)
	}

	f := &metaEnfFixture{configDir: configDir}
	f.writer = newTestWriter(configDir)
	f.base = strings.TrimSpace(gitOut(t, configDir, "rev-parse", "main"))
	f.rbacMgr = newRBACManagerWithClaims(t, metaEnfRBACYAML, nil)
	return f
}

// deps deliberately leaves TenantOrg nil — the metadata axis must stand on its
// own, and OrgAllowed is nil-receiver-safe (reports the tenant as unlabeled).
func (f *metaEnfFixture) deps() *Deps {
	return &Deps{
		ConfigDir: f.configDir,
		State:     mustDirState(f.configDir),
		Writer:    f.writer,
		RBAC:      f.rbacMgr,
		Groups:    groups.NewManager(testutil.DirStore(f.configDir)),
		Views:     views.NewManager(testutil.DirStore(f.configDir)),
		WriteMode: WriteModeDirect,
	}
}

func metaEnfIdentity(req *http.Request) *http.Request {
	req.Header.Set("X-Forwarded-Email", "meta-caller@example.com")
	req.Header.Set("X-Forwarded-Groups", metaEnfGroup)
	return req
}

// putTenant drives one real request end-to-end: middleware → handler.
// headers may add request headers (used by the ordering row); may be nil.
func (f *metaEnfFixture) putTenant(t *testing.T, tenantID, bodyYAML string, headers map[string]string) *httptest.ResponseRecorder {
	t.Helper()
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/"+tenantID, "id", tenantID,
		bytes.NewBufferString(bodyYAML))

	req = metaEnfIdentity(req)
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(afterGET(PutTenant, f.deps()).ServeHTTP, f.rbacMgr, rbac.PermWrite, PathID).ServeHTTP(w, req)
	return w
}

// denialAction returns the JSON error envelope's code + error text.
func decodeEnvelope(t *testing.T, w *httptest.ResponseRecorder) (code, errText string) {
	t.Helper()
	var env struct {
		Code  string `json:"code"`
		Error string `json:"error"`
	}
	if err := json.Unmarshal(w.Body.Bytes(), &env); err != nil {
		t.Fatalf("denial body is not the JSON error envelope: %v; raw=%s", err, w.Body.String())
	}
	return env.Code, env.Error
}

// ── Pre-state gate: the tenant's metadata AS IT IS ON DISK ─────────────────

// The core end-to-end claim, asserted once per half of the axis: a write to a
// tenant labeled outside the caller's environments[]/domains[] is refused, and
// refused BEFORE anything is committed.
//
// ⚠️ Each row's body deliberately proposes IN-scope metadata. An out-of-scope
// body would make the row pass for the wrong reason: the post-state gate would
// refuse it too, so deleting the pre-state gate entirely would leave the 403
// (and the zero-commit) intact and the test green. Measured, not assumed — that
// is exactly what happened to the first version of this test. With an in-scope
// body only the ON-DISK label can deny.
//
// The message assertion is what separates this from a middleware denial: see
// metaEnfHandlerPreStateFrag.
func TestMetadataWriteEnforce_EndToEnd_PreStateDenied(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name   string
		tenant string
	}{
		{"environment_half", metaEnfTenantEnvOut},
		{"domain_half", metaEnfTenantDomainOut},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			f := newMetaEnfFixture(t)

			w := f.putTenant(t, tc.tenant,
				tenantYAMLWithMeta(tc.tenant, metaEnfScopedEnv, metaEnfScopedDomain, metaEnfPutMode), nil)

			if w.Code != http.StatusForbidden {
				t.Fatalf("status = %d, want 403; body=%s", w.Code, w.Body.String())
			}
			code, errText := decodeEnvelope(t, w)
			if code != string(errcode.Forbidden) {
				t.Errorf("code = %q, want %q", code, errcode.Forbidden)
			}
			if !strings.Contains(errText, metaEnfHandlerPreStateFrag) {
				t.Errorf("error = %q, want the handler's own denial (containing %q) — a bare "+
					"\"insufficient permissions\" prefix is also what the middleware emits",
					errText, metaEnfHandlerPreStateFrag)
			}
			if n := f.written(t); n != 0 {
				t.Errorf("denied request committed %d time(s), want 0", n)
			}
		})
	}
}

// The axis must NARROW, not deny outright. A tenant inside the caller's scope on
// both halves stays writable over real HTTP.
func TestMetadataWriteEnforce_EndToEnd_InScopeTenantAllowed(t *testing.T) {
	t.Parallel()
	f := newMetaEnfFixture(t)

	w := f.putTenant(t, metaEnfTenantIn,
		tenantYAMLWithMeta(metaEnfTenantIn, metaEnfScopedEnv, metaEnfScopedDomain, metaEnfPutMode), nil)

	if w.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200; body=%s", w.Code, w.Body.String())
	}
	if n := f.written(t); n != 1 {
		t.Errorf("allowed request commits = %d, want 1", n)
	}
}

// The gate must run BEFORE the request is judged against the tenant, which
// tenant_put.go states as an ordering property: a denied caller triggers no
// side effect and learns nothing from a body it was never allowed to submit.
// #4821: the route judges the request's own shape (X-DA-Base-Hash's format,
// the body's size) first, the same for every caller, so the probe sends a
// well-formed, stale hash — if the gate ever moves below the hash's
// comparison with the file, this answers 409 instead.
func TestMetadataWriteEnforce_EndToEnd_GateRunsBeforeHeaderParsing(t *testing.T) {
	t.Parallel()
	f := newMetaEnfFixture(t)

	w := f.putTenant(t, metaEnfTenantEnvOut,
		tenantYAMLWithMeta(metaEnfTenantEnvOut, metaEnfScopedEnv, metaEnfScopedDomain, metaEnfPutMode),
		map[string]string{BaseHashHeader: "0000000000000000"})

	if w.Code != http.StatusForbidden {
		t.Fatalf("status = %d, want 403 — authorization must precede judging %s against the file; body=%s",
			w.Code, BaseHashHeader, w.Body.String())
	}
	if n := f.written(t); n != 0 {
		t.Errorf("denied request committed %d time(s), want 0", n)
	}
}

// ── Post-state gate: the metadata the BODY proposes ───────────────────────

// The relabel shape, end-to-end, once per half of the axis. The pre-state gate
// passes (the tenant is in scope today, on both halves), so this 403 can only
// come from requireOrgWriteProposedAt — which makes these the only assertions
// that prove the post-state gate is wired into the routed PUT rather than
// merely unit-tested.
func TestMetadataWriteEnforce_EndToEnd_RelabelOutOfScopeDenied(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name        string
		env, domain string
	}{
		{"environment_half", metaEnfOutsideEnv, metaEnfScopedDomain},
		{"domain_half", metaEnfScopedEnv, metaEnfOutsideDomain},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			f := newMetaEnfFixture(t)

			// Precondition, over the same wire: this tenant IS writable.
			if w := f.putTenant(t, metaEnfTenantIn,
				tenantYAMLWithMeta(metaEnfTenantIn, metaEnfScopedEnv, metaEnfScopedDomain, metaEnfPutMode), nil); w.Code != http.StatusOK {
				t.Fatalf("precondition: in-scope write status = %d, want 200; body=%s", w.Code, w.Body.String())
			}
			before := f.written(t)

			// Same tenant, same caller — a body that moves it out of scope.
			w := f.putTenant(t, metaEnfTenantIn,
				tenantYAMLWithMeta(metaEnfTenantIn, tc.env, tc.domain, metaEnfPutMode), nil)

			if w.Code != http.StatusForbidden {
				t.Fatalf("relabel: status = %d, want 403; body=%s", w.Code, w.Body.String())
			}
			code, errText := decodeEnvelope(t, w)
			if code != string(errcode.Forbidden) {
				t.Errorf("code = %q, want %q", code, errcode.Forbidden)
			}
			if want := "the environment/domain in the body places tenant " + metaEnfTenantIn +
				" outside your scope"; !strings.Contains(errText, want) {
				t.Errorf("error = %q, want it to contain %q", errText, want)
			}
			if n := f.written(t); n != before {
				t.Errorf("relabel: commits went %d → %d, want no additional commit", before, n)
			}
		})
	}
}

// ── Onboarding: the tenant that does not exist on disk yet ─────────────────

// scopeFieldModes (rbac.go) treats an UNRESOLVABLE metadata field as unlabeled,
// and unlabeled on a restricting rule is a DENY — fail-closed by design. A tenant file
// that does not exist yet resolves to exactly that pair, so the pre-state gate
// sees a brand-new tenant the same way it sees a mislabeled one.
//
// This row is here because that consequence is the operationally surprising
// one: a caller whose rule restricts environments/domains keeps every
// existing in-scope tenant writable but cannot ONBOARD one, with a message
// about the tenant's environment/domain for a tenant that has neither yet. The
// behavior is measured here rather than reasoned about, and the unrestricted
// counterpart below pins that the rule's restriction is what changes it.
func TestMetadataWriteEnforce_EndToEnd_CreateNewTenantDenied(t *testing.T) {
	t.Parallel()
	f := newMetaEnfFixture(t)

	const newTenant = "tenant-meta-brandnew"
	w := f.putTenant(t, newTenant,
		tenantYAMLWithMeta(newTenant, metaEnfScopedEnv, metaEnfScopedDomain, metaEnfPutMode), nil)

	if w.Code != http.StatusForbidden {
		t.Fatalf("status = %d, want 403 — an absent tenant file resolves as unlabeled, "+
			"and unlabeled on a restricting rule is fail-closed; body=%s", w.Code, w.Body.String())
	}
	code, errText := decodeEnvelope(t, w)
	if code != "FORBIDDEN" {
		t.Errorf("code = %q, want FORBIDDEN", code)
	}
	// Same discriminator as the pre-state rows: this must be the HANDLER's
	// denial, not the middleware's (which is metadata-blind and would deny for
	// an unrelated reason).
	if !strings.Contains(errText, metaEnfHandlerPreStateFrag) {
		t.Errorf("error = %q, want it to contain %q", errText, metaEnfHandlerPreStateFrag)
	}
	if n := f.written(t); n != 0 {
		t.Errorf("denied create committed %d time(s), want 0", n)
	}
}

// The contrast half of the row above: the identical create succeeds for a
// rule that restricts neither environments nor domains. Together they pin
// that onboarding is blocked BY THE RULE'S METADATA RESTRICTION and not by
// something else in the create path.
func TestMetadataWriteEnforce_EndToEnd_UnrestrictedRuleCreatesNewTenant(t *testing.T) {
	t.Parallel()
	f := newMetaEnfFixture(t)
	f.rbacMgr = newRBACManagerWithClaims(t, `groups:
  - name: `+metaEnfGroup+`
    tenants: ["*"]
    permissions: [read, write, admin]
`, nil)

	const newTenant = "tenant-meta-brandnew"
	w := f.putTenant(t, newTenant,
		tenantYAMLWithMeta(newTenant, metaEnfScopedEnv, metaEnfScopedDomain, metaEnfPutMode), nil)

	if w.Code != http.StatusOK {
		t.Fatalf("unrestricted rule: status = %d, want 200; body=%s", w.Code, w.Body.String())
	}
	if n := f.written(t); n != 1 {
		t.Errorf("unrestricted rule: commits = %d, want 1", n)
	}
}
