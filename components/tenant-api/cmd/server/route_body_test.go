package main

// #4821: what each route takes in its request body and X-DA-Base-Hash is
// declared where the handler is built (handler.JSONBody / RawBody /
// IgnoredBody, WithBaseHash), and the router answers by that declaration —
// these tests drive the production router.

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

// send is gateFixture.do with the request's headers given (Content-Type
// included: do sets application/json on any body).
func (f *gateFixture) send(t *testing.T, c caller, method, path, body string, hdr map[string]string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequest(method, path, strings.NewReader(body))
	req.Header.Set("X-Forwarded-Email", c.email())
	req.Header.Set("X-Forwarded-Groups", c.group)
	for k, v := range hdr {
		req.Header.Set(k, v)
	}
	w := httptest.NewRecorder()
	f.router.ServeHTTP(w, req)
	return w
}

func wantAnswer(t *testing.T, what string, w *httptest.ResponseRecorder, status int, text string) {
	t.Helper()
	if w.Code != status || !strings.Contains(w.Body.String(), text) {
		t.Errorf("%s: %d %s, want %d containing %q", what, w.Code, w.Body.String(), status, text)
	}
}

const noBody = "this endpoint takes no request body"

// A route that takes no body refuses one — `{}` and whitespace included —
// before it does anything: a DELETE that a caller believed was a dry run
// (a body of {"dry_run":true}) deletes nothing.
func TestRouteBody_RoutesWithoutABodyRefuseOne(t *testing.T) {
	t.Parallel()
	f := newGateFixture(t, anyTenantRBACYAML)
	for _, body := range []string{`{}`, `null`, " \n", `{"dry_run":true}`} {
		wantAnswer(t, "GET /tenants with "+body, f.do(t, adminCaller, http.MethodGet, "/api/v1/tenants", body),
			http.StatusBadRequest, noBody)
		wantAnswer(t, "DELETE a group with "+body, f.do(t, adminCaller, http.MethodDelete, "/api/v1/groups/g-alpha-one", body),
			http.StatusBadRequest, noBody)
		wantAnswer(t, "backfill with "+body, f.do(t, adminCaller, http.MethodPost, "/api/v1/federation/accounts/backfill", body),
			http.StatusBadRequest, noBody)
	}
	// The group is still there, and an empty body is the request as before.
	if w := f.do(t, adminCaller, http.MethodGet, "/api/v1/groups/g-alpha-one", ""); w.Code != http.StatusOK {
		t.Fatalf("GET g-alpha-one after the refused DELETEs: %d %s", w.Code, w.Body.String())
	}
	if w := f.do(t, adminCaller, http.MethodGet, "/api/v1/tenants", ""); w.Code != http.StatusOK {
		t.Errorf("GET /tenants without a body: %d %s", w.Code, w.Body.String())
	}
}

// POST /tenants/simulate answers 501 whatever is sent: the portal widget
// sends a body and reads the 501.
func TestRouteBody_SimulateIgnoresItsBody(t *testing.T) {
	t.Parallel()
	f := newGateFixture(t, anyTenantRBACYAML)
	for _, body := range []string{"", `{"tenant":"alpha-one"}`, "not json"} {
		wantAnswer(t, "simulate with "+body, f.send(t, adminCaller, http.MethodPost, "/api/v1/tenants/simulate", body, nil),
			http.StatusNotImplemented, "")
	}
}

// A JSON route takes application/json (any parameters) and nothing else; a
// YAML route reads its body whatever Content-Type is sent (#4768).
func TestRouteBody_ContentType(t *testing.T) {
	t.Parallel()
	f := newGateFixture(t, anyTenantRBACYAML)
	group := `{"label":"mine","members":["alpha-one"]}`
	for _, ct := range []string{"", "text/plain", "application/x-www-form-urlencoded", "application/jsonx", "multipart/form-data; boundary=x"} {
		wantAnswer(t, "PUT a group as "+ct,
			f.send(t, adminCaller, http.MethodPut, "/api/v1/groups/g-ct", group, map[string]string{"Content-Type": ct}),
			http.StatusUnsupportedMediaType, "UNSUPPORTED_MEDIA_TYPE")
	}
	wantAnswer(t, "PUT a group with a charset",
		f.send(t, adminCaller, http.MethodPut, "/api/v1/groups/g-ct", group,
			map[string]string{"Content-Type": "Application/JSON; charset=utf-8"}),
		http.StatusOK, "")

	yaml := "tenants:\n  alpha-one:\n    cpu: \"75\"\n"
	for _, ct := range []string{"", "text/plain", "application/json"} {
		w := f.send(t, adminCaller, http.MethodPost, "/api/v1/tenants/alpha-one/validate", yaml, map[string]string{"Content-Type": ct})
		// The fixture has no git writer, so the verdict is "not judged" —
		// but it is the handler's verdict: the body was read, not refused.
		wantAnswer(t, "validate as "+ct, w, http.StatusOK, `"valid":`)
	}
}

