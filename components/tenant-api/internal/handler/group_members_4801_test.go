package handler

import (
	"encoding/json"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/rbac"
)

// #4801: PUT reads members as the set of tenants it is — each a tenant id a
// write may name, none listed twice — and a refused PUT stores nothing.
func TestPutGroup_MembersAreWritableTenantIDsListedOnce(t *testing.T) {
	t.Parallel()
	for _, c := range []struct {
		name    string
		members string
		field   string // the violation's field
		reason  string // in its reason
	}{
		{"a path", `["../x"]`, "members[0]", "must not contain"},
		{"a reserved control file", `["_defaults"]`, "members[0]", "reserved control file"},
		{"the reserved batch id", `["batch"]`, "members[0]", "is reserved"},
		{"outside the tenant-id rule", `["Tenant A"]`, "members[0]", "is not valid"},
		{"listed twice", `["` + orgEnfTenantIn + `","` + orgEnfTenantIn + `"]`, "members[1]", `is already members[0]`},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			f := newOrgEnfFixture(t, orgEnfGroupMemberFiles("groups: {}\n"))
			d := f.deps()
			w := visCall(t, f, d, PutGroup(d).ServeHTTP, rbac.PermWrite, "PUT", "g-new", `{"label":"x","members":`+c.members+`}`)
			if w.Code != http.StatusBadRequest {
				t.Fatalf("status = %d %s, want 400", w.Code, w.Body.String())
			}
			var resp ErrorResponse
			if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
				t.Fatal(err)
			}
			if len(resp.Violations) != 1 || resp.Violations[0].Field != c.field || !strings.Contains(resp.Violations[0].Reason, c.reason) {
				t.Errorf("violations = %+v, want one on %s naming %q", resp.Violations, c.field, c.reason)
			}
			stored, err := os.ReadFile(filepath.Join(f.configDir, "_groups.yaml"))
			if err != nil {
				t.Fatal(err)
			}
			if strings.Contains(string(stored), "g-new") {
				t.Errorf("a refused PUT stored the group: %s", stored)
			}
		})
	}
	// One answer names every refused field: a label refusal does not hide
	// the members' (a caller would otherwise learn of them one PUT later).
	t.Run("with another field's refusal", func(t *testing.T) {
		t.Parallel()
		f := newOrgEnfFixture(t, orgEnfGroupMemberFiles("groups: {}\n"))
		d := f.deps()
		w := visCall(t, f, d, PutGroup(d).ServeHTTP, rbac.PermWrite, "PUT", "g-new", `{"members":["../x"]}`)
		var resp ErrorResponse
		if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
			t.Fatal(err)
		}
		fields := map[string]bool{}
		for _, v := range resp.Violations {
			fields[v.Field] = true
		}
		if w.Code != http.StatusBadRequest || !fields["label"] || !fields["members[0]"] {
			t.Errorf("status %d, violations %+v; want 400 naming label and members[0]", w.Code, resp.Violations)
		}
	})
	// An empty member does not hide the others' refusals either (#4811
	// review): one answer names members[0] and the repeat at members[2].
	t.Run("an empty member beside a repeat", func(t *testing.T) {
		t.Parallel()
		f := newOrgEnfFixture(t, orgEnfGroupMemberFiles("groups: {}\n"))
		d := f.deps()
		w := visCall(t, f, d, PutGroup(d).ServeHTTP, rbac.PermWrite, "PUT", "g-new",
			`{"label":"x","members":["","`+orgEnfTenantIn+`","`+orgEnfTenantIn+`"]}`)
		var resp ErrorResponse
		if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
			t.Fatal(err)
		}
		got := map[string]string{}
		for _, v := range resp.Violations {
			got[v.Field] = v.Reason
		}
		if w.Code != http.StatusBadRequest || len(resp.Violations) != 2 ||
			!strings.Contains(got["members[0]"], "must not be empty") ||
			!strings.Contains(got["members[2]"], "is already members[1]") {
			t.Errorf("status %d, violations %+v; want 400 naming an empty members[0] and the repeat at members[2]", w.Code, resp.Violations)
		}
	})
	t.Run("a set of writable ids", func(t *testing.T) {
		t.Parallel()
		f := newOrgEnfFixture(t, orgEnfGroupMemberFiles("groups: {}\n"))
		d := f.deps()
		if w := visCall(t, f, d, PutGroup(d).ServeHTTP, rbac.PermWrite, "PUT", "g-new", `{"label":"x","members":["`+orgEnfTenantIn+`"]}`); w.Code != http.StatusOK {
			t.Errorf("status = %d %s, want 200", w.Code, w.Body.String())
		}
	})
}

// #4801: a group stored before PUT refused a repeat — or edited outside the
// API — still gets one op per tenant from its batch.
func TestGroupBatch_StoredRepeatIsOneOp(t *testing.T) {
	t.Parallel()
	f := newOrgEnfFixture(t, orgEnfGroupMemberFiles("groups:\n  g-twice:\n    label: Twice\n    members: ["+
		orgEnfTenantIn+", "+orgEnfTenantIn+"]\n"))
	d := f.deps()
	w := visCall(t, f, d, GroupBatch(d).ServeHTTP, rbac.PermRead, "POST+batch", "g-twice", `{"patch":{"_silent_mode":"warning"}}`)
	if w.Code != http.StatusOK {
		t.Fatalf("status = %d %s, want 200", w.Code, w.Body.String())
	}
	var resp GroupBatchResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatal(err)
	}
	if len(resp.Results) != 1 || resp.Results[0].TenantID != orgEnfTenantIn {
		t.Errorf("results = %+v, want one op on %s", resp.Results, orgEnfTenantIn)
	}
	if n := f.writes.Load(); n != 1 {
		t.Errorf("writer commits = %d, want 1", n)
	}
}
