package federation

// #4828: the federation token history. The revocation's answer must not
// depend on the history in any way; the history endpoint is gated exactly
// like the live listing. Every test passes its own history.Metrics, so
// nothing counts into the process-wide counters /metrics renders.

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/federation/history"
	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/testutil"
	corev1 "k8s.io/api/core/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/client-go/kubernetes/fake"
)

// newHistoryStore returns the production history store over a fake clientset
// whose history ConfigMap is pre-created, as the Helm chart does.
func newHistoryStore(t *testing.T) *history.ConfigMapStore {
	t.Helper()
	const ns, name = "monitoring", "tenant-federation-history"
	client := fake.NewSimpleClientset(&corev1.ConfigMap{ObjectMeta: metav1.ObjectMeta{Name: name, Namespace: ns}})
	return history.NewConfigMapStore(client, ns, name, history.Limits{}, &history.Metrics{})
}

// historyStoreFunc is a history.Store whose Append is the given func.
type historyStoreFunc struct {
	append func(ctx context.Context, es []history.Entry) error
	list   func(ctx context.Context, tenantID string) ([]history.Entry, error)
}

func (s historyStoreFunc) Append(ctx context.Context, es []history.Entry) error {
	return s.append(ctx, es)
}

func (s historyStoreFunc) List(ctx context.Context, tenantID string) ([]history.Entry, error) {
	if s.list == nil {
		return nil, nil
	}
	return s.list(ctx, tenantID)
}

func historyRoute(d *handler.Deps) http.HandlerFunc {
	return handler.WithQuery(HistoryQuery, ListFederationTokenHistory(d)).ServeHTTP
}

// deleteAs revokes a freshly issued tenant-a token as a fed admin and returns
// the answer plus the token id.
func deleteAs(t *testing.T, rec *history.Recorder) (*httptest.ResponseRecorder, string, *handler.Deps) {
	t.Helper()
	rbacMgr := newRBACManager(t, fedAdminRBAC)
	fed := newTestFederation(t)
	_, tok, err := fed.Issue("tenant-a", "issuer@example.com", "")
	if err != nil {
		t.Fatalf("Issue: %v", err)
	}
	d := &handler.Deps{RBAC: rbacMgr, Federation: fed, FederationHistory: rec}
	req := testutil.ChiRequest("DELETE", "/api/v1/federation/tokens/"+tok.TokenID, "id", tok.TokenID, nil)
	req.Header.Set("X-Forwarded-Email", "revoker@example.com")
	req.Header.Set("X-Forwarded-Groups", "fed-admins")
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(DeleteFederationToken(d), rbacMgr, rbac.PermRead, nil).ServeHTTP(w, req)
	return w, tok.TokenID, d
}

// decodeDeleteAnswer is the DELETE body with the token id replaced, so two
// answers for different tokens compare equal when nothing else differs.
func decodeDeleteAnswer(t *testing.T, w *httptest.ResponseRecorder, tokenID string) map[string]string {
	t.Helper()
	var m map[string]string
	if err := json.Unmarshal(w.Body.Bytes(), &m); err != nil {
		t.Fatalf("DELETE body is not the JSON object it should be: %v: %s", err, w.Body.String())
	}
	if m["token_id"] != tokenID {
		t.Fatalf("token_id = %q, want %q", m["token_id"], tokenID)
	}
	m["token_id"] = "<id>"
	return m
}

// A history write that fails, panics or hangs leaves DELETE exactly as it is
// without a history: 200, the same body, the token revoked. The failure is
// counted, and a hang costs at most the Recorder's timeout.
func TestDeleteFederationToken_HistoryFailureLeavesAnswerUnchanged(t *testing.T) {
	t.Parallel()
	baseline, baseID, _ := deleteAs(t, nil)
	if baseline.Code != http.StatusOK {
		t.Fatalf("baseline DELETE = %d: %s", baseline.Code, baseline.Body.String())
	}
	want := decodeDeleteAnswer(t, baseline, baseID)

	release := make(chan struct{})
	t.Cleanup(func() { close(release) })
	for name, appendFn := range map[string]func(context.Context, []history.Entry) error{
		"error": func(context.Context, []history.Entry) error { return errors.New("etcd is on fire") },
		"panic": func(context.Context, []history.Entry) error { panic("history exploded") },
		"hang":  func(context.Context, []history.Entry) error { <-release; return nil }, // ignores its context
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			m := &history.Metrics{}
			rec := history.NewRecorder(historyStoreFunc{append: appendFn}, 100*time.Millisecond, m)
			start := time.Now()
			w, id, d := deleteAs(t, rec)
			if el := time.Since(start); el > 5*time.Second {
				t.Errorf("DELETE took %s: the history write was not bounded", el)
			}
			if w.Code != http.StatusOK {
				t.Fatalf("DELETE = %d, want 200 whatever the history does: %s", w.Code, w.Body.String())
			}
			got := decodeDeleteAnswer(t, w, id)
			if len(got) != len(want) {
				t.Fatalf("DELETE body = %v, want %v", got, want)
			}
			for k, v := range want {
				if got[k] != v {
					t.Errorf("DELETE body %s = %q, want %q (the history changed the answer)", k, got[k], v)
				}
			}
			if _, ok, _ := d.Federation.Get(id); ok {
				t.Error("the token is still live: the revocation did not happen")
			}
			if c := m.Snapshot(); c.WriteErrors != 1 {
				t.Errorf("write errors = %d, want 1", c.WriteErrors)
			}
		})
	}
}

