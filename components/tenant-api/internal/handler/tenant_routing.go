package handler

// GET / PUT /api/v1/tenants/{id}/routing (ADR-203 §10): the tenant's
// notification routing as a form reads and writes it. What its file writes is
// read and rewritten here (routingedit); what that comes to once merged, and
// whether it is acceptable, is the route generator's answer alone.

import (
	"encoding/json"
	"errors"
	"log/slog"
	"net/http"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/credmask"
	"github.com/vencil/tenant-api/internal/errkind"
	"github.com/vencil/tenant-api/internal/gitops"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/routingedit"
)

// TenantRouting is the body of GET /tenants/{id}/routing.
type TenantRouting struct {
	TenantID string `json:"tenant_id"`
	// ManagedBy, GitManagedReason: as GET /tenants/{id} answers them. A
	// git-managed tenant has only effective: its file is not read here. So
	// has one whose routing itself uses a YAML anchor, alias or merge key
	// (yaml_indirection), though the rest of it may be written here.
	ManagedBy        string `json:"managed_by" enums:"api,git"`
	GitManagedReason string `json:"git_managed_reason,omitempty"`
	// SourceHash is what a PUT sends as X-DA-Base-Hash. Absent for a caller
	// who may not write the tenant, and for a git-managed one.
	SourceHash string `json:"source_hash,omitempty"`
	// Masked: the caller may not write the tenant, so every credential field
	// of routing is the placeholder "<masked: write permission required>".
	Masked bool `json:"masked,omitempty"`
	// Profile is the tenant's _routing_profile, null when it has none.
	Profile *string `json:"profile" extensions:"x-nullable"`
	// Routing is the tenant's own _routing: an object, a text such as
	// "disable", or null when it has none. A credential written out in the
	// file is never shown: in its place is {"kept": "<JSON Pointer>"}, which a
	// PUT sends back to keep the stored value. A Secret reference is shown as
	// written.
	Routing any `json:"routing" extensions:"x-nullable"`
	// Effective is what the route generator makes of it, at the last
	// commit, credentials masked. Null when the generator cannot read the
	// conf.d tree.
	Effective *gitops.ExplainedRouting `json:"effective" extensions:"x-nullable"`
}

// PutRoutingRequest is the body of PUT /tenants/{id}/routing. Both fields are
// required, so that one left out is never read as "remove it".
type PutRoutingRequest struct {
	// Profile replaces _routing_profile; null removes it.
	Profile *string `json:"profile" binding:"required" extensions:"x-nullable"`
	// Routing replaces _routing as a whole; null removes it. {"kept": …}, as
	// GET answered it, keeps the stored credential.
	Routing json.RawMessage `json:"routing" binding:"required" extensions:"x-nullable" swaggertype:"object"`
}

// GetTenantRouting handles GET /api/v1/tenants/{id}/routing.
//
// @Summary     Get a tenant's notification routing
// @Description The tenant's own _routing_profile and _routing as its conf.d file writes them, and what the route
// @Description generator merges them into (effective: final, what the tenant inherits when it writes nothing, and the
// @Description routing profiles it can reference). No credential is ever in the answer, not even for a caller who may
// @Description write: one written out in the file is replaced by a marker a PUT sends back to keep it. A routing takes
// @Description effect only once Alertmanager's configuration is generated again and loaded; this answer does not say
// @Description whether that has happened.
// @Tags        tenants
// @Produce     json
// @Param       id   path     string true "Tenant ID"
// @Success     200  {object} TenantRouting
// @Failure     400  {object} ErrorResponse
// @Failure     403  {object} ErrorResponse
// @Failure     404  {object} ErrorResponse
// @Failure     409  {object} ErrorResponse "Conflict: as GET /api/v1/tenants/{id}; also code TENANT_CONFIG_NOT_LOADABLE when the tenant's file cannot be loaded as a tenant config"
// @Failure     429  {object} ErrorResponse "Too many requests: code GENERATOR_BUSY, the route generator container gave no answer this time, retry; or RATE_LIMITED"
// @Failure     422  {object} ErrorResponse "Code GENERATOR_REJECTED: the route generator container could not read the tree within its limits"
// @Failure     500  {object} ErrorResponse
// @Failure     503  {object} ErrorResponse "Code VALIDATOR_UNAVAILABLE or POLICY_UNAVAILABLE: the route generator container cannot answer; Retry-After"
// @Router      /api/v1/tenants/{id}/routing [get]
func GetTenantRouting(d *Deps) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		tenantID := PathID(r)
		out := TenantRouting{TenantID: tenantID, ManagedBy: managedByAPI}
		if !ownRouting(w, r, d, &out) {
			return
		}
		effective, err := d.Writer.ExplainRouting(r.Context(), tenantID)
		if err != nil {
			writeErr(w, r, d, err, errCtx{accept: kindsGenerator, fallback: fallbackInternal})
			return
		}
		out.Effective = effective
		writeJSON(w, http.StatusOK, out)
	}
}

