package handler

import (
	"net/http"

	"github.com/vencil/tenant-api/internal/credmask"
	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/gitops"
)

// DiffResponse is returned by POST /api/v1/tenants/{id}/diff.
type DiffResponse struct {
	TenantID string `json:"tenant_id"`
	Diff     string `json:"diff"`
	HasDiff  bool   `json:"has_diff"`
	// Masked is true when the caller may read the tenant but not write it
	// (#1560): the diff is then between the masked forms of the current file
	// and the proposal — re-encoded, without comments, every receiver
	// credential replaced by "<masked: write permission required>" — so
	// has_diff does not report a change to a credential value.
	Masked bool `json:"masked,omitempty"`
}

// DiffTenant handles POST /api/v1/tenants/{id}/diff
//
// The request is PUT's (#4768): the body is the tenant YAML PUT would write,
// read as PUT reads it whatever the Content-Type, and X-DA-Base-Hash the
// precondition PUT would judge. Returns the unified diff between the current
// file and what PUT would write.
//
// #3062: the proposal is judged by PUT's own refusal sequence, in PUT's
// order (planPut and gitops.PreviewPut, tenant_put_plan.go): a proposal PUT
// refuses is refused here with PUT's status and body.
//
// #1560: a caller who may read the tenant but not write it (canSeeCredentials,
// PUT's write gate on {id}) gets the diff of the two MASKED texts instead of
// PUT's 403. ⛔ Both sides, and the equality test too: "no diff" for a
// guessed file would confirm a guessed credential. Any side that cannot be
// masked with certainty is a 422, never the raw diff.
//
// @Summary     Preview config diff
// @Description Returns unified diff between current file and proposed content.
// @Description The diff header names current/<id>.yaml and proposed/<id>.yaml.
// @Description The proposed side is what PUT /api/v1/tenants/{id} would write: the proposal, which replaces the tenant's
// @Description file whole (#3064: only an API-managed tenant's file, which holds that tenant alone, is written or shown).
// @Description A proposal PUT would refuse is refused here exactly as PUT refuses it — the same status and body, judged in PUT's
// @Description order (#3062): the write scope on {id} as the file holds it and as the proposal proposes it, a masked-credential
// @Description placeholder, the proposal's own shape (it must declare tenants.{id} alone, API-shaped, #3064), the tenant file's
// @Description resolution, a git-managed tenant (409 TENANT_GIT_MANAGED, for every caller, #3064), a tenant another conf.d file
// @Description also declares, validation. In PR write mode the current file is this server's copy, which may lag the base branch
// @Description PUT judges on.
// @Description The request is read as PUT reads it (#4768): the body is the tenant YAML, whatever the Content-Type (there is no JSON
// @Description envelope), and X-DA-Base-Hash is judged as PUT judges it — a stale one is PUT's 409 CONFLICT with current_source_hash, two
// @Description lines or a malformed value PUT's 400, any value in PR write mode PUT's 501. A caller shown the masked preview who sends
// @Description X-DA-Base-Hash gets PUT's 403: its source_hash is withheld (#1560), so a hash it sends is not judged.
// @Description A caller who may read the tenant but not write it gets, instead of PUT's 403, the diff of the masked forms of
// @Description both sides (re-encoded, without comments, every receiver credential replaced by "<masked: write permission required>"),
// @Description with masked: true; a change to a credential value alone then shows has_diff false. Such a caller gets 422
// @Description MASKED_PREVIEW_UNAVAILABLE when either side is not YAML, holds several documents, or uses an anchor, alias or merge key.
// @Tags        tenants
// @Accept      application/yaml
// @Produce     json
// @Param       id    path     string      true "Tenant ID"
// @Param       body  body     string      true "Tenant YAML content, as PUT takes it"
// @Param       X-DA-Base-Hash header string false "The precondition PUT would judge (#4768): a stale one is PUT's 409 CONFLICT; 400 when malformed or given on two lines; 501 in PR mode; 403 for a caller shown the masked preview"
// @Success     200   {object} DiffResponse
// @Failure     400   {object} ErrorResponse "Bad request: the PUT this previews would be refused with this 400 (#3062: the same body)"
// @Failure     403   {object} ErrorResponse "Forbidden: the PUT this previews would be refused with this 403 (#3062: the same body) — the proposal moves {id} outside the caller's write scope; or the caller is shown the masked preview and sent X-DA-Base-Hash (#4768: PUT's 403 at its first gate, whatever the header holds)"
// @Failure     409   {object} ErrorResponse "Conflict: the PUT this previews would be refused — code CONFLICT with current_source_hash when X-DA-Base-Hash is stale (#4768); code TENANT_GIT_MANAGED when the tenant is git-managed (#3064; as PUT's 409, for every caller), ambiguous tenant file (TENANT_FILE_AMBIGUOUS), TENANT_DECLARED_ELSEWHERE, or code TENANT_TREE_UNREADABLE when conf.d holds an unresolvable symlink (dangling, looping, or with a non-directory in its path) other than the file this write replaces (#2939, ADR-036 §4: the tree after the write is judged; repair it in git; nothing written; unreadable_count always, the entries' names and reasons in the text and in unreadable only for a caller with write permission on all tenants). The tenant's own file being unreadable in any other way (a failed read, a FIFO) is TENANT_CONFIG_NOT_LOADABLE (config_error unreadable or not_regular_file) for every caller: it is never replaced; or code TENANT_FILE_DIRTY (#1535, direct mode) when the tenant's conf.d file, or an entry at the conf.d root whose name starts with _ (#3685: the root platform files the write's key checks read), in tenant-api's copy differs from the commit the write lands on (modified, staged, deleted, untracked or marked skip-worktree / assume-unchanged outside tenant-api, or a link or the target on a symlinked tenant file's way inside the repository changed; a target outside the repository, in a nested repository or a submodule is not judged): fixed text, no path; nothing written; commit or discard the change in the repository, then retry"
// @Failure     413   {object} ErrorResponse
// @Failure     422   {object} ErrorResponse
// @Failure     501   {object} ErrorResponse "X-DA-Base-Hash in PR write-back mode (#4768), as PUT"
// @Failure     500   {object} ErrorResponse "Internal error; or code TENANT_STORE_FAULT (#2939): tenant-api's own copy of conf.d holds an entry the server cannot read and git cannot hold — a FIFO, socket or device named like a config file, a file whose read fails, a sub-directory that cannot be listed, a failed stat that is not an unresolvable link — other than the written tenant file; it is fixed on the server or its volume (or by resetting the copy from git), not by a write; wins over TENANT_TREE_UNREADABLE; nothing written; entry names disclosed as for TENANT_TREE_UNREADABLE (the 500 the PUT this previews would get)"
// @Router      /api/v1/tenants/{id}/diff [post]
func DiffTenant(d *Deps) http.HandlerFunc {
	return func(rw http.ResponseWriter, r *http.Request) {
		// #3062, #4768: PUT's refusal sequence, PUT's answers, PUT's reading
		// of the request (tenant_put_plan.go): the body is the tenant YAML PUT
		// would write, X-DA-Base-Hash the precondition PUT would judge.
		plan, ok := planPut(rw, rw, r, d, endpointDiff)
		if !ok {
			return
		}
		tenantID := plan.tenantID
		res, errs, err := plan.preview(d)
		if err == nil && len(errs) > 0 {
			err = validationError(errs)
		}
		if err != nil {
			writePutDirectError(rw, plan.r, d, tenantID, err)
			return
		}

		// What the preview may SHOW, decided after the verdict (see the
		// file comment of tenant_put_plan.go). The current file is
		// API-shaped — the tenant's own — or the verdict refused it (#3064).
		if !plan.masked {
			diff, err := previewWriter(d).DiffTexts(tenantID, string(res.Existing), res.Exists, res.Content)
			if err != nil {
				WriteJSONError(rw, r, http.StatusInternalServerError, err.Error())
				return
			}
			writeJSON(rw, http.StatusOK, DiffResponse{
				TenantID: tenantID,
				Diff:     diff,
				HasDiff:  diff != "",
			})
			return
		}

		// #1560: the masked preview parses both sides, for a caller who may
		// not write the tenant: bound the proposal first (#1722's gate, as
		// a 413), and mask both sides or show nothing.
		if errs := gitops.CheckTenantDocSize(plan.body); len(errs) > 0 {
			WriteJSONError(rw, r, http.StatusRequestEntityTooLarge, errs[0])
			return
		}
		var maskedCurrent []byte
		if res.Exists {
			if len(gitops.CheckTenantDocSize(string(res.Existing))) > 0 {
				writeMaskedPreviewUnavailable(rw, r, "the current file")
				return
			}
			if maskedCurrent, err = credmask.MaskYAML(res.Existing); err != nil {
				writeMaskedPreviewUnavailable(rw, r, "the current file")
				return
			}
		}
		maskedProposed, err := credmask.MaskYAML([]byte(res.Content))
		if err != nil {
			writeMaskedPreviewUnavailable(rw, r, "the proposal")
			return
		}
		diff, err := previewWriter(d).DiffTexts(tenantID, string(maskedCurrent), res.Exists, string(maskedProposed))
		if err != nil {
			WriteJSONError(rw, r, http.StatusInternalServerError, err.Error())
			return
		}
		writeJSON(rw, http.StatusOK, DiffResponse{
			TenantID: tenantID,
			Diff:     diff,
			HasDiff:  diff != "",
			Masked:   true,
		})
	}
}

// writeMaskedPreviewUnavailable is the 422 for a masked preview one of whose
// sides cannot be masked with certainty. which names the side.
func writeMaskedPreviewUnavailable(rw http.ResponseWriter, r *http.Request, which string) {
	WriteJSONErrorWithCode(rw, r, http.StatusUnprocessableEntity, errcode.MaskedPreviewUnavailable,
		"a caller without write permission on the tenant is shown a preview with credentials masked, and "+
			which+" cannot be masked with certainty (not YAML, several documents, or an anchor, alias or merge key)")
}
