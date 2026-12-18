package handler

// #4839 (owner ruling 2026-12-14): a group's members are a sub-resource.
// PUT / DELETE /api/v1/groups/{id}/members/{tenant} add or remove one,
// idempotently, needing write on that tenant and a group the caller can see;
// PUT /groups/{id} creates a group (with members) or edits an existing one's
// label, description and filters — members on an existing group are a 400;
// the group's last member cannot be removed (409 GROUP_LAST_MEMBER, #3123).

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"testing"

	"github.com/go-chi/chi/v5"

	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/groups"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/testutil"
)

// newRequestWithChiParams is newRequestWithChiParam with several path
// parameters ({id} and {tenant} of the member routes).
func newRequestWithChiParams(method, path string, params map[string]string) *http.Request {
	req := httptest.NewRequest(method, path, nil)
	rctx := chi.NewRouteContext()
	for k, v := range params {
		rctx.URLParams.Add(k, v)
	}
	return req.WithContext(context.WithValue(req.Context(), chi.RouteCtxKey, rctx))
}

// requestID4839 is the one part of an error body that differs per request.
var requestID4839 = regexp.MustCompile(`"request_id":"[^"]*"`)

// The caller writes (and reads) the m4839-mine-* tenants and reads
// m4839-shared; m4839-other is neither. Neutral tenant ids (dev-rules §2).
const members4839RBAC = `groups:
  - name: owners
    tenants: ["m4839-mine-*"]
    permissions: [read, write]
  - name: readers
    tenants: ["m4839-shared"]
    permissions: [read]
`

const (
	mineA  = "m4839-mine-a"
	mineB  = "m4839-mine-b"
	shared = "m4839-shared"
	other  = "m4839-other"
)

var members4839Groups = fmt.Sprintf(`groups:
  g-shared:
    label: Shared
    members: [%[3]s, %[4]s]
  g-hidden:
    label: Hidden
    members: [%[4]s]
  g-solo:
    label: Solo
    members: [%[1]s]
  g-pair:
    label: Pair
    description: kept
    filters:
      environment: production
    members: [%[1]s, %[4]s]
`, mineA, mineB, shared, other)

type members4839Fixture struct {
	dir  string
	mgr  *groups.Manager
	rbac *rbac.Manager
	deps *Deps
}

func newMembers4839Fixture(t *testing.T) members4839Fixture {
	t.Helper()
	dir := setupConfigDir(t, nil)
	setupGroupsFile(t, dir, members4839Groups)
	mgr := groups.NewManager(testutil.DirStore(dir))
	rb := newRBACManager(t, members4839RBAC)
	return members4839Fixture{dir: dir, mgr: mgr, rbac: rb, deps: &Deps{State: mustDirState(dir), Groups: mgr, RBAC: rb}}
}

// serve runs h behind the route's identity middleware as the caller.
func (f members4839Fixture) serve(h http.Handler, req *http.Request) *httptest.ResponseRecorder {
	req.Header.Set("X-Forwarded-Email", "op@example.com")
	req.Header.Set("X-Forwarded-Groups", "owners,readers")
	w := httptest.NewRecorder()
	rbac.ResolveIdentity(rbac.HeaderResolver{})(f.rbac.MiddlewareAuthenticated()(h)).ServeHTTP(w, req)
	return w
}

func (f members4839Fixture) member(t *testing.T, method, group, tenant string) *httptest.ResponseRecorder {
	t.Helper()
	req := newRequestWithChiParams(method, "/api/v1/groups/"+group+"/members/"+tenant, map[string]string{"id": group, "tenant": tenant})
	h := PutGroupMember(f.deps)
	if method == http.MethodDelete {
		h = DeleteGroupMember(f.deps)
	}
	return f.serve(h, req)
}

func (f members4839Fixture) putGroup(t *testing.T, group, body string) *httptest.ResponseRecorder {
	t.Helper()
	return f.serve(PutGroup(f.deps), newRequestWithChiParam(http.MethodPut, "/api/v1/groups/"+group, "id", group, bytes.NewBufferString(body)))
}

func (f members4839Fixture) get(t *testing.T, group string) *httptest.ResponseRecorder {
	t.Helper()
	return f.serve(GetGroup(f.deps), newRequestWithChiParam(http.MethodGet, "/api/v1/groups/"+group, "id", group, nil))
}

// stored is the group as the state record holds it now.
func (f members4839Fixture) stored(t *testing.T, group string) (groups.Group, bool) {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join(f.dir, "_groups.yaml"))
	if err != nil {
		t.Fatal(err)
	}
	cfg, err := groups.ParseConfig(raw)
	if err != nil {
		t.Fatal(err)
	}
	g, ok := cfg.Groups[group]
	return g, ok
}

