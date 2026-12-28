// Package generator is tenant-api's side of the generator container
// (ADR-203 §3–§6, #2903): the `da-tools generator-service` that judges every
// content-changing conf.d write with `generate-routes --validate --strict`,
// over HTTP/1.1 on a pod-internal Unix socket.
//
// Client speaks the service's three endpoints (POST /v1/validate,
// GET /v1/status, GET /metrics). Gate is the gitops.WriteValidator built on
// it: deadline propagation, the "judged = written" reconciliation, findings
// ordering and the pre-existing comparison, and the error each outcome maps
// to (errors.go). The request and answer shapes are defined in
// scripts/tools/ops/_gsvc_proto.py and _gsvc_child.py.
package generator

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"slices"
	"strings"
	"time"

	"github.com/vencil/tenant-api/internal/gitops"
)

// ScrapeTimeout bounds every call made while /metrics is being scraped
// (GET /v1/status for tenant_api_policy_available, GET /metrics for the
// da_generator_* families). The one place it is written.
const ScrapeTimeout = 2 * time.Second

// maxResponseBytes caps what is read of one response. The service starts
// with no --max-result-bytes above its ceiling (16 MiB, the default:
// _gsvc_proto.MAX_RESULT_BYTES_CEILING), and an answer adds at most
// _gsvc_proto.ANSWER_ENVELOPE_BYTES to the result it is made of; this must
// hold the sum, or a write the service passes is refused here as
// bad_response. tests/ops/test_generator_service_unit.py reads this constant and
// holds the two together (#4570).
const maxResponseBytes = 32 << 20

// Client talks to the generator service on its Unix socket.
type Client struct {
	socket string
	hc     *http.Client
}

// NewClient returns a Client for the service listening on socket.
func NewClient(socket string) *Client {
	tr := &http.Transport{
		DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
			var d net.Dialer
			return d.DialContext(ctx, "unix", socket)
		},
		// The service answers every request with Connection: close.
		DisableKeepAlives: true,
	}
	return &Client{socket: socket, hc: &http.Client{Transport: tr}}
}

// Socket is the path the client dials.
func (c *Client) Socket() string { return c.socket }

// Write is one entry of a validate request's `writes`.
type Write struct {
	Path    string
	Content []byte
}

// Validated is what the service judged (the response's `validated`).
type Validated struct {
	BaseCommit string          `json:"base_commit"`
	Files      []ValidatedFile `json:"files"`
	// PolicySHA256 is nil when the service runs without --policy.
	PolicySHA256 *string `json:"policy_sha256"`
}

// ValidatedFile is one judged write.
type ValidatedFile struct {
	Path    string `json:"path"`
	SHA256  string `json:"sha256"`
	Deleted bool   `json:"deleted"`
}

// Finding is one entry of the generator's `--findings-json` document
// (schema da-tools.findings/v1), plus the two marks Gate adds.
type Finding struct {
	Kind     string  `json:"kind"`
	Severity string  `json:"severity"`
	Blocks   string  `json:"blocks"`
	Tenant   *string `json:"tenant"`
	Policy   *string `json:"policy"`
	File     *string `json:"file"`
	Field    *string `json:"field"`
	Message  string  `json:"message"`
	// Related: the finding names a file or a tenant this write changes.
	Related bool `json:"related"`
	// PreExisting: the same finding is reported on the base commit without
	// this write. nil when the base was not judged (see
	// FindingsError.ComparedWithBase).
	PreExisting *bool `json:"pre_existing,omitempty"`
}

// FindingsDoc is the `findings` document of a verdict.
type FindingsDoc struct {
	Schema    string    `json:"schema"`
	ConfigDir string    `json:"config_dir"`
	ExitCode  int       `json:"exit_code"`
	Findings  []Finding `json:"findings"`
}

// Verdict is a 200 answer of POST /v1/validate. The answer carries no free
// text (#3961): every message tenant-api shows is built from Reason.
type Verdict struct {
	Result    string       `json:"result"` // pass | findings | rejected
	Reason    string       `json:"reason"` // when rejected
	RC        *int         `json:"rc"`
	Findings  *FindingsDoc `json:"findings"`
	Validated *Validated   `json:"validated"`
	// KeyVerdict is the key verdict on a pass (ADR-205 §5); nil
	// from a service that predates it.
	KeyVerdict *KeyVerdict `json:"key_verdict"`
	// Rendered is the split of the judged tree (#4570) on a pass asked to
	// render (ValidateOptions.Render) whose key verdict completed. nil when
	// not asked, on any other result, when the base commit has no render
	// config, and when conf.d is the repository root — the caller decides
	// what a nil means for its write. ⚠️ A service that predates render
	// never answers it: it refuses a request carrying `render` as malformed
	// (400 → *RejectedError ReasonInvalidRequest, not retryable), so send
	// Render only to a service whose Status.SupportsRender is true.
	Rendered *Rendered `json:"rendered"`
	// Explained answers Client.Explain; nil when the tree cannot be read or
	// declares no such tenant, and on every judgement.
	Explained *gitops.ExplainedRouting `json:"explained"`
}

