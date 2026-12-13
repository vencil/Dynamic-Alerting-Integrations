package handler

// --- One refusal sequence for PUT, /diff and /validate (#3062) -----------
//
// PUT /tenants/{id}, POST /tenants/{id}/diff and POST /tenants/{id}/validate
// answer the same question — would this body be written, and as what? — so
// they refuse it by ONE sequence, in PUT's order, written once:
//
//  1. planPut, in the handler, on the serving tree: the id; the write
//     scope on {id} as the file holds it now (requireOrgWriteAt's rule);
//     {id}'s file not a regular file; the X-DA-Base-Hash precondition's
//     shape, and a masked /diff caller asking for one; the body (read here
//     for all three, as PUT reads it: #4768); the write scope on {id} as
//     the body proposes it; the body changing {id}'s environment/domain
//     labels without platform admin (ADR-027 §7, label_guard.go); a
//     masked-credential placeholder (#1560); a base hash in PR mode (501).
//     The precondition itself is judged in step 2, after the git-managed
//     refusal — for the previews too.
//  2. gitops: the body-only pre-flight (validateBodyOnly — among others, the
//     body must be API-shaped: tenants.{id} and no other tenant, #3064), then
//     resolvePut on the tree the write replaces: the tenant file's
//     resolution (#1673, #2078, #2939); a git-managed tenant refused (#3064,
//     409 TENANT_GIT_MANAGED); validation. PUT runs it in the Writer — under
//     its lock on the serving tree (direct mode), or on the fresh base (PR
//     mode) — and the previews on the serving tree without a lock
//     (gitops.PreviewPut).
//
// Only the tree step 2 reads differs. A preview's refusal is PUT's, with the
// same status and body: /diff answers it as PUT does (planPut writes it, and
// writePutDirectError), /validate as its verdict — valid: false with the
// same text (validateWarnings), its convention for every refusal that is not
// about the request itself (the id, the body's size).
//
// ⛔ ORDER IS PART OF THE ANSWER. A check that runs earlier in one endpoint
// than in PUT answers a question PUT never answers. No endpoint has a check of
// its own here.
//
// Two places where a preview cannot be PUT, by design:
//
//   - /diff for a caller who may read {id} but not write it: the {id} write
//     scope refusing is not a 403 there but the masked preview (#1560): PUT
//     refuses that caller before anything else, which the caller knows. The
//     rest of the sequence runs unchanged (the proposed scope on {id} aside,
//     which only asks again what was refused); a git-managed tenant is the
//     same 409 TENANT_GIT_MANAGED its GET marks with managed_by: git.
//   - PR mode: PUT runs step 2 on the fresh base, under the writer lock;
//     the serving tree may lag it (#1718). /diff previews on the serving tree,
//     as it must to diff anything; /validate runs step 2's body-only part
//     only (gitops.DryRunValidateBodyOnly), so it never refuses on a stale
//     tree what the PR would accept — a git-managed tenant included.
//
// After the sequence, /diff decides what it may SHOW: for a masked preview,
// nothing it cannot mask with certainty. The file it shows is API-shaped —
// the tenant's own — or the sequence refused it (#3064).

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strings"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/errkind"
	"github.com/vencil/tenant-api/internal/gitops"
	"github.com/vencil/tenant-api/internal/httphdr"
	"github.com/vencil/tenant-api/internal/rbac"
)

// putEndpoint names the endpoint a planPut runs for.
type putEndpoint int

const (
	endpointPut putEndpoint = iota
	endpointValidate
	endpointDiff
)

// putPlan is what planPut established about a request: the body, and what
// the gates judged on it (for PR mode's re-judgement on the fresh base).
type putPlan struct {
	tenantID string
	body     string
	// baseHash is the X-DA-Base-Hash precondition, "" when none was asked:
	// the write gates on it, and so does its preview (#4768).
	baseHash string
	// r is the request carrying the #2405 bit (withReplaceUnparseable) and
	// the caller's TenantNames (withTenantNames): every later step reads
	// them from here.
	r *http.Request
	// masked: /diff only, the caller may not write {id} (see the file
	// comment).
	masked bool
	// gatePre, gatePost: what the write scope gates judged, passed down to
	// the verdict under the writer lock (tree_judge.go).
	gatePre, gatePost writeGate
}

