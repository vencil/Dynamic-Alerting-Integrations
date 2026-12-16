package handler

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"slices"
	"strings"

	cfg "github.com/vencil/threshold-exporter/pkg/config"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/errkind"
	"github.com/vencil/tenant-api/internal/groups"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/statestore"
	"github.com/vencil/tenant-api/internal/tenantorg"
	"gopkg.in/yaml.v3"
)

// GroupResponse is the response body for a single group.
type GroupResponse struct {
	ID          string            `json:"id"`
	Label       string            `json:"label"`
	Description string            `json:"description,omitempty"`
	Filters     map[string]string `json:"filters,omitempty"`
	Members     []string          `json:"members"`
	// SourceHash is the group's base hash for optimistic concurrency
	// (#4828): send it back as the X-DA-Base-Hash header of PUT or DELETE
	// /api/v1/groups/{id}, which answer 409 CONFLICT when the group has
	// changed since. It covers label, description and filters only — not
	// members (#4839: members change one at a time through
	// /groups/{id}/members/{tenant}) — so it says nothing about members the
	// caller cannot read, and every caller who sees the group is shown it.
	SourceHash string `json:"source_hash"`
}

// groupResponse is the GET / LIST answer for one group as stored, with its
// base hash (#4828) — also the answer of the member routes (#4839).
func groupResponse(d *Deps, p *rbac.VerifiedPrincipal, id string, g groups.Group) GroupResponse {
	return GroupResponse{
		ID:          id,
		Label:       g.Label,
		Description: g.Description,
		Filters:     g.Filters,
		Members:     filterAccessibleMembers(d.RBAC, d.TenantOrg, p, g.Members),
		SourceHash:  groupSourceHash(g),
	}
}

// groupSourceHash is a group's base hash for X-DA-Base-Hash (#4828): the
// same function and shape as a tenant's source_hash (cfg.ComputeSourceHash,
// 16 lowercase hex characters — what readBaseHash accepts), over the
// group's own content.
//
// ⚠️ Not over file bytes, as a tenant's is. A tenant's file holds that
// tenant alone (API-shaped, #3064), so its bytes are exactly its content;
// the groups record is ONE shared document holding every group, so its bytes
// would make an edit of one group a conflict for every other group — the very
// concurrent edits #2856's in-lock rebuild exists to let through. The hash is
// therefore over a canonical encoding of the parsed group: JSON (struct
// fields in declaration order, map keys sorted), with the spellings YAML and
// a request body give of "no filters" (absent, null or {}) made one.
//
// #4839: members are NOT in it. A PUT of an existing group no longer carries
// them — they change one at a time through /groups/{id}/members/{tenant},
// an idempotent add or remove that cannot lose a concurrent one — so the
// hash guards exactly what a PUT replaces: label, description, filters. A
// hash over members also confirmed a guess of the members the read plane
// hides, which is why #4828 withheld it from a caller who could not read
// every member; without them there is nothing to withhold.
func groupSourceHash(g groups.Group) string {
	filters := g.Filters
	if len(filters) == 0 {
		filters = nil
	}
	b, err := json.Marshal(struct {
		Label       string            `json:"label"`
		Description string            `json:"description"`
		Filters     map[string]string `json:"filters"`
	}{g.Label, g.Description, filters})
	if err != nil {
		// Strings and a string map always encode.
		panic("groupSourceHash: " + err.Error())
	}
	return cfg.ComputeSourceHash(b)
}

// msgGroupPreconditionRefresh is the text of a group write's 409 CONFLICT
// when X-DA-Base-Hash no longer matches (#4828) — the group counterpart of
// msgPreconditionRefresh.
const msgGroupPreconditionRefresh = "the group was updated by someone else; refresh and retry"

// errGroupPrecondition is PutGroup's / DeleteGroup's transform error when
// the stored group no longer hashes to X-DA-Base-Hash (#4828).
var errGroupPrecondition = errors.New("the group changed since the base hash was read")

// writeGroupPreconditionFailed answers a group write whose X-DA-Base-Hash no
// longer matches (#4828) with the envelope a tenant write's precondition
// answers (custom alerts, PUT /tenants/{id}): 409, code CONFLICT, the
// refresh advice, and current_source_hash — "" when the group is gone, and
// then left out.
func writeGroupPreconditionFailed(w http.ResponseWriter, r *http.Request, current string) {
	spec := kindSpecOf(errkind.PreconditionFailed)
	extra := map[string]any{}
	if current != "" {
		extra["current_source_hash"] = current
	}
	writeKindAnswer(w, r, spec, spec.RetryAfterS, ErrorResponse{Error: msgGroupPreconditionRefresh, Extra: extra})
}

// groupPrecondition judges X-DA-Base-Hash against the group as stored, in
// the transform (#4828). baseHash "" asks for no gate. A group that is not
// there hashes to nothing, so any hash is a mismatch — as a tenant write's
// base hash is for a tenant with no file (gitops afterResolveStep). On a
// mismatch *shown is the current hash ("" when the group is not there). It
// runs after the visibility check, so the caller is one GET shows the hash
// to.
func groupPrecondition(baseHash string, stored groups.Group, present bool, shown *string) error {
	if baseHash == "" {
		return nil
	}
	var current string
	if present {
		current = groupSourceHash(stored)
	}
	if current == baseHash {
		return nil
	}
	*shown = current
	return errGroupPrecondition
}