// Rendered is a verdict's `rendered`: `da-guard confd-split --render-config`
// of the tree judged, as the repository's CI check re-splits it. Every path
// is relative to the service's --repo, the frame its --config-subdir is in.
type Rendered struct {
	// RenderConfig is the render config read from the base commit.
	RenderConfig string `json:"render_config"`
	// OutDir is where da-guard writes the split (its fixed convention,
	// `--print out_dir`), never a value tenant-api holds.
	OutDir string `json:"out_dir"`
	// Files is every file of OutDir, sorted by path.
	Files []RenderedFile `json:"files"`
}

// RenderedFile is one file of a Rendered. Content is decoded from the
// wire's `content_b64`; SHA256 is the service's hex digest of it.
type RenderedFile struct {
	Path    string `json:"path"`
	Content []byte `json:"content_b64"`
	SHA256  string `json:"sha256"`
}

// ValidateOptions are the optional fields of a validate request.
type ValidateOptions struct {
	// Render asks for the split of the judged tree on a pass (#4570):
	// Verdict.Rendered. Only for a service whose Status.Supports it is
	// true: an older one answers 400 (ReasonInvalidRequest).
	Render bool
	// explain asks what this tenant's routing is made of instead of judging
	// writes (Client.Explain).
	explain string
}

// CapabilityRender is the GET /v1/status `capabilities` entry of a service
// that takes `render` (#4570; _gsvc_proto.CAPABILITIES).
const CapabilityRender = "render"

// CapabilityExplain is the entry of a service that takes `explain`
// (ADR-203 §10): Client.Explain.
const CapabilityExplain = "explain"

// renderedProblem is why r is not a split tenant-api may commit as is, or
// "": RenderConfig and OutDir clean relative paths (gitops.CleanRelPath), every file a clean
// relative path below OutDir, sorted, none twice, its sha256 that of its
// content.
func renderedProblem(r *Rendered) string {
	if !gitops.CleanRelPath(r.RenderConfig) || !gitops.CleanRelPath(r.OutDir) {
		return "a rendered render_config or out_dir that is not a clean relative path"
	}
	prev := ""
	for i, f := range r.Files {
		if !gitops.CleanRelPath(f.Path) || !strings.HasPrefix(f.Path, r.OutDir+"/") {
			return "a rendered file path that is not a clean relative path below out_dir"
		}
		if i > 0 && f.Path <= prev {
			return "rendered files not sorted by path, or one twice"
		}
		prev = f.Path
		if sum := sha256.Sum256(f.Content); hex.EncodeToString(sum[:]) != f.SHA256 {
			return "a rendered file's sha256 is not that of its content"
		}
	}
	return ""
}

// KeyVerdict is a pass's `key_verdict`: status complete or not_completed
// (with reason), findings when complete, truncated the findings not sent.
type KeyVerdict struct {
	Status    string       `json:"status"`
	Reason    string       `json:"reason"`
	Tenants   int          `json:"tenants"`
	Seconds   float64      `json:"seconds"`
	Findings  []KeyFinding `json:"findings"`
	Truncated int          `json:"truncated"`
}

// KeyFinding is one finding of a KeyVerdict.
type KeyFinding struct {
	Severity string   `json:"severity"`
	Kind     string   `json:"kind"`
	Key      string   `json:"key"`
	File     *string  `json:"file"`
	Tenants  []string `json:"tenants"`
	Reason   *string  `json:"reason"`
	// Hint (#3829): a retired key's hint, naming what replaces it or
	// saying to delete it; nil for any other finding, and from a generator image
	// before it sent one.
	Hint *string `json:"hint"`
	// SameSeriesAs: the other keys of a series_collision; nil for any other
	// finding, and from a generator image before it sent one.
	SameSeriesAs []string `json:"same_series_as"`
	// Blocks is the shared verdict's own answer to whether this finding
	// refuses a write (da-guard key-verdict's `blocks`, #3016); nil from a
	// generator image before it sent one.
	Blocks *bool `json:"blocks"`
}

