package handler

// ============================================================
// PUT /api/v1/tenants/{id}/custom-alerts — v2.9.0 (ADR-105 §3, #741)
// ============================================================
//
// Server-side, comment-preserving write of a tenant's `_custom_alerts`
// list. The portal RecipeBuilder modal sends the desired full recipe
// array as JSON; the server merges it into the (human-authored)
// tenant.yaml via yaml.Node AST surgery (preserving comments — Reef 1),
// validates with the same S5 Go validator as every other write boundary,
// and commits via the existing gitops.Writer.
//
// Why a sub-resource endpoint (not the full PUT /{id}): PUT is full-
// overlay and the portal has no YAML serializer, so the client would
// have to reconstruct + re-serialise the whole tenant doc (the blocker).
// Here the client sends only a JSON array; the server owns the robust
// YAML round-trip. See ADR-105 §3.

import (
	"errors"
	"io/fs"
	"log/slog"
	"net/http"

	cfg "github.com/vencil/threshold-exporter/pkg/config"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/customalerts"
	"github.com/vencil/tenant-api/internal/errkind"
	"github.com/vencil/tenant-api/internal/gitops"
	"github.com/vencil/tenant-api/internal/rbac"
	"gopkg.in/yaml.v3"
)

// PutCustomAlertsRequest is the body of PUT /tenants/{id}/custom-alerts.
type PutCustomAlertsRequest struct {
	// CustomAlerts is the desired FULL recipe list (collection-replace —
	// the client owns the array, having loaded it via GET). Required, and
	// not null: an absent field must NOT be read as "delete every recipe"
	// (self-review F1, a data-loss footgun). An explicit empty array `[]`
	// IS the intentional delete-all (Reef 2).
	CustomAlerts []map[string]any `json:"custom_alerts" binding:"required"`
	// #4800: the base hash is the required X-DA-Base-Hash header, read as
	// PUT /tenants/{id} reads it; a body base_hash is an unknown field (400).
}

// PutCustomAlertsResponse is the success body.
type PutCustomAlertsResponse struct {
	// Status is success (direct mode: committed), or in PR write-back mode
	// pending_review (a PR/MR is open; nothing changed until it is merged) or
	// no_changes.
	Status   string `json:"status"`
	TenantID string `json:"tenant_id"`
	// SourceHash is the hash of the tenant's file now, for the next edit: the
	// new file's in direct mode, still the one sent in PR write-back mode.
	SourceHash string `json:"source_hash"`
	// PRURL, PRNumber, Message: as PUT /tenants/{id} answers them.
	PRURL    string `json:"pr_url,omitempty"`
	PRNumber int    `json:"pr_number,omitempty"`
	Message  string `json:"message,omitempty"`
	// Warnings carries non-blocking advisories for a write that SUCCEEDED —
	// the #1231 deprecated-key alias notices from the shared write-boundary
	// validation. They concern the tenant file's THRESHOLD keys (the write
	// re-validates the whole merged document), not the recipes being saved:
	// this endpoint is the portal's only tenant-file write path, so it is
	// where a mysql_cpu-era file gets its author-facing migration signal.
	// Also the key verdict on the write ("key verdict:" lines, ADR-205
	// §5), which never refuses it.
	Warnings []string `json:"warnings,omitempty"`
}

