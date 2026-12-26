package generator

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"sort"
	"strings"
	"sync/atomic"
	"time"

	"github.com/go-chi/chi/v5/middleware"
	"github.com/vencil/tenant-api/internal/gitops"
)

// ServiceReserve is the service's --deadline-reserve-seconds default: of
// the `deadline_ms` it is given, it keeps this much back for the caller
// (tenant-api's reconciliation and commit, ADR-203 §3). The chart does not
// override it.
const ServiceReserve = 5 * time.Second

// MinJudgeTime is the least time left at which a judgement is asked for:
// the service's reserve plus one second to judge in. With less, the write is
// refused as retryable (ReasonNoTime) without asking — the service would
// only answer `deadline` (ADR-203 §3; the reasons are listed in
// docs/design/conf-d-reading-and-writing.md §3).
const MinJudgeTime = ServiceReserve + time.Second

// FallbackDeadline is the request time assumed for a ctx that carries no
// deadline. Every write path has one (the request's, or an async task's
// --write-timeout); this only keeps a missing one from meaning "forever".
const FallbackDeadline = 30 * time.Second

// Gate is the gitops.WriteValidator of the generator container: it asks the
// service about every content-changing write and turns the answer into the
// write's fate (ADR-203 §4, §5).
type Gate struct {
	client *Client
	// policyPath is tenant-api's read-only copy of the deployment policy
	// file the service reads (--deploy-policy); "" when there is none.
	policyPath string
	rejections map[string]*atomic.Int64
	// minJudge is MinJudgeTime; a test seam (a test cannot wait seconds
	// for every deadline case).
	minJudge time.Duration
	// now is the clock the time left is read against (time.Now); a test
	// seam, so a deadline case does not depend on how fast the wall clock
	// runs under the test (#3846).
	now func() time.Time
}

// NewGate returns the Gate for client; policyPath as Gate.policyPath.
func NewGate(client *Client, policyPath string) *Gate {
	g := &Gate{client: client, policyPath: policyPath, rejections: map[string]*atomic.Int64{}, minJudge: MinJudgeTime, now: time.Now}
	for _, r := range RejectionReasons {
		g.rejections[r] = &atomic.Int64{}
	}
	return g
}

// Client is the service client the gate asks.
func (g *Gate) Client() *Client { return g.client }

// Rejections is how many writes were refused for each RejectionReasons
// reason (tenant_api_generator_rejections_total).
func (g *Gate) Rejections() map[string]int64 {
	out := make(map[string]int64, len(g.rejections))
	for r, n := range g.rejections {
		out[r] = n.Load()
	}
	return out
}

var (
	_ gitops.WriteValidator       = (*Gate)(nil)
	_ gitops.NormalizationRefuser = (*Gate)(nil)
	_ gitops.RenderedSplitRefuser = (*Gate)(nil)
	_ gitops.RoutingExplainer     = (*Gate)(nil)
)

// RefuseRenderedSplit is the refusal of a write whose split cannot be
// committed in this repository (gitops.RenderedSplitRefuser): its render
// config or layout puts the split where tenant-api must not write it.
// GENERATOR_REJECTED reason render_config, as the service's own refusal of
// a render config; not retryable, counted.
func (g *Gate) RefuseRenderedSplit(problem string) error {
	return g.reject(context.Background(), ReasonRenderConfig, problem+
		"; nothing was written — fix the render config (da-render.yaml) or where conf.d is in the repository")
}

// RefuseNormalized is the refusal of a write whose staged bytes are not the
// ones judged (gitops.NormalizationRefuser): GENERATOR_REJECTED reason
// normalized, counted.
func (g *Gate) RefuseNormalized(paths []string) error {
	return g.reject(context.Background(), ReasonNormalized, "git attributes (.gitattributes: eol, text or a filter) would commit other bytes than the ones the generator judged for "+
		strings.Join(paths, ", ")+"; nothing was written — send the content as git stores it, or change the attributes")
}