// errorBody is the service's non-200 JSON body: closed codes only (#3961).
type errorBody struct {
	Error  string `json:"error"`
	Reason string `json:"reason"`
}

// Validate asks the service to judge base with writes, giving it remaining
// as the caller's time left (`deadline_ms`). A 200 is a Verdict; every other
// answer is an error from errors.go: 503 → *UnavailableError with the
// service's code and reason, 413 → *RejectedError (ReasonTooLarge), 400 →
// *RejectedError (ReasonInvalidRequest), anything unreadable or unreachable
// → *UnavailableError (VALIDATOR_UNAVAILABLE). A ctx that ends first is
// returned as ctx's error, wrapped. opts, at most one, sets the request's
// optional fields (ValidateOptions); none sends none of them.
func (c *Client) Validate(ctx context.Context, base string, writes []Write, remaining time.Duration, opts ...ValidateOptions) (*Verdict, error) {
	type wireWrite struct {
		Path       string `json:"path"`
		ContentB64 string `json:"content_b64"`
	}
	if len(opts) > 1 {
		return nil, unavailable(ReasonInternal, "encode the validate request: more than one ValidateOptions")
	}
	var opt ValidateOptions
	if len(opts) == 1 {
		opt = opts[0]
	}
	req := struct {
		BaseCommit string      `json:"base_commit"`
		Writes     []wireWrite `json:"writes"`
		DeadlineMS int64       `json:"deadline_ms"`
		Render     bool        `json:"render,omitempty"`
		Explain    string      `json:"explain,omitempty"`
	}{BaseCommit: base, Writes: make([]wireWrite, 0, len(writes)), DeadlineMS: remaining.Milliseconds(), Render: opt.Render, Explain: opt.explain}
	if req.DeadlineMS < 0 {
		req.DeadlineMS = 0
	}
	for _, w := range writes {
		req.Writes = append(req.Writes, wireWrite{Path: w.Path, ContentB64: base64.StdEncoding.EncodeToString(w.Content)})
	}
	body, err := json.Marshal(req)
	if err != nil {
		return nil, unavailable(ReasonInternal, "encode the validate request: "+err.Error())
	}
	status, raw, err := c.do(ctx, http.MethodPost, "/v1/validate", body)
	if err != nil {
		return nil, err
	}
	switch status {
	case http.StatusOK:
		var v Verdict
		if err := json.Unmarshal(raw, &v); err != nil {
			return nil, unavailable(ReasonBadResponse, "the validate answer is not JSON: "+err.Error())
		}
		if v.Rendered != nil {
			if prob := renderedProblem(v.Rendered); prob != "" {
				return nil, unavailable(ReasonBadResponse, prob)
			}
		}
		switch v.Result {
		case ResultPass, ResultFindings:
			if opt.explain == "" {
				return &v, nil
			}
		case ResultExplained:
			if opt.explain != "" {
				return &v, nil
			}
		case ResultRejected:
			return &v, nil
		}
		return nil, unavailable(ReasonBadResponse, fmt.Sprintf("the validate answer has an unknown result %q", v.Result))
	case http.StatusServiceUnavailable:
		var e errorBody
		_ = json.Unmarshal(raw, &e)
		code := e.Error
		if code != CodePolicyUnavailable {
			code = CodeValidatorUnavailable
		}
		reason := e.Reason
		if reason == "" {
			reason = ReasonUnknown
		}
		return nil, &UnavailableError{Code: code, Reason: reason}
	case http.StatusRequestEntityTooLarge:
		return nil, &RejectedError{Reason: ReasonTooLarge}
	case http.StatusBadRequest:
		return nil, &RejectedError{Reason: ReasonInvalidRequest}
	}
	return nil, unavailable(ReasonBadResponse, fmt.Sprintf("the validate answer has HTTP status %d", status))
}

// Explain asks what tenant's routing is made of at commit base (`explain`,
// ADR-203 §10): Verdict.Explained of a ResultExplained, or a ResultRejected.
// Only for a service whose Status.Supports(CapabilityExplain); errors as
// Validate's.
func (c *Client) Explain(ctx context.Context, base, tenant string, remaining time.Duration) (*Verdict, error) {
	return c.Validate(ctx, base, nil, remaining, ValidateOptions{explain: tenant})
}