func (f members4839Fixture) recordBytes(t *testing.T) []byte {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join(f.dir, "_groups.yaml"))
	if err != nil {
		t.Fatal(err)
	}
	return raw
}

func decodeGroupResponse(t *testing.T, w *httptest.ResponseRecorder) GroupResponse {
	t.Helper()
	if w.Code != http.StatusOK {
		t.Fatalf("status %d body %s, want 200", w.Code, w.Body.String())
	}
	var resp GroupResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("body %s: %v", w.Body.String(), err)
	}
	return resp
}

func TestPutGroupMember(t *testing.T) {
	t.Parallel()

	t.Run("write on that tenant is enough — not on the other members — and the answer is the group as GET shows it", func(t *testing.T) {
		t.Parallel()
		f := newMembers4839Fixture(t)
		resp := decodeGroupResponse(t, f.member(t, http.MethodPut, "g-shared", mineB))
		if g, _ := f.stored(t, "g-shared"); !slices.Equal(g.Members, []string{shared, other, mineB}) {
			t.Fatalf("stored members %v, want the tenant appended", g.Members)
		}
		if got := decodeGroupResponse(t, f.get(t, "g-shared")); !slices.Equal(resp.Members, got.Members) || resp.SourceHash != got.SourceHash {
			t.Errorf("answer %+v, GET %+v: want the same", resp, got)
		}
		if !slices.Equal(resp.Members, []string{shared, mineB}) {
			t.Errorf("answer members %v: want only the readable ones", resp.Members)
		}
	})

	t.Run("a tenant already a member is the same 200 and nothing is written", func(t *testing.T) {
		t.Parallel()
		f := newMembers4839Fixture(t)
		before := f.recordBytes(t)
		resp := decodeGroupResponse(t, f.member(t, http.MethodPut, "g-pair", mineA))
		if !bytes.Equal(before, f.recordBytes(t)) {
			t.Error("an idempotent add rewrote the record")
		}
		if !slices.Equal(resp.Members, []string{mineA}) {
			t.Errorf("answer members %v", resp.Members)
		}
	})

	t.Run("a tenant the caller may not write is 403 naming it, and nothing is written", func(t *testing.T) {
		t.Parallel()
		f := newMembers4839Fixture(t)
		before := f.recordBytes(t)
		w := f.member(t, http.MethodPut, "g-pair", shared)
		if w.Code != http.StatusForbidden || !strings.Contains(w.Body.String(), shared) {
			t.Fatalf("status %d body %s, want 403 naming %s", w.Code, w.Body.String(), shared)
		}
		if !bytes.Equal(before, f.recordBytes(t)) {
			t.Error("the refused add wrote the record")
		}
	})

	t.Run("a group not there, or one the caller cannot see, is GET's 404", func(t *testing.T) {
		t.Parallel()
		f := newMembers4839Fixture(t)
		for _, g := range []string{"g-hidden", "g-absent"} {
			w := f.member(t, http.MethodPut, g, mineB)
			get := f.get(t, g)
			if w.Code != http.StatusNotFound || get.Code != http.StatusNotFound ||
				requestID4839.ReplaceAllString(w.Body.String(), "") != requestID4839.ReplaceAllString(get.Body.String(), "") {
				t.Errorf("%s: PUT member %d %s; GET %d %s — want the same 404", g, w.Code, w.Body.String(), get.Code, get.Body.String())
			}
		}
		if g, _ := f.stored(t, "g-hidden"); slices.Contains(g.Members, mineB) {
			t.Error("the tenant was added to a group the caller cannot see")
		}
	})

	t.Run("a group already holding the most members it may is 400", func(t *testing.T) {
		t.Parallel()
		dir := setupConfigDir(t, nil)
		var b strings.Builder
		b.WriteString("groups:\n  g-full:\n    label: Full\n    members:\n")
		fmt.Fprintf(&b, "      - %s\n", mineA)
		for i := 1; i < maxGroupMembers; i++ {
			fmt.Fprintf(&b, "      - m4839-mine-n%d\n", i)
		}
		setupGroupsFile(t, dir, b.String())
		rb := newRBACManager(t, members4839RBAC)
		f := members4839Fixture{dir: dir, rbac: rb, deps: &Deps{State: mustDirState(dir), Groups: groups.NewManager(testutil.DirStore(dir)), RBAC: rb}}
		if w := f.member(t, http.MethodPut, "g-full", mineB); w.Code != http.StatusBadRequest {
			t.Fatalf("status %d body %s, want 400", w.Code, w.Body.String())
		}
		if w := f.member(t, http.MethodPut, "g-full", mineA); w.Code != http.StatusOK {
			t.Fatalf("an existing member: status %d body %s, want the idempotent 200", w.Code, w.Body.String())
		}
	})
}