// ValidateWrites asks the service about files over base and returns a nil
// error only for a `pass` whose `validated` names exactly base, every file's
// bytes and the deployment policy file tenant-api reads (ADR-203 §4 "驗的和
// 寫的必須是同一份"), with that pass's key verdict (keyVerdict) and split
// (renderedSplit). A pass that does not match is judged once more; a second
// mismatch, or too little time to ask again, is a retryable refusal.
//
// Every request of a write asks for the split of the judged tree (`render`,
// #4570), the second attempt's too: the Writer commits it with the write. A
// preview's (gitops.IsPreview) does not — it commits nothing. A service
// without the capability refuses `render` (400): Status.ReadyForVerdicts
// requires it.
//
// The time given to the service is what is left of ctx's deadline.
func (g *Gate) ValidateWrites(ctx context.Context, base string, files []gitops.ProposedFile) (*gitops.Judgement, error) {
	deadline, ok := ctx.Deadline()
	if !ok {
		deadline = g.now().Add(FallbackDeadline)
	}
	writes := make([]Write, len(files))
	for i, f := range files {
		writes[i] = Write{Path: f.Path, Content: f.Content}
	}
	opts := ValidateOptions{Render: !gitops.IsPreview(ctx)}
	for attempt := 1; ; attempt++ {
		policy, err := g.policyHash()
		if err != nil {
			return nil, err
		}
		remaining := deadline.Sub(g.now())
		if remaining < g.minJudge {
			what := "judge the write"
			if attempt > 1 {
				what = "judge the write again after the generator judged other content than tenant-api would write"
			}
			return nil, g.reject(ctx, ReasonNoTime, fmt.Sprintf("%v of the request's time is left, too little to %s (at least %v is needed); retry", remaining.Round(time.Millisecond), what, g.minJudge))
		}
		v, err := g.client.Validate(ctx, base, writes, remaining, opts)
		if err != nil {
			if opts.Render && g.unsupported(ctx, err, CapabilityRender) {
				return nil, unavailable(ReasonGeneratorTooOld, "the generator does not take `render` (#4570): "+
					"its image predates it, so the split of conf.d tenant-api commits with every write cannot be made")
			}
			return nil, g.fromCallError(ctx, err)
		}
		switch v.Result {
		case ResultRejected:
			return nil, g.reject(ctx, v.Reason, "")
		case ResultFindings:
			// #1560 ⑤-b: only structured fields reach the platform log —
			// never a finding's message or its field, which quote what the
			// tenants wrote. The caller sees the findings
			// in the 422 (disclosedFindings, by RBAC); the CLI on its tree.
			slog.Info("generator: write refused with findings", "request_id", middleware.GetReqID(ctx),
				"base", base, "files", len(files), "verdict", v)
			return nil, g.findings(ctx, deadline, base, files, v)
		}
		code, problem := mismatch(v.Validated, base, files, policy)
		if code == "" {
			// Only this pass's key verdict: an earlier pass judged other
			// content.
			if err := g.refuseUnjudged(ctx, v.KeyVerdict, base, len(files)); err != nil {
				return nil, err
			}
			return &gitops.Judgement{KeyVerdict: keyVerdict(v.KeyVerdict), Rendered: renderedSplit(v.Rendered)}, nil
		}
		// #1560 ⑤-b: the code, never the text.
		slog.Warn("generator: the judged content is not what would be written", "request_id", middleware.GetReqID(ctx),
			"attempt", attempt, "problem", code)
		if attempt >= 2 {
			return nil, g.reject(ctx, ReasonMismatch, "the generator judged other content than tenant-api would write, twice: "+problem+"; retry")
		}
	}
}

// refuseUnjudged refuses a pass whose key verdict is missing or did not
// complete (ADR-205 §5: no fallback — neither taken unjudged nor
// judged by another key check). No verdict at all is a generator image
// older than that decision: the container is unavailable (ADR-203 §3). A
// verdict that did not complete refuses this write (keyVerdictReasons):
// retryable when time ran out, otherwise not. The service's message is
// neither passed on nor logged (#1560 ⑤-b: the log keeps structured fields
// only — KeyVerdict.LogValue); it can carry a platform path or a program's
// stderr.
func (g *Gate) refuseUnjudged(ctx context.Context, kv *KeyVerdict, base string, files int) error {
	if kv == nil {
		return unavailable(ReasonGeneratorTooOld, "the generator passed the write without a key "+
			"verdict: its image predates ADR-205 §5, so whether every key of the write is read "+
			"cannot be judged")
	}
	if kv.Status == gitops.KeyVerdictComplete {
		// Whether a finding refuses the write is the verdict's own `blocks`
		// (#3016), never re-derived here: an image that does not send it
		// cannot be relied on, as one that sends no verdict at all.
		for _, f := range kv.Findings {
			if f.Blocks == nil {
				return unavailable(ReasonGeneratorTooOld, "the generator sent a key verdict without "+
					"`blocks`: its image predates #3016, so which findings refuse the write cannot be read")
			}
		}
		return nil
	}
	slog.Info("generator: write refused, key verdict not completed", "request_id", middleware.GetReqID(ctx),
		"base", base, "files", files, "key_verdict", kv)
	r, ok := keyVerdictReasons[kv.Reason]
	if !ok {
		r = keyVerdictReasons["error"]
	}
	return g.reject(ctx, r.reason, r.message)
}

