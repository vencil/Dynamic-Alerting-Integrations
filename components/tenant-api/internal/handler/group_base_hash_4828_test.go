package handler

// #4828 (owner ruling D6): PUT / DELETE /api/v1/groups/{id} take the
// X-DA-Base-Hash precondition tenant writes take — GET shows the group's
// source_hash, a write carrying a hash that no longer matches answers 409
// CONFLICT with current_source_hash, and an absent header asks for no gate
// (PUT /tenants/{id}'s option). #4839: the hash covers label, description
// and filters only — members change one at a time through the member routes
// — so it is shown to every caller who sees the group.

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"sync"
	"testing"

	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/groups"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/testutil"
)

type groupHashFixture struct {
	mgr  *groups.Manager
	deps *Deps
}

func newGroupHashFixture(t *testing.T) groupHashFixture {
	t.Helper()
	configDir := testutil.ConfigDir(t, nil)
	setupGroupsFile(t, configDir, testGroupsYAML)
	testutil.InitGitRepo(t, configDir)
	mgr := groups.NewManager(testutil.DirStore(configDir))
	return groupHashFixture{mgr: mgr, deps: &Deps{State: mustDirState(configDir), Groups: mgr, Writer: newTestWriter(configDir), RBAC: permissiveRBACManager(t)}}
}

// getGroupHash is the source_hash GET /groups/{id} shows.
func (f groupHashFixture) getGroupHash(t *testing.T, id string) string {
	t.Helper()
	req := setRequestIdentity(testutil.ChiRequest("GET", "/api/v1/groups/"+id, "id", id, nil), "test@example.com")
	w := executeWithRBAC(t, GetGroup(f.deps), req)
	if w.Code != http.StatusOK {
		t.Fatalf("GET %s: status %d body %s", id, w.Code, w.Body.String())
	}
	var resp GroupResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("GET %s: %v", id, err)
	}
	if !isSourceHash(resp.SourceHash) {
		t.Fatalf("GET %s: source_hash %q, want a 16-hex hash", id, resp.SourceHash)
	}
	return resp.SourceHash
}

// write sends PUT (body != "") or DELETE with the given X-DA-Base-Hash lines.
func (f groupHashFixture) write(t *testing.T, method, id, body string, hashes ...string) *httptest.ResponseRecorder {
	t.Helper()
	var buf *bytes.Buffer
	if body != "" {
		buf = bytes.NewBufferString(body)
	}
	req := setRequestIdentity(testutil.ChiRequest(method, "/api/v1/groups/"+id, "id", id, buf), "test@example.com")
	if body != "" {
		req.Header.Set("Content-Type", "application/json")
	}
	for _, h := range hashes {
		req.Header.Add(BaseHashHeader, h)
	}
	h := PutGroup(f.deps)
	if method == http.MethodDelete {
		h = DeleteGroup(f.deps)
	}
	return executeWithRBAC(t, h.ServeHTTP, req)
}

type groupConflictBody struct {
	Error             string       `json:"error"`
	Code              errcode.Code `json:"code"`
	CurrentSourceHash *string      `json:"current_source_hash"`
}

func decodeGroupConflict(t *testing.T, w *httptest.ResponseRecorder) groupConflictBody {
	t.Helper()
	if w.Code != http.StatusConflict {
		t.Fatalf("status %d body %s, want 409", w.Code, w.Body.String())
	}
	var b groupConflictBody
	if err := json.Unmarshal(w.Body.Bytes(), &b); err != nil {
		t.Fatalf("409 body: %v (%s)", err, w.Body.String())
	}
	if b.Code != errcode.Conflict || b.Error != msgGroupPreconditionRefresh {
		t.Fatalf("409 body %s, want code %s with %q", w.Body.String(), errcode.Conflict, msgGroupPreconditionRefresh)
	}
	return b
}

// Member ids written by these tests: neutral names, not a real tenant's
// (tenant-agnostic, dev-rules §2). The fixture's stored members come from the
// shared testGroupsYAML; what a write puts in its place is ours to name.
const (
	hashMemberA = "tenant-hash-a"
	hashMemberB = "tenant-hash-b"
	hashMemberC = "tenant-hash-c"
)

// groupHashUpdateBody edits an existing group (no members, #4839);
// groupHashCreateBody creates one.
const (
	groupHashUpdateBody = `{"label":"Updated DBA"}`
	groupHashCreateBody = `{"label":"Updated DBA","members":["` + hashMemberA + `","` + hashMemberB + `","` + hashMemberC + `"]}`
)

