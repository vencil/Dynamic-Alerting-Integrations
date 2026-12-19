package handler

import (
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"path"
	"path/filepath"
	"strings"

	"github.com/vencil/tenant-api/internal/errkind"
	"github.com/vencil/tenant-api/internal/generator"
	"github.com/vencil/tenant-api/internal/gitops"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/threshold-exporter/pkg/confdname"
)

// msgGeneratorTooLarge is the text of GENERATOR_REJECTED reason too_large.
const msgGeneratorTooLarge = "the files this write produces are too large for the generator to judge in one request; " +
	"nothing was written — split the batch into smaller ones"

// disclosedFindings is what the caller of r is shown of a GENERATOR_FINDINGS
// refusal — the one visibility rule of the single write, the tenant batch
// and the group batch (sync and PR): every finding to a caller with write
// permission on all tenants (treePathsVisible); to anyone else only the
// findings related to the write that name nothing the caller cannot read
// (findingReadable), plus how many others were withheld. A finding
// elsewhere in the tree names other tenants and files (the disclosure rule
// of TENANT_TREE_UNREADABLE, #2939 D3a); a related one can still name a
// tenant the caller may not read — a group member reassigned to another
// org while the batch ran.
func disclosedFindings(d *Deps, r *http.Request, all []generator.Finding) ([]generator.Finding, int) {
	if d == nil {
		return []generator.Finding{}, len(all)
	}
	var p *rbac.VerifiedPrincipal
	if r != nil {
		p = rbac.RequestPrincipal(r)
	}
	if r != nil && treePathsVisible(d.RBAC, p) {
		return nonNilFindings(all), 0
	}
	names := tenantNamesFor(d.RBAC, d.TenantOrg, p)
	shown := make([]generator.Finding, 0, len(all))
	for _, f := range all {
		if f.Related && findingReadable(names, f) {
			shown = append(shown, f)
		}
	}
	return shown, len(all) - len(shown)
}

// findingReadable reports whether f names nothing names withholds: its
// tenant, and the tenant its file is named after (a file-only finding names
// its tenant that way). It is asked only for a caller who may not see the
// whole tree (disclosedFindings shows everything to the rest).
//
// The file's tenant is confdname.TenantNamedBy, the one name rule the
// exporter and da-guard use (#3206): `<id>.YAML` names `<id>`, and
// `a.yml.yaml` names `a.yml` (only the last extension is stripped).
//
// ⛔ A file that names NO tenant by that rule — a `_` platform file, a hidden
// or empty-stem name (`.yaml`, `.x.yaml`), anything without a YAML
// extension — is withheld. Such a file can hold any tenant's settings, so
// nothing here can say the caller may read what the finding quotes from it;
// only a caller who sees the whole tree gets it. (The hand-written rule this
// replaced passed some of these, `_defaults.yaml` among them, and withheld
// others by deriving a tenant like `.x` from them — fail-safe now means
// never passing what it could not attribute.)
func findingReadable(names gitops.TenantNames, f generator.Finding) bool {
	if f.Tenant != nil && *f.Tenant != "" && !names.Shown(*f.Tenant) {
		return false
	}
	if f.File != nil {
		base := path.Base(filepath.ToSlash(*f.File))
		if id, ok := confdname.TenantNamedBy(base); !ok || !names.Shown(id) {
			return false
		}
	}
	return true
}

func nonNilFindings(f []generator.Finding) []generator.Finding {
	if f == nil {
		return []generator.Finding{}
	}
	return f
}

// The client text of the generator's refusals (GENERATOR_REJECTED,
// GENERATOR_BUSY and the 503s) is one rule: a fixed sentence for the code, the reason as the
// client may see it (generator.ClientReason) — never the error's Message.
// Messages carry server and tree detail whatever their reason: tenant-api's
// own (socket paths, transport errors, an os.ReadFile error naming the
// policy path, a mismatch naming the file judged otherwise — in a group
// batch possibly a member the caller can no longer read) and the service's
// (internal_error is a Python repr; a rejected verdict's or a 400's message
// is its text as written); neither the client nor the log gets them. A list
// of reasons whose message is safe to show is a list that misses the next
// shape. The
// findings of a GENERATOR_FINDINGS refusal are the judgement itself and are
// disclosed by disclosedFindings, not here.
//
// No text sends the reader to the server log: it keeps the reason code
// only (#1560 ⑤-b).

// generatorRejectedText is the client text of GENERATOR_REJECTED and
// GENERATOR_BUSY (#3202: the retryable reasons).
func generatorRejectedText(e *generator.RejectedError) string {
	if e.Reason == generator.ReasonTooLarge {
		return msgGeneratorTooLarge
	}
	if text, ok := keyVerdictRejectedTexts[e.Reason]; ok {
		return text
	}
	head := "the route generator could not judge this write (" + generator.ClientReason(e.Reason) + "); nothing was written"
	if generator.Retryable(e.Reason) {
		head += " — retry"
	}
	return head
}