// A revocation lands in the history with who revoked it, and the endpoint
// returns it with best_effort: true.
func TestFederationTokenHistory_RevocationIsListed(t *testing.T) {
	t.Parallel()
	store := newHistoryStore(t)
	rec := history.NewRecorder(store, time.Second, &history.Metrics{})
	w, id, d := deleteAs(t, rec)
	if w.Code != http.StatusOK {
		t.Fatalf("DELETE = %d", w.Code)
	}

	req := httptest.NewRequest("GET", "/api/v1/federation/tokens/history?tenant_id=tenant-a", nil)
	req.Header.Set("X-Forwarded-Email", "ops@example.com")
	req.Header.Set("X-Forwarded-Groups", "fed-admins")
	hw := httptest.NewRecorder()
	wrapWithRBACMiddleware(historyRoute(d), d.RBAC, rbac.PermRead, nil).ServeHTTP(hw, req)
	if hw.Code != http.StatusOK {
		t.Fatalf("history = %d: %s", hw.Code, hw.Body.String())
	}
	var resp FederationTokenHistoryResponse
	if err := json.Unmarshal(hw.Body.Bytes(), &resp); err != nil {
		t.Fatal(err)
	}
	if !resp.BestEffort {
		t.Error("best_effort = false; the history is never complete")
	}
	if len(resp.Entries) != 1 {
		t.Fatalf("entries = %+v, want the one revocation", resp.Entries)
	}
	e := resp.Entries[0]
	if e.TokenID != id || e.EndReason != "revoked" || e.RevokedBy != "revoker@example.com" || e.IssuedBy != "issuer@example.com" || e.Capability != "metrics" || e.EndedAt == "" {
		t.Errorf("entry = %+v", e)
	}
}

func TestListFederationTokenHistory_NewestFirstAndOtherTenantsHidden(t *testing.T) {
	t.Parallel()
	now := time.Now().UTC().Truncate(time.Second)
	store := newHistoryStore(t)
	_ = store.Append(context.Background(), []history.Entry{
		{TokenID: "ftk_1", TenantID: "tenant-a", Capability: "metrics", EndedAt: now.Add(-2 * time.Hour), EndReason: history.ReasonExpired},
		{TokenID: "ftk_2", TenantID: "tenant-b", Capability: "metrics", EndedAt: now.Add(-time.Hour), EndReason: history.ReasonRevoked},
		{TokenID: "ftk_3", TenantID: "tenant-a", Capability: "logs", AccountID: 7, EndedAt: now.Add(-time.Minute), EndReason: history.ReasonRevoked, RevokedBy: "x@example.com"},
	})
	rbacMgr := newRBACManager(t, fedAdminRBAC)
	d := &handler.Deps{RBAC: rbacMgr, Federation: newTestFederation(t),
		FederationHistory: history.NewRecorder(store, time.Second, &history.Metrics{})}
	req := httptest.NewRequest("GET", "/api/v1/federation/tokens/history?tenant_id=tenant-a", nil)
	req.Header.Set("X-Forwarded-Email", "ops@example.com")
	req.Header.Set("X-Forwarded-Groups", "fed-admins")
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(historyRoute(d), rbacMgr, rbac.PermRead, nil).ServeHTTP(w, req)
	var resp FederationTokenHistoryResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("%d %s: %v", w.Code, w.Body.String(), err)
	}
	if len(resp.Entries) != 2 || resp.Entries[0].TokenID != "ftk_3" || resp.Entries[1].TokenID != "ftk_1" {
		t.Fatalf("entries = %+v, want ftk_3 then ftk_1 (newest first, tenant-a only)", resp.Entries)
	}
	if resp.Entries[0].AccountID != 7 || resp.Entries[0].Capability != "logs" {
		t.Errorf("logs entry = %+v", resp.Entries[0])
	}
}