func TestDeleteGroupMember(t *testing.T) {
	t.Parallel()

	t.Run("removes the tenant, needing write on it alone", func(t *testing.T) {
		t.Parallel()
		f := newMembers4839Fixture(t)
		resp := decodeGroupResponse(t, f.member(t, http.MethodDelete, "g-pair", mineA))
		if g, _ := f.stored(t, "g-pair"); !slices.Equal(g.Members, []string{other}) || g.Label != "Pair" || g.Filters["environment"] != "production" {
			t.Fatalf("stored %+v, want only the member removed", g)
		}
		if len(resp.Members) != 0 {
			t.Errorf("answer members %v, want none readable", resp.Members)
		}
	})

	t.Run("a tenant that is not a member is the same 200 and nothing is written", func(t *testing.T) {
		t.Parallel()
		f := newMembers4839Fixture(t)
		before := f.recordBytes(t)
		decodeGroupResponse(t, f.member(t, http.MethodDelete, "g-pair", mineB))
		if !bytes.Equal(before, f.recordBytes(t)) {
			t.Error("an idempotent remove rewrote the record")
		}
	})

	t.Run("the last member is 409 GROUP_LAST_MEMBER pointing to deleting the group; nothing is written", func(t *testing.T) {
		t.Parallel()
		f := newMembers4839Fixture(t)
		before := f.recordBytes(t)
		w := f.member(t, http.MethodDelete, "g-solo", mineA)
		var body struct {
			Error string       `json:"error"`
			Code  errcode.Code `json:"code"`
		}
		_ = json.Unmarshal(w.Body.Bytes(), &body)
		if w.Code != http.StatusConflict || body.Code != errcode.GroupLastMember || !strings.Contains(body.Error, "DELETE /api/v1/groups/{id}") {
			t.Fatalf("status %d body %s, want 409 %s naming the group delete", w.Code, w.Body.String(), errcode.GroupLastMember)
		}
		if !bytes.Equal(before, f.recordBytes(t)) {
			t.Error("the refused remove wrote the record")
		}
	})

	t.Run("a tenant the caller may not write is 403", func(t *testing.T) {
		t.Parallel()
		f := newMembers4839Fixture(t)
		if w := f.member(t, http.MethodDelete, "g-pair", other); w.Code != http.StatusForbidden {
			t.Fatalf("status %d body %s, want 403", w.Code, w.Body.String())
		}
		if g, _ := f.stored(t, "g-pair"); !slices.Contains(g.Members, other) {
			t.Error("the refused remove removed the member")
		}
	})

	t.Run("a group the caller cannot see is 404", func(t *testing.T) {
		t.Parallel()
		f := newMembers4839Fixture(t)
		if w := f.member(t, http.MethodDelete, "g-hidden", mineA); w.Code != http.StatusNotFound {
			t.Fatalf("status %d body %s, want 404", w.Code, w.Body.String())
		}
	})
}