// planPut runs step 1 of the sequence (see the file comment). Refusals of
// the request itself — the id, a malformed X-DA-Base-Hash, the body's size,
// a base hash PR mode cannot honour — go to rw;
// every other refusal goes to verdict (rw for PUT and /diff, a
// verdictCapture for /validate). ok is false once a refusal was written.
func planPut(rw, verdict http.ResponseWriter, r *http.Request, d *Deps, ep putEndpoint) (*putPlan, bool) {
	tenantID := PathID(r)
	p := &putPlan{tenantID: tenantID}

	// ADR-027 §7: org-scope-aware write gate, BEFORE the body is
	// read, so a denied caller triggers no side effect and learns nothing
	// from policy-violation details. Judged once (a second OrgAllowed would
	// count a second scope denial).
	var allowed bool
	p.gatePre, allowed = orgWriteAt(r, d, tenantID)
	if !allowed {
		if ep != endpointDiff {
			WriteJSONErrorWithCode(verdict, r, http.StatusForbidden, errcode.Forbidden, orgWriteDeniedText(tenantID))
			return nil, false
		}
		p.masked = true // #1560: canSeeCredentials is this very predicate
		if _, lines := httphdr.Line(r, BaseHashHeader); lines > 0 {
			// A caller who may not write {id} is shown no source_hash
			// (#1560): judging a hash it guessed would confirm a guess of
			// the masked credentials. Any X-DA-Base-Hash, however many
			// lines or whatever its value, gets the 403 PUT gives this
			// caller at this same gate.
			WriteJSONErrorWithCode(verdict, r, http.StatusForbidden, errcode.Forbidden, orgWriteDeniedText(tenantID))
			return nil, false
		}
	}
	// #2477: a tenant file that is not a regular file is refused here, at
	// once (409, config_error not_regular_file), before any step touches
	// it. A new tenant (no file yet) and every other resolve outcome go on.
	if existing, err := confd.ResolveTenantFile(d.ConfigDir, tenantID); err == nil {
		if errors.Is(confd.CheckRegularFile(existing), confd.ErrNotRegularFile) {
			writeTenantFileNotRegular(verdict, r, tenantID)
			return nil, false
		}
	}

	// #4768: the request, read here once for the three endpoints, so a
	// preview reads exactly what PUT reads: the X-DA-Base-Hash precondition,
	// then the body — the tenant YAML as PUT writes it, whatever the
	// Content-Type says.
	baseHash, ok := readBaseHashHeader(rw, r)
	if !ok {
		return nil, false
	}
	p.baseHash = baseHash
	raw, ok := readLimitedBody(rw, r, d)
	if !ok {
		return nil, false
	}
	body := string(raw)
	p.body = body

	// #1597 follow-up: the gate above authorized against the tenant's
	// metadata AS IT IS ON DISK; the body can move it into an
	// environment/domain the caller does not administer, so the PROPOSED
	// state is authorized too. A masked /diff caller was refused the write
	// already.
	if !p.masked {
		if p.gatePost, ok = requireOrgWriteProposedAt(verdict, r, d, tenantID, rbac.PermWrite, body); !ok {
			return nil, false
		}
		// ADR-027 §7: the environment/domain labels decide the scope gates
		// above, so only a platform administrator changes them
		// (label_guard.go). After the scope gates: a caller they refuse
		// learns nothing more here. An early refusal only: the verdict that
		// counts is taken under the writer lock (tree_judge.go).
		if !requireLabelsUnchangedAt(verdict, r, d, tenantID, scopeLabelsOnTree(d.ConfigDir, tenantID), p.gatePost.pair) {
			return nil, false
		}
	}
	// #1560: a masked-credential placeholder written back is a 400.
	if err := gitops.PlaceholderPreflight(body); err != nil {
		writePlaceholderError(verdict, r, err)
		return nil, false
	}

	// A base hash cannot mean anything in PR mode. PR mode writes on a
	// feature branch and then restores the working tree to base, so the file
	// a hash could be checked against is the BASE version — a second write
	// quoting the same hash would pass while an unmerged PR already carries a
	// change to that tenant. Refused rather than ignored: the caller could
	// not tell an ignored precondition from a met one. A refusal of the
	// request itself, so /validate answers it as this 501 too.
	if p.baseHash != "" && d.prWritePath() {
		WriteJSONError(rw, r, http.StatusNotImplemented,
			"X-DA-Base-Hash is not supported in PR write-back mode: the on-disk file "+
				"tracks the base branch, so it cannot witness a pending PR's change")
		return nil, false
	}

	// #2405: replacing a current file that cannot be parsed needs write
	// permission on all tenants; the bit is read where the file is (step 2).
	// #3039: which other tenants a validation message may name.
	p.r = withTenantNames(withReplaceUnparseable(r, d), d)
	return p, true
}

