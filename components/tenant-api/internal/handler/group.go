package handler

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strings"

	cfg "github.com/vencil/threshold-exporter/pkg/config"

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
	// changed since. It covers the group as stored — every member,
	// including those the caller cannot read — so it is shown only to a
	// caller who can read every member; for anyone else it is empty and
	// source_hash_withheld is true.
	SourceHash string `json:"source_hash,omitempty"`
	// SourceHashWithheld is true, with source_hash empty, when the group
	// has members the caller cannot read (#4828): the hash covers them, so
	// it would confirm a guess of the hidden member ids offline. Such a
	// caller cannot write the group either (a write needs write permission
	// on every stored member), so the hash has no use to them.
	SourceHashWithheld bool `json:"source_hash_withheld,omitempty"`
}

// groupResponse is the GET / LIST answer for one group as stored (#4828:
// with its base hash, or that it was withheld).
func groupResponse(d *Deps, p *rbac.VerifiedPrincipal, id string, g groups.Group) GroupResponse {
	resp := GroupResponse{
		ID:          id,
		Label:       g.Label,
		Description: g.Description,
		Filters:     g.Filters,
		Members:     filterAccessibleMembers(d.RBAC, d.TenantOrg, p, g.Members),
	}
	if groupHashShown(d, p, g.Members) {
		resp.SourceHash = groupSourceHash(g)
	} else {
		resp.SourceHashWithheld = true
	}
	return resp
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
// fields in declaration order, map keys sorted), with the two spellings YAML
// and a request body give of "none" made one — no filters (absent, null or
// {}) and no members (null or []). Members keep their order: it is part of
// what a PUT stores.
func groupSourceHash(g groups.Group) string {
	members := g.Members
	if members == nil {
		members = []string{}
	}
	filters := g.Filters
	if len(filters) == 0 {
		filters = nil
	}
	b, err := json.Marshal(struct {
		Label       string            `json:"label"`
		Description string            `json:"description"`
		Filters     map[string]string `json:"filters"`
		Members     []string          `json:"members"`
	}{g.Label, g.Description, filters, members})
	if err != nil {
		// Strings, a string map and a string slice always encode.
		panic("groupSourceHash: " + err.Error())
	}
	return cfg.ComputeSourceHash(b)
}

// groupHashShown reports whether the caller may be shown a group's base
// hash (#4828): only when they can read every stored member. The hash covers
// every member, so for anyone else it confirms a guess of the members the
// read plane hides (filterAccessibleMembers) — #1560's reason for not
// showing a masked tenant's source_hash. A member-less group (visible only to
// an unrestricted platform admin, groupVisible) has nothing to hide.
func groupHashShown(d *Deps, p *rbac.VerifiedPrincipal, members []string) bool {
	for _, m := range members {
		if !OrgAllowedRead(d.RBAC, d.TenantOrg, p, m, rbac.PermRead) {
			return false
		}
	}
	return true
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
// refresh advice, and current_source_hash — "" when the group is gone, or
// when the caller may not be shown it (groupHashShown), and then left out.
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
// mismatch *shown is the current hash when the caller may see it.
func groupPrecondition(d *Deps, p *rbac.VerifiedPrincipal, baseHash string, stored groups.Group, present bool, shown *string) error {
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
	if present && groupHashShown(d, p, stored.Members) {
		*shown = current
	}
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
// @Description Returns a tenant group by ID. source_hash is the base hash to send as X-DA-Base-Hash on PUT or
// @Description DELETE (#4828); it is withheld (source_hash_withheld) when the group has members the caller cannot read.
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
	// id in the URL (else 400), so
	// a GroupResponse sent back as it came is a valid PUT (#4714).
	ID          *string           `json:"id,omitempty"`
	Label       string            `json:"label" validate:"required,min=1,max=256"`
	Description string            `json:"description" validate:"max=4096"`
	Filters     map[string]string `json:"filters" validate:"max=20"`
	// At least one member (#3123): an empty group has nothing to authorize a
	// reader or writer against. Emptying a group is a DELETE.
	Members []string `json:"members" validate:"min=1,max=1000,dive,max=256"`
	// SourceHash is accepted and IGNORED, so a GroupResponse sent back as it
	// came stays a valid PUT (#4714). The base hash a write is gated on is
	// the X-DA-Base-Hash header only (#4828), as on every other write that
	// takes one.
	SourceHash string `json:"source_hash,omitempty"`
	// SourceHashWithheld is accepted and ignored, as source_hash is (#4714).
	SourceHashWithheld bool `json:"source_hash_withheld,omitempty"`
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
// one a tenant id a write may name — ValidateWritableTenantID, the rule group
// batch holds each member to when it runs — and none listed twice. Before,
// "../x", "_defaults" or a tenant listed twice were stored, and only the
// batch over the group refused them, one op at a time.
func memberViolations(members []string) []Violation {
	var out []Violation
	first := make(map[string]int, len(members))
	for i, m := range members {
		field := fmt.Sprintf("members[%d]", i)
		if err := ValidateWritableTenantID(m); err != nil {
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

// PutGroup handles PUT /api/v1/groups/{id}
//
// Creates or updates a group. Writes to _groups.yaml via gitops writer.
//
// **v2.8.0 B-6 PR-2 hardening**: requires PermWrite on **every member
// tenant**, not just route-level PermWrite. Without this check, any
// PermWrite user could rewrite any group's `members` field to point at
// tenants they cannot read — an info-disclosure escalation surface
// (e.g. group could later be referenced by a dashboard query that
// reveals the tenants' merged_hash). The check returns 403 with a
// list of forbidden tenant IDs so the operator knows exactly what to
// fix.
//
// #1529: an UPDATE also requires PermWrite on every member the group
// already has, because replacing the list removes them — otherwise PUT
// does what DELETE refuses. Stored members the caller cannot read are
// not named in the 403 (writeGroupMemberForbidden).
//
// #3123: an id held by a group the caller cannot see (groupVisible) is a 409
// GROUP_ID_UNAVAILABLE that says nothing about that group
// (writeGroupIDUnavailable — it discloses only that the id is taken). A
// visible group the caller may not write keeps the 403. `members` must be
// non-empty. #4801: each member a writable tenant id, none listed twice.
//
// #4828: optimistic concurrency through X-DA-Base-Hash, as PUT
// /tenants/{id} takes it — an option: absent asks for no gate (a create, and
// every client written before the header existed); present, it must be the
// source_hash GET /groups/{id} showed, else 409 CONFLICT. Judged in the
// transform, on the stored copy, after the visibility and member checks, so
// the comparison and the write are one read-modify-write: no write can land
// between them.
//
// @Summary     Create or update a group
// @Tags        groups
// @Accept      json
// @Produce     json
// @Param       id   path     string          true "Group ID"
// @Param       X-DA-Base-Hash header string false "Optimistic concurrency (#4828): the source_hash GET /api/v1/groups/{id} returned. 409 CONFLICT if the group changed since, or no longer exists; absent: no check (create, or an unconditional replace); 400 when malformed or given on two lines"
// @Param       body body     PutGroupRequest true "Group definition"
// @Success     200  {object} PutGroupResponse
// @Failure     400  {object} ErrorResponse "Invalid id or body; members must list at least one tenant (an empty group is removed with DELETE), each a writable tenant id, none twice; or a malformed X-DA-Base-Hash"
// @Failure     403  {object} ErrorResponse "The caller may not write a member tenant (of the request, or of the visible stored group)"
// @Failure     409  {object} ErrorResponse "Code GROUP_ID_UNAVAILABLE: the id is held by a group the caller cannot see — choose another id; do not retry. The body is the same whatever that group holds; it discloses only that the id is taken. Code CONFLICT with the refresh advice when X-DA-Base-Hash no longer matches the group (#4828): current_source_hash is the group's hash now, left out when the group no longer exists; nothing written — GET the group and retry on it. Otherwise a state write lost a race (CONFLICT; retry)"
// @Failure     413  {object} ErrorResponse
// @Failure     500  {object} ErrorResponse
// @Failure     503  {object} ErrorResponse
// @Failure     507  {object} ErrorResponse
// @Router      /api/v1/groups/{id} [put]
func PutGroup(d *Deps) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		groupID := PathID(r)

		email := rbac.RequestEmail(r)
		p := rbac.RequestPrincipal(r)

		body, ok := readLimitedBody(w, r, d)
		if !ok {
			return
		}

		var req PutGroupRequest
		if !decodeBody(w, r, body, &req) || !bodyIDMatchesURL(w, r, req.ID, groupID) {
			return
		}
		// #4828: the precondition's shape, refused as a request error
		// before the body's content is judged — PUT /tenants/{id}'s option.
		baseHash, ok := readBaseHash(w, r, false)
		if !ok {
			return
		}

		// v2.8.0 issue #134 — body-content range validation. Struct-tag
		// rules cover Label / Description / Members; per-pair Filters
		// length checks need the imperative path because validator's
		// `dive` doesn't render the offending key in the field path.
		violations := ValidateStructTags(&req)
		violations = append(violations, validateFilterMap(req.Filters, "filters")...)
		if !violationOn(violations, "members") {
			// Unless the tags refused members — none, too many, or one over
			// the length cap, which this must not echo — in the same answer
			// as any other field's refusal. An empty member is not a tag
			// refusal: ValidateWritableTenantID names it here, beside the
			// other members' violations (#4811 review).
			violations = append(violations, memberViolations(req.Members)...)
		}
		if len(violations) > 0 {
			WriteValidationErrors(w, r, violations)
			return
		}

		// v2.8.0 B-6 PR-2: tenant-scoped authz on members.
		// Caller must have PermWrite on every member tenant; reject
		// if any member is forbidden. List ALL forbidden ids in the
		// error so the operator can fix in one round-trip rather
		// than discovering them one-at-a-time. These ids come from the
		// request, so naming them tells the caller nothing they did not send.
		if forbidden := tenantsLackingPermission(d.RBAC, d.TenantOrg, p, req.Members, rbac.PermWrite, WriteScopeMeta(d)); len(forbidden) > 0 {
			writeGroupMemberForbidden(w, r, d, p, "write", forbidden, nil)
			return
		}

		// Rebuild the whole record from the STORED copy, inside the state
		// store's read-modify-write (#2856). The groups record is a single
		// shared object, so this write necessarily rewrites every OTHER group
		// too — computing it from the in-memory snapshot silently reverts
		// anything the snapshot has not seen: an operator's out-of-band edit
		// of the state ConfigMap before the next reload, or a concurrent edit
		// to a different group. Reading the base inside the store's
		// compare-and-swap removes both — the same fix WriteMerged made for
		// the tenant batch path (#1097).
		//
		// #1529: a PUT REPLACES the stored member list, so it removes every
		// stored member the request leaves out — the same outcome DELETE
		// refuses unless the caller may write every stored member. The check
		// above only covers the members the request brings; this one covers
		// the members it would overwrite, and it runs on the stored copy, in
		// the lock, for the reason DeleteGroup's in-lock check gives. There is
		// deliberately no snapshot pre-check: DeleteGroup's comment records
		// how a stale snapshot makes that one refuse callers who are entitled.
		//
		// #4828: the X-DA-Base-Hash precondition is judged here too, on the
		// stored copy, after the two checks above (a caller they refuse is
		// shown no hash). The store runs this transform inside its
		// compare-and-swap, so the group compared is the group replaced.
		written := groups.Group{
			Label:       req.Label,
			Description: req.Description,
			Filters:     req.Filters,
			Members:     req.Members,
		}
		var forbiddenOnDisk []string
		var currentHash string
		if err := d.mutateState(r.Context(), statestore.KeyGroups, "groups", email,
			func(current []byte) ([]byte, error) {
				gcfg, perr := parseGroupsFile(current)
				if perr != nil {
					return nil, perr
				}
				stored, present := gcfg.Groups[groupID]
				if present {
					// #3123: a group the caller cannot see is answered before
					// its members are looked at, so nothing about them leaks.
					if !groupVisible(d, p, stored.Members) {
						return nil, errGroupIDUnavailable
					}
					if f := tenantsLackingPermission(d.RBAC, d.TenantOrg, p, stored.Members, rbac.PermWrite, WriteScopeMeta(d)); len(f) > 0 {
						forbiddenOnDisk = f
						return nil, errGroupMemberForbidden
					}
				}
				// A store may run the transform more than once: only the
				// last run's hash is the answer.
				currentHash = ""
				if err := groupPrecondition(d, p, baseHash, stored, present, &currentHash); err != nil {
					return nil, err
				}
				gcfg.Groups[groupID] = written
				return groups.MarshalConfig(gcfg)
			}); err != nil {
			if errors.Is(err, errGroupIDUnavailable) {
				writeGroupIDUnavailable(w, r)
				return
			}
			if errors.Is(err, errGroupPrecondition) {
				writeGroupPreconditionFailed(w, r, currentHash)
				return
			}
			if errors.Is(err, errGroupMemberForbidden) {
				writeGroupMemberForbidden(w, r, d, p, "write", nil, forbiddenOnDisk)
				return
			}
			writeConfigFileError(w, r, err)
			return
		}

		writeJSON(w, http.StatusOK, PutGroupResponse{
			Status:     "ok",
			GroupID:    groupID,
			SourceHash: groupSourceHash(written),
		})
	}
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
// the header: the end state the request asked for is reached.
//
// @Summary     Delete a group
// @Tags        groups
// @Produce     json
// @Param       id path string true "Group ID"
// @Param       X-DA-Base-Hash header string false "Optimistic concurrency (#4828): the source_hash GET /api/v1/groups/{id} returned. 409 CONFLICT if the group changed since; absent: no check; 400 when malformed or given on two lines"
// @Success     200 {object} map[string]string
// @Failure     400 {object} ErrorResponse
// @Failure     403 {object} ErrorResponse
// @Failure     404 {object} ErrorResponse
// @Failure     409 {object} ErrorResponse "Code CONFLICT with the refresh advice when X-DA-Base-Hash no longer matches the group (#4828; current_source_hash is its hash now; nothing deleted). Otherwise a state write lost a race (CONFLICT; retry)"
// @Failure     500 {object} ErrorResponse
// @Failure     503 {object} ErrorResponse
// @Failure     507 {object} ErrorResponse
// @Router      /api/v1/groups/{id} [delete]
func DeleteGroup(d *Deps) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		groupID := PathID(r)

		email := rbac.RequestEmail(r)
		p := rbac.RequestPrincipal(r)

		// #4828: the precondition's shape, a request error refused first.
		baseHash, ok := readBaseHash(w, r, false)
		if !ok {
			return
		}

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
				if err := groupPrecondition(d, p, baseHash, stored, true, &currentHash); err != nil {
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

// errGroupNotVisible is returned by DeleteGroup's transform when the group as
// stored is one the caller cannot see (groupVisible); the handler answers it
// with the same 404 as a missing group.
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