// ListGroups handles GET /api/v1/groups
//
// v2.5.0 Phase C: Permission-filtered — only returns groups where the user
// has access to at least one member tenant (based on RBAC tenant patterns).
//
// @Summary     List all custom groups
// @Description Returns tenant groups visible to the authenticated user, filtered by RBAC.
// @Tags        groups
// @Produce     json
// @Success     200 {array}  GroupResponse
// @Router      /api/v1/groups [get]
func ListGroups(d *Deps) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		p := rbac.RequestPrincipal(r)

		list := d.Groups.ListGroups()
		resp := make([]GroupResponse, 0, len(list))
		for _, g := range list {
			// v2.5.0: Skip groups where user has no accessible members
			if !groupVisible(d, p, g.Members) {
				continue
			}
			resp = append(resp, groupResponse(d, p, g.ID, g.Group))
		}
		writeJSON(w, http.StatusOK, resp)
	}
}

// hasAccessibleMember returns true if the user can access at least one member.
// Org-aware read (ADR-027 §7): each member tenant is checked through
// OrgAllowedRead, so a group with only other-org members is hidden from an
// org-scoped caller (records on axis="org"). tenantOrg
// may be nil (nil-receiver-safe → unlabeled).
func hasAccessibleMember(rbacMgr *rbac.Manager, tenantOrg *tenantorg.Manager, p *rbac.VerifiedPrincipal, members []string) bool {
	for _, m := range members {
		if OrgAllowedRead(rbacMgr, tenantOrg, p, m, rbac.PermRead) {
			return true
		}
	}
	return false
}

// groupVisible is the ONE predicate deciding whether a group exists for this
// caller. GET, LIST, DELETE and the batch endpoint all answer an invisible
// group exactly as they answer a missing one (#1530 / #1531): an endpoint that
// tells the two apart — a 403 here, a 400 there — confirms a group the read
// plane says is not there, and the denial can name the members the read plane
// hid.
//
// A group with NO members (#3123) is visible only to a platform admin
// restricted on no axis (rbac.PlatformAdminUnrestricted — NOT
// PlatformAdminNonOrgScoped, which ignores environments / domains). It has no
// member to authorize against, so it used to be visible to — and overwritable
// and deletable by — every caller; a PUT can no longer create one (members:
// min=1), and the admin is who can still see and remove one left from before.
func groupVisible(d *Deps, p *rbac.VerifiedPrincipal, members []string) bool {
	if len(members) == 0 {
		return d.RBAC.PlatformAdminUnrestricted(p)
	}
	return hasAccessibleMember(d.RBAC, d.TenantOrg, p, members)
}

// writeGroupNotFound is the one 404 body for a missing OR invisible group, so
// the two stay byte-identical.
func writeGroupNotFound(w http.ResponseWriter, r *http.Request, groupID string) {
	WriteJSONError(w, r, http.StatusNotFound, "group not found: "+groupID)
}

// msgGroupIDUnavailable is the text of writeGroupIDUnavailable's 409.
const msgGroupIDUnavailable = "group id is not available; choose another id"

// writeGroupIDUnavailable answers a PUT /groups/{id} whose id is held by a
// group the caller cannot see (groupVisible false) — the same body whatever
// that group's members are, naming none of them (#3123).
//
// ⚠️ Accepted disclosure: the answer differs from a free id's (which a PUT
// creates), so a writer learns ONE bit — "this id is taken". Group ids are one
// namespace shared by every caller, so a create on a taken id cannot succeed
// silently; Kubernetes object names and S3 bucket names make the same trade.
// What it no longer tells is anything about the group: its members, whether
// the caller could see some of them, or that it is empty.
func writeGroupIDUnavailable(w http.ResponseWriter, r *http.Request) {
	WriteJSONErrorWithCode(w, r, http.StatusConflict, errcode.GroupIDUnavailable, msgGroupIDUnavailable)
}

// errGroupIDUnavailable is PutGroup's transform error for writeGroupIDUnavailable.
var errGroupIDUnavailable = errors.New("group id is held by a group the caller cannot see")

// filterAccessibleMembers returns only the members the user has read
// access to. Members are tenant IDs themselves (so the identity
// extractor `tenantIDFromString` is just `s -> s`).
func filterAccessibleMembers(rbacMgr *rbac.Manager, tenantOrg *tenantorg.Manager, p *rbac.VerifiedPrincipal, members []string) []string {
	return filterByRBAC(rbacMgr, tenantOrg, p, members, tenantIDFromString, rbac.PermRead)
}

// tenantIDFromString is the identity extractor used when filtering a
// slice whose elements are themselves tenant IDs.
func tenantIDFromString(s string) string { return s }

// GetGroup handles GET /api/v1/groups/{id}
//
// @Summary     Get a single group
// @Description Returns a tenant group by ID, with only the members the caller can read. source_hash is the base
// @Description hash to send as X-DA-Base-Hash on PUT or DELETE (#4828); it covers label, description and filters, not
// @Description members (#4839).
// @Tags        groups
// @Produce     json
// @Param       id   path     string true "Group ID"
// @Success     200  {object} GroupResponse
// @Failure     400  {object} ErrorResponse
// @Failure     404  {object} ErrorResponse
// @Router      /api/v1/groups/{id} [get]
func GetGroup(d *Deps) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		groupID := PathID(r)

		g, ok := d.Groups.GetGroup(groupID)
		if !ok {
			writeGroupNotFound(w, r, groupID)
			return
		}

		// LD-6 P4c follow-up (#962): mirror ListGroups' RBAC member
		// filtering. Without it, GetGroup returned the FULL member tenant-id
		// list to any reader who cleared the route gate — the
		// read-by-id twin of the group-member enumeration oracle P4c closed for
		// the list view. Hide the group entirely (an identical 404 to a missing
		// group, so existence leaks nothing) when the caller can read none of
		// its members, mirroring ListGroups' skip; otherwise return only the
		// members they can read. Where org-scope rules label member tenants,
		// this filters them on the org axis exactly as ListGroups already
		// does — cross-org and unlabeled members drop.
		p := rbac.RequestPrincipal(r)
		if !groupVisible(d, p, g.Members) {
			writeGroupNotFound(w, r, groupID)
			return
		}

		writeJSON(w, http.StatusOK, groupResponse(d, p, groupID, g))
	}
}