// ownRouting fills out with what the tenant's file says. false: the answer
// was written.
func ownRouting(w http.ResponseWriter, r *http.Request, d *Deps, out *TenantRouting) bool {
	tenantID := out.TenantID
	f := readTenantFile(d.ConfigDir, tenantID)
	switch f.state {
	case tenantFileAbsent:
		if !RequireDeclaredTenant(w, r, d, tenantID) {
			return false
		}
		out.ManagedBy, out.GitManagedReason = managedByGit, confd.GitManagedNoOwnFile
		return true
	case tenantFileAmbiguous:
		WriteKind(w, r, errkind.AmbiguousTenantFile, f.err.Error())
		return false
	case tenantFileGone:
		WriteJSONError(w, r, http.StatusNotFound, "tenant not found: "+tenantID)
		return false
	case tenantFileNotRegular:
		writeTenantFileNotRegular(w, r, tenantID)
		return false
	case tenantFileUnresolved, tenantFileUnreadable:
		WriteJSONError(w, r, http.StatusInternalServerError, f.err.Error())
		return false
	}
	if reason := confd.TenantFileManagement(f.data, tenantID); reason != "" {
		out.ManagedBy, out.GitManagedReason = managedByGit, reason
		return true
	}
	var notLoadable *tenantFileNotLoadableError
	if err := checkPartialWriteBase(tenantID, f.data); errors.As(err, &notLoadable) {
		writeTenantFileNotLoadable(w, r, notLoadable)
		return false
	}
	own, err := routingedit.Read(string(f.data), tenantID)
	if errors.Is(err, routingedit.ErrIndirection) {
		out.ManagedBy, out.GitManagedReason = managedByGit, confd.GitManagedYAMLIndirection
		return true
	}
	if err != nil {
		slog.Warn("tenant routing: cannot read the tenant file", "tenant", tenantID, "error", err)
		WriteKind(w, r, errkind.TenantFileDecode, msgRoutingUnreadable)
		return false
	}
	out.Masked = !canSeeCredentials(r, d, tenantID)
	out.SourceHash = sourceHashFor(f.data, out.Masked)
	out.Profile = own.Profile
	if out.Masked {
		out.Routing = credmask.MaskValue(own.Routing)
	} else {
		out.Routing = routingedit.MarkKept(own.Routing)
	}
	return true
}

const msgRoutingUnreadable = "internal error: cannot read the routing of the tenant file (the details are in the server log)"