func TestPutGroup_MembersOnlyOnCreate(t *testing.T) {
	t.Parallel()

	t.Run("members on an existing group are a 400 INVALID_BODY on members; nothing is written", func(t *testing.T) {
		t.Parallel()
		f := newMembers4839Fixture(t)
		before := f.recordBytes(t)
		for _, body := range []string{
			`{"label":"Pair","members":["` + mineA + `"]}`,
			`{"label":"Pair","members":["` + mineA + `","` + mineB + `"]}`,
			`{"label":"Pair","members":[]}`,
		} {
			w := f.putGroup(t, "g-pair", body)
			if w.Code != http.StatusBadRequest || !strings.Contains(w.Body.String(), string(errcode.InvalidBody)) ||
				!strings.Contains(w.Body.String(), `"field":"members"`) || !strings.Contains(w.Body.String(), "/members/{tenant}") {
				t.Errorf("%s: status %d body %s, want 400 INVALID_BODY on members pointing to the member routes", body, w.Code, w.Body.String())
			}
		}
		if !bytes.Equal(before, f.recordBytes(t)) {
			t.Error("a refused PUT wrote the record")
		}
	})

	t.Run("members on an existing group are the 400 even when the caller may not write them (#4839 review)", func(t *testing.T) {
		t.Parallel()
		f := newMembers4839Fixture(t)
		for _, body := range []string{
			`{"label":"Pair","members":["` + shared + `"]}`,
			`{"label":"Pair","members":["` + other + `"]}`,
		} {
			w := f.putGroup(t, "g-pair", body)
			if w.Code != http.StatusBadRequest || !strings.Contains(w.Body.String(), `"field":"members"`) ||
				!strings.Contains(w.Body.String(), "/members/{tenant}") {
				t.Errorf("%s: status %d body %s, want 400 on members pointing to the member routes", body, w.Code, w.Body.String())
			}
		}
	})

	t.Run("a create naming a member the caller may not write is 403 naming it; nothing is created", func(t *testing.T) {
		t.Parallel()
		f := newMembers4839Fixture(t)
		w := f.putGroup(t, "g-new", `{"label":"New","members":["`+mineA+`","`+shared+`"]}`)
		if w.Code != http.StatusForbidden || !strings.Contains(w.Body.String(), shared) {
			t.Fatalf("status %d body %s, want 403 naming %s", w.Code, w.Body.String(), shared)
		}
		if _, ok := f.stored(t, "g-new"); ok {
			t.Error("a refused create wrote the group")
		}
	})

	t.Run("an edit keeps the members and needs write on one of them, not all (#1529 is DELETE's alone)", func(t *testing.T) {
		t.Parallel()
		f := newMembers4839Fixture(t)
		w := f.putGroup(t, "g-pair", `{"label":"Pair v2","description":"new"}`)
		if w.Code != http.StatusOK {
			t.Fatalf("status %d body %s, want 200", w.Code, w.Body.String())
		}
		g, _ := f.stored(t, "g-pair")
		if g.Label != "Pair v2" || g.Description != "new" || len(g.Filters) != 0 || !slices.Equal(g.Members, []string{mineA, other}) {
			t.Errorf("stored %+v, want label/description/filters replaced and members kept", g)
		}
		var resp PutGroupResponse
		_ = json.Unmarshal(w.Body.Bytes(), &resp)
		if resp.SourceHash != decodeGroupResponse(t, f.get(t, "g-pair")).SourceHash {
			t.Errorf("answered source_hash %q is not what GET shows", resp.SourceHash)
		}
	})

	t.Run("an edit of a group none of whose members the caller may write is 403", func(t *testing.T) {
		t.Parallel()
		f := newMembers4839Fixture(t)
		if w := f.putGroup(t, "g-shared", `{"label":"Mine now"}`); w.Code != http.StatusForbidden {
			t.Fatalf("status %d body %s, want 403", w.Code, w.Body.String())
		}
		if g, _ := f.stored(t, "g-shared"); g.Label != "Shared" {
			t.Errorf("label %q, want unchanged", g.Label)
		}
	})

	t.Run("an empty member id (state written outside the API) does not count as one the caller may write", func(t *testing.T) {
		t.Parallel()
		f := newMembers4839Fixture(t)
		// Readable (shared) so the group is visible, writable by nobody:
		// only "" could make the edit pass, and it must not (#4839 review).
		setupGroupsFile(t, f.dir, fmt.Sprintf("groups:\n  g-blank:\n    label: Blank\n    members: [\"\", %s]\n", shared))
		w := f.putGroup(t, "g-blank", `{"label":"Mine now"}`)
		if w.Code == http.StatusOK {
			t.Fatalf("status 200 body %s, want the edit refused", w.Body.String())
		}
		if g, ok := f.stored(t, "g-blank"); !ok || g.Label != "Blank" {
			t.Errorf("stored %+v (present %v), want the label unchanged", g, ok)
		}
	})

	t.Run("a create needs members; with them it is created", func(t *testing.T) {
		t.Parallel()
		f := newMembers4839Fixture(t)
		w := f.putGroup(t, "g-new", `{"label":"New"}`)
		if w.Code != http.StatusBadRequest || !strings.Contains(w.Body.String(), `"field":"members"`) {
			t.Fatalf("no members: status %d body %s, want 400 on members", w.Code, w.Body.String())
		}
		if _, ok := f.stored(t, "g-new"); ok {
			t.Fatal("created without members")
		}
		if w := f.putGroup(t, "g-new", `{"label":"New","members":["`+mineB+`"]}`); w.Code != http.StatusOK {
			t.Fatalf("create: status %d body %s", w.Code, w.Body.String())
		}
		// A second create of the same id no longer replaces the first.
		if w := f.putGroup(t, "g-new", `{"label":"Again","members":["`+mineA+`"]}`); w.Code != http.StatusBadRequest {
			t.Fatalf("second create: status %d body %s, want 400", w.Code, w.Body.String())
		}
		if g, _ := f.stored(t, "g-new"); g.Label != "New" || !slices.Equal(g.Members, []string{mineB}) {
			t.Errorf("stored %+v, want the first create kept", g)
		}
	})

	t.Run("an id held by a group the caller cannot see stays 409 GROUP_ID_UNAVAILABLE, members or not", func(t *testing.T) {
		t.Parallel()
		f := newMembers4839Fixture(t)
		for _, body := range []string{`{"label":"x"}`, `{"label":"x","members":["` + mineA + `"]}`} {
			w := f.putGroup(t, "g-hidden", body)
			if w.Code != http.StatusConflict || !strings.Contains(w.Body.String(), string(errcode.GroupIDUnavailable)) {
				t.Errorf("%s: status %d body %s, want 409 %s", body, w.Code, w.Body.String(), errcode.GroupIDUnavailable)
			}
		}
	})
}