// PutGroupRequest is the body for PUT /api/v1/groups/{id}.
//
// `Filters` per-key length checks live in
// `body_validator.go::validateFilterMap` (struct-tag `dive` could
// cover values but the per-pair field-path reporting needs custom
// rendering for the JSON `field` response value).
type PutGroupRequest struct {
	// ID is optional (absent or null: not checked); a string must equal the
	// id in the URL (else 400) (#4714).
	ID          *string           `json:"id,omitempty" extensions:"x-nullable"`
	Label       string            `json:"label" validate:"required,min=1,max=256"`
	Description string            `json:"description" validate:"max=4096"`
	Filters     map[string]string `json:"filters,omitempty" validate:"max=20"`
	// Members are the initial members of a group this PUT CREATES: required
	// then, at least one (#3123: an empty group has nothing to authorize a
	// reader or writer against). On a group that already exists they are
	// refused (400, #4839): members change one at a time through PUT and
	// DELETE /api/v1/groups/{id}/members/{tenant}.
	Members []string `json:"members,omitempty" validate:"max=1000,dive,max=256"`
	// SourceHash is accepted and IGNORED (#4714). The base hash a write is
	// gated on is the X-DA-Base-Hash header only (#4828), as on every other
	// write that takes one.
	SourceHash string `json:"source_hash,omitempty"`
}

// PutGroupResponse is the success body of PUT /api/v1/groups/{id}.
type PutGroupResponse struct {
	Status  string `json:"status"`
	GroupID string `json:"group_id"`
	// SourceHash is the group's base hash after the write (#4828): the
	// X-DA-Base-Hash for the next edit, as a GET would now show it.
	SourceHash string `json:"source_hash"`
}

// memberViolations reads members as the set of tenants it is (#4801): each
// one a tenant id a write may name — confd.ValidateWritableTenantID, the rule group
// batch holds each member to when it runs — and none listed twice. Before,
// "../x", "_defaults" or a tenant listed twice were stored, and only the
// batch over the group refused them, one op at a time.
func memberViolations(members []string) []Violation {
	var out []Violation
	first := make(map[string]int, len(members))
	for i, m := range members {
		field := fmt.Sprintf("members[%d]", i)
		if err := confd.ValidateWritableTenantID(m); err != nil {
			out = append(out, Violation{Field: field, Reason: err.Error()})
			continue
		}
		if j, dup := first[m]; dup {
			out = append(out, Violation{Field: field, Reason: fmt.Sprintf("tenant %q is already members[%d]; a group lists each tenant once", m, j)})
			continue
		}
		first[m] = i
	}
	return out
}

// violationOn reports whether any violation is on field or inside it.
func violationOn(violations []Violation, field string) bool {
	for _, v := range violations {
		if v.Field == field || strings.HasPrefix(v.Field, field+"[") || strings.HasPrefix(v.Field, field+".") {
			return true
		}
	}
	return false
}

// msgGroupMembersOnUpdate is the violation reason of a PUT that carries
// members for a group that exists (#4839).
const msgGroupMembersOnUpdate = "the group exists: members are not replaced by PUT /api/v1/groups/{id}; " +
	"add or remove each one with PUT or DELETE /api/v1/groups/{id}/members/{tenant}"

// msgGroupMembersOnCreate is the violation reason of a PUT that creates a
// group without members (#3123, #4839).
const msgGroupMembersOnCreate = "a new group needs at least one member; an empty group is removed with DELETE"

// errGroupMembersOnUpdate / errGroupMembersOnCreate are putGroup's transform
// errors for the two violations above: whether the group exists is known
// only on the stored copy, inside the read-modify-write.
var (
	errGroupMembersOnUpdate = errors.New("PUT carries members for an existing group")
	errGroupMembersOnCreate = errors.New("PUT creates a group without members")
)

// msgGroupEditForbidden is the 403 of a PUT that edits a group none of whose
// members the caller may write (#4839).
const msgGroupEditForbidden = "insufficient permission to edit group: it needs write permission on at least one of its member tenants"

// errGroupEditForbidden is putGroup's transform error for msgGroupEditForbidden.
var errGroupEditForbidden = errors.New("caller may write no member of the group")