// Status is GET /v1/status, as far as tenant-api reads it.
type Status struct {
	Policy struct {
		Configured bool    `json:"configured"`
		Available  bool    `json:"available"`
		SHA256     *string `json:"sha256"`
		Error      *string `json:"error"`
	} `json:"policy"`
	GeneratorVersion *string `json:"generator_version"`
	GeneratorTooOld  *string `json:"generator_too_old"`
	DAGuardVersion   *string `json:"da_guard_version"`
	// ToolFault is the latest judgement's tool faults (#3862): JSON null
	// when it had none, absent from an image older than #3862. Its presence
	// marks an image that gives the key verdict (ReadyForVerdicts).
	ToolFault json.RawMessage `json:"tool_fault"`
	// DAGuardAvailable is what an image from the shared key verdict
	// (ADR-205 §5) up to #3862 sends instead of ToolFault; nil from
	// an image older than the key verdict, or from one that sends ToolFault.
	DAGuardAvailable *bool `json:"da_guard_available"`
	Ready            bool  `json:"ready"`
	// Capabilities is the optional request fields the service takes
	// (#4570); nil from a service that predates them.
	Capabilities []string `json:"capabilities"`
}

// Supports is whether the service lists capability (CapabilityRender,
// CapabilityExplain). An older service refuses a request carrying the field
// (400).
func (s *Status) Supports(capability string) bool {
	return slices.Contains(s.Capabilities, capability)
}

// ReadyForVerdicts is whether the container can judge writes as tenant-api
// takes them: ready, an image that gives the key verdict (ToolFault or,
// before #3862, DAGuardAvailable present), and one that takes `render`
// (CapabilityRender, #4570). An image without the key verdict answers ready,
// yet every write it passes is refused 503 generator_too_old
// (Gate.refuseUnjudged); one without `render` refuses every write's request
// as malformed (400), since every write asks for the split
// (Gate.ValidateWrites).
func (s *Status) ReadyForVerdicts() bool {
	return s.Ready && (s.ToolFault != nil || s.DAGuardAvailable != nil) && s.Supports(CapabilityRender)
}

// Status reads GET /v1/status.
func (c *Client) Status(ctx context.Context) (*Status, error) {
	status, raw, err := c.do(ctx, http.MethodGet, "/v1/status", nil)
	if err != nil {
		return nil, err
	}
	if status != http.StatusOK {
		return nil, unavailable(ReasonBadResponse, fmt.Sprintf("the status answer has HTTP status %d", status))
	}
	var s Status
	if err := json.Unmarshal(raw, &s); err != nil {
		return nil, unavailable(ReasonBadResponse, "the status answer is not JSON: "+err.Error())
	}
	return &s, nil
}

// Metrics reads GET /metrics (Prometheus text format), as is.
func (c *Client) Metrics(ctx context.Context) ([]byte, error) {
	status, raw, err := c.do(ctx, http.MethodGet, "/metrics", nil)
	if err != nil {
		return nil, err
	}
	if status != http.StatusOK {
		return nil, unavailable(ReasonBadResponse, fmt.Sprintf("the metrics answer has HTTP status %d", status))
	}
	return raw, nil
}

// do sends one request and reads the whole answer. A transport failure is
// *UnavailableError (ReasonUnreachable), unless ctx ended first: then ctx's
// error, wrapped, so a caller tells "no time left" from "nobody answered".
func (c *Client) do(ctx context.Context, method, path string, body []byte) (int, []byte, error) {
	var rd io.Reader
	if body != nil {
		rd = bytes.NewReader(body)
	}
	req, err := http.NewRequestWithContext(ctx, method, "http://generator"+path, rd)
	if err != nil {
		return 0, nil, unavailable(ReasonInternal, err.Error())
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	resp, err := c.hc.Do(req)
	if err != nil {
		if ctx.Err() != nil {
			return 0, nil, fmt.Errorf("generator %s %s: %w", method, path, ctx.Err())
		}
		return 0, nil, unavailable(ReasonUnreachable, fmt.Sprintf("%s %s on %s: %v", method, path, c.socket, err))
	}
	defer func() { _ = resp.Body.Close() }()
	raw, err := io.ReadAll(io.LimitReader(resp.Body, maxResponseBytes+1))
	if err != nil {
		if ctx.Err() != nil {
			return 0, nil, fmt.Errorf("generator %s %s: %w", method, path, ctx.Err())
		}
		return 0, nil, unavailable(ReasonUnreachable, fmt.Sprintf("read the answer to %s %s: %v", method, path, err))
	}
	if len(raw) > maxResponseBytes {
		return 0, nil, unavailable(ReasonBadResponse, fmt.Sprintf("the answer to %s %s is over %d bytes", method, path, maxResponseBytes))
	}
	return resp.StatusCode, raw, nil
}

// isCtxErr reports whether err is (wraps) a context's end.
func isCtxErr(err error) bool {
	return errors.Is(err, context.DeadlineExceeded) || errors.Is(err, context.Canceled)
}
