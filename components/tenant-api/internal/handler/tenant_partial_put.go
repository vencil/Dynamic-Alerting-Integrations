package handler

// The write of one part of a tenant's file — PUT …/custom-alerts, PUT
// …/routing — around that part's own merge: load and check the file the part
// is merged into (loadPartialBase), check that the merge changed nothing else
// (keepsTheRest), commit it (commitPartial).

import (
	"errors"
	"io/fs"
	"net/http"

	cfg "github.com/vencil/threshold-exporter/pkg/config"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/errkind"
	"github.com/vencil/tenant-api/internal/gitops"
	"github.com/vencil/tenant-api/internal/rbac"
)

// PartialWriteResponse is the success body of a write of one part of a
// tenant's file: PUT …/custom-alerts, PUT …/routing.
type PartialWriteResponse struct {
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
	// re-validates the whole merged document), not the part being saved: a
	// mysql_cpu-era file gets its author-facing migration signal here.
	// Also the key verdict on the write ("key verdict:" lines, ADR-205
	// §5), which never refuses it.
	Warnings []string `json:"warnings,omitempty"`
}

// loadPartialBase reads the file tenantID's part is merged into, and checks
// that baseHash is its hash. ok false: the answer was written.
func loadPartialBase(w http.ResponseWriter, r *http.Request, d *Deps, tenantID, baseHash string) (raw []byte, ok bool) {
	// Load the current tenant file (must exist — only an
	// existing tenant has a part to replace). #1673: resolve the tenant's actual
	// file instead of assuming the `.yaml` spelling.
	filePath, err := confd.ResolveTenantFile(d.ConfigDir, tenantID)
	switch {
	case errors.Is(err, confd.ErrTenantFileNotFound):
		WriteJSONError(w, r, http.StatusNotFound, "tenant not found: "+tenantID)
		return nil, false
	case errors.Is(err, confd.ErrAmbiguousTenantFile):
		WriteKind(w, r, errkind.AmbiguousTenantFile, err.Error())
		return nil, false
	case err != nil:
		WriteJSONError(w, r, http.StatusInternalServerError, err.Error())
		return nil, false
	}
	// #2477: a tenant file that is not a regular file is refused at once
	// (409, config_error not_regular_file) instead of being read — before
	// the tree is judged, exactly as PUT /tenants/{id} refuses it.
	if errors.Is(confd.CheckRegularFile(filePath), confd.ErrNotRegularFile) {
		writeTenantFileNotRegular(w, r, tenantID)
		return nil, false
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
			return nil, false
		}
	}
	// gitops.ReadTenantFile: an unresolvable symlink (dangling, looping)
	// reads as missing — there is no tenant to merge into.
	raw, err = gitops.ReadTenantFile(filePath)
	if errors.Is(err, fs.ErrNotExist) {
		WriteJSONError(w, r, http.StatusNotFound, "tenant not found: "+tenantID)
		return nil, false
	}
	if errors.Is(err, confd.ErrNotRegularFile) {
		writeTenantFileNotRegular(w, r, tenantID)
		return nil, false
	}
	if err != nil {
		// The judgement above refuses a tenant file that cannot be read
		// (TargetUnreadableError), so this is a file that broke after it
		// — a server-side failure, not a classification of the file.
		WriteJSONError(w, r, http.StatusInternalServerError, writeErrorText(r, err))
		return nil, false
	}

	// #2373 review F1: a file threshold-exporter rejects is answered by
	// GET without the part being replaced, so what a client sends was not
	// built from the file's real content — merging it in would replace
	// that. Refused
	// before the base hash check: a matching hash proves only that the
	// client read THIS file, not that it saw that part. The in-lock
	// base-hash precondition (Writer.Put, PutPR) compares the same bytes, so
	// `raw` is the base.
	// #3064: a git-managed tenant is not written through the API. GET
	// shows it neither the part nor a source_hash, so no edit can be
	// based on them — and the conflict answer below would hand out the
	// hash of a file GET does not show. Before the loadability check: a
	// file that is not YAML is git-managed (its shape cannot be told).
	if h, _ := writeErr(w, r, d, gitops.CheckAPIManaged(tenantID, raw), errCtx{accept: kindsOf(errkind.TenantGitManaged)}); h {
		return nil, false
	}
	var notLoadable *tenantFileNotLoadableError
	if err := checkPartialWriteBase(tenantID, raw); errors.As(err, &notLoadable) {
		writeTenantFileNotLoadable(w, r, notLoadable)
		return nil, false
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
	// proves the bytes committed are `raw` with only the edited keys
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
		return nil, false
	}
	return raw, true
}

// keepsTheRest checks that merged changes nothing of raw but edits, the keys
// of tenantID's block the write is about (#2903, verifyPartialWrite). false:
// the answer was written.
func keepsTheRest(w http.ResponseWriter, r *http.Request, d *Deps, tenantID string, raw []byte, merged string, edits ...partialEdit) bool {
	r = withTenantNames(r, d) // #3039: which other tenants the refusal may name
	var notLoadable *tenantFileNotLoadableError
	if err := verifyPartialWrite(raw, []byte(merged), tenantID, edits, gitops.TenantNamesOf(r.Context())); errors.As(err, &notLoadable) {
		writeTenantFileNotLoadable(w, r, notLoadable)
		return false
	}
	return true
}

// commitPartial commits merged as tenantID's file over the base baseHash
// names, or opens a PR/MR with it ("Update <tenant> <what>"), and answers.
func commitPartial(w http.ResponseWriter, r *http.Request, d *Deps, tenantID, what, merged, baseHash string, gate writeGate) {
	r = withTenantNames(r, d) // #3039: which other tenants the Writer's refusals may name
	// Commit via the shared writer (re-validates schema + custom alerts,
	// attributes the commit to the operator).
	put := gitops.PutRequest{TenantID: tenantID, Author: rbac.RequestEmail(r), Body: merged, BaseHash: baseHash}
	if d.prWritePath() {
		// ADR-301: a branch and a PR/MR, as PUT /tenants/{id}. the
		// merge base is this server's copy; one that moved on is the in-lock 409.
		put.Check = prTreeJudge(d, rbac.RequestPrincipal(r)).stateCheck(tenantID, gate)
		putTenantPR(d, w, r, "Update "+tenantID+" "+what, put, func(w http.ResponseWriter, resp PutTenantResponse) {
			writeJSON(w, http.StatusOK, PartialWriteResponse{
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
		if writePartialPutError(w, r, d, tenantID, err) {
			attempt.fault = true
		}
		return
	}

	writeJSON(w, http.StatusOK, PartialWriteResponse{
		Status:     "success",
		TenantID:   tenantID,
		SourceHash: cfg.ComputeSourceHash([]byte(merged)),
		Warnings:   notices,
	})
}

// writePartialPutError answers a PUT of a part of a tenant's file (commitPartial)
// whose Writer.Put failed. It always writes the answer; fault reports a
// failure that is the server's (#3054).
func writePartialPutError(w http.ResponseWriter, r *http.Request, d *Deps, tenantID string, err error) (fault bool) {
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