func TestPutGroup_BaseHash(t *testing.T) {
	t.Parallel()

	t.Run("the current hash writes, and the answer's hash is what GET then shows", func(t *testing.T) {
		t.Parallel()
		f := newGroupHashFixture(t)
		base := f.getGroupHash(t, "production-dba")
		w := f.write(t, http.MethodPut, "production-dba", groupHashUpdateBody, base)
		if w.Code != http.StatusOK {
			t.Fatalf("status %d body %s, want 200", w.Code, w.Body.String())
		}
		var resp PutGroupResponse
		if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
			t.Fatal(err)
		}
		if g, _ := f.mgr.GetGroup("production-dba"); g.Label != "Updated DBA" {
			t.Errorf("label = %q, want the write's", g.Label)
		}
		if now := f.getGroupHash(t, "production-dba"); resp.SourceHash != now || now == base {
			t.Errorf("PUT answered source_hash %q; GET now shows %q (base was %q)", resp.SourceHash, now, base)
		}
	})

	t.Run("a stale hash is 409 CONFLICT with the current hash, and nothing is written", func(t *testing.T) {
		t.Parallel()
		f := newGroupHashFixture(t)
		stale := f.getGroupHash(t, "production-dba")
		if w := f.write(t, http.MethodPut, "production-dba", `{"label":"Someone else"}`, stale); w.Code != http.StatusOK {
			t.Fatalf("the other writer: status %d body %s", w.Code, w.Body.String())
		}
		current := f.getGroupHash(t, "production-dba")
		b := decodeGroupConflict(t, f.write(t, http.MethodPut, "production-dba", groupHashUpdateBody, stale))
		if b.CurrentSourceHash == nil || *b.CurrentSourceHash != current {
			t.Errorf("current_source_hash = %v, want %q", b.CurrentSourceHash, current)
		}
		if g, _ := f.mgr.GetGroup("production-dba"); g.Label != "Someone else" {
			t.Errorf("label = %q, want the other writer's kept", g.Label)
		}
	})

	t.Run("no header writes unconditionally", func(t *testing.T) {
		t.Parallel()
		f := newGroupHashFixture(t)
		if w := f.write(t, http.MethodPut, "production-dba", groupHashUpdateBody); w.Code != http.StatusOK {
			t.Fatalf("status %d body %s, want 200", w.Code, w.Body.String())
		}
		if w := f.write(t, http.MethodPut, "brand-new", groupHashCreateBody); w.Code != http.StatusOK {
			t.Fatalf("create: status %d body %s, want 200", w.Code, w.Body.String())
		}
	})

	t.Run("a hash for a group that is not there is 409 without current_source_hash; nothing created", func(t *testing.T) {
		t.Parallel()
		f := newGroupHashFixture(t)
		b := decodeGroupConflict(t, f.write(t, http.MethodPut, "brand-new", groupHashCreateBody, f.getGroupHash(t, "production-dba")))
		if b.CurrentSourceHash != nil {
			t.Errorf("current_source_hash = %q, want absent for a group that is not there", *b.CurrentSourceHash)
		}
		if _, ok := f.mgr.GetGroup("brand-new"); ok {
			t.Error("the refused write created the group")
		}
	})

	t.Run("an edit (no members) with a hash for a group deleted since is 409 CONFLICT, not a create short of members", func(t *testing.T) {
		t.Parallel()
		f := newGroupHashFixture(t)
		// #4839 review: the precondition is judged before the create's own
		// checks, so the caller learns the group is gone, not that a create
		// needs members.
		b := decodeGroupConflict(t, f.write(t, http.MethodPut, "brand-new", `{"label":"x"}`, f.getGroupHash(t, "production-dba")))
		if b.CurrentSourceHash != nil {
			t.Errorf("current_source_hash = %q, want absent for a group that is not there", *b.CurrentSourceHash)
		}
		if _, ok := f.mgr.GetGroup("brand-new"); ok {
			t.Error("the refused write created the group")
		}
	})

	t.Run("a malformed or repeated header is 400", func(t *testing.T) {
		t.Parallel()
		f := newGroupHashFixture(t)
		base := f.getGroupHash(t, "production-dba")
		for name, hashes := range map[string][]string{
			"blank":     {""},
			"uppercase": {"ABCDEF0123456789"},
			"two lines": {base, base},
		} {
			if w := f.write(t, http.MethodPut, "production-dba", groupHashUpdateBody, hashes...); w.Code != http.StatusBadRequest {
				t.Errorf("%s: status %d body %s, want 400", name, w.Code, w.Body.String())
			}
		}
		if g, _ := f.mgr.GetGroup("production-dba"); g.Label != "Production DBA" {
			t.Errorf("label = %q, want unchanged", g.Label)
		}
	})

	t.Run("an edit of another group does not move this group's hash", func(t *testing.T) {
		t.Parallel()
		f := newGroupHashFixture(t)
		base := f.getGroupHash(t, "production-dba")
		if w := f.write(t, http.MethodPut, "staging-all", `{"label":"Staging v2"}`); w.Code != http.StatusOK {
			t.Fatalf("other group: status %d body %s", w.Code, w.Body.String())
		}
		if w := f.write(t, http.MethodPut, "production-dba", groupHashUpdateBody, base); w.Code != http.StatusOK {
			t.Fatalf("status %d body %s, want 200: the hash covers this group, not the shared record", w.Code, w.Body.String())
		}
	})
}