// preview runs step 2 on the serving tree, without a lock
// (gitops.PreviewPut): what PUT would write, or its refusal — errs the
// validation set PUT wraps in ErrValidation, err any earlier refusal. It
// runs the direct-mode PUT's verdict under the lock too (tree_judge.go), so
// the preview is refused where and as the write would be — except for a
// masked /diff, whose caller may not write the tenant and is shown the
// change, not judged on it.
func (p *putPlan) preview(d *Deps) (gitops.PutResolution, []string, error) {
	var check gitops.TreeCheck
	if !p.masked {
		check = p.directTreeCheck(d)
	}
	return previewWriter(d).PreviewPut(p.r.Context(), p.tenantID, p.body, p.baseHash, check)
}

// directTreeCheck is the verdict a direct-mode PUT takes under the writer
// lock on the serving tree (tree_judge.go), for this plan's caller.
func (p *putPlan) directTreeCheck(d *Deps) gitops.TreeCheck {
	return directTreeJudge(d.RBAC, d.TenantOrg, rbac.RequestPrincipal(p.r)).putTreeCheck(p.tenantID, p.body, p.gatePre, p.gatePost)
}

// previewWriter is d.Writer, or for handler-test literals that set only
// ConfigDir a Writer on it: the same checks, without the production
// Writer's shared read walk and its stuck-walk breaker. Production always
// wires d.Writer (cmd/server/main.go).
func previewWriter(d *Deps) *gitops.Writer {
	if d.Writer != nil {
		return d.Writer
	}
	return gitops.NewWriter(d.ConfigDir, "")
}

// validationError is the error PUT's writer returns for a validation set.
func validationError(errs []string) error {
	return fmt.Errorf("%w: %s", gitops.ErrValidation, strings.Join(errs, "; "))
}

// writePutDirectError answers a direct-mode PUT whose write the Writer
// refused, and a /diff whose preview of it was refused (the same refusal,
// the same answer). fault reports a failure that is the server's (#3054).
func writePutDirectError(rw http.ResponseWriter, r *http.Request, d *Deps, tenantID string, err error) (fault bool) {
	// Custom alerts' answers, plus #1673: two files claim this tenant — the
	// request is well-formed, the on-disk state is ambiguous: 409, not the
	// fallback. A PreconditionError carries the refresh advice under
	// "message" (preconditionMessage).
	_, fault = writeErr(rw, r, d, err, errCtx{
		accept:              kindsDirectWrite.with(errkind.AmbiguousTenantFile, errkind.FreshBaseScope),
		fallback:            fallbackWrite,
		tenantID:            tenantID,
		preconditionMessage: true,
	})
	return fault
}

// verdictCapture is the http.ResponseWriter /validate hands planPut for its
// verdicts: the refusal PUT would write, kept to be read back as the
// dry-run's warnings (validateWarnings) — the same text, never a second
// copy of it.
type verdictCapture struct {
	header http.Header
	status int
	body   bytes.Buffer
}

func (c *verdictCapture) Header() http.Header {
	if c.header == nil {
		c.header = http.Header{}
	}
	return c.header
}

func (c *verdictCapture) WriteHeader(status int) {
	if c.status == 0 {
		c.status = status
	}
}

func (c *verdictCapture) Write(b []byte) (int, error) {
	if c.status == 0 {
		c.status = http.StatusOK
	}
	return c.body.Write(b)
}

// validateWarnings is /validate's rendering of the refusal c holds: its
// violations one per line ("field: reason", as the dry-run has always listed
// them), or else its error text.
func (c *verdictCapture) validateWarnings() []string {
	var env struct {
		Error      string      `json:"error"`
		Violations []Violation `json:"violations"`
	}
	// The response this handler wrote itself into c, not a request body (#4714).
	if err := json.Unmarshal(c.body.Bytes(), &env); err != nil || (env.Error == "" && len(env.Violations) == 0) { //nolint:forbidigo // our own captured response
		return []string{msgInternal}
	}
	if len(env.Violations) > 0 {
		out := make([]string, len(env.Violations))
		for i, v := range env.Violations {
			out[i] = v.Field + ": " + v.Reason
		}
		return out
	}
	return []string{env.Error}
}