// The history endpoint has the live listing's bar: a reader of the tenant
// is refused, and the history is never read for them.
func TestListFederationTokenHistory_ForbiddenWithoutAdmin(t *testing.T) {
	t.Parallel()
	rbacMgr := newRBACManager(t, fedViewerRBAC)
	read := false
	store := historyStoreFunc{
		append: func(context.Context, []history.Entry) error { return nil },
		list: func(context.Context, string) ([]history.Entry, error) {
			read = true
			return []history.Entry{{TokenID: "ftk_1", TenantID: "tenant-a", EndReason: history.ReasonRevoked, RevokedBy: "secret@example.com"}}, nil
		},
	}
	d := &handler.Deps{RBAC: rbacMgr, Federation: newTestFederation(t),
		FederationHistory: history.NewRecorder(store, time.Second, &history.Metrics{})}
	req := httptest.NewRequest("GET", "/api/v1/federation/tokens/history?tenant_id=tenant-a", nil)
	req.Header.Set("X-Forwarded-Email", "viewer@example.com")
	req.Header.Set("X-Forwarded-Groups", "fed-viewers")
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(historyRoute(d), rbacMgr, rbac.PermRead, nil).ServeHTTP(w, req)
	if w.Code != http.StatusForbidden {
		t.Fatalf("status = %d, want 403: %s", w.Code, w.Body.String())
	}
	if read {
		t.Error("the history was read for a caller without admin")
	}
}

func TestOrgWriteEnforce_ListFederationTokenHistory(t *testing.T) {
	t.Parallel()
	run := func(t *testing.T, callerOrg string) *httptest.ResponseRecorder {
		t.Helper()
		rbacMgr := newFedOrgEnforceRBAC(t)
		d := &handler.Deps{RBAC: rbacMgr, TenantOrg: newFedOrgTenantOrg(), Federation: newTestFederation(t),
			FederationHistory: history.NewRecorder(newHistoryStore(t), time.Second, &history.Metrics{})}
		req := httptest.NewRequest("GET", "/api/v1/federation/tokens/history?tenant_id="+fedOrgTenant, nil)
		req = fedOrgIdentity(req, callerOrg)
		w := httptest.NewRecorder()
		wrapWithRBACMiddleware(historyRoute(d), rbacMgr, rbac.PermRead, nil).ServeHTTP(w, req)
		return w
	}
	t.Run("outsider_denied_403", func(t *testing.T) {
		t.Parallel()
		if w := run(t, fedOrgOutsider); w.Code != http.StatusForbidden {
			t.Fatalf("status = %d, want 403; body=%s", w.Code, w.Body.String())
		}
	})
	t.Run("member_allowed_200", func(t *testing.T) {
		t.Parallel()
		if w := run(t, fedOrgMember); w.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200; body=%s", w.Code, w.Body.String())
		}
	})
}

// No history wired, or one whose ConfigMap is missing / forbidden: 503
// FEDERATION_NOT_CONFIGURED; any other failure is a 500.
func TestListFederationTokenHistory_Degraded(t *testing.T) {
	t.Parallel()
	cases := map[string]struct {
		rec  *history.Recorder
		code int
		ec   errcode.Code
	}{
		"not wired": {nil, http.StatusServiceUnavailable, errcode.FederationNotConfigured},
		"unavailable": {history.NewRecorder(historyStoreFunc{
			append: func(context.Context, []history.Entry) error { return nil },
			list: func(context.Context, string) ([]history.Entry, error) {
				return nil, history.ErrUnavailable
			},
		}, time.Second, &history.Metrics{}), http.StatusServiceUnavailable, errcode.FederationNotConfigured},
		"broken": {history.NewRecorder(historyStoreFunc{
			append: func(context.Context, []history.Entry) error { return nil },
			list: func(context.Context, string) ([]history.Entry, error) {
				return nil, errors.New("parse history.json: unexpected EOF")
			},
		}, time.Second, &history.Metrics{}), http.StatusInternalServerError, ""},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			rbacMgr := newRBACManager(t, fedAdminRBAC)
			d := &handler.Deps{RBAC: rbacMgr, Federation: newTestFederation(t), FederationHistory: c.rec}
			req := httptest.NewRequest("GET", "/api/v1/federation/tokens/history?tenant_id=tenant-a", nil)
			req.Header.Set("X-Forwarded-Email", "ops@example.com")
			req.Header.Set("X-Forwarded-Groups", "fed-admins")
			w := httptest.NewRecorder()
			wrapWithRBACMiddleware(historyRoute(d), rbacMgr, rbac.PermRead, nil).ServeHTTP(w, req)
			if w.Code != c.code {
				t.Fatalf("status = %d, want %d: %s", w.Code, c.code, w.Body.String())
			}
			if c.ec != "" {
				var env handler.ErrorResponse
				_ = json.Unmarshal(w.Body.Bytes(), &env)
				if env.Code != c.ec {
					t.Errorf("code = %q, want %q", env.Code, c.ec)
				}
			}
		})
	}
}