// required and null (#4821): a required field must be sent, and null only
// stands where the field declares it — {} and null no longer clear a
// federation policy; [] does.
func TestRouteBody_RequiredAndNull(t *testing.T) {
	t.Parallel()
	f := newGateFixture(t, anyTenantRBACYAML)
	for body, text := range map[string]string{
		`{}`:                 "$.whitelist: required, and not given",
		`{"whitelist":null}`: "$.whitelist: null is not accepted here",
		`null`:               "$: null is not accepted here",
	} {
		wantAnswer(t, "PUT policy "+body, f.do(t, adminCaller, http.MethodPut, "/api/v1/federation/policy/", body),
			http.StatusBadRequest, text)
	}
	wantAnswer(t, "PUT policy []", f.do(t, adminCaller, http.MethodPut, "/api/v1/federation/policy/", `{"whitelist":[]}`),
		http.StatusOK, "")
	for body, text := range map[string]string{
		`{}`:               "$.metrics: required, and not given",
		`{"metrics":null}`: "$.metrics: null is not accepted here",
	} {
		wantAnswer(t, "PUT subset "+body, f.do(t, adminCaller, http.MethodPut, "/api/v1/tenants/alpha-one/federation", body),
			http.StatusBadRequest, text)
	}
}

// X-DA-Base-Hash is taken only where a route declares it; anywhere else it
// is a 400, so no caller believes a precondition was judged that was not.
func TestRouteBody_BaseHashOnlyWhereDeclared(t *testing.T) {
	t.Parallel()
	f := newGateFixture(t, anyTenantRBACYAML)
	hash := map[string]string{"X-DA-Base-Hash": "0000000000000000", "Content-Type": "application/json"}
	const notTaken = "X-DA-Base-Hash is not taken by this endpoint"
	wantAnswer(t, "PUT a view", f.send(t, adminCaller, http.MethodPut, "/api/v1/views/v-h",
		`{"label":"x","filters":{}}`, hash), http.StatusBadRequest, notTaken)
	wantAnswer(t, "GET a tenant", f.send(t, adminCaller, http.MethodGet, "/api/v1/tenants/alpha-one", "", hash),
		http.StatusBadRequest, notTaken)
	// Group DELETE declares the header (NoBody + WithBaseHash): it judges a
	// malformed hash, and still refuses a body it does not take.
	wantAnswer(t, "DELETE a group, malformed hash", f.send(t, adminCaller, http.MethodDelete,
		"/api/v1/groups/g-alpha-two", "", map[string]string{"X-DA-Base-Hash": "nothex"}),
		http.StatusBadRequest, "X-DA-Base-Hash")
	if w := f.send(t, adminCaller, http.MethodDelete, "/api/v1/groups/g-alpha-two", `{"x":1}`,
		map[string]string{"Content-Type": "application/json"}); w.Code != http.StatusBadRequest {
		t.Errorf("DELETE a group with a body: %d %s, want 400", w.Code, w.Body.String())
	}
	// A route that declares it judges it: a stale hash on /validate is not
	// refused as an undeclared header.
	if w := f.send(t, adminCaller, http.MethodPost, "/api/v1/tenants/alpha-one/validate",
		"tenants:\n  alpha-one:\n    cpu: \"75\"\n", hash); strings.Contains(w.Body.String(), notTaken) {
		t.Errorf("/validate refused its own header: %d %s", w.Code, w.Body.String())
	}
}

// The route's body checks run before a permission bar written inside a
// handler (the federation subset's admin bar here); the route middleware's
// RBAC gate still runs first. The early answers depend on the request's bytes
// alone, so they say nothing of the tenant.
func TestRouteBody_BodyChecksBeforeAHandlersOwnBar(t *testing.T) {
	t.Parallel()
	f := newGateFixture(t, anyTenantRBACYAML)
	const path = "/api/v1/tenants/alpha-one/federation"
	wantAnswer(t, "read-only caller, bad body", f.do(t, prefixCaller, http.MethodPut, path, `{}`),
		http.StatusBadRequest, "$.metrics: required, and not given")
	wantAnswer(t, "read-only caller, wrong type", f.send(t, prefixCaller, http.MethodPut, path, `{"metrics":[]}`,
		map[string]string{"Content-Type": "text/plain"}), http.StatusUnsupportedMediaType, "")
	wantAnswer(t, "read-only caller, good body", f.do(t, prefixCaller, http.MethodPut, path, `{"metrics":[]}`),
		http.StatusForbidden, "")
	wantAnswer(t, "no grant at all", f.do(t, noRuleCaller, http.MethodPut, path, `{}`),
		http.StatusForbidden, "")
}