// Two writers that read the same version: the store's read-modify-write
// judges the hash and replaces the group in one step, so exactly one wins.
func TestPutGroup_BaseHashConcurrentWritersOneWins(t *testing.T) {
	t.Parallel()
	f := newGroupHashFixture(t)
	base := f.getGroupHash(t, "production-dba")
	codes := make([]int, 2)
	var wg sync.WaitGroup
	for i := range codes {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			body := `{"label":"writer-` + string(rune('a'+i)) + `"}`
			codes[i] = f.write(t, http.MethodPut, "production-dba", body, base).Code
		}(i)
	}
	wg.Wait()
	ok, conflict := 0, 0
	for _, c := range codes {
		switch c {
		case http.StatusOK:
			ok++
		case http.StatusConflict:
			conflict++
		}
	}
	if ok != 1 || conflict != 1 {
		t.Fatalf("answers %v, want one 200 and one 409", codes)
	}
}

func TestDeleteGroup_BaseHash(t *testing.T) {
	t.Parallel()

	t.Run("the current hash deletes", func(t *testing.T) {
		t.Parallel()
		f := newGroupHashFixture(t)
		if w := f.write(t, http.MethodDelete, "staging-all", "", f.getGroupHash(t, "staging-all")); w.Code != http.StatusOK {
			t.Fatalf("status %d body %s, want 200", w.Code, w.Body.String())
		}
		if _, ok := f.mgr.GetGroup("staging-all"); ok {
			t.Error("group still there")
		}
	})

	t.Run("a stale hash is 409 CONFLICT with the current hash, and the group stays", func(t *testing.T) {
		t.Parallel()
		f := newGroupHashFixture(t)
		stale := f.getGroupHash(t, "staging-all")
		if w := f.write(t, http.MethodPut, "staging-all", `{"label":"All Staging v2"}`); w.Code != http.StatusOK {
			t.Fatalf("the other writer: status %d body %s", w.Code, w.Body.String())
		}
		current := f.getGroupHash(t, "staging-all")
		b := decodeGroupConflict(t, f.write(t, http.MethodDelete, "staging-all", "", stale))
		if b.CurrentSourceHash == nil || *b.CurrentSourceHash != current {
			t.Errorf("current_source_hash = %v, want %q", b.CurrentSourceHash, current)
		}
		if g, ok := f.mgr.GetGroup("staging-all"); !ok || g.Label != "All Staging v2" {
			t.Errorf("group = %+v (present %v), want the other writer's version kept", g, ok)
		}
	})

	t.Run("no header deletes unconditionally", func(t *testing.T) {
		t.Parallel()
		f := newGroupHashFixture(t)
		if w := f.write(t, http.MethodDelete, "staging-all", ""); w.Code != http.StatusOK {
			t.Fatalf("status %d body %s, want 200", w.Code, w.Body.String())
		}
	})

	t.Run("a malformed header is 400 and nothing is deleted", func(t *testing.T) {
		t.Parallel()
		f := newGroupHashFixture(t)
		if w := f.write(t, http.MethodDelete, "staging-all", "", "not-a-hash"); w.Code != http.StatusBadRequest {
			t.Fatalf("status %d body %s, want 400", w.Code, w.Body.String())
		}
		if _, ok := f.mgr.GetGroup("staging-all"); !ok {
			t.Error("group deleted")
		}
	})
}