// PutGroup handles PUT /api/v1/groups/{id}
//
// Creates a group, or edits an existing one's label, description and
// filters. Writes the groups record in the state store.
//
// Create: `members` is required (#3123: at least one), each a writable
// tenant id listed once (#4801), and the caller needs PermWrite on every one
// of them (v2.8.0 B-6 PR-2) — else 403 naming each forbidden id (the ids
// come from the request, so naming them tells the caller nothing new).
//
// Edit (#4839, breaking): `members` is refused (400 INVALID_BODY on
// `members`) — members change one at a time through
// PUT/DELETE /groups/{id}/members/{tenant}, which need write on that one
// member. The edit replaces label, description and filters and keeps the
// stored members; it needs PermWrite on at least one stored member — the
// bar the member routes set for changing the group at all. #1529's "write on
// every stored member" now guards DELETE /groups/{id} alone: a PUT no longer
// removes members, so it no longer does what DELETE refuses.
//
// #3123: an id held by a group the caller cannot see (groupVisible) is a 409
// GROUP_ID_UNAVAILABLE that says nothing about that group
// (writeGroupIDUnavailable — it discloses only that the id is taken), judged
// before anything else about the stored group.
//
// #4828: optimistic concurrency through X-DA-Base-Hash, as PUT
// /tenants/{id} takes it — an option: absent asks for no gate; present, it
// must be the source_hash GET /groups/{id} showed (label, description,
// filters — #4839), else 409 CONFLICT. Judged in the transform, on the
// stored copy, after the visibility and permission checks, so the
// comparison and the write are one read-modify-write.
//
// A create cannot overwrite: a PUT carrying members for an id that exists
// is the 400 above, so two concurrent creates of one id give one 200 and one
// 400 (#4839 — before, the later replaced the earlier).
//
// @Summary     Create a group, or edit its label, description and filters
// @Description Creates the group (members required) or edits an existing one's label, description and filters, keeping
// @Description its members (#4839, breaking: members are refused on an existing group; change them one at a time with
// @Description PUT / DELETE /api/v1/groups/{id}/members/{tenant}).
// @Tags        groups
// @Produce     json
// @Param       id   path     string          true "Group ID"
// @Success     200  {object} PutGroupResponse
// @Failure     400  {object} ErrorResponse "Invalid id or body; or a malformed X-DA-Base-Hash. INVALID_BODY on members: creating a group needs at least one member, each a writable tenant id, none twice; an existing group's PUT carries no members (#4839)"
// @Failure     403  {object} ErrorResponse "Create: the caller may not write a member the request names. Edit: the caller may write none of the group's members"
// @Failure     409  {object} ErrorResponse "Code GROUP_ID_UNAVAILABLE: the id is held by a group the caller cannot see — choose another id; do not retry. The body is the same whatever that group holds; it discloses only that the id is taken. Code CONFLICT with the refresh advice when X-DA-Base-Hash no longer matches the group (#4828): current_source_hash is the group's hash now, left out when the group no longer exists; nothing written — GET the group and retry on it. Otherwise a state write lost a race (CONFLICT; retry)"
// @Failure     413  {object} ErrorResponse
// @Failure     500  {object} ErrorResponse
// @Failure     503  {object} ErrorResponse
// @Failure     507  {object} ErrorResponse
// @Router      /api/v1/groups/{id} [put]
func PutGroup(d *Deps) *BodyRoute {
	return putGroup(d).WithBaseHash(Optional, groupBaseHashDoc+
		" 409 CONFLICT if the group's label, description or filters changed since, or it no longer exists; absent: no check; 400 when malformed or given on two lines")
}

// groupBaseHashDoc opens what X-DA-Base-Hash means on PUT and DELETE
// /groups/{id} (the OpenAPI parameter's description).
const groupBaseHashDoc = "Optimistic concurrency (#4828): the source_hash GET /api/v1/groups/{id} returned."

func putGroup(d *Deps) *BodyRoute {
	return JSONBody(d.WriteBodyCap(), func(w http.ResponseWriter, r *http.Request, req *PutGroupRequest) {
		groupID := PathID(r)

		email := rbac.RequestEmail(r)
		p := rbac.RequestPrincipal(r)

		if !bodyIDMatchesURL(w, r, req.ID, groupID) {
			return
		}
		// #4828: the precondition, its shape judged by the route (#4821).
		baseHash, _ := RequestBaseHash(r)

		// v2.8.0 issue #134 — body-content range validation. Struct-tag
		// rules cover Label / Description / Members; per-pair Filters
		// length checks need the imperative path because validator's
		// `dive` doesn't render the offending key in the field path.
		violations := ValidateStructTags(req)
		violations = append(violations, validateFilterMap(req.Filters, "filters")...)
		if !violationOn(violations, "members") {
			// Unless the tags refused members — too many, or one over the
			// length cap, which this must not echo — in the same answer as
			// any other field's refusal. An empty member is not a tag
			// refusal: confd.ValidateWritableTenantID names it here, beside the
			// other members' violations (#4811 review).
			violations = append(violations, memberViolations(req.Members)...)
		}
		if len(violations) > 0 {
			WriteValidationErrors(w, r, violations)
			return
		}

		// #4839: whether the body may carry members depends on whether the
		// group exists, which only the stored copy answers. "Carries" is the
		// key being sent: absent is nil; [] is carried (and, on a create,
		// too few).
		carriesMembers := req.Members != nil

		// Rebuild the whole record from the STORED copy, inside the state
		// store's read-modify-write (#2856). The groups record is a single
		// shared object, so this write necessarily rewrites every OTHER group
		// too — computing it from the in-memory snapshot silently reverts
		// anything the snapshot has not seen: an operator's out-of-band edit
		// of the state ConfigMap before the next reload, or a concurrent edit
		// to a different group (or a member added to this one, #4839).
		// Reading the base inside the store's compare-and-swap removes both —
		// the same fix WriteMerged made for the tenant batch path (#1097).
		var written groups.Group
		var currentHash string
		var forbiddenInRequest []string
		if err := d.mutateState(r.Context(), statestore.KeyGroups, "groups", email,
			func(current []byte) ([]byte, error) {
				gcfg, perr := parseGroupsFile(current)
				if perr != nil {
					return nil, perr
				}
				stored, present := gcfg.Groups[groupID]
				if present {
					// #3123: a group the caller cannot see is answered before
					// anything else about it, so nothing about it leaks.
					if !groupVisible(d, p, stored.Members) {
						return nil, errGroupIDUnavailable
					}
					if carriesMembers {
						return nil, errGroupMembersOnUpdate
					}
					// #4839: an edit changes no member, so it needs write on
					// one of them, not all (#1529 is DELETE's alone now).
					if !anyMemberWritable(d, p, stored.Members) {
						return nil, errGroupEditForbidden
					}
				}
				// A store may run the transform more than once: only the
				// last run's hash is the answer. Judged before the create's
				// own checks: a hash sent for a group that is gone is the
				// 409 its contract names, not a create short of members.
				currentHash = ""
				if err := groupPrecondition(baseHash, stored, present, &currentHash); err != nil {
					return nil, err
				}
				if !present {
					if len(req.Members) == 0 {
						return nil, errGroupMembersOnCreate
					}
					// v2.8.0 B-6 PR-2: a create needs PermWrite on every
					// member it names — judged once the PUT is known to be a
					// create, so a PUT of an existing group carrying members
					// gets the 400 above whatever they are (#4839 review).
					// List ALL forbidden ids so the operator can fix them in
					// one round-trip; they come from the request, so naming
					// them tells the caller nothing they did not send.
					forbiddenInRequest = tenantsLackingPermission(d.RBAC, d.TenantOrg, p, req.Members, rbac.PermWrite, WriteScopeMeta(d))
					if len(forbiddenInRequest) > 0 {
						return nil, errGroupMemberForbidden
					}
				}
				written = groups.Group{
					Label:       req.Label,
					Description: req.Description,
					Filters:     req.Filters,
					Members:     req.Members,
				}
				if present {
					written.Members = stored.Members
				}
				gcfg.Groups[groupID] = written
				return groups.MarshalConfig(gcfg)
			}); err != nil {
			switch {
			case errors.Is(err, errGroupIDUnavailable):
				writeGroupIDUnavailable(w, r)
			case errors.Is(err, errGroupPrecondition):
				writeGroupPreconditionFailed(w, r, currentHash)
			case errors.Is(err, errGroupMembersOnUpdate):
				WriteValidationErrors(w, r, []Violation{{Field: "members", Reason: msgGroupMembersOnUpdate}})
			case errors.Is(err, errGroupMembersOnCreate):
				WriteValidationErrors(w, r, []Violation{{Field: "members", Reason: msgGroupMembersOnCreate}})
			case errors.Is(err, errGroupEditForbidden):
				WriteJSONError(w, r, http.StatusForbidden, msgGroupEditForbidden)
			case errors.Is(err, errGroupMemberForbidden):
				writeGroupMemberForbidden(w, r, d, p, "write", forbiddenInRequest, nil)
			default:
				writeConfigFileError(w, r, err)
			}
			return
		}

		writeJSON(w, http.StatusOK, PutGroupResponse{
			Status:     "ok",
			GroupID:    groupID,
			SourceHash: groupSourceHash(written),
		})
	})
}