// keyVerdictRejectedTexts are the client texts of a write the generator
// passed but whose key verdict did not complete (ADR-038 decision 5): fixed
// sentences per reason, never the generator's message.
var keyVerdictRejectedTexts = map[string]string{
	generator.ReasonKeyVerdictNoTime: "the route generator passed this write, but too little time was left to judge " +
		"whether every key of it is read (key_verdict_no_time); nothing was written — retry",
	generator.ReasonKeyVerdictDeadline: "the route generator passed this write, but its time ran out before it judged " +
		"whether every key of it is read (key_verdict_deadline); nothing was written — retry",
	generator.ReasonKeyVerdictMemory: "the route generator passed this write, but judging whether every key of it is " +
		"read ran out of memory (key_verdict_memory); nothing was written",
	generator.ReasonKeyVerdictError: "the route generator passed this write, but judging whether every key of it is " +
		"read failed (key_verdict_error); nothing was written",
	generator.ReasonKeyVerdictPlatformFile: "this write changes a platform file, whose keys only a whole-tree judgement " +
		"can judge (key_verdict_platform_file); nothing was written",
}

// generatorUnavailableText is the client text of the generator's 503.
func generatorUnavailableText(e *generator.UnavailableError) string {
	what := "the route generator container cannot judge writes"
	if e.Code == generator.CodePolicyUnavailable {
		what = "the deployment policy file the route generator judges with is unusable"
	}
	return what + " (reason: " + generator.ClientReason(e.Reason) + "), so content-changing writes are refused; nothing was written"
}

// generatorRejectsBatch reports whether err is a refusal by the generator
// that a batch answers as a REJECTED batch — 422 with the BatchResponse /
// GroupBatchResponse shape every rejected batch has (#2900): findings, or a
// rejection that is not retryable. The retryable ones (429) and the
// container's 503s are ErrorResponse envelopes (writeErr, kindsGenerator).
func generatorRejectsBatch(err error) bool {
	var (
		found *generator.FindingsError
		rej   *generator.RejectedError
	)
	return errors.As(err, &found) || (errors.As(err, &rej) && !generator.Retryable(rej.Reason))
}

// generatorOpResult is op tenantID's result when the generator refused the
// whole batch (err): every op is refused with the same code; for findings,
// the message lists the ones that name this op's tenant — the rest are in
// the response's findings (generatorBatchFindings), or, in an async task's
// stored results, only counted. ok is false when err is not the
// generator's.
func generatorOpResult(tenantID string, err error) (BatchResult, bool) {
	k, ok := firstKind(err, kindsGenerator)
	if !ok {
		return BatchResult{}, false
	}
	var msg string
	switch k {
	case errkind.GeneratorFindings:
		var found *generator.FindingsError
		errors.As(err, &found)
		var mine []string
		for _, f := range found.Findings {
			if f.Tenant != nil && *f.Tenant == tenantID {
				mine = append(mine, f.Message)
			}
		}
		msg = fmt.Sprintf("the route generator refuses the configuration this batch would produce; nothing was written "+
			"(%d finding(s) in all, %d naming this tenant)", len(found.Findings), len(mine))
		if len(mine) > 0 {
			msg += ": " + strings.Join(mine, "; ")
		}
	case errkind.GeneratorRejectedRetryable, errkind.GeneratorRejected:
		var rej *generator.RejectedError
		errors.As(err, &rej)
		// #1560 ⑤-b: the typed error, never err (a wrapper logs its Error()
		// text): its LogValue keeps the code and reason only.
		slog.Warn("batch op refused: the generator gave no verdict", "tenant", tenantID, "error", rej)
		msg = generatorRejectedText(rej)
	default: // ValidatorUnavailable, PolicyUnavailable
		var unav *generator.UnavailableError
		errors.As(err, &unav)
		// #1560 ⑤-b: the typed error, never err (a wrapper logs its Error()
		// text): its LogValue keeps the code and reason only.
		slog.Error("batch op refused: the generator container cannot judge", "tenant", tenantID, "error", unav)
		msg = generatorUnavailableText(unav)
	}
	return BatchResult{TenantID: tenantID, Status: "error", Message: msg, Code: kindSpecOf(k).Code}, true
}

// generatorBatchFindings is the batch-level findings of a GENERATOR_FINDINGS
// rejection, as the caller may see them (disclosedFindings): nil when err
// is not one.
func generatorBatchFindings(d *Deps, r *http.Request, err error) (findings []generator.Finding, compared *bool, withheld int) {
	var found *generator.FindingsError
	if !errors.As(err, &found) {
		return nil, nil, 0
	}
	findings, withheld = disclosedFindings(d, r, found.Findings)
	c := found.ComparedWithBase
	return findings, &c, withheld
}

// rejectedByGenerator is the 422 rejected-batch body of a batch the
// generator refused (generatorRejectsBatch): results as given (every op
// refused with the generator's code), and for findings the batch-level list.
func rejectedByGenerator(d *Deps, r *http.Request, taskID string, results []BatchResult, err error) BatchResponse {
	resp := rejectedBatchResponse(taskID, results)
	resp.Findings, resp.FindingsComparedWithBase, resp.UnrelatedFindingsWithheld = generatorBatchFindings(d, r, err)
	return resp
}