// keyVerdictLogReason is *reason* as the log may keep it (#1560 ⑤-b): a
// reason keyVerdictReasons knows, else "unknown" — a closed vocabulary,
// never the service's free text.
func keyVerdictLogReason(reason string) string {
	if _, ok := keyVerdictReasons[reason]; ok {
		return reason
	}
	return ReasonUnknown
}

// keyVerdictReasons maps the generator's reason for a key verdict that did
// not complete to the refusal's reason and message. An unknown reason (a
// newer generator) is refused as error.
var keyVerdictReasons = map[string]struct{ reason, message string }{
	"no_time": {ReasonKeyVerdictNoTime, "too little of the judgement's time was left for the key " +
		"verdict; retry"},
	"deadline": {ReasonKeyVerdictDeadline, "the judgement's time ran out before the key verdict " +
		"completed; retry"},
	// An image before ADR-205's 2026-10-30 revision yielded to a waiting
	// write: time, for the caller — a retry may complete.
	"preempted": {ReasonKeyVerdictDeadline, "the key verdict yielded to another write; retry"},
	"memory":    {ReasonKeyVerdictMemory, "the key verdict ran out of memory"},
	"error":     {ReasonKeyVerdictError, "the key verdict failed"},
	"platform_file": {ReasonKeyVerdictPlatformFile, "the write changes a platform file, whose keys " +
		"only a whole-tree verdict judges"},
}

// keyVerdict is a pass's complete key verdict as gitops has it (ADR-205
// §5): refuseUnjudged has refused every other. The service's
// message is not passed on.
func keyVerdict(kv *KeyVerdict) *gitops.KeyVerdict {
	out := &gitops.KeyVerdict{Status: gitops.KeyVerdictComplete, Truncated: kv.Truncated,
		Findings: make([]gitops.KeyFinding, len(kv.Findings))}
	for i, f := range kv.Findings {
		out.Findings[i] = gitops.KeyFinding{Severity: f.Severity, Kind: f.Kind, Key: f.Key,
			File: deref(f.File), Tenants: f.Tenants, Reason: deref(f.Reason), Hint: deref(f.Hint),
			SameSeriesAs: f.SameSeriesAs, Blocks: f.Blocks != nil && *f.Blocks}
	}
	return out
}

// renderedSplit is a pass's `rendered` as gitops commits it (#4570); nil
// when the service sent none (not asked, no render config at the base, or
// conf.d the repository root). The Client has already checked its shape
// (renderedProblem); gitops checks it against the repository
// (ErrRenderedSplitRefused).
func renderedSplit(r *Rendered) *gitops.RenderedSplit {
	if r == nil {
		return nil
	}
	out := &gitops.RenderedSplit{RenderConfig: r.RenderConfig, OutDir: r.OutDir,
		Files: make([]gitops.RenderedFile, len(r.Files))}
	for i, f := range r.Files {
		out.Files[i] = gitops.RenderedFile{Path: f.Path, Content: f.Content}
	}
	return out
}

func deref(s *string) string {
	if s == nil {
		return ""
	}
	return *s
}

// fromCallError is ValidateWrites' answer to a failed call: an
// *UnavailableError or *RejectedError as it came (a rejection is counted),
// a ctx that ended while waiting — deadline: the service did not answer in
// the time it was given, which only a wedged service does (ADR-203 §3), so
// VALIDATOR_UNAVAILABLE; cancelled: ctx's error, as every write path
// returns it.
func (g *Gate) fromCallError(ctx context.Context, err error) error {
	var rej *RejectedError
	if errors.As(err, &rej) {
		return g.reject(ctx, rej.Reason, rej.Message)
	}
	if isCtxErr(err) {
		if errors.Is(ctx.Err(), context.DeadlineExceeded) {
			return unavailable(ReasonUnreachable, "the generator did not answer before the request's deadline")
		}
		return err
	}
	return err
}