// anyMemberWritable reports whether the caller may write at least one of
// members (#4839: the bar for editing a group's label, description and
// filters). An empty legacy group — visible only to an unrestricted platform
// admin (groupVisible) — has no member to judge; that admin may write it.
func anyMemberWritable(d *Deps, p *rbac.VerifiedPrincipal, members []string) bool {
	// An empty id (state written outside the API) is no member to judge:
	// tenantsLackingPermission skips "", so it would read as writable.
	real := make([]string, 0, len(members))
	for _, m := range members {
		if m != "" {
			real = append(real, m)
		}
	}
	if len(real) == 0 {
		return d.RBAC.PlatformAdminUnrestricted(p)
	}
	for _, m := range real {
		if len(tenantsLackingPermission(d.RBAC, d.TenantOrg, p, []string{m}, rbac.PermWrite, WriteScopeMeta(d))) == 0 {
			return true
		}
	}
	return false
}

// DeleteGroup handles DELETE /api/v1/groups/{id}
//
// Removes a group from _groups.yaml.
//
// #4828: X-DA-Base-Hash as PutGroup takes it — absent, no check; present,
// the group as stored must still hash to it (judged in the transform, after
// the member checks), else 409 CONFLICT, so a delete confirmed on one
// version of the group does not remove a version the caller never saw. A
// group already gone from the file stays the no-op success it is without
// the header: the end state the request asked for is reached. ⚠️ Since
// #4839 the hash covers label, description and filters only: a member added
// or removed since the caller read the group does not stop the delete.
//
// #1529: the caller needs PermWrite on EVERY stored member — since #4839 the
// one operation that still asks for that, because it is the one that
// removes every member at once.
//
// @Summary     Delete a group
// @Tags        groups
// @Produce     json
// @Param       id path string true "Group ID"
// @Success     200 {object} map[string]string
// @Failure     400 {object} ErrorResponse
// @Failure     403 {object} ErrorResponse
// @Failure     404 {object} ErrorResponse
// @Failure     409 {object} ErrorResponse "Code CONFLICT with the refresh advice when X-DA-Base-Hash no longer matches the group (#4828; current_source_hash is its hash now; nothing deleted). Otherwise a state write lost a race (CONFLICT; retry)"
// @Failure     500 {object} ErrorResponse
// @Failure     503 {object} ErrorResponse
// @Failure     507 {object} ErrorResponse
// @Router      /api/v1/groups/{id} [delete]
func DeleteGroup(d *Deps) *BodyRoute {
	return NoBody(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		groupID := PathID(r)

		email := rbac.RequestEmail(r)
		p := rbac.RequestPrincipal(r)

		// #4828: the precondition, its shape judged by the route (#4821).
		baseHash, _ := RequestBaseHash(r)

		snapshot := d.Groups.Get()
		existing, ok := snapshot.Groups[groupID]
		if !ok || !groupVisible(d, p, existing.Members) {
			writeGroupNotFound(w, r, groupID)
			return
		}

		// v2.8.0 B-6 PR-2: tenant-scoped authz. Caller must have
		// PermWrite on every member of the to-be-deleted group.
		// Without this, a malicious operator could destroy a
		// group whose members they don't own — a denial-of-
		// service surface against teams who depend on dashboards
		// keyed off that group.
		//
		// This one runs on the snapshot. It exists to turn away an
		// obviously-forbidden caller before they consume a write admission
		// slot, and the identical call inside the transform below is what
		// makes ALLOWING correct — a snapshot that has gone stale can no
		// longer let a forbidden delete through.
		//
		// ⚠️ It is NOT merely an optimisation: on the DENY side it is final,
		// because this branch returns and the in-lock check never runs. A
		// snapshot that is stale in the other direction (the file has since
		// lost the member the caller cannot write — an admin edited the state
		// record directly) therefore 403s a caller who is in fact entitled to
		// delete, until the next Reload or WatchLoop tick refreshes the snapshot. Closing the fail-closed half means dropping this
		// pre-check entirely and paying an admission slot per forbidden call;
		// that trade is deliberately not made here — it is recorded so the
		// next reader does not mistake the current shape for full coverage.
		if forbidden := tenantsLackingPermission(d.RBAC, d.TenantOrg, p, existing.Members, rbac.PermWrite, WriteScopeMeta(d)); len(forbidden) > 0 {
			writeGroupMemberForbidden(w, r, d, p, "delete", nil, forbidden)
			return
		}

		// Same in-lock rebuild as PutGroup — see the comment there for why the
		// stored copy, not the snapshot, has to be the base. A target that is
		// already absent from the file returns nil (no-op success): the 404
		// above answered "does it exist" from the snapshot, and re-answering it
		// here would turn a concurrent delete of the same group into an error
		// for the caller who lost the race, on a request whose desired end
		// state was reached anyway.
		//
		// The member gate is re-evaluated HERE, against the group as stored,
		// because this is a DELETE: the object being destroyed is the
		// stored one, not one the request supplies. Checking the snapshot alone
		// would authorize against a member list that no longer describes what
		// gets removed — and the snapshot stays wrong until the next Reload or
		// WatchLoop tick. Under org-scoped RBAC (ADR-027) that gap is a real
		// authorization bypass: the route gate only proves write on SOME tenant
		// (#2520), while OrgAllowed can still deny individual member tenants.
		var forbiddenOnDisk []string
		var currentHash string
		if err := d.mutateState(r.Context(), statestore.KeyGroups, "groups", email,
			func(current []byte) ([]byte, error) {
				gcfg, perr := parseGroupsFile(current)
				if perr != nil {
					return nil, perr
				}
				stored, present := gcfg.Groups[groupID]
				if !present {
					return nil, nil
				}
				// The snapshot said visible; the file may since have changed
				// members. Re-judged here so the answer matches what a GET
				// would now say about the group being destroyed.
				if !groupVisible(d, p, stored.Members) {
					return nil, errGroupNotVisible
				}
				if f := tenantsLackingPermission(d.RBAC, d.TenantOrg, p, stored.Members, rbac.PermWrite, WriteScopeMeta(d)); len(f) > 0 {
					forbiddenOnDisk = f
					return nil, errGroupMemberForbidden
				}
				// #4828: the group destroyed is the group the caller read.
				currentHash = ""
				if err := groupPrecondition(baseHash, stored, true, &currentHash); err != nil {
					return nil, err
				}
				delete(gcfg.Groups, groupID)
				return groups.MarshalConfig(gcfg)
			}); err != nil {
			if errors.Is(err, errGroupNotVisible) {
				writeGroupNotFound(w, r, groupID)
				return
			}
			if errors.Is(err, errGroupPrecondition) {
				writeGroupPreconditionFailed(w, r, currentHash)
				return
			}
			if errors.Is(err, errGroupMemberForbidden) {
				writeGroupMemberForbidden(w, r, d, p, "delete", nil, forbiddenOnDisk)
				return
			}
			writeConfigFileError(w, r, err)
			return
		}

		writeJSON(w, http.StatusOK, map[string]string{
			"status":   "ok",
			"group_id": groupID,
		})
	})).WithBaseHash(Optional, groupBaseHashDoc+
		" 409 CONFLICT if the group changed since; absent: no check; 400 when malformed or given on two lines")
}