// PutTenantRouting handles PUT /api/v1/tenants/{id}/routing.
//
// @Summary     Replace a tenant's notification routing
// @Description Replaces the tenant's _routing_profile and _routing in its conf.d file (comment-preserving), and commits.
// @Description Whether the routing is acceptable is the route generator's verdict (422 GENERATOR_FINDINGS), never judged here.
// @Description In PR write-back mode it opens a PR/MR instead, as PUT /api/v1/tenants/{id}: status pending_review with
// @Description pr_url. X-DA-Base-Hash is the source_hash GET /api/v1/tenants/{id}/routing returned (409 on drift). Success means
// @Description the file was written, not that alerts are routed by it: Alertmanager's configuration has to be generated
// @Description again and loaded first.
// @Tags        tenants
// @Produce     json
// @Param       id    path     string                 true "Tenant ID"
// @Success     200   {object} PartialWriteResponse
// @Failure     400   {object} ErrorResponse "Bad request: the body is not the JSON described, or a kept marker names a stored value that is not there any more (code INVALID_BODY, violations naming the field)"
// @Failure     403   {object} ErrorResponse "Forbidden: answered as PUT /api/v1/tenants/{id}/custom-alerts answers it. Nothing written"
// @Failure     404   {object} ErrorResponse "Not found: answered as PUT /api/v1/tenants/{id}/custom-alerts answers it. Nothing written"
// @Failure     409   {object} ErrorResponse "Conflict: X-DA-Base-Hash drift (CONFLICT, current_source_hash), the tenant is git-managed (TENANT_GIT_MANAGED), a PR/MR is open (PENDING_PR_EXISTS); answered as PUT /api/v1/tenants/{id}/custom-alerts answers it. Nothing written"
// @Failure     413   {object} ErrorResponse
// @Failure     422   {object} ErrorResponse "Refused by the route generator container: code GENERATOR_FINDINGS, findings[] saying what in the routing is refused and why (receiver, domain policy, profile, credential), or GENERATOR_REJECTED; answered as PUT /api/v1/tenants/{id}/custom-alerts answers it. Nothing written"
// @Failure     429   {object} ErrorResponse "Too many requests: answered as PUT /api/v1/tenants/{id}/custom-alerts answers it. Nothing written"
// @Failure     500   {object} ErrorResponse "Internal error: answered as PUT /api/v1/tenants/{id}/custom-alerts answers it. Nothing written"
// @Failure     503   {object} ErrorResponse "Service unavailable: answered as PUT /api/v1/tenants/{id}/custom-alerts answers it. Nothing written"
// @Router      /api/v1/tenants/{id}/routing [put]
func PutTenantRouting(d *Deps) *BodyRoute {
	return JSONBody(d.WriteBodyCap(), func(w http.ResponseWriter, r *http.Request, req *PutRoutingRequest) {
		tenantID := PathID(r)
		// ADR-305 §7: judged again under the writer lock (commitPartial).
		gate, ok := requireOrgWriteAt(w, r, d, tenantID, rbac.PermWrite)
		if !ok {
			return
		}
		baseHash, _ := RequestBaseHash(r)
		raw, ok := loadPartialBase(w, r, d, tenantID, baseHash)
		if !ok {
			return
		}
		merged, err := routingedit.Merge(string(raw), tenantID, req.Profile, req.Routing)
		if errors.Is(err, routingedit.ErrIndirection) {
			err = &gitops.GitManagedError{TenantID: tenantID, Reason: confd.GitManagedYAMLIndirection}
			writeErr(w, r, d, err, errCtx{accept: kindsOf(errkind.TenantGitManaged)})
			return
		}
		var bad *routingedit.BodyError
		if errors.As(err, &bad) {
			WriteValidationErrors(w, r, []Violation{{Field: bad.Field, Reason: bad.Reason}})
			return
		}
		if err != nil {
			slog.Warn("tenant routing: cannot merge into the tenant file", "tenant", tenantID, "error", err)
			WriteKind(w, r, errkind.TenantFileDecode, msgRoutingUnreadable)
			return
		}
		if !keepsTheRest(w, r, d, tenantID, raw, merged,
			partialEdit{key: routingedit.ProfileKey, set: req.Profile != nil},
			partialEdit{key: routingedit.RoutingKey, set: string(req.Routing) != "null"}) {
			return
		}
		// #1560: the masked form a read-only caller is shown is never stored.
		if err := gitops.PlaceholderPreflight(merged); writePlaceholderError(w, r, err) {
			return
		}
		commitPartial(w, r, d, tenantID, "routing", raw, merged, baseHash, gate)
	}).WithBaseHash(Required, "Optimistic concurrency: the source_hash GET /tenants/{id}/routing returned. 409 if the file changed since; 400 when absent, malformed or given on two lines")
}