// ExplainRouting asks what tenant's routing is made of at commit base
// (gitops.RoutingExplainer). Errors as ValidateWrites', but none is counted
// as a write's refusal: nothing was to be written (gitops.WithPreview).
func (g *Gate) ExplainRouting(ctx context.Context, base, tenant string) (*gitops.ExplainedRouting, error) {
	ctx = gitops.WithPreview(ctx)
	deadline, ok := ctx.Deadline()
	if !ok {
		deadline = g.now().Add(FallbackDeadline)
	}
	remaining := deadline.Sub(g.now())
	if remaining < g.minJudge {
		return nil, g.reject(ctx, ReasonNoTime, "too little of the request's time is left to read the routing; retry")
	}
	v, err := g.client.Explain(ctx, base, tenant, remaining)
	if err != nil {
		if g.unsupported(ctx, err, CapabilityExplain) {
			return nil, unavailable(ReasonGeneratorTooOld, "the generator does not take `explain`: its image predates it")
		}
		return nil, g.fromCallError(ctx, err)
	}
	if v.Result == ResultRejected {
		return nil, g.reject(ctx, v.Reason, "")
	}
	return v.Explained, nil
}

// unsupported reports whether err, the answer to a request carrying an
// optional field, is a 400 from a service that does not list that field's
// capability: an image that predates it refuses the field as malformed, and
// that is the container being too old (503), not the write being invalid
// (422). Only a status that positively lacks the capability decides; one
// that cannot be read leaves err as it is.
func (g *Gate) unsupported(ctx context.Context, err error, capability string) bool {
	var rej *RejectedError
	if !errors.As(err, &rej) || rej.Reason != ReasonInvalidRequest {
		return false
	}
	st, serr := g.client.Status(ctx)
	return serr == nil && !st.Supports(capability)
}

// reject is the *RejectedError of reason, counted in
// tenant_api_generator_rejections_total — a write's refusal; a preview's
// (gitops.IsPreview) is not one, and is not counted.
func (g *Gate) reject(ctx context.Context, reason, message string) error {
	if gitops.IsPreview(ctx) {
		return &RejectedError{Reason: reason, Message: message}
	}
	if n, ok := g.rejections[reason]; ok {
		n.Add(1)
	} else {
		// A reason this tenant-api does not know (a newer service): kept as
		// its own text, counted under incomplete — no verdict was given.
		g.rejections[ReasonIncomplete].Add(1)
	}
	return &RejectedError{Reason: reason, Message: message}
}

// policyHash is the SHA-256 (lowercase hex) of tenant-api's copy of the
// deployment policy file, nil when there is none. A copy that cannot be read
// is POLICY_UNAVAILABLE: tenant-api cannot check what the service judged
// with.
func (g *Gate) policyHash() (*string, error) {
	if g.policyPath == "" {
		return nil, nil
	}
	data, err := os.ReadFile(g.policyPath)
	if err != nil {
		return nil, &UnavailableError{Code: CodePolicyUnavailable, Reason: ReasonPolicyUnreadable,
			Message: "tenant-api cannot read the deployment policy file (--deploy-policy): " + err.Error()}
	}
	sum := sha256.Sum256(data)
	h := hex.EncodeToString(sum[:])
	return &h, nil
}

// mismatch is ("", "") when v names exactly base, files and policy, else
// what differs: a code (mismatch* below, what the log keeps) and a text for
// the refusal's message.
func mismatch(v *Validated, base string, files []gitops.ProposedFile, policy *string) (code, text string) {
	if v == nil {
		return mismatchNothingNamed, "the answer names nothing it judged"
	}
	if v.BaseCommit != base {
		// The service's base_commit is its text: never repeated (#1560 ⑤-b).
		return mismatchBaseCommit, "the base commit judged is not " + base
	}
	if len(v.Files) != len(files) {
		return mismatchFileCount, fmt.Sprintf("%d file(s) judged, %d to write", len(v.Files), len(files))
	}
	judged := make(map[string]ValidatedFile, len(v.Files))
	for _, f := range v.Files {
		judged[f.Path] = f
	}
	for _, f := range files {
		j, ok := judged[f.Path]
		if !ok {
			return mismatchFileNotJudged, fmt.Sprintf("%s was not judged", f.Path)
		}
		sum := sha256.Sum256(f.Content)
		if j.Deleted || j.SHA256 != hex.EncodeToString(sum[:]) {
			return mismatchFileContent, fmt.Sprintf("%s was judged with other content", f.Path)
		}
	}
	switch {
	case policy == nil && v.PolicySHA256 == nil:
	case policy == nil:
		return mismatchPolicy, "the generator judged with a deployment policy file, tenant-api has none (--deploy-policy)"
	case v.PolicySHA256 == nil:
		return mismatchPolicy, "the generator judged without a deployment policy file, tenant-api has one (--deploy-policy)"
	case *policy != *v.PolicySHA256:
		return mismatchPolicy, "the generator judged with another deployment policy file than tenant-api reads"
	}
	return "", ""
}