// msgGroupLastMember is the 409 GROUP_LAST_MEMBER text (#4839).
const msgGroupLastMember = "the tenant is the group's only member and a group keeps at least one; " +
	"delete the group with DELETE /api/v1/groups/{id} instead"

// maxGroupMembers is the most members a group holds: the cap PUT's
// `members` tag sets (PutGroupRequest, max=1000), held by the member route
// too (#4839).
const maxGroupMembers = 1000

var (
	// errGroupLastMember is DeleteGroupMember's transform error for the
	// group's only member (#4839, #3123).
	errGroupLastMember = errors.New("the member is the group's last")
	// errGroupFull is PutGroupMember's transform error for a group already
	// holding maxGroupMembers.
	errGroupFull = errors.New("the group holds the most members it may")
)

// PutGroupMember handles PUT /api/v1/groups/{id}/members/{tenant}
//
// #4839: adds one member. Idempotent: a tenant already a member is the same
// 200 with nothing written. The caller needs PermWrite on THAT tenant
// (checked first, from the request alone: the 403 names the tenant the
// caller sent and says nothing about the group) and must see the group
// (groupVisible) — a group that is not there or that they cannot see is
// GET's 404, byte for byte. No X-DA-Base-Hash: an add cannot lose a
// concurrent change, it is applied to the group as stored, inside the state
// store's read-modify-write.
//
// @Summary     Add a member to a group
// @Description Adds the tenant to the group (#4839); a tenant already a member is the same 200 with nothing written.
// @Description Needs write permission on that tenant, and a group the caller can see. Answers the group as GET does.
// @Tags        groups
// @Produce     json
// @Param       id     path     string true "Group ID"
// @Param       tenant path     string true "Member tenant ID"
// @Success     200    {object} GroupResponse
// @Failure     400    {object} ErrorResponse "Invalid group or tenant id; or the group already holds 1000 members"
// @Failure     403    {object} ErrorResponse "The caller may not write the tenant"
// @Failure     404    {object} ErrorResponse "No such group, or one the caller cannot see"
// @Failure     409    {object} ErrorResponse "A state write lost a race (CONFLICT; retry)"
// @Failure     500    {object} ErrorResponse
// @Failure     503    {object} ErrorResponse
// @Failure     507    {object} ErrorResponse
// @Router      /api/v1/groups/{id}/members/{tenant} [put]
func PutGroupMember(d *Deps) http.HandlerFunc {
	return groupMemberWrite(d, "add a member to", func(stored groups.Group, tenant string) (groups.Group, bool, error) {
		if slices.Contains(stored.Members, tenant) {
			return stored, false, nil
		}
		if len(stored.Members) >= maxGroupMembers {
			return stored, false, errGroupFull
		}
		next := stored
		next.Members = append(append([]string(nil), stored.Members...), tenant)
		return next, true, nil
	})
}