// #4839: a member added or removed does not move the hash — an edit or a
// delete based on the version read before still applies.
func TestGroupBaseHash_MemberChangesDoNotMoveIt(t *testing.T) {
	t.Parallel()
	f := newGroupHashFixture(t)
	base := f.getGroupHash(t, "production-dba")
	member := func(method string) {
		t.Helper()
		req := setRequestIdentity(newRequestWithChiParams(method, "/api/v1/groups/production-dba/members/"+hashMemberA,
			map[string]string{"id": "production-dba", "tenant": hashMemberA}), "test@example.com")
		h := PutGroupMember(f.deps)
		if method == http.MethodDelete {
			h = DeleteGroupMember(f.deps)
		}
		if w := executeWithRBAC(t, h, req); w.Code != http.StatusOK {
			t.Fatalf("%s member: status %d body %s", method, w.Code, w.Body.String())
		}
	}
	member(http.MethodPut)
	if now := f.getGroupHash(t, "production-dba"); now != base {
		t.Fatalf("hash after adding a member = %q, want %q unchanged", now, base)
	}
	if w := f.write(t, http.MethodPut, "production-dba", groupHashUpdateBody, base); w.Code != http.StatusOK {
		t.Fatalf("edit on the hash read before the add: status %d body %s, want 200", w.Code, w.Body.String())
	}
	if g, _ := f.mgr.GetGroup("production-dba"); !slices.Contains(g.Members, hashMemberA) {
		t.Errorf("members = %v: the edit dropped the member added before it", g.Members)
	}
}

// #4839: the hash covers no member, so every caller who sees the group is
// shown it — also one who cannot read every member (#4828 withheld it from
// them while it covered members).
func TestGetGroup_SourceHashShownWhenMembersHidden(t *testing.T) {
	t.Parallel()
	const groupsYAML = `groups:
  mixed-org:
    label: Mixed Org
    members:
      - ` + orgReadTenantIn + `
      - ` + orgReadTenantOut + `
`
	configDir := testutil.ConfigDir(t, nil)
	setupGroupsFile(t, configDir, groupsYAML)
	groupMgr := groups.NewManager(testutil.DirStore(configDir))
	mgr, torg, _ := newOrgReadManager(t, orgReadRBACYAML)
	d := &Deps{State: mustDirState(configDir), Groups: groupMgr, RBAC: mgr, TenantOrg: torg}

	req := orgReadIdentity(testutil.ChiRequest("GET", "/api/v1/groups/mixed-org", "id", "mixed-org", nil), orgReadMemberOrg)
	w := httptest.NewRecorder()
	wrapWithRBACMiddleware(GetGroup(d), mgr, rbac.PermRead, nil).ServeHTTP(w, req)
	if w.Code != http.StatusOK {
		t.Fatalf("GET: status %d body %s", w.Code, w.Body.String())
	}
	var resp GroupResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatal(err)
	}
	if want := groupSourceHash(groups.Group{Label: "Mixed Org"}); resp.SourceHash != want {
		t.Errorf("source_hash %q, want %q (label, description, filters only)", resp.SourceHash, want)
	}
	if len(resp.Members) != 1 || resp.Members[0] != orgReadTenantIn {
		t.Errorf("members %v, want only %s", resp.Members, orgReadTenantIn)
	}
	if strings.Contains(w.Body.String(), "source_hash_withheld") {
		t.Errorf("body %s still carries source_hash_withheld", w.Body.String())
	}
}

// The hash is over the group's label, description and filters, with "no
// filters" spelled one way: what YAML stores ({} filters) and what a request
// sends (no filters) hash alike. Members are not in it (#4839).
func TestGroupSourceHash_Canonical(t *testing.T) {
	t.Parallel()
	a := groups.Group{Label: "L", Members: []string{"t-1"}}
	b := groups.Group{Label: "L", Members: []string{"t-1"}, Filters: map[string]string{}}
	if groupSourceHash(a) != groupSourceHash(b) {
		t.Error("absent and empty filters hash differently")
	}
	for name, other := range map[string]groups.Group{
		"no members":    {Label: "L"},
		"more members":  {Label: "L", Members: []string{"t-1", "t-2"}},
		"members order": {Label: "L", Members: []string{"t-2", "t-1"}},
	} {
		if groupSourceHash(a) != groupSourceHash(other) {
			t.Errorf("%s: the hash moved, but members are not in it", name)
		}
	}
	for name, other := range map[string]groups.Group{
		"label":       {Label: "M", Members: []string{"t-1"}},
		"description": {Label: "L", Description: "d", Members: []string{"t-1"}},
		"filters":     {Label: "L", Members: []string{"t-1"}, Filters: map[string]string{"environment": "production"}},
	} {
		if groupSourceHash(a) == groupSourceHash(other) {
			t.Errorf("a change of %s does not change the hash", name)
		}
	}
}