// The codes of mismatch: a closed vocabulary, what the log keeps.
const (
	mismatchNothingNamed  = "nothing_named"
	mismatchBaseCommit    = "base_commit_differs"
	mismatchFileCount     = "file_count_differs"
	mismatchFileNotJudged = "file_not_judged"
	mismatchFileContent   = "file_content_differs"
	mismatchPolicy        = "policy_differs"
)

// findings builds the *FindingsError of a `findings` verdict: the findings
// that name a file or a tenant of this write are marked related and put
// first; then, if the time left allows another judgement, base is judged
// without the write and every finding it also reports is marked
// pre-existing (ADR-203 §4). The order and the marks only shape the message.
func (g *Gate) findings(ctx context.Context, deadline time.Time, base string, files []gitops.ProposedFile, v *Verdict) error {
	out := &FindingsError{}
	if v.RC != nil {
		out.RC = *v.RC
	}
	var configDir string
	if v.Findings != nil {
		configDir = v.Findings.ConfigDir
		out.Findings = append(out.Findings, v.Findings.Findings...)
	}
	paths, tenants := map[string]bool{}, map[string]bool{}
	for _, f := range files {
		paths[f.Path] = true
		for _, t := range f.Tenants {
			tenants[t] = true
		}
	}
	for i := range out.Findings {
		f := &out.Findings[i]
		f.Related = (f.File != nil && paths[*f.File]) || (f.Tenant != nil && tenants[*f.Tenant])
		f.PreExisting = nil
	}
	sort.SliceStable(out.Findings, func(i, j int) bool {
		return out.Findings[i].Related && !out.Findings[j].Related
	})
	// A preview (gitops.IsPreview) does not judge the base again: the marks
	// only shape the message, and a second judgement would double what a
	// preview asks of the generator.
	if remaining := deadline.Sub(g.now()); remaining >= g.minJudge && !gitops.IsPreview(ctx) {
		bv, err := g.client.Validate(ctx, base, nil, remaining)
		switch {
		case err != nil:
			slog.Info("generator: base not judged for the pre-existing marks", "request_id", middleware.GetReqID(ctx),
				"error", err)
		case bv.Result == ResultPass:
			out.ComparedWithBase = true
			mark(out.Findings, configDir, nil, "")
		case bv.Result == ResultFindings && bv.Findings != nil:
			out.ComparedWithBase = true
			mark(out.Findings, configDir, bv.Findings.Findings, bv.Findings.ConfigDir)
		}
	}
	return out
}

// mark sets PreExisting on every finding: whether before (the base's, read
// with baseDir as its config_dir) holds the same one.
func mark(findings []Finding, dir string, before []Finding, baseDir string) {
	seen := make(map[string]bool, len(before))
	for _, f := range before {
		seen[findingKey(f, baseDir)] = true
	}
	for i := range findings {
		pre := seen[findingKey(findings[i], dir)]
		findings[i].PreExisting = &pre
	}
}

// findingKey identifies a finding across two judgements. Each judgement
// runs in its own scratch tree, so that tree's path (config_dir) is
// replaced in the message first.
func findingKey(f Finding, configDir string) string {
	msg := f.Message
	if configDir != "" {
		msg = strings.ReplaceAll(msg, configDir, "<conf.d>")
	}
	s := func(p *string) string {
		if p == nil {
			return "\x00"
		}
		return *p
	}
	return strings.Join([]string{f.Kind, s(f.Tenant), s(f.Policy), s(f.File), s(f.Field), msg}, "\x1f")
}