// DeleteGroupMember handles DELETE /api/v1/groups/{id}/members/{tenant}
//
// #4839: removes one member. Idempotent: a tenant that is not a member is
// the same 200 with nothing written. Permission and the 404 as
// PutGroupMember. The group's only member is a 409 GROUP_LAST_MEMBER and
// nothing is written (#3123: no empty group) — delete the group instead.
// The route takes {tenant} by the read rule, not the write rule PUT holds a
// new member to (#4866): a stored member may be an existing tenant the write
// rule refuses (ADR-035), and it must stay removable.
//
// @Summary     Remove a member from a group
// @Description Removes the tenant from the group (#4839); a tenant that is not a member is the same 200 with nothing
// @Description written. Needs write permission on that tenant, and a group the caller can see. The group's only member
// @Description is refused with 409 GROUP_LAST_MEMBER: delete the group with DELETE /api/v1/groups/{id} instead.
// @Description The tenant id is checked as a read checks it, not as adding a member does: a stored member whose id
// @Description predates the tenant-id grammar (or is the reserved batch) can be removed, though it cannot be added.
// @Tags        groups
// @Produce     json
// @Param       id     path     string true "Group ID"
// @Param       tenant path     string true "Member tenant ID"
// @Success     200    {object} GroupResponse
// @Failure     400    {object} ErrorResponse "Invalid group or tenant id"
// @Failure     403    {object} ErrorResponse "The caller may not write the tenant"
// @Failure     404    {object} ErrorResponse "No such group, or one the caller cannot see"
// @Failure     409    {object} ErrorResponse "Code GROUP_LAST_MEMBER: the tenant is the group's only member — delete the group instead; nothing written. Otherwise a state write lost a race (CONFLICT; retry)"
// @Failure     500    {object} ErrorResponse
// @Failure     503    {object} ErrorResponse
// @Failure     507    {object} ErrorResponse
// @Router      /api/v1/groups/{id}/members/{tenant} [delete]
func DeleteGroupMember(d *Deps) http.HandlerFunc {
	return groupMemberWrite(d, "remove a member from", func(stored groups.Group, tenant string) (groups.Group, bool, error) {
		if !slices.Contains(stored.Members, tenant) {
			return stored, false, nil
		}
		next := stored
		next.Members = make([]string, 0, len(stored.Members))
		for _, m := range stored.Members {
			if m != tenant {
				next.Members = append(next.Members, m)
			}
		}
		// Judged on what would remain, not on the count. A repeat stored
		// before #4801 is already dropped by groups.ParseConfig (#4866);
		// this stays right whether or not it is.
		if len(next.Members) == 0 {
			return stored, false, errGroupLastMember
		}
		return next, true, nil
	})
}

// groupMemberWrite is the one body of the member routes (#4839): the
// caller's write permission on the tenant, then — inside the state store's
// read-modify-write, on the stored copy — the group's visibility and change.
// change returns the group after the request and whether it differs; an
// unchanged group writes nothing (the idempotent 200).
func groupMemberWrite(d *Deps, verb string, change func(stored groups.Group, tenant string) (groups.Group, bool, error)) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		groupID := PathID(r)
		tenant := PathParam(r, "tenant")
		email := rbac.RequestEmail(r)
		p := rbac.RequestPrincipal(r)

		// The tenant comes from the request: naming it tells the caller
		// nothing they did not send, and the answer does not depend on the
		// group.
		if forbidden := tenantsLackingPermission(d.RBAC, d.TenantOrg, p, []string{tenant}, rbac.PermWrite, WriteScopeMeta(d)); len(forbidden) > 0 {
			writeGroupMemberForbidden(w, r, d, p, verb, forbidden, nil)
			return
		}

		var after groups.Group
		if err := d.mutateState(r.Context(), statestore.KeyGroups, "groups", email,
			func(current []byte) ([]byte, error) {
				gcfg, perr := parseGroupsFile(current)
				if perr != nil {
					return nil, perr
				}
				stored, present := gcfg.Groups[groupID]
				if !present || !groupVisible(d, p, stored.Members) {
					return nil, errGroupNotVisible
				}
				next, changed, err := change(stored, tenant)
				if err != nil {
					return nil, err
				}
				after = next
				if !changed {
					return nil, nil
				}
				gcfg.Groups[groupID] = next
				return groups.MarshalConfig(gcfg)
			}); err != nil {
			switch {
			case errors.Is(err, errGroupNotVisible):
				writeGroupNotFound(w, r, groupID)
			case errors.Is(err, errGroupLastMember):
				WriteJSONErrorWithCode(w, r, http.StatusConflict, errcode.GroupLastMember, msgGroupLastMember)
			case errors.Is(err, errGroupFull):
				WriteJSONError(w, r, http.StatusBadRequest, fmt.Sprintf("the group already holds %d members, the most it may", maxGroupMembers))
			default:
				writeConfigFileError(w, r, err)
			}
			return
		}
		writeJSON(w, http.StatusOK, groupResponse(d, p, groupID, after))
	}
}