// PutTenantCustomAlerts handles PUT /api/v1/tenants/{id}/custom-alerts.
//
// @Summary     Replace a tenant's custom-alert recipes
// @Description Merges the supplied recipe array into the tenant's
// @Description `_custom_alerts` (comment-preserving AST edit), validates
// @Description (S5 Go validator), and commits. In PR write-back mode it opens a PR/MR instead, as PUT /api/v1/tenants/{id}:
// @Description status pending_review with pr_url, X-DA-Base-Hash compared with the file on the latest base branch, 409
// @Description PENDING_PR_EXISTS while the tenant has a PR/MR open. Optimistic concurrency via
// @Description the required X-DA-Base-Hash header (409 on drift). Empty array deletes the key.
// @Description 409 TENANT_CONFIG_NOT_LOADABLE config_error not_round_trippable when re-encoding the tenant file would change content other than _custom_alerts (#2903; the message names the first difference inside the tenant's own block; nothing written).
// @Description 409 TENANT_CONFIG_NOT_LOADABLE (with tenant_id, config_error) when the tenant's file cannot be loaded as a
// @Description tenant config (malformed_yaml | invalid_config, as on GET): repair the tenant file itself first. A
// @Description whole-file PUT /api/v1/tenants/{id} replaces it (an API-shaped file only: one that is not YAML, or
// @Description is shared with other tenants, is git-managed and repaired in git); when parse-tree refuses the file (its kind
// @Description is in parse_tree_kind, #3206) or that PUT's end-of-life check cannot read it, the PUT needs write permission on
// @Description all tenants, and any other caller asks one who has it or repairs the file in git. Also 409 TENANT_CONFIG_NOT_LOADABLE with config_error
// @Description not_regular_file when the tenant's conf.d file is not a regular file: nothing is read or written, and the
// @Description whole-file PUT refuses it too, so replace it with a regular file in git.
// @Description 409 TENANT_TREE_UNREADABLE as on PUT /api/v1/tenants/{id} when conf.d holds an unresolvable symlink (dangling, looping, or with a non-directory in its path) other
// @Description than the tenant's file, 500 TENANT_STORE_FAULT when tenant-api's copy holds an entry the server cannot
// @Description read (#2939; nothing written); 409 TENANT_CONFIG_NOT_LOADABLE config_error unreadable when the tenant's
// @Description own file cannot be read.
// @Description 409 TENANT_GIT_MANAGED when the tenant is git-managed (#3064): its conf.d file is not API-shaped (shared
// @Description with other tenants, a name that is not the declared id, several documents, YAML indirection where tenants are
// @Description declared, or not YAML), so GET shows no custom_alerts or source_hash and no edit can be based on them; judged
// @Description before the X-DA-Base-Hash check; nothing written. For an API-managed tenant the file holds that tenant alone, so
// @Description X-DA-Base-Hash (the whole file's source_hash) covers exactly its content. A 409 CONFLICT carries
// @Description current_source_hash only when the current file is API-shaped.
// @Tags        tenants
// @Produce     json
// @Param       id    path     string                 true "Tenant ID"
// @Success     200   {object} PutCustomAlertsResponse
// @Failure     400   {object} ErrorResponse
// @Failure     403   {object} ErrorResponse "Forbidden: insufficient permissions (code FORBIDDEN). The write scope is judged again under the writer lock on the tree the write lands on — the serving tree in direct mode, the latest base branch in PR write-back mode (with tenant_id) — before X-DA-Base-Hash; nothing written. In PR write-back mode also code FORGE_FORBIDDEN when the forge refuses tenant-api's own configured token the write scope to open the PR/MR — an operator must fix the token"
// @Failure     404   {object} ErrorResponse "Not found: no tenant file, or the tenant file is a symlink that cannot be resolved (dangling, looping — a self-loop included — or through a non-directory): it has no content to merge recipes into, so there is no tenant here (a whole-file PUT /api/v1/tenants/{id} replaces such a link)"
// @Failure     409   {object} ErrorResponse "Conflict: the tenant is git-managed (TENANT_GIT_MANAGED, #3064), X-DA-Base-Hash drift (CONFLICT; judged on the latest base branch in PR write-back mode), the tenant already has a PR/MR open or being opened (PENDING_PR_EXISTS, PR write-back mode, with existing_pr_url and pr_number), both <id>.yaml and <id>.yml exist (TENANT_FILE_AMBIGUOUS), the tenant file cannot be loaded or is not a regular file (TENANT_CONFIG_NOT_LOADABLE), the tenant is declared by another conf.d file (TENANT_DECLARED_ELSEWHERE), or code TENANT_TREE_UNREADABLE when conf.d holds an unresolvable symlink (dangling, looping, or with a non-directory in its path) other than the file this write replaces (#2939, ADR-203 §4: the tree after the write is judged; repair it in git; nothing written; unreadable_count always, the entries' names and reasons in the text and in unreadable only for a caller with write permission on all tenants). The tenant's own file being unreadable in any other way (a failed read, a FIFO) is TENANT_CONFIG_NOT_LOADABLE (config_error unreadable or not_regular_file) for every caller: it is never replaced; or code TENANT_FILE_DIRTY (#1535, direct mode) when the tenant's conf.d file, or an entry at the conf.d root whose name starts with _ (#3685: the root platform files the write's key checks read), in tenant-api's copy differs from the commit the write lands on (modified, staged, deleted, untracked or marked skip-worktree / assume-unchanged outside tenant-api, or a link or the target on a symlinked tenant file's way inside the repository changed; a target outside the repository, in a nested repository or a submodule is not judged): fixed text, no path; nothing written; commit or discard the change in the repository, then retry"
// @Failure     413   {object} ErrorResponse
// @Failure     422   {object} ErrorResponse "Refused by the route generator container (#2903, ADR-203 §4): code GENERATOR_FINDINGS — the conf.d tree with this write applied does not pass `generate-routes --validate --strict`; findings[] lists the generator's findings, the ones naming this write's file or tenant first (related: true), pre_existing set when findings_compared_with_base is true (the tree before the write was judged too); a finding unrelated to this write is shown only to a caller with write permission on all tenants (others get unrelated_findings_withheld). Or code GENERATOR_REJECTED with reason key_verdict_memory / key_verdict_error / key_verdict_platform_file (the shared key verdict did not complete, ADR-205 §5) / memory / incomplete / too_large (the files the write produces are too large to judge in one request) / invalid_request: the generator gave no verdict; or normalized: git attributes (.gitattributes eol, text or a filter) would commit other bytes than the ones the generator judged. Nothing written"
// @Failure     429   {object} ErrorResponse "Too many requests: code GENERATOR_BUSY (#2903, #3202) — the route generator container gave no verdict this time, retry (Retry-After): reason busy, deadline, git_read, mismatch (what it judged is still not what would be written after one re-judgement) or no_time (too little of the request's time left to judge); or key_verdict_no_time / key_verdict_deadline: the generator passed the write but its shared key verdict ran out of time (ADR-205 §5). Nothing written. Also code RATE_LIMITED (per-caller rate limit)"
// @Failure     500   {object} ErrorResponse "Internal error: code INTERNAL_ERROR, among others when the commit or the file write fails (#1535: a fault of the server, not of the body; the detail is in the server log under request_id); or code TENANT_STORE_FAULT (#2939): tenant-api's own copy of conf.d holds an entry the server cannot read and git cannot hold — a FIFO, socket or device named like a config file, a file whose read fails, a sub-directory that cannot be listed, a failed stat that is not an unresolvable link — other than the written tenant file; it is fixed on the server or its volume (or by resetting the copy from git), not by a write; wins over TENANT_TREE_UNREADABLE; nothing written; entry names disclosed as for TENANT_TREE_UNREADABLE"
// @Failure     503   {object} ErrorResponse "Service unavailable: the write plane is busy (WRITE_OVERLOADED), the forge is degraded (FORGE_UNAVAILABLE) or the config worktree is not on the base branch (TREE_NOT_ON_BASE). Also, for every write that changes a conf.d file (#2903, ADR-203 §5): code VALIDATOR_UNAVAILABLE when the route generator container cannot judge (reason unreachable, bad_response, tool_fault, generator_too_old, internal_error), or POLICY_UNAVAILABLE when its deployment policy file is unusable (reason policy_unusable, or policy_unreadable for tenant-api's own copy); Retry-After; nothing written. In PR/MR write-back mode, code GIT_PUSH_FAILED (#1724) when pushing the feature branch to the config repository failed, a timeout included: no PR/MR opened, Retry-After (the branch may be left on origin without a PR/MR). Also code UPSTREAM_ERROR (#1535, #3173) when the write was stopped before anything of it was committed: the request was cancelled or reached its deadline, or a git command hit its own deadline (TENANT_API_GIT_TIMEOUT) and the server read the branch back unmoved; nothing written, safe to retry. And code WRITE_OUTCOME_UNKNOWN (#3202) when updating the branch failed and the server could not read the branch back: unlike the cases above it may already be committed, so refresh to see whether it was before retrying"
// @Router      /api/v1/tenants/{id}/custom-alerts [put]
func PutTenantCustomAlerts(d *Deps) *BodyRoute {
	return JSONBody(d.WriteBodyCap(), func(w http.ResponseWriter, r *http.Request, req *PutCustomAlertsRequest) {
		tenantID := PathID(r)

		// ADR-305 §7: org-scope-aware write gate; judged again under the
		// writer lock, on the tree the write lands on (stateCheck).
		gate, ok := requireOrgWriteAt(w, r, d, tenantID, rbac.PermWrite)
		if !ok {
			return
		}

		// F2: the base hash is required (WithBaseHash(Required) below) —
		// optimistic concurrency is the safe default. Clients GET the tenant
		// (which returns source_hash) first.
		baseHash, _ := RequestBaseHash(r)
		// #1017: a string-typed field (quantile, objective) must arrive as a
		// JSON STRING. A number has already
		// lost its authored text and would be merged into conf.d as a bare
		// YAML scalar, which YAML dialects read differently (see
		// customalerts.StringTypedFieldViolations). Fail loud
		// before merging — symmetric with the conf.d schema CI gate, which
		// would reject the committed file anyway (schema type: string).
		if viol := customalerts.StringTypedFieldViolations(req.CustomAlerts); len(viol) > 0 {
			violations := make([]Violation, 0, len(viol))
			for _, v := range viol {
				violations = append(violations, Violation{Field: "_custom_alerts", Reason: v})
			}
			WriteValidationErrors(w, r, violations)
			return
		}

		// Load the current tenant file (must exist — recipes are authored
		// against an existing tenant). #1673: resolve the tenant's actual
		// file instead of assuming the `.yaml` spelling.
		filePath, err := confd.ResolveTenantFile(d.ConfigDir, tenantID)
		switch {
		case errors.Is(err, confd.ErrTenantFileNotFound):
			WriteJSONError(w, r, http.StatusNotFound, "tenant not found: "+tenantID)
			return
		case errors.Is(err, confd.ErrAmbiguousTenantFile):
			WriteKind(w, r, errkind.AmbiguousTenantFile, err.Error())
			return
		case err != nil:
			WriteJSONError(w, r, http.StatusInternalServerError, err.Error())
			return
		}
		// #2477: a tenant file that is not a regular file is refused at once
		// (409, config_error not_regular_file) instead of being read — before
		// the tree is judged, exactly as PUT /tenants/{id} refuses it.
		if errors.Is(confd.CheckRegularFile(filePath), confd.ErrNotRegularFile) {
			writeTenantFileNotRegular(w, r, tenantID)
			return
		}
		// #2939 R4-N3: the Writer's verdict on the tree BEFORE this handler
		// reads the file, so PUT, /diff and this endpoint answer one tree the
		// same way — a store fault elsewhere before the file's own
		// unreadability (TENANT_CONFIG_NOT_LOADABLE), an unresolvable link
		// elsewhere, a declaration elsewhere. The write is judged again
		// under the lock. Direct mode only, as for PUT: in PR mode the tree
		// that counts is the base's (PutPR), and an uncommitted entry in this
		// server's directory blocks no write (#2972).
		if !d.prWritePath() {
			if err := d.Writer.JudgeWrite(tenantID); err != nil {
				if h, _ := writeErr(w, r, d, err, errCtx{accept: kindsPlacement}); !h {
					WriteJSONError(w, r, http.StatusInternalServerError, writeErrorText(r, err))
				}
				return
			}
		}
		// gitops.ReadTenantFile: an unresolvable symlink (dangling, looping)
		// reads as missing — there is no tenant to merge recipes into.
		raw, err := gitops.ReadTenantFile(filePath)
		if errors.Is(err, fs.ErrNotExist) {
			WriteJSONError(w, r, http.StatusNotFound, "tenant not found: "+tenantID)
			return
		}
		if errors.Is(err, confd.ErrNotRegularFile) {
			writeTenantFileNotRegular(w, r, tenantID)
			return
		}
		if err != nil {
			// The judgement above refuses a tenant file that cannot be read
			// (TargetUnreadableError), so this is a file that broke after it
			// — a server-side failure, not a classification of the file.
			WriteJSONError(w, r, http.StatusInternalServerError, writeErrorText(r, err))
			return
		}

		// #2373 review F1: a file threshold-exporter rejects is answered by
		// GET without custom_alerts, so a client's list was not built from
		// the file's real recipes — merging it in would replace them. Refused
		// before the base hash check: a matching hash proves only that the
		// client read THIS file, not that it saw its recipes. The in-lock
		// base-hash precondition (Writer.Put, PutPR) compares the same bytes, so
		// `raw` is the base.
		// #3064: a git-managed tenant is not written through the API. GET
		// shows it no custom_alerts and no source_hash, so no edit can be
		// based on them — and the conflict answer below would hand out the
		// hash of a file GET does not show. Before the loadability check: a
		// file that is not YAML is git-managed (its shape cannot be told).
		if h, _ := writeErr(w, r, d, gitops.CheckAPIManaged(tenantID, raw), errCtx{accept: kindsOf(errkind.TenantGitManaged)}); h {
			return
		}
		var notLoadable *tenantFileNotLoadableError
		if err := checkPartialWriteBase(tenantID, raw); errors.As(err, &notLoadable) {
			writeTenantFileNotLoadable(w, r, notLoadable)
			return
		}

		// Optimistic concurrency (Reef 3): reject if the file moved under us.
		// This is the CHEAP check — it runs outside the writer's lock, so it
		// can only catch a base that was already stale when the request
		// arrived. It exists to reject those before they consume a write
		// admission slot; the authoritative comparison happens inside the lock
		// in Writer.Put or PutPR below (BaseHash), which is what closes
		// the read→write window this comment previously recorded as a
		// remaining TOCTOU (F4).
		//
		// The two checks share one base: `raw` is both what this hash is
		// computed over and what `merged` is built from, so the in-lock check
		// passing proves the merge base was still current at commit time.
		//
		// #3064: that is why merging OUTSIDE the writer lock is safe, and why
		// the whole-file hash is the right token. `raw` is API-shaped (checked
		// above), so the file holds this tenant and nothing else: the hash
		// covers exactly this tenant's content, and the in-lock comparison
		// (Writer.Put or PutPR, which also refuses a file git-managed by then)
		// proves the bytes committed are `raw` with only `_custom_alerts`
		// changed — no other tenant's content is in them to be overwritten.
		currentHash := cfg.ComputeSourceHash(raw)
		if baseHash != currentHash {
			// The table's PreconditionFailed answer (#3202), with the
			// current hash: raw is API-shaped (checked above), so GET shows it.
			spec := kindSpecOf(errkind.PreconditionFailed)
			writeKindAnswer(w, r, spec, spec.RetryAfterS, ErrorResponse{
				Error: msgPreconditionRefresh,
				Extra: map[string]any{"current_source_hash": currentHash},
			})
			return
		}

		// Comment-preserving AST merge (Reef 1 / Reef 2). A merge error means
		// the EXISTING tenant file is malformed (not a document / no
		// `tenants.<id>` mapping) — a server-state issue, not the client's
		// (valid JSON) input. Surface 500, not a misleading 400 (self-review
		// G4, consistent with the unparseable-merged 500 below).
		merged, err := customalerts.MergeCustomAlerts(string(raw), tenantID, req.CustomAlerts)
		if err != nil {
			// The text describes the tenant file's content, not the
			// server (#1700): its own code, so it is not withheld.
			// #2903: the decode error's text may quote another tenant's
			// value (the file can be shared); it goes to the log only.
			slog.Warn("custom alerts: cannot merge into the tenant file", "tenant", tenantID, "error", err)
			WriteKind(w, r, errkind.TenantFileDecode,
				"internal error: cannot merge into the tenant file (the details are in the server log)")
			return
		}
		// #2903: the re-encode must change nothing but `_custom_alerts`.
		edit := partialEdit{key: "_custom_alerts", set: len(req.CustomAlerts) > 0}
		r = withTenantNames(r, d) // #3039: which other tenants the refusals below may name
		if err := verifyPartialWrite(raw, []byte(merged), tenantID, []partialEdit{edit}, gitops.TenantNamesOf(r.Context())); errors.As(err, &notLoadable) {
			writeTenantFileNotLoadable(w, r, notLoadable)
			return
		}

		// Pre-validate for STRUCTURED violations (Reef 4): the S5 validator
		// runs over the whole array, so a pre-existing bad recipe also
		// surfaces here — return all of them by name/index so the UI can
		// point at the offending rule, not just reject opaquely.
		var mcfg cfg.ThresholdConfig
		if err := yaml.Unmarshal([]byte(merged), &mcfg); err != nil {
			// The merge produces YAML via the encoder, so this should be
			// unreachable — if it fires, our merge logic is at fault (a
			// server bug), not the client's input. Fail-fast as 500, not a
			// misleading 400.
			// The text describes the tenant file's content, not the
			// server (#1700): its own code, so it is not withheld.
			slog.Warn("custom alerts: merged config is not parseable", "tenant", tenantID, "error", err)
			WriteKind(w, r, errkind.TenantFileDecode,
				"internal error: merged config is not parseable (the details are in the server log)")
			return
		}
		if viol := cfg.ValidateTenantCustomAlerts(tenantID, mcfg.Tenants[tenantID], cfg.MaxCustomRecipesDefault); len(viol) > 0 {
			violations := make([]Violation, 0, len(viol))
			for _, v := range viol {
				violations = append(violations, Violation{Field: "_custom_alerts", Reason: v})
			}
			WriteValidationErrors(w, r, violations)
			return
		}

		// B2-wide eol-expansion guard (ADR-105 §8): block writes that GROW usage
		// of an end-of-life recipe, without collateral-blocking edits to existing
		// or unrelated recipes (the outage-hostage failure mode). This handler-level
		// check returns STRUCTURED Violations (portal-friendly) and runs first; the
		// shared gitops.Writer.validate enforces the same guard for PutTenant +
		// batch full-config writes (which never pass through here), so every
		// tenant-api write path is covered.
		currentAlerts, err := customalerts.Extract(string(raw), tenantID)
		if err != nil {
			// The text describes the tenant file's content, not the
			// server (#1700): its own code, so it is not withheld.
			slog.Warn("custom alerts: cannot read current custom alerts", "tenant", tenantID, "error", err)
			WriteKind(w, r, errkind.TenantFileDecode,
				"internal error: cannot read current custom alerts (the details are in the server log)")
			return
		}
		if viol := customalerts.EolExpansionViolations(currentAlerts, req.CustomAlerts); len(viol) > 0 {
			violations := make([]Violation, 0, len(viol))
			for _, v := range viol {
				violations = append(violations, Violation{Field: "_custom_alerts", Reason: v})
			}
			WriteValidationErrors(w, r, violations)
			return
		}

		// Commit via the shared writer (re-validates schema + custom alerts,
		// attributes the commit to the operator).
		put := gitops.PutRequest{TenantID: tenantID, Author: rbac.RequestEmail(r), Body: merged, BaseHash: baseHash}
		if d.prWritePath() {
			// ADR-301: a branch and a PR/MR, as PUT /tenants/{id}. `raw` is
			// this server's copy; a base that moved on is the in-lock 409.
			put.Check = prTreeJudge(d, rbac.RequestPrincipal(r)).stateCheck(tenantID, gate)
			putTenantPR(d, w, r, "Update "+tenantID+" custom alerts", put, func(w http.ResponseWriter, resp PutTenantResponse) {
				writeJSON(w, http.StatusOK, PutCustomAlertsResponse{
					Status: resp.Status, TenantID: tenantID, SourceHash: baseHash,
					PRURL: resp.PRURL, PRNumber: resp.PRNumber, Message: resp.Message, Warnings: resp.Warnings,
				})
			})
			return
		}
		put.Check = directTreeJudge(d.RBAC, d.TenantOrg, rbac.RequestPrincipal(r)).stateCheck(tenantID, gate)
		// #3054: one write attempt, counted by the answer it gets.
		attempt := d.startWriteAttempt(w, r)
		defer attempt.end()
		w = attempt
		if d.hooks.afterWriteGates != nil {
			d.hooks.afterWriteGates()
		}
		notices, err := d.Writer.Put(r.Context(), put)
		if err != nil {
			if writeCustomAlertsWriteError(w, r, d, tenantID, err) {
				attempt.fault = true
			}
			return
		}

		writeJSON(w, http.StatusOK, PutCustomAlertsResponse{
			Status:     "success",
			TenantID:   tenantID,
			SourceHash: cfg.ComputeSourceHash([]byte(merged)),
			Warnings:   notices,
		})
	}).WithBaseHash(Required, "Optimistic concurrency (#4800): the source_hash GET /tenants/{id} returned. 409 if the file changed since; 400 when absent, malformed or given on two lines")
}

// writeCustomAlertsWriteError answers a PUT …/custom-alerts whose
// Writer.Put failed. It always writes the answer; fault reports a
// failure that is the server's (#3054).
func writeCustomAlertsWriteError(w http.ResponseWriter, r *http.Request, d *Deps, tenantID string, err error) (fault bool) {
	// The base moved between the pre-check above and the lock: the same
	// envelope as that pre-check, so a client cannot tell which of the two
	// rejected it — only that it must re-read and retry. No ErrForgeDegraded:
	// it comes only from the in-lock base fetch of the PR-mode writes, which
	// putTenantPR answers. #1700 / #1535: the fallback is
	// PutTenant's — 400 with the error's own text only when it is about the
	// request, else the server's 500 (#3054: counted as an error).
	_, fault = writeErr(w, r, d, err, errCtx{
		accept:   kindsDirectWrite.with(errkind.FreshBaseScope),
		fallback: fallbackWrite,
		tenantID: tenantID,
	})
	return fault
}
