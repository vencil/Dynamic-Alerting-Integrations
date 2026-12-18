package handler

// Deps is the dependency container shared by every tenant-api HTTP
// handler. Pre-PR-4 each handler constructor took 1–8 positional
// arguments; the worst (BatchTenants) took 8 — adding a single new
// dependency required editing every call site. This struct collapses
// the surface to one place.
//
// All fields are wired once at startup in cmd/server/main.go. Every
// handler method on *Deps reads them as needed; nothing on Deps gets
// mutated after wiring (the embedded managers do their own internal
// concurrency control).
//
// Note on PRClient / PRTracker / WriteMode:
//
//	When tenant-api runs in `direct` write-back mode (ADR-009 default)
//	these three are zero-valued. Handlers that branch on PR mode
//	(PutTenant, BatchTenants) MUST gate with `d.WriteMode.IsPRMode()`
//	AND the nil-checks for client/tracker so the direct path stays
//	allocation-free.

import (
	"log/slog"
	"time"

	"github.com/vencil/tenant-api/internal/async"
	"github.com/vencil/tenant-api/internal/boundedcall"
	"github.com/vencil/tenant-api/internal/federation/account"
	"github.com/vencil/tenant-api/internal/federation/fedpolicy"
	"github.com/vencil/tenant-api/internal/federation/history"
	"github.com/vencil/tenant-api/internal/federation/token"
	"github.com/vencil/tenant-api/internal/gitops"
	"github.com/vencil/tenant-api/internal/groups"
	"github.com/vencil/tenant-api/internal/platform"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/statestore"
	"github.com/vencil/tenant-api/internal/tenantorg"
	"github.com/vencil/tenant-api/internal/views"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// WriteMode represents the tenant-api write-back mode (ADR-011).
// Lives here (not in tenant_put.go) because every handler that does
// writes branches on it via Deps.
type WriteMode string

const (
	// WriteModeDirect is the default commit-on-write mode (ADR-009).
	WriteModeDirect WriteMode = "direct"
	// WriteModePR creates a GitHub PR instead of committing directly (ADR-011).
	WriteModePR WriteMode = "pr"
	// WriteModePRGitHub is an explicit alias for GitHub PR mode.
	WriteModePRGitHub WriteMode = "pr-github"
	// WriteModePRGitLab creates a GitLab MR instead of committing directly (ADR-011).
	WriteModePRGitLab WriteMode = "pr-gitlab"
)

// IsPRMode returns true if the write mode is any PR/MR-based mode.
func (wm WriteMode) IsPRMode() bool {
	return wm == WriteModePR || wm == WriteModePRGitHub || wm == WriteModePRGitLab
}

// Deps wires every dependency every handler might need. Construct
// once at startup; pass `*Deps` (NOT `Deps`) — handlers expect a
// stable address so middleware closures can capture it.
type Deps struct {
	// ConfigDir is the directory containing tenant YAML files +
	// _rbac.yaml / _groups.yaml / _views.yaml / _domain_policy.yaml /
	// _tenant_orgs.yaml (and other admin `_`-prefixed policy files).
	ConfigDir string

	// Writer commits configuration changes to the GitOps repo.
	Writer *gitops.Writer

	// RBAC enforces tenant-scoped permissions on every routed handler.
	// Open-mode (no _rbac.yaml) returns "allow all" from Allowed.
	RBAC *rbac.Manager

	// ClaimHeaders is the claim-name→headerName map read from
	// the oauth2-proxy config (proxyconfig.Load), the SAME map the
	// RBAC manager was constructed with (ADR-027 §7). Handlers that
	// validate a candidate _rbac.yaml (rbac.ParseCandidateConfig) need it so
	// the candidate is checked against the identity axes this deployment
	// actually runs. nil — no claim axes declared — is a valid value and
	// needs no accessor fallback: parse validation treats a nil declaration
	// as "no claim keys are declared", exactly the live loader's behavior.
	ClaimHeaders map[string]string

	// TenantOrg maps tenants to their organizations (_tenant_orgs.yaml,
	// ADR-027 §7). Read on BOTH scope planes: by the list/search RBAC
	// filter to feed the org-scope axis of ScopeAllowed (P4a), and by
	// handler.OrgAllowed / RequireOrgWrite to feed AllowedInOrg on the
	// write plane (P4b, incl. the federation handlers). Optional — nil when
	// unwired (e.g. a handler test literal); OrgsForTenant is nil-receiver-safe
	// and every tenant then evaluates as unlabeled, which with no org-scoped
	// rule is byte-identical to the pre-P4 permission/metadata checks.
	TenantOrg *tenantorg.Manager

	// State holds tenant-api's own records — groups, views, the federation
	// whitelist and subsets, the AccountID registry — outside the conf.d
	// git tree (#2856). Writes to those records go through it, never Writer.
	State statestore.Store

	// Groups manages the `_groups.yaml` view of tenant groupings.
	Groups *groups.Manager

	// Views manages saved filter views (`_views.yaml`).
	Views *views.Manager

	// RecipePreview asks the recipe-preview container of this pod for a
	// would-fire verdict (ADR-027 §5). Optional — nil when
	// --recipe-preview-socket is unset; the route then answers 503
	// PREVIEW_NOT_CONFIGURED.
	RecipePreview RecipePreviewer

	// Federation signs tenant federation tokens (ADR-020 §Token).
	// Optional — nil when no signing key is configured, in which case
	// main.go leaves the /federation/tokens routes unregistered, so
	// handlers reading it are never reached with a nil value.
	Federation *token.Manager

	// FederationHistory records and lists ended (revoked / expired)
	// federation tokens (#4828). Best effort and never on the revocation
	// path: writes go through history.Recorder, which bounds, recovers and
	// swallows. nil — tests that build Deps literally, or a server whose
	// history could not be wired — makes revocations skip the history and
	// GET /federation/tokens/history answer 503.
	FederationHistory *history.Recorder

	// Accounts allocates monotonic per-tenant AccountIDs for log
	// federation (ADR-021 / #609), persisted commit-on-write into
	// conf.d/_account_registry.yaml via Writer. Wired alongside
	// Federation (same --federation-key gate) — it is only consulted when
	// a logs-plane (capability=logs) token is requested, so it shares the
	// federation feature's nil-when-disabled lifecycle.
	Accounts *account.Allocator

	// FederationPolicy holds the platform federation whitelist
	// (ADR-020 §隔離與治理的分界, `_federation_policy.yaml`). Always wired — the
	// 2-tier policy is independent of token signing.
	FederationPolicy *fedpolicy.Manager

	// AdmissionValidator runs the data-layer label-enrichment check
	// when a metric is added to the federation whitelist (ADR-020
	// §白名單收錄檢查). Optional — nil when --federation-prometheus-url is unset,
	// in which case PutFederationPolicy skips admission and the
	// whitelist edit is schema-checked only.
	AdmissionValidator *fedpolicy.AdmissionValidator

	// MetricDiscoverer backs GET /tenants/{id}/metrics — the stateless
	// metric-discovery catalog for the portal recipe-authoring UX
	// (ADR-024 §3, #741). Optional — nil when --federation-prometheus-url
	// is unset (shares the same Prometheus backend as AdmissionValidator),
	// in which case DiscoverMetrics returns HTTP 503.
	MetricDiscoverer *fedpolicy.MetricDiscoverer

	// VersionProber backs GET /tenants/{id}/versions — whether the tenant's
	// version-aware thresholds can take effect (ADR-024 §1–§2, #716).
	// Optional — nil when --federation-prometheus-url is unset (same
	// backend as MetricDiscoverer), in which case TenantVersions returns
	// HTTP 503.
	VersionProber *fedpolicy.VersionProber

	// Tasks runs async batch operations behind a goroutine pool.
	Tasks *async.Manager

	// RetiredThresholdKeys (#3829) is a TEST SEAM: threshold keys a batch
	// op's `unset` may remove beside cfg.BatchUnsettable's (the registry's
	// `retired_keys:`). nil in production;
	// a handler test sets it for the key its fake generator's verdict
	// retires, instead of swapping the generated table.
	RetiredThresholdKeys []string

	// PRClient / PRTracker are populated only in PR/MR write-back
	// modes. In `direct` mode both are nil; handlers that read them
	// MUST also check WriteMode.IsPRMode().
	PRClient  platform.Client
	PRTracker platform.Tracker

	// WriteMode selects the write-back path:
	//   direct      — commit-on-write (ADR-009)
	//   pr          — alias for pr-github
	//   pr-github   — GitHub PR (ADR-011)
	//   pr-gitlab   — GitLab MR (ADR-011)
	WriteMode WriteMode

	// WriteResults counts this Deps' conf.d write attempts for
	// tenant_api_writes_total{result} (#3054; see write_metrics.go). nil —
	// the server, and tests that build Deps literally — counts into the
	// process-wide counters /metrics renders. A test asserting on the counts
	// passes its own, so parallel tests never share one.
	WriteResults *WriteResults

	// SearchCache is the snapshot cache used by ListTenants and
	// SearchTenants (it also holds the config.LoadDirAt the tenants'
	// config_derived states are read from, #1988). Shared across
	// requests so the TTL has effect; nil loads on every request —
	// see tenant_search.go for design notes.
	SearchCache *tenantSnapshotCache

	// RootReadGuard bounds GET /tenants/{id}'s read of the conf.d root
	// platform files (#2208; see loadMergedConfig): a root `_*.yaml` whose
	// read never returns (a hung mount) fails the GET instead of
	// hanging it. nil — tests that build Deps literally, and the server,
	// which has no reason to tune it — uses one process-wide guard with
	// boundedcall.DefaultTimeout. A test that stalls a read must pass its
	// own: a stuck read fails every GET sharing the guard until it returns.
	// Concurrent GETs for one ConfigDir under one guard share a single
	// in-flight read (see loadMergedConfig).
	RootReadGuard *boundedcall.Guard

	// loadRoot replaces the root platform read GET runs under RootReadGuard;
	// nil (every production Deps) is cfg.LoadRootPlatform. A test seam, per
	// Deps so parallel tests do not share it.
	loadRoot func(configDir string) cfg.RootPlatform

	// afterWriteGates, when not nil, runs in a direct-mode PUT or batch after
	// the handler's gates passed and before the Writer is called — where a
	// write queued ahead of it can still change the tree (ADR-027 §7,
	// tree_judge.go). A test seam, per Deps; nil in every production Deps.
	afterWriteGates func()

	// readyLog receives Ready's failure lines (the config dir, socket path and
	// error text the unauthenticated /ready body withholds, #2811); nil (every
	// production Deps) is slog.Default(). A test seam, per Deps so parallel
	// tests do not share it — the same shape as loadRoot.
	readyLog *slog.Logger

	// MaxBodyBytes caps the request body of the non-batch write
	// handlers. Every route that takes a body, federation included,
	// reads it under a declared cap (body.go), answering a body over it
	// with 413 rather than reading a truncated prefix (#2778, #4821):
	// Deps.WriteBodyCap under this cap, BatchBodyCap under
	// BatchBodyLimit(), recipe preview under recipepreview.MaxRequestBytes.
	// forbidigo keeps any other read of r.Body out of internal/handler
	// (.golangci.yml, #2778). Wired from `TA_MAX_BODY_BYTES`
	// (default 1 MiB; see DefaultMaxBodyBytes / MaxBodyBytesFromEnv
	// in middleware.go). Read via d.MaxBody() so a zero value (e.g.
	// in tests that construct Deps literally) falls back to the
	// default instead of rejecting every write.
	MaxBodyBytes int64

	// HumanSocketPath is the pod-internal Unix domain socket serving the human
	// (oauth2-proxy) plane (ADR-027 §2, --human-socket). Empty when the human
	// socket is disabled (the default). When set, Ready self-dials GET /health
	// over it so a dead human listener surfaces as pod NotReady instead of a
	// silent human-plane outage that the kubelet's TCP-only probe would miss.
	HumanSocketPath string

	// BackfillTimeout bounds the AccountID backfill's GitOps write
	// (POST /federation/accounts/backfill). Wired from the server's
	// --write-timeout, NOT the global request Timeout middleware:
	// backfill enumerates the WHOLE fleet and does one committed registry
	// write, which on a large fleet / slow forge can legitimately exceed
	// the 30s chi request timeout. The handler runs its allocation on a
	// context derived from --write-timeout (detached from the request
	// deadline) so the operator's tuning — not the fixed 30s — governs it.
	// Read via d.BackfillTimeout() so a zero value (tests that build Deps
	// literally) falls back to a safe default.
	BackfillTimeoutDur time.Duration

	// MaxBatchBodyBytes caps the request body of the BATCH write endpoints,
	// which are parsed repeatedly inside the single-writer token and so get a
	// tighter budget than MaxBodyBytes (see DefaultMaxBatchBodyBytes). Wired
	// from `TA_MAX_BATCH_BODY_BYTES`. Read via d.MaxBatchBody().
	//
	// ⛔ Placed AFTER BackfillTimeoutDur, with a blank line above: inserting it
	// between that field's doc comment and the field itself made godoc attach
	// the backfill prose to THIS field and leave BackfillTimeoutDur undocumented
	// — the same defect #1730 had just fixed one commit earlier.
	MaxBatchBodyBytes int64

	// WriteTimeoutDur is the server's --write-timeout. An async batch has no
	// request to take a deadline from, so it runs under this one, counted
	// from when its task starts (#2903, ADR-036 §3: the generator is given
	// what is left of it). Read via d.WriteTimeout().
	WriteTimeoutDur time.Duration
}

// DefaultWriteTimeout is the fallback of WriteTimeout: the server's default
// --write-timeout.
const DefaultWriteTimeout = 30 * time.Second

// WriteTimeout returns WriteTimeoutDur with a fallback to
// DefaultWriteTimeout when unset (zero / negative).
func (d *Deps) WriteTimeout() time.Duration {
	if d.WriteTimeoutDur <= 0 {
		return DefaultWriteTimeout
	}
	return d.WriteTimeoutDur
}

// prWritePath reports whether tenant writes take the PR/MR path — the one
// predicate PutTenant, BatchTenants and the dry-run ValidateTenant branch on,
// so the dry-run cannot pick a different mode than the write it predicts.
func (d *Deps) prWritePath() bool {
	return d.WriteMode.IsPRMode() && d.PRClient != nil && d.PRTracker != nil
}

// MaxBatchBody returns d.MaxBatchBodyBytes with a fallback to
// DefaultMaxBatchBodyBytes when unset (zero / negative), so test fixtures
// that build Deps literally keep working unchanged.
func (d *Deps) MaxBatchBody() int64 {
	n, _ := d.BatchBodyLimit()
	return n
}

// BatchBodyLimit returns the effective batch-body cap AND the name of the knob
// that produced it.
//
// ⛔ The two can disagree, and the 413 message is what the operator acts on.
// The global cap still bounds the batch endpoints — an operator lowering
// TA_MAX_BODY_BYTES to shrink the OOM blast radius would otherwise see the
// batch endpoints keep buffering up to their own, larger budget — so when the
// global cap is the binding one, naming TA_MAX_BATCH_BODY_BYTES in the error
// would send them to a knob that cannot move the limit.
func (d *Deps) BatchBodyLimit() (limit int64, knob string) {
	n := d.MaxBatchBodyBytes
	if n <= 0 {
		n = DefaultMaxBatchBodyBytes
	}
	if g := d.MaxBody(); g < n {
		return g, "TA_MAX_BODY_BYTES"
	}
	return n, "TA_MAX_BATCH_BODY_BYTES"
}

// MaxBody returns d.MaxBodyBytes with a fallback to
// DefaultMaxBodyBytes when unset (zero / negative). Handlers should
// call this rather than reading the field directly so test
// fixtures that build Deps without wiring MaxBodyBytes keep
// working unchanged.
func (d *Deps) MaxBody() int64 {
	if d.MaxBodyBytes <= 0 {
		return DefaultMaxBodyBytes
	}
	return d.MaxBodyBytes
}

// DefaultBackfillTimeout is the fallback bound for the AccountID backfill
// GitOps write when BackfillTimeoutDur is unset. Matches the server's
// default --write-timeout (30s would be the very value backfill needs to
// escape, so the fallback is deliberately generous — a fleet-wide single
// committed write).
const DefaultBackfillTimeout = 5 * time.Minute

// BackfillTimeout returns BackfillTimeoutDur with a fallback to
// DefaultBackfillTimeout when unset (zero / negative), so test fixtures that
// build Deps literally keep working without wiring the field.
func (d *Deps) BackfillTimeout() time.Duration {
	if d.BackfillTimeoutDur <= 0 {
		return DefaultBackfillTimeout
	}
	return d.BackfillTimeoutDur
}