// parseGroupsFile decodes _groups.yaml bytes as read inside the state store's read-modify-write.
// A missing file (current == nil, the first-ever write) starts from an empty
// config; an existing but unparseable file is an ERROR, never an empty start —
// silently treating a malformed file as "no groups" would let one bad edit wipe
// every group on the next unrelated write.
//
// "Unparseable" has to mean more than "yaml.Unmarshal returned an error".
// yaml.v3 is not strict by default, so a document that is valid YAML but the
// wrong SHAPE — a typo'd top-level key, someone's ConfigMap wrapper, another
// file entirely — decodes cleanly into a zero GroupsConfig. That is
// indistinguishable from "no groups" to the code above, and rebuilding the
// file from it is precisely the one-bad-edit wipe this function exists to
// refuse. So the top-level key has to be probed for PRESENCE, not read for its
// value. An explicit `groups:` with a null or empty value stays legal: the
// shape is recognised and the file is genuinely declaring zero groups.
func parseGroupsFile(current []byte) (*groups.GroupsConfig, error) {
	if len(current) == 0 {
		return &groups.GroupsConfig{Groups: make(map[string]groups.Group)}, nil
	}
	if err := requireTopLevelKey(current, "groups"); err != nil {
		return nil, &configFileParseError{fmt.Errorf("read current _groups.yaml: %w", err)}
	}
	cfg, err := groups.ParseConfig(current)
	if err != nil {
		return nil, &configFileParseError{fmt.Errorf("read current _groups.yaml: %w", err)}
	}
	if cfg.Groups == nil {
		cfg.Groups = make(map[string]groups.Group)
	}
	return cfg, nil
}

// requireTopLevelKey fails unless data is a YAML mapping carrying key at its
// top level. Shared by parseGroupsFile / parseViewsFile: both rebuild a whole
// shared config file from what they read, so both need the shape of what they
// read to be the shape they think it is.
func requireTopLevelKey(data []byte, key string) error {
	var doc map[string]yaml.Node
	if err := yaml.Unmarshal(data, &doc); err != nil {
		return err
	}
	if _, present := doc[key]; !present {
		return fmt.Errorf("no top-level %q key — refusing to rebuild the file from a document "+
			"whose shape is not recognised (a wipe of every existing entry would look identical "+
			"to a legitimate write)", key)
	}
	return nil
}

// errGroupMemberForbidden is returned by the PutGroup / DeleteGroup transforms
// when the group AS STORED has member tenants the caller may not write. The state
// store returns a transform error unchanged, so it arrives here as-is, and is matched with
// errors.Is so the handler can answer 403 instead of the generic 500 a
// transform failure would otherwise produce. The offending ids ride alongside
// in a captured variable rather than in the error, because the transform runs
// inside the store's read-modify-write and the handler renders the response after it returns.
var errGroupMemberForbidden = errors.New("group has member tenants the caller may not write")

// errGroupNotVisible is returned by DeleteGroup's and the member routes'
// transforms when the group as stored is one the caller cannot see
// (groupVisible) — or, on the member routes, is not there; the handler
// answers it with the same 404 as a missing group.
var errGroupNotVisible = errors.New("group is not visible to the caller")

// writeGroupMemberForbidden renders the 403 for both the pre-check and the
// in-lock check, so a caller cannot tell which of the two rejected them.
//
// The ids it names depend on where they came from (#1531). fromRequest are ids
// the caller sent, and are always named: the caller knows them already, and
// naming every one is what authz.go's "fix it in one round-trip" contract asks
// for. fromStored are ids read off the stored group; only those the caller
// can READ are named. The rest would hand out exactly what GET /groups/{id}
// filters away, so they are only acknowledged, without a count: the 403 itself
// already says something was refused, and a count would tell how many members
// the read plane hid.
func writeGroupMemberForbidden(w http.ResponseWriter, r *http.Request, d *Deps, p *rbac.VerifiedPrincipal, verb string, fromRequest, fromStored []string) {
	named := append([]string(nil), fromRequest...)
	hidden := false
	for _, id := range fromStored {
		if OrgAllowedRead(d.RBAC, d.TenantOrg, p, id, rbac.PermRead) {
			named = append(named, id)
		} else {
			hidden = true
		}
	}
	msg := "insufficient permission to " + verb + " group"
	switch {
	case len(named) > 0 && hidden:
		msg += " with forbidden member tenants: " + strings.Join(named, ", ") +
			"; it also has member tenants you cannot view"
	case len(named) > 0:
		msg += " with forbidden member tenants: " + strings.Join(named, ", ")
	default:
		msg += ": it has member tenants you cannot view"
	}
	WriteJSONError(w, r, http.StatusForbidden, msg)
}
