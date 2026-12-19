// tenant-api: Tenant Management API server for the Dynamic Alerting Platform.
//
// Architecture: ADR-009 — commit-on-write GitOps + oauth2-proxy sidecar auth.
//
// Usage:
//
//	tenant-api --config-dir /conf.d --port 8080 --rbac /etc/rbac/_rbac.yaml
//
// @title          Tenant API
// @version        v2.8.0
// @description    Multi-tenant configuration management API for the Dynamic Alerting Platform.
// @description    Provides CRUD over per-tenant alert thresholds, RBAC-scoped writes, and async batch operations.
// @description    Auth is enforced by the oauth2-proxy sidecar and forwarded via X-Forwarded-Email / X-Forwarded-Groups.
// @license.name   See repository LICENSE
//
// 刻意不宣告 @BasePath：各 handler 的 @Router 已寫完整路徑（/api/v1/...），
// OpenAPI 2.0 的 path 相對於 basePath，兩者並存會組出 /api/v1/api/v1/...
// （#2597；守衛 tests/contract/test_swagger_basepath.py）。
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"log"
	"log/slog"
	"net"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"syscall"
	"time"

	"github.com/vencil/tenant-api/internal/async"
	"github.com/vencil/tenant-api/internal/configwatcher"
	"github.com/vencil/tenant-api/internal/federation/account"
	"github.com/vencil/tenant-api/internal/federation/fedpolicy"
	"github.com/vencil/tenant-api/internal/federation/history"
	"github.com/vencil/tenant-api/internal/federation/orphan"
	"github.com/vencil/tenant-api/internal/federation/token"
	"github.com/vencil/tenant-api/internal/generator"
	"github.com/vencil/tenant-api/internal/gitops"
	"github.com/vencil/tenant-api/internal/groups"
	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/recipepreview"
	"github.com/vencil/tenant-api/internal/statemigrate"
	"github.com/vencil/tenant-api/internal/tenantorg"
	"github.com/vencil/tenant-api/internal/views"
	"github.com/vencil/tenant-api/internal/ws"
)

// configureLogger wires slog's default to a JSON handler on stderr.
// Called before any other startup work so even early-init failures
// emit structured lines. Verbosity controlled by TA_LOG_LEVEL
// (debug / info / warn / error; default info).
func configureLogger() {
	level := slog.LevelInfo
	switch os.Getenv("TA_LOG_LEVEL") {
	case "debug":
		level = slog.LevelDebug
	case "warn":
		level = slog.LevelWarn
	case "error":
		level = slog.LevelError
	}
	logger := slog.New(slog.NewJSONHandler(os.Stderr, &slog.HandlerOptions{Level: level}))
	slog.SetDefault(logger)
	// Bridge the stdlib `log` package (the startup log.Fatalf calls, and any
	// third-party log.Printf) into the same JSON pipeline. ⛔ The stdlib log
	// has no levels, and log.Fatalf exits right after its Write: the bridge
	// must not drop that line, or TA_LOG_LEVEL=warn|error turns every
	// refusal to start into a silent exit 1. slogLogWriter reads the level
	// from the line's own prefix (logLineLevel).
	log.SetFlags(0)
	log.SetOutput(slogLogWriter{logger: logger})
}

// logLinePrefixes maps the prefix a stdlib log line of this binary starts
// with to the slog level the bridge emits it at. FATAL and BUG lines are
// log.Fatalf's (the process exits right after): they map to LevelError,
// the highest level TA_LOG_LEVEL can filter at, so no setting hides them.
// TestFatalLogCallsCarryAnErrorPrefix holds every log.Fatal* call of this
// package to a prefix mapped to LevelError. The "http: " entry is not this
// binary's prefix but net/http's.
var logLinePrefixes = []struct {
	prefix string
	level  slog.Level
}{
	{"FATAL:", slog.LevelError},
	{"BUG:", slog.LevelError},
	{"ERROR:", slog.LevelError},
	{"WARN:", slog.LevelWarn},
	{"INFO:", slog.LevelInfo},
	// net/http's own error lines (http.Server.ErrorLog is unset, so they
	// come through this bridge): "http: panic serving …", "http: Accept
	// error …", "http: TLS handshake error …". Without this entry they are
	// unprefixed INFO and TA_LOG_LEVEL=warn hides a handler panic.
	{"http: ", slog.LevelWarn},
}

// logLineLevel is the level of one stdlib log line: its prefix's
// (logLinePrefixes), or LevelInfo for a line with none (a third-party
// library's log.Printf).
func logLineLevel(msg string) slog.Level {
	for _, p := range logLinePrefixes {
		if strings.HasPrefix(msg, p.prefix) {
			return p.level
		}
	}
	return slog.LevelInfo
}

// slogLogWriter implements io.Writer by forwarding each Write to logger at
// the line's level (logLineLevel), stripping the trailing newline so the
// JSON `msg` field doesn't carry "\n". Used to bridge stdlib log callers
// (log.Fatalf at startup, third-party log.Printf) to the structured
// pipeline.
type slogLogWriter struct {
	logger *slog.Logger
}

func (w slogLogWriter) Write(p []byte) (int, error) {
	msg := strings.TrimRight(string(p), "\r\n")
	w.logger.Log(context.Background(), logLineLevel(msg), msg)
	return len(p), nil
}

func main() {
	// #2884: `tenant-api state restore ...` runs in place of the server,
	// with its own flags; see runStateCmd.
	if stateSubcommand(os.Args) {
		os.Exit(runStateCmd(os.Args[2:], os.Stdin, os.Stdout, os.Stderr))
	}
	// ADR-036 §12: `tenant-api config check --kind rbac|tenant-orgs FILE|-`.
	if configSubcommand(os.Args) {
		os.Exit(runConfigCmd(os.Args[2:], os.Stdin, os.Stdout, os.Stderr))
	}
	// #4212: `tenant-api log-projection render|run`, Vector's tenant log
	// projection config from the ledger and conf.d's _log_projection.
	if logProjSubcommand(os.Args) {
		os.Exit(runLogProjCmd(os.Args[2:], os.Stdin, os.Stdout, os.Stderr))
	}

	// ── Flags ──────────────────────────────────────────────────────────────────
	// --config-dir and the state-store flags are shared with `tenant-api
	// state restore` (#2884), so they are registered in one place.
	sf := registerStateFlags(flag.CommandLine)
	configDir := &sf.ConfigDir
	gitDir := flag.String("git-dir", envOrDefault("TA_GIT_DIR", ""),
		"Git repository root for commit-on-write (defaults to config-dir)")
	rbacPath := flag.String("rbac", envNonEmptyOrDefault("TA_RBAC_PATH", ""),
		"Path to _rbac.yaml. Without one — or with one that has no rules — every request is denied (ADR-027 §7: no open mode). An empty value is refused (#2491)")
	// Shared with `tenant-api config check` (ADR-036 §12).
	oauth2ProxyConfig := registerOAuth2ProxyConfigFlag(flag.CommandLine)
	listenAddr := flag.String("addr", envOrDefault("TA_ADDR", ":8080"),
		"HTTP listen address")
	reloadInterval := flag.Duration("reload-interval", 30*time.Second,
		"How often to check for RBAC config changes")

	// LOCAL-DEV-ONLY auth bypass (ADR-022). Default off. When on, a dev
	// identity is injected for requests oauth2-proxy sent without an identity
	// (try-local / contract tests run oauth2-proxy with login skipped). RBAC still applies
	// to the injected group. Guarded by a runtime poison pill (panics in k8s)
	// + /metrics tripwire + #448 SAST (forbids the env var in manifests).
	devBypassAuth := flag.Bool("dev-bypass-auth", envBool("TA_DEV_BYPASS_AUTH"),
		"LOCAL DEV ONLY: inject a dev identity when no oauth2-proxy header is present (default off; panics if run in Kubernetes)")
	devBypassEmail := flag.String("dev-bypass-email", envOrDefault("TA_DEV_BYPASS_EMAIL", "dev@local"),
		"Identity email injected by --dev-bypass-auth")
	devBypassGroups := flag.String("dev-bypass-groups", envOrDefault("TA_DEV_BYPASS_GROUPS", "demo-admins"),
		"Comma-separated IdP groups injected by --dev-bypass-auth (must map to tenants in _rbac.yaml)")

	// v2.6.0: PR-based write-back mode (ADR-011)
	// Supports: "direct" (default), "pr-github" (GitHub PRs), "pr-gitlab" (GitLab MRs).
	// "pr" is no longer accepted (#1594): it was an alias the Helm chart never wired.
	writeMode := flag.String("write-mode", envNonEmptyOrDefault("TA_WRITE_MODE", "direct"),
		"Write-back mode: 'direct' (commit-on-write), 'pr-github' (GitHub PR), 'pr-gitlab' (GitLab MR)")

	// GitHub flags
	ghRepo := flag.String("github-repo", envOrDefault("TA_GITHUB_REPO", ""),
		"GitHub repository in owner/repo format (required for pr-github mode)")
	ghBaseBranch := flag.String("github-base-branch", envOrDefault("TA_GITHUB_BASE_BRANCH", "main"),
		"Target branch for GitHub PRs (default: main)")

	// LOCAL git base branch the gitops Writer branches from / returns to in PR mode
	// (#638). Forge-neutral — distinct from the forge's PR target above. Set to your
	// conf.d repo's default branch if it isn't "main" (e.g. "master").
	gitBaseBranch := flag.String("git-base-branch", envOrDefault("TA_GIT_BASE_BRANCH", "main"),
		"Local base branch the gitops Writer branches from in PR mode (default: main)")

	// v2.6.0 Phase E: GitLab flags
	glProject := flag.String("gitlab-project", envOrDefault("TA_GITLAB_PROJECT", ""),
		"GitLab project path (group/project) or numeric ID (required for pr-gitlab mode)")
	glTargetBranch := flag.String("gitlab-target-branch", envOrDefault("TA_GITLAB_TARGET_BRANCH", "main"),
		"Target branch for GitLab MRs (default: main)")

	// v2.8.0 Phase B Track C (B-6 hardening): per-caller rate limit.
	// Numeric requests-per-minute; "0" disables; default 100.
	rateLimitPerMin := flag.String("rate-limit-per-min", envOrDefault("TA_RATE_LIMIT_PER_MIN", ""),
		"Per-caller rate limit (requests / 60s rolling window). 0 disables. Default 100.")

	// PR-11/11: HTTP server timeouts. Pre-PR-11 these were
	// hard-coded (15s read / 30s write / 60s idle). Some long-tail
	// operations (PR-mode batch with N tenants × per-tenant commit
	// latency) brushed up against the 30s write deadline; making
	// these tunable lets operators raise WriteTimeout for
	// deployments that need it without rebuilding.
	readTimeout := flag.Duration("read-timeout",
		parseDurationOrDefault(os.Getenv("TA_READ_TIMEOUT"), 15*time.Second),
		"HTTP server read timeout (default 15s; TA_READ_TIMEOUT)")
	writeTimeout := flag.Duration("write-timeout",
		parseDurationOrDefault(os.Getenv("TA_WRITE_TIMEOUT"), 30*time.Second),
		"HTTP server write timeout (default 30s; TA_WRITE_TIMEOUT)")
	idleTimeout := flag.Duration("idle-timeout",
		parseDurationOrDefault(os.Getenv("TA_IDLE_TIMEOUT"), 60*time.Second),
		"HTTP server idle timeout (default 60s; TA_IDLE_TIMEOUT)")

	// #143: SSE (/api/v1/events) per-client liveness. Duration form (matches
	// TA_*_TIMEOUT) rather than the issue's original _SEC integer naming, for
	// consistency with the server-timeout knobs above. See ws.Config docs for
	// the heartbeat↔write-deadline dependency and the cost of disabling each.
	sseHeartbeat := flag.Duration("sse-heartbeat",
		parseDurationOrDefault(os.Getenv("TA_SSE_HEARTBEAT"), 25*time.Second),
		"SSE per-client heartbeat interval (default 25s; 0=disable, which re-opens the idle-stuck-client leak; must stay below the downstream proxy idle timeout; TA_SSE_HEARTBEAT)")
	sseWriteTimeout := flag.Duration("sse-write-timeout",
		parseDurationOrDefault(os.Getenv("TA_SSE_WRITE_TIMEOUT"), 10*time.Second),
		"SSE per-write deadline; a stuck client's write unblocks the goroutine after this (default 10s; 0=disable; TA_SSE_WRITE_TIMEOUT)")
	sseMaxLifetime := flag.Duration("sse-max-lifetime",
		parseDurationOrDefault(os.Getenv("TA_SSE_MAX_LIFETIME"), 0),
		"SSE hard max connection lifetime cap, defense-in-depth (default 0=disabled; TA_SSE_MAX_LIFETIME)")

	// #144: request body size cap. Pre-issue this was hardcoded to
	// 1<<20 in every write handler; now configurable via env so
	// operators with atypical payloads (e.g. tenants with deeply-
	// nested rule packs) can raise it without rebuilding.
	maxBodyBytesEnv := os.Getenv("TA_MAX_BODY_BYTES")

	// #1722: the BATCH endpoints get their own, tighter budget. Separate knob
	// because the constraint is different: WritePRBatch parses the whole body
	// several times over while holding the single-writer token, so this bounds
	// cross-tenant write latency, not just memory.
	maxBatchBodyBytesEnv := os.Getenv("TA_MAX_BATCH_BODY_BYTES")

	// #2856: tenant-api's own records (groups, views, federation whitelist and
	// subsets, AccountID registry) live in a state store, not in conf.d.

	// v2.9.0 ADR-020 §Token: tenant federation token endpoint.
	// An empty --federation-key disables the endpoint entirely.
	ff := registerFederationStoreFlags(flag.CommandLine)
	federationTTL := flag.Duration("federation-token-ttl",
		parseDurationOrDefault(os.Getenv("TA_FEDERATION_TOKEN_TTL"), token.DefaultTTL),
		"Federation token lifetime (default 4h; ADR-020 §Token)")
	// #4828: the best-effort history of ended (revoked / expired) federation
	// tokens, in its own ConfigMap beside the token store. Never on the
	// revocation path; a missing ConfigMap degrades it, never the start.
	historyFlags := federationHistoryFlags{}
	flag.StringVar(&historyFlags.ConfigMapName, "federation-history-store",
		envOrDefault("TA_FEDERATION_HISTORY_STORE", "tenant-federation-history"),
		"Name of the ConfigMap holding the best-effort federation token history (revoked / expired tokens), in the federation store's namespace. The Helm chart pre-creates it; when it is missing the history is off and everything else works.")
	flag.DurationVar(&historyFlags.Retention, "federation-history-retention",
		parseDurationOrDefault(os.Getenv("TA_FEDERATION_HISTORY_RETENTION"), history.DefaultRetention),
		"How long an ended federation token stays in the history (default 168h)")
	flag.IntVar(&historyFlags.MaxRevoked, "federation-history-max-revoked",
		envIntOrDefault("TA_FEDERATION_HISTORY_MAX_REVOKED", history.DefaultMaxRevoked),
		"Most revoked tokens the history keeps across all tenants, newest first (default 500)")
	flag.IntVar(&historyFlags.MaxExpired, "federation-history-max-expired",
		envIntOrDefault("TA_FEDERATION_HISTORY_MAX_EXPIRED", history.DefaultMaxExpired),
		"Most expired tokens the history keeps across all tenants, newest first; separate from the revoked cap (default 500)")
	// v2.9.0 ADR-020 §白名單收錄檢查: federation admission validator backend.
	federationPrometheusURL := flag.String("federation-prometheus-url",
		envOrDefault("TA_FEDERATION_PROMETHEUS_URL", ""),
		"Base URL of the Prometheus/VictoriaMetrics backend the federation admission validator queries (Series API). Empty disables admission.")
	// ADR-028 §證據通道 / #1234: evidence-channel liveness canary. The reconciler's
	// healthy state ("no revocations happened") and its blind state ("the
	// tenant-api → Vector → VictoriaLogs evidence path is severed") both look
	// like zero rows, and the blind one still publishes a clean all-clear. A
	// content-free heartbeat down the SAME path makes the two distinguishable.
	//
	// 5m is chosen against the DETECTION side's windows: the reconciler runs
	// every 300s over a 30m heartbeat window, so ~5-6 heartbeats land in any one
	// window and a single missed emission can never drive channel_up to 0.
	// Raising this toward 30m removes that margin; lowering it only adds volume.
	federationHeartbeatInterval := flag.Duration("federation-heartbeat-interval",
		parseDurationOrDefault(os.Getenv("TA_FEDERATION_HEARTBEAT_INTERVAL"), token.DefaultHeartbeatInterval),
		"ADR-028 evidence channel: cadence of the federation revocation evidence-channel liveness canary (default 5m; must stay well below the reconciler's 30m heartbeat window; TA_FEDERATION_HEARTBEAT_INTERVAL)")

	// ADR-027 §2: the API's only listener. The same pod's oauth2-proxy
	// routes /api/ to this socket; the TCP --addr listener serves only
	// /health, /ready and /metrics (tcp_router.go). Required: no socket, no
	// start. The UDS listener stamps every connection (ConnContext) so
	// identity is read from headers only on this plane.
	humanSocket := flag.String("human-socket", envOrDefault("TA_HUMAN_SOCKET", ""),
		"ADR-027 §2: path of the pod-internal Unix domain socket the API is served on, behind the same pod's oauth2-proxy. Required: tenant-api refuses to start without it. The TCP --addr listener serves only /health, /ready and /metrics")

	// #2903 (ADR-036 §3–§5): the generator container. Every content-changing
	// conf.d write asks it first, so it is required: no socket, no start.
	generatorSocket := flag.String("generator-socket", envOrDefault("TA_GENERATOR_SOCKET", ""),
		"#2903 (ADR-036 §3): Unix socket of the generator container (`da-tools generator-service`), which judges every content-changing conf.d write before it is committed. Required: tenant-api refuses to start without it")
	// ADR-027 §5: the recipe-preview container of this pod. Optional: unset,
	// POST /tenants/{id}/recipe-preview answers 503 PREVIEW_NOT_CONFIGURED.
	recipePreviewSocket := flag.String("recipe-preview-socket", envOrDefault("TA_RECIPE_PREVIEW_SOCKET", ""),
		"ADR-027 §5: Unix socket of the recipe-preview container in this pod, which answers would-fire previews (POST /api/v1/tenants/{id}/recipe-preview) after tenant-api has authorized the caller. Empty = that route answers 503 PREVIEW_NOT_CONFIGURED")
	deployPolicy := flag.String("deploy-policy", envOrDefault("TA_DEPLOY_POLICY", ""),
		"#2903 (ADR-036 §4/§5): read-only path of the deployment policy file the generator container judges with (its --policy). tenant-api hashes it to check that the generator judged with the same file. Empty = the generator runs without one (both sides must agree)")

	flag.Parse()
	// ADR-036 §12: an unknown TA_* variable is a usage error, like an unknown
	// flag (env_check.go).
	if !checkTAEnv(os.Environ(), os.Stderr) {
		os.Exit(2)
	}
	// A non-positive --reload-interval is a usage error, exit 2 like a flag
	// value the flag package rejects: every WatchLoop below hands it to
	// time.NewTicker, which panics on it.
	if err := checkReloadInterval(*reloadInterval); err != nil {
		fmt.Fprintf(os.Stderr, "tenant-api: %v\n", err)
		os.Exit(2)
	}
	if err := checkRBACFlag(flagExplicit(flag.CommandLine, "rbac"), *rbacPath); err != nil {
		log.Fatalf("FATAL: %v (#2491)", err)
	}
	if err := checkGeneratorSocketFlag(*generatorSocket); err != nil {
		log.Fatalf("FATAL: %v", err)
	}
	if err := checkIdentityPlaneFlags(*humanSocket, *oauth2ProxyConfig); err != nil {
		log.Fatalf("FATAL: %v", err)
	}

	// PR-10/11: structured (JSON) logging via slog. Configure before
	// any Manager / Writer / Tracker construction so their initial-
	// load logs go through the same pipeline.
	configureLogger()

	slog.Info("tenant-api starting", "config_dir", *configDir, "addr", *listenAddr)

	// ── dev-auth-bypass safety (ADR-022) ──────────────────────────────────────
	// Layer 3: runtime poison pill — refuse (panic) to start with the bypass
	// inside a Kubernetes cluster. Layer 2: loud WARN + /metrics tripwire gauge.
	if *devBypassAuth {
		if err := checkDevBypassEmail(*devBypassEmail); err != nil {
			log.Fatalf("FATAL: %v", err)
		}
		rbac.DevBypassK8sGuard(os.Getenv, pathExists)
		handler.SetDevBypassActive(true)
		slog.Warn("⚠️  DEV AUTH BYPASS ACTIVE — a dev identity is injected on the Unix-socket (API) plane for requests oauth2-proxy sent without one. LOCAL DEV ONLY; never enable in production.",
			"inject_email", *devBypassEmail, "inject_groups", *devBypassGroups)
	}

	// ── Dependencies ──────────────────────────────────────────────────────────
	// ADR-027 §2: the oauth2-proxy config file the same pod's oauth2-proxy
	// runs with decides which headers carry email, groups and each extra
	// claim; tenant-api reads that file rather than keeping a list of its own.
	// A file whose shape is ambiguous stops the start. Read BEFORE the RBAC
	// manager because the injected claims participate in _rbac.yaml
	// validation (a match.claims rule on a claim no header carries is
	// rejected at load — initial load fatal below, hot-reload keeps
	// last-good). The INFO line logs claim and header NAMES only.
	proxyIdentity, err := loadProxyIdentity(*oauth2ProxyConfig)
	if err != nil {
		log.Fatalf("FATAL: --oauth2-proxy-config: %v", err)
	}
	claimHeaders := proxyIdentity.ClaimHeaders
	slog.Info("identity headers from the oauth2-proxy config", "config", *oauth2ProxyConfig,
		"email", proxyIdentity.EmailHeader, "groups", proxyIdentity.GroupsHeader, "claims", formatClaimHeaders(claimHeaders))

	// v2.6.0: WebSocket/SSE hub for real-time config change notifications.
	// #143: per-client liveness (heartbeat + per-write deadline) from TA_SSE_* env.
	eventHub := ws.NewHubWithConfig(ws.Config{
		HeartbeatInterval: *sseHeartbeat,
		WriteTimeout:      *sseWriteTimeout,
		MaxLifetime:       *sseMaxLifetime,
	})

	writer := gitops.NewWriter(*configDir, *gitDir)
	writer.SetBaseBranch(*gitBaseBranch) // #638: explicit PR-mode base (forge-neutral)
	// #3175: no start while the git config names a filter, diff or merge
	// driver — before any other git command here (RecoverBatchPublish's
	// checkout below would run a smudge filter). Every write and preview
	// checks again.
	if err := writer.CheckGitDrivers(); err != nil {
		if errors.Is(err, gitops.ErrGitConfigUnreadable) {
			// #3226: not "a driver is configured" — the config could not
			// be read to check it; fix what git reports and start again.
			log.Fatalf("FATAL: cannot start: the git config could not be read to check it for filter, diff or merge drivers (#3175): %v", err)
		}
		log.Fatalf("FATAL: %v", err)
	}
	// #2903 (ADR-036 §4): every content-changing write asks the generator
	// container before it commits; /metrics reads its state and appends its
	// own metrics.
	generatorGate := generator.NewGate(generator.NewClient(*generatorSocket), strings.TrimSpace(*deployPolicy))
	writer.SetValidator(generatorGate)
	handler.SetGeneratorSource(generatorGate)
	slog.Info("generator container configured (ADR-036 §3)", "socket", *generatorSocket, "deploy_policy", *deployPolicy)
	// #4967: the serving tree is settled (an interrupted publish finished, a
	// stranded PR branch left) BEFORE _rbac.yaml is loaded: --rbac may name a
	// file tracked in that tree, and loading it first would serve the policy
	// of the old branch until the first watcher poll.
	rbacMgr, err := settleTreeThenLoadRBAC(writer, *configDir, *gitDir, *rbacPath, claimHeaders)
	if err != nil {
		log.Fatalf("FATAL: rbac init: %v", err)
	}
	if len(rbacMgr.Get().Groups) == 0 {
		slog.Warn("_rbac.yaml is absent or has no rules: every request is denied (ADR-027 §7: there is no open mode)")
	}

	// ADR-027 §7: every scope axis (metadata read, metadata write, org) is
	// enforced; there is no shadow mode. The recorder is wired unconditionally
	// so tenant_api_scope_denied_total is always present (0-series) and counts
	// decisions a scope axis denied.
	rbacMgr.SetScopeAuditor(handler.NewScopeDeniedRecorder())

	// v2.6.0: Register callback for real-time event broadcasting. #3123: the
	// event is addressed to its tenant; EventStream delivers it only to
	// subscribers who may read that tenant.
	writer.SetOnWrite(func(tenantID string) {
		eventHub.Broadcast(handler.ConfigChangeEvent(tenantID))
	})

	// #2856: the state store, and the one-time move of these records out of
	// conf.d. Import never overwrites a record the store already holds.
	stateStore, err := wireStateStore(*sf, func(entity string) {
		eventHub.Broadcast(handler.StateChangeEvent(entity))
	})
	if err != nil {
		log.Fatalf("FATAL: %v", err)
	}
	{
		// The AccountID floor reads the registry's git history — when conf.d is
		// a git repository at all. A plain directory (gitRepoUrl unset, a
		// pre-populated volume) has no history to read, so it is skipped
		// rather than failing the boot.
		var hist statemigrate.History
		repoDir := *gitDir
		if repoDir == "" {
			repoDir = *configDir
		}
		if _, err := os.Stat(filepath.Join(repoDir, ".git")); err == nil {
			hist = writer
		}
		ictx, cancel := context.WithTimeout(context.Background(), *writeTimeout)
		rep, ierr := statemigrate.Import(ictx, stateStore, *configDir, hist, statemigrate.FleetSize(account.FleetSizeOf(writer.Tenants)))
		cancel()
		if ierr != nil {
			log.Fatalf("FATAL: move tenant-api state out of conf.d: %v", ierr)
		}
		if len(rep.Withheld) > 0 {
			slog.Error("AccountID registry in conf.d is blank or missing while tenants exist; not imported — "+
				"restore it from a backup before enabling federation (#2856)", "keys", rep.Withheld)
		}
		slog.Info("tenant-api state store ready", "store", stateStore.Describe(),
			"imported_from_confd", rep.Imported, "already_in_store", rep.Kept)
		if len(rep.Imported)+len(rep.Kept) > 0 {
			slog.Warn("conf.d still holds tenant-api state files that are no longer read; delete them once the store is confirmed (#2856)",
				"keys", append(append([]string{}, rep.Imported...), rep.Kept...))
		}
	}

	groupMgr := groups.NewManager(stateStore)

	// #2903 (ADR-036 §4): the domain policy (_domain_policy.yaml in conf.d)
	// is judged by the route generator container on every write; tenant-api
	// no longer reads it.

	// ADR-027 §7: tenant→organization mapping (_tenant_orgs.yaml) backing
	// the org-scope authorization axis. Admin-only (no write API) and strict-
	// parsed: a malformed org-boundary file is FATAL (an unparseable file is not
	// safe to serve, like _rbac.yaml), but a missing/empty file is the benign
	// default (no tenant has any org — org-scope simply grants nothing extra).
	// The axis covers list visibility (P4a, ScopeAllowed), per-tenant write
	// authorization (P4b, AllowedInOrg via handler.OrgAllowed) and read-by-id
	// (P4c, AllowedInOrgRead via the resolver wired below); an org-scoped rule
	// grants nothing on an unlabeled tenant (ADR-027 §7).
	tenantOrgMgr, err := tenantorg.NewManager(*configDir)
	if err != nil {
		log.Fatalf("FATAL: tenantorg init: %v", err)
	}

	// ADR-027 §7: wire the tenant→orgs resolver into the RBAC manager so
	// the read-by-id middleware gate can evaluate the org axis (rbac does not
	// import tenantorg — the resolver is a func value, mirroring SetScopeAuditor).
	rbacMgr.SetOrgResolver(func(tid string) []string {
		orgs, _ := tenantOrgMgr.OrgsForTenant(tid)
		return orgs
	})

	// v2.5.0: Saved Views for tenant-manager UI
	viewMgr := views.NewManager(stateStore)

	// v2.9.0 ADR-020 §隔離與治理的分界: federation 2-tier policy — the platform
	// metric whitelist (`_federation_policy.yaml`). Per-tenant subsets
	// live in separate files, read on demand by the handler.
	federationPolicyMgr := fedpolicy.NewManager(stateStore)

	// v2.9.0 ADR-020 §白名單收錄檢查: federation admission validator. nil when
	// --federation-prometheus-url is unset — admission is then disabled
	// and whitelist edits are schema-checked only.
	federationValidator := fedpolicy.NewAdmissionValidator(*federationPrometheusURL)
	if federationValidator == nil {
		slog.Info("federation admission validator disabled — set --federation-prometheus-url to enable")
	}

	// v2.9.0 ADR-024 §3 (#741): metric discovery catalog backing the
	// portal recipe-authoring UX. Shares the same Prometheus backend as
	// the admission validator; nil (→ HTTP 503) when the URL is unset.
	metricDiscoverer := fedpolicy.NewMetricDiscoverer(*federationPrometheusURL)
	if metricDiscoverer == nil {
		slog.Info("metric discovery disabled — set --federation-prometheus-url to enable")
	}
	// ADR-024 §1–§2 (#716): per-tenant version reconciliation, same backend.
	versionProber := fedpolicy.NewVersionProber(*federationPrometheusURL)

	// v2.6.0: Async task manager for batch operations
	taskMgr := async.NewManager(async.DefaultWorkerCount)
	// #2913: /metrics reads how many of its tasks panicked (recovered, failed).
	handler.SetAsyncTaskSource(taskMgr)
	// #2939 D3c: /metrics reads the store faults of the Writer's last conf.d walk.
	handler.SetStoreUnreadableSource(writer)

	// v2.6.0: PR-based write-back mode (ADR-011) — supports GitHub + GitLab.
	// PR-5/11: bootstrap logic lives in wire.go::wirePRBackend so main()
	// shows the wiring shape without 50 lines of switch-case noise.
	prClient, prTracker, wm := wirePRBackend(prBackendFlags{
		Mode:           *writeMode,
		GitHubRepo:     *ghRepo,
		GitHubBase:     *ghBaseBranch,
		GitLabProject:  *glProject,
		GitLabBranch:   *glTargetBranch,
		ReloadInterval: *reloadInterval,
	})

	// v2.9.0 ADR-020 §Token: federation token signer. Optional — when
	// --federation-key is unset wireFederation returns nil and the
	// /federation routes below stay unregistered. Token
	// records live in a Kubernetes ConfigMap so tenant-api stays
	// stateless and can run multi-replica.
	ff.TTL = *federationTTL
	federationMgr, accountHighWater, federationNS, err := wireFederation(*ff)
	if err != nil {
		log.Fatalf("FATAL: federation init: %v", err)
	}
	// #4828: after wireFederation, so the history hooks the token store's
	// expiry prune before anything can write.
	historyFlags.ServerWriteTimeout = *writeTimeout
	federationHistory := wireFederationHistory(historyFlags, federationNS, federationMgr)
	// v2.10.0 ADR-021 (#609): monotonic AccountID allocator for log
	// federation. Shares federation's --federation-key gate — it is only
	// consulted for capability=logs token issuance and the backfill
	// endpoint. Persisted commit-on-write into conf.d/_account_registry.yaml
	// via the same gitops Writer (no external stateful DB).
	var accountAllocator *account.Allocator
	if federationMgr != nil {
		accountAllocator = account.NewAllocator(stateStore, account.FleetSizeOf(writer.Tenants)).WithHighWater(accountHighWater)
		// #609 (Gemini #2) fail-loud startup guard: if the AccountID registry is
		// blank/missing BUT conf.d already holds tenants, the ledger was lost
		// (truncated mount / interrupted write) and booting would silently
		// re-issue ids from the floor → cross-tenant log leak. Day-0 (no tenants
		// yet) with a blank registry is fine and proceeds. Refuse to start
		// otherwise — before any token can be issued against the reset registry.
		if err := account.VerifyRegistryNotResetWithFleet(context.Background(), account.FleetSizeOf(writer.Tenants), stateStore); err != nil {
			log.Fatalf("FATAL: %v", err)
		}
		// #2884: a live logs token the registry does not account for means
		// the registry went back in time (an older backup applied over it).
		liveLogs, err := federationMgr.LiveLogsAccounts()
		if err != nil {
			log.Fatalf("FATAL: read live logs tokens for the AccountID registry check: %v", err)
		}
		if err := account.VerifyLiveTokensAgainstRegistry(context.Background(), stateStore, toTokenAllocations(liveLogs)); err != nil {
			log.Fatalf("FATAL: %v", err)
		}
		// #2928: a registry counter below the AccountID high-water mark means
		// an older registry was put back, whether or not any live token shows it.
		if err := account.VerifyRegistryAgainstHighWater(context.Background(), stateStore, accountHighWater); err != nil {
			log.Fatalf("FATAL: %v", err)
		}
		slog.Info("federation token endpoint enabled",
			"token_ttl", federationMgr.TTL(),
			"store_configmap", ff.ConfigMapName, "store_namespace", federationNS,
			"account_registry", account.RegistryFileName)
		if len(rbacMgr.Get().Groups) == 0 {
			slog.Warn("federation endpoint enabled but _rbac.yaml has no rules — ALL access is denied, including token issuance; fix the _rbac.yaml referenced by --rbac")
		}
	}

	// Wire all handler dependencies into a single struct (PR-4/11).
	// Every handler is now a method on *deps; pass-through positional
	// args are gone.
	// #1988: the tenant list / search snapshot (a config.LoadDirAt of conf.d)
	// loads only under the writer's tree lock, never waits for it, and goes
	// stale whenever a write section ends — see handler.WireTenantSnapshots.
	tenantSnapshots := handler.WireTenantSnapshots(writer, *configDir, wm.IsPRMode())

	deps := &handler.Deps{
		ConfigDir:          *configDir,
		Writer:             writer,
		State:              stateStore,
		RBAC:               rbacMgr,
		ClaimHeaders:       claimHeaders,
		TenantOrg:          tenantOrgMgr,
		Groups:             groupMgr,
		Views:              viewMgr,
		Federation:         federationMgr,
		FederationHistory:  federationHistory,
		Accounts:           accountAllocator,
		FederationPolicy:   federationPolicyMgr,
		AdmissionValidator: federationValidator,
		MetricDiscoverer:   metricDiscoverer,
		VersionProber:      versionProber,
		Tasks:              taskMgr,
		PRClient:           prClient,
		PRTracker:          prTracker,
		WriteMode:          wm,
		HumanSocketPath:    *humanSocket,
		SearchCache:        tenantSnapshots,
		RecipePreview:      recipePreviewer(*recipePreviewSocket),
		// #609 CodeRabbit: the fleet-wide AccountID backfill must be bounded by
		// the operator's --write-timeout, NOT the global 30s request Timeout
		// middleware — the handler detaches from the request deadline and uses
		// this instead (see federation.BackfillAccounts).
		BackfillTimeoutDur: *writeTimeout,
		// #2903: an async batch's deadline (the generator gets what is left).
		WriteTimeoutDur: *writeTimeout,
	}

	// Gemini #1056 disposition 3a (+ current-state gauge follow-up): one shared
	// reload observer wired into EVERY config manager, so a silent reload failure
	// (parse error → keep last-good → edited config quietly inert) surfaces as
	// tenant_api_config_reload_failures_total{component} (rate) AND
	// tenant_api_config_last_reload_successful{component} (current state). Both
	// reload paths are observed: the periodic WatchLoop only WARN-logs, and the
	// post-write Reload's error is answered to the writer as 503
	// STATE_RELOAD_FAILED (handler/state.go, #1073) but tells no one else.
	// MUST be installed
	// BEFORE the WatchLoop goroutines below start AND before the server serves
	// (handlers reach the observer via Reload) — both hold at this point in startup.
	managers := configManagers(rbacMgr, tenantOrgMgr, federationPolicyMgr, groupMgr, viewMgr)
	wireConfigReloadObserver(handler.NewConfigReloadObserver(configManagerLabels(managers)), managers)

	// ── config hot-reload goroutines ──────────────────────────────────────────
	// Every config manager reloads on the same cadence. #2856: a state
	// ConfigMap can be edited out of band (kubectl), so groups and views
	// reload like the file-backed managers.
	stopCh := make(chan struct{})
	for _, m := range managers {
		go m.WatchLoop(*reloadInterval, stopCh)
	}
	if prTracker != nil {
		go prTracker.WatchLoop(stopCh)
	}

	// v2.9.0 ADR-020 #521: federation offboarding orphan detector.
	// Warn-only — flags zombie tokens / stale subset files for the
	// offboarding runbook; never auto-revokes (a transient conf.d
	// glitch must not nuke live tenants' tokens).
	if federationMgr != nil {
		go orphan.NewDetector(writer.Tenants, orphan.SubsetTenants(stateStore), federationMgr.ListAllRecords).
			Run(*reloadInterval, stopCh)
		// ADR-028 §證據通道 / #1234: evidence-channel liveness canary. Gated on the
		// SAME `federationMgr != nil` condition as the orphan detector on
		// purpose — the canary asserts that the federation REVOCATION evidence
		// path works, and with federation disabled there is no revocation
		// producer to assert anything about. Emitting it anyway would report a
		// healthy evidence channel on a deployment that cannot produce evidence.
		go token.NewHeartbeater().Run(*federationHeartbeatInterval, stopCh)
	}

	// ── Router ────────────────────────────────────────────────────────────────
	// v2.8.0 B-6 PR-1: per-caller rate limiter config. The middleware is
	// mounted inside buildRouter after ResolveIdentity, so the limiter keys
	// on the resolved caller (ADR-027 §2).
	rlCfg, rlMalformed := handler.RateLimitConfigFromEnv(*rateLimitPerMin)
	if rlMalformed {
		slog.Warn("rate limit env malformed, falling back to default",
			"env_value", *rateLimitPerMin,
			"default_per_min", rlCfg.RequestsPerMinute)
	}

	// #144: parse TA_MAX_BODY_BYTES. Empty / valid → no warn;
	// malformed (negative, zero, non-numeric) → WARN + fallback.
	maxBodyBytes, mbbMalformed := handler.MaxBodyBytesFromEnv(maxBodyBytesEnv)
	if mbbMalformed {
		slog.Warn("max body bytes env malformed, falling back to default",
			"env_value", maxBodyBytesEnv,
			"default_bytes", maxBodyBytes)
	}
	deps.MaxBodyBytes = maxBodyBytes
	slog.Info("request body size limit", "max_bytes", maxBodyBytes)
	maxBatchBodyBytes, mbbbMalformed := handler.MaxBatchBodyBytesFromEnv(maxBatchBodyBytesEnv)
	if mbbbMalformed {
		slog.Warn("max batch body bytes env malformed, falling back to default",
			"env_value", maxBatchBodyBytesEnv,
			"default_bytes", maxBatchBodyBytes)
	}
	deps.MaxBatchBodyBytes = maxBatchBodyBytes
	// ⛔ Log the EFFECTIVE value, not just the configured one: MaxBatchBody()
	// clamps to the global TA_MAX_BODY_BYTES, so an operator who lowers the
	// global cap below this one would otherwise read a startup line stating a
	// budget the server never enforces.
	slog.Info("batch request body size limit",
		"max_bytes", maxBatchBodyBytes,
		"effective_max_bytes", deps.MaxBatchBody())
	// #1722: the per-document ceiling is resolved at gitops package-init (it sits
	// on a package-level function, not a Writer), which runs BEFORE
	// configureLogger — so the malformed flag is re-derived and logged HERE,
	// through the configured JSON handler, rather than warned from init where it
	// would bypass TA_LOG_LEVEL and the platform's log pipeline.
	if _, tdbMalformed := gitops.TenantDocBytesFromEnv(os.Getenv("TA_MAX_TENANT_DOC_BYTES")); tdbMalformed {
		slog.Warn("max tenant doc bytes env malformed, falling back to default",
			"env_value", os.Getenv("TA_MAX_TENANT_DOC_BYTES"),
			"default_bytes", gitops.MaxTenantDocBytes())
	}
	slog.Info("tenant document size limit", "max_bytes", gitops.MaxTenantDocBytes())
	if rlCfg.RequestsPerMinute > 0 {
		slog.Info("rate limiter enabled", "per_min_per_caller", rlCfg.RequestsPerMinute)
	} else {
		slog.Info("rate limiter disabled", "hint", "set TA_RATE_LIMIT_PER_MIN > 0 to enable")
	}
	// PR-11/11: stopCh terminates the limiter's bucket-sweeper
	// goroutine alongside the rbac/policy/tracker WatchLoops.
	// The second return value (limiter handle) is for tests;
	// /metrics finds the limiter via activeLimiter, set inside
	// RateLimit().
	rlMw, _ := handler.RateLimit(rlCfg, stopCh)

	// Route table + middleware chain live in routes.go::buildRouter (LD-6
	// P4b §5b) so the route-manifest test can enumerate every write-method
	// route against the org-gate manifest. Behavior-identical extraction.
	r := buildRouter(routerDeps{
		Deps:            deps,
		RBAC:            rbacMgr,
		Events:          handler.EventStream(deps, eventHub), // #3123: filtered per subscriber
		Identity:        rbac.HeaderResolver{Identity: proxyIdentity},
		DevBypass:       *devBypassAuth,
		DevBypassEmail:  *devBypassEmail,
		DevBypassGroups: *devBypassGroups,
		RateLimit:       rlMw,
	})

	// ── HTTP servers with graceful shutdown ───────────────────────────────────
	// PR-11/11: timeouts now configurable via TA_{READ,WRITE,IDLE}_TIMEOUT.
	//
	// ADR-027 §2, §3: two listeners, two routers. The network TCP listener
	// (--addr) serves only /health, /ready and /metrics and refuses identity
	// headers (buildTCPRouter); the API router `r` is served only on the
	// pod-internal Unix socket behind the same pod's oauth2-proxy. Each
	// server's ConnContext stamps its listener (tcp|uds) onto every request
	// context at accept time — CONNECTION-derived, so a request cannot forge
	// it. ResolveIdentity, mounted only on `r`, skips headers on a request
	// stamped with any other listener; an unstamped request (an in-process
	// test serving `r` directly) is resolved, so every http.Server serving
	// `r` must stamp ListenerUDS.
	srvTCP := &http.Server{
		Addr:         *listenAddr,
		Handler:      buildTCPRouter(deps, proxyIdentity),
		ReadTimeout:  *readTimeout,
		WriteTimeout: *writeTimeout,
		IdleTimeout:  *idleTimeout,
		ConnContext: func(ctx context.Context, _ net.Conn) context.Context {
			return rbac.WithListener(ctx, rbac.ListenerTCP)
		},
	}
	slog.Info("http server timeouts",
		"read", *readTimeout, "write", *writeTimeout, "idle", *idleTimeout)

	// The API's Unix socket. A bind failure is fatal (fail-loud): without it
	// tenant-api has no API at all.
	udsListener, err := listenUnix(*humanSocket)
	if err != nil {
		log.Fatalf("FATAL: human socket: %v", err)
	}
	// Emit the tenant_api_human_socket_up gauge (the Ready self-dial drives
	// its value).
	handler.SetHumanSocketConfigured(true)
	srvUDS := &http.Server{
		Handler:      r,
		ReadTimeout:  *readTimeout,
		WriteTimeout: *writeTimeout,
		IdleTimeout:  *idleTimeout,
		ConnContext: func(ctx context.Context, _ net.Conn) context.Context {
			return rbac.WithListener(ctx, rbac.ListenerUDS)
		},
	}
	slog.Info("API served on the Unix socket (ADR-027 §2)", "path", *humanSocket)

	// Graceful shutdown on SIGTERM / SIGINT
	quit := make(chan os.Signal, 1)
	signal.Notify(quit, syscall.SIGTERM, syscall.SIGINT)

	go func() {
		slog.Info("tenant-api listening", "addr", *listenAddr)
		if err := srvTCP.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			log.Fatalf("FATAL: listen: %v", err)
		}
	}()

	go func() {
		slog.Info("tenant-api listening (API)", "socket", *humanSocket)
		// A non-ErrServerClosed error means the API plane died — fatal, so
		// the kubelet restarts the pod rather than the process serving only
		// probes.
		if err := srvUDS.Serve(udsListener); err != nil && err != http.ErrServerClosed {
			log.Fatalf("FATAL: human socket serve: %v", err)
		}
	}()

	<-quit
	slog.Info("tenant-api shutting down")

	if err := taskMgr.Close(); err != nil {
		slog.Warn("task manager close error", "error", err)
	}
	close(stopCh)

	// #675: gracefully tear down SSE before srv.Shutdown. SSE streams are never
	// idle, so without this srv.Shutdown blocks the full 15s grace period waiting
	// for them to drain, then severs them abruptly. Hub.Shutdown broadcasts a
	// "server_shutdown" hint (so clients back off with jitter instead of
	// stampeding the new pod) and closes the streams, letting Shutdown finish in
	// milliseconds. 2s reconnect hint: long enough to cover a typical new-pod
	// readiness gap, short enough not to feel like an outage to a watching client.
	eventHub.Shutdown(2 * time.Second)

	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	// Shut down BOTH servers on the same deadline. The UDS server first so the
	// human plane drains before the TCP plane; either Shutdown returning is
	// logged but non-fatal (we're already exiting). srvUDS.Shutdown also closes
	// the underlying listener, which unlinks the socket file (Go UnixListener
	// semantics) — the successor pod's unlink-before-bind covers an unclean exit.
	if err := srvUDS.Shutdown(ctx); err != nil {
		slog.Warn("human socket shutdown error", "error", err)
	}
	if err := srvTCP.Shutdown(ctx); err != nil {
		slog.Warn("shutdown error", "error", err)
	}
	slog.Info("tenant-api stopped")
}

// parseDurationOrDefault parses a Go duration string ("30s", "1m") and
// returns def on empty input or parse error. Errors are logged at WARN
// so misconfigured TA_*_TIMEOUT env vars don't silently fall back —
// the operator sees the rejected value and the chosen default.
func parseDurationOrDefault(s string, def time.Duration) time.Duration {
	if s == "" {
		return def
	}
	d, err := time.ParseDuration(s)
	if err != nil {
		slog.Warn("invalid duration env value, using default",
			"value", s, "default", def, "error", err)
		return def
	}
	return d
}

// envIntOrDefault parses the environment variable as a positive int, or
// returns def when it is unset. Like parseDurationOrDefault it is lenient: a
// value that is not a positive integer is logged and def used — these are
// tuning knobs, and the Helm chart's values schema refuses a bad one first.
func envIntOrDefault(key string, def int) int {
	s := os.Getenv(key)
	if s == "" {
		return def
	}
	n, err := strconv.Atoi(s)
	if err != nil || n < 1 {
		slog.Warn("invalid positive-integer env value, using default",
			"key", key, "value", s, "default", def)
		return def
	}
	return n
}

// envOrDefault returns the environment variable value or the default if unset.
//
// ⚠️ Set-but-empty also returns def. That is wrong for a value whose default
// is the MORE OPEN side — use envNonEmptyOrDefault there (#2491).
func envOrDefault(key, def string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return def
}

// errEnvSetButEmpty is the reason resolveNonEmptyEnv rejects a value.
var errEnvSetButEmpty = errors.New("set but empty")

// resolveNonEmptyEnv is envNonEmptyOrDefault's parse contract, split out so it
// is testable without the process exit (#2491).
//
// Unset keeps def. Set to "" or whitespace only is rejected rather than read
// as "unset": an unrendered Helm/Kustomize/Compose variable produces exactly
// that, and for the values this guards, def is the more open side — direct
// write (no review). Landing there from an empty value is
// indistinguishable from choosing it (ADR-034's failure shape). envBool may
// treat whitespace as unset because every flag it serves defaults to the
// fail-closed false; these do not.
func resolveNonEmptyEnv(raw string, set bool, def string) (string, error) {
	if !set {
		return def, nil
	}
	if strings.TrimSpace(raw) == "" {
		return "", errEnvSetButEmpty
	}
	return raw, nil
}

// envNonEmptyOrDefault is envOrDefault for a value whose default is the more
// open side: unset keeps def, set-but-empty refuses to start. Like envBool it
// runs while flags are being defined, so it fires before flag.Parse.
func envNonEmptyOrDefault(key, def string) string {
	raw, set := os.LookupEnv(key)
	v, err := resolveNonEmptyEnv(raw, set, def)
	if err != nil {
		log.Fatalf("FATAL: %s is %v (%q). Refusing to start: unset it for the default, or give it a value. "+
			"An empty value is not read as unset because the default here is the more open choice (#2491, ADR-034).",
			key, err, raw)
	}
	return v
}

// errRBACFlagEmpty is checkRBACFlag's rejection.
var errRBACFlagEmpty = errors.New("--rbac was given an empty path; give it the path to _rbac.yaml (without one every request is denied)")

// checkRBACFlag rejects --rbac passed explicitly with an empty or whitespace
// value (#2491, R3): an explicit empty value is the same accident
// envNonEmptyOrDefault rejects for TA_RBAC_PATH.
func checkRBACFlag(explicit bool, v string) error {
	if explicit && strings.TrimSpace(v) == "" {
		return errRBACFlagEmpty
	}
	return nil
}

// checkReloadInterval refuses a --reload-interval that is not positive: the
// managers' WatchLoops and the PR tracker tick on it (time.NewTicker panics
// on a non-positive duration), and there is no "never reload" setting.
func checkReloadInterval(d time.Duration) error {
	if d <= 0 {
		return fmt.Errorf("invalid value %q for flag -reload-interval: must be a positive duration (e.g. 30s)", d)
	}
	return nil
}

// errGeneratorSocketMissing is checkGeneratorSocketFlag's rejection.
var errGeneratorSocketMissing = errors.New("--generator-socket (TA_GENERATOR_SOCKET) is required: every content-changing conf.d write " +
	"is judged by the generator container (`da-tools generator-service`, ADR-036 §3) on that Unix socket, and without it " +
	"no write could be judged (#2903)")

// checkIdentityPlaneFlags refuses a start without the API's Unix socket or
// without the oauth2-proxy config file that says which headers carry
// identity (ADR-027 §2: neither is optional).
func checkIdentityPlaneFlags(humanSocket, oauth2ProxyConfig string) error {
	if strings.TrimSpace(humanSocket) == "" {
		return errors.New("--human-socket (TA_HUMAN_SOCKET) is required: the API is served only on this Unix socket, behind the same pod's oauth2-proxy (ADR-027 §2)")
	}
	if strings.TrimSpace(oauth2ProxyConfig) == "" {
		return errors.New("--oauth2-proxy-config (TA_OAUTH2_PROXY_CONFIG) is required: the oauth2-proxy config file decides which headers carry the caller's identity (ADR-027 §2)")
	}
	return nil
}

// checkDevBypassEmail refuses a dev bypass whose identity has no email: the
// injected principal would pass the RBAC gate on its groups alone while
// carrying no caller to log, rate-limit or attribute commits to.
func checkDevBypassEmail(email string) error {
	if strings.TrimSpace(email) == "" {
		return errors.New("--dev-bypass-email (TA_DEV_BYPASS_EMAIL) is empty: the dev bypass needs an email for the identity it injects (ADR-022)")
	}
	return nil
}

// checkGeneratorSocketFlag refuses to start without a generator socket
// (#2903): writes are never committed unjudged, so there is no mode without
// the generator container.
func checkGeneratorSocketFlag(v string) error {
	if strings.TrimSpace(v) == "" {
		return errGeneratorSocketMissing
	}
	return nil
}

// flagExplicit reports whether name was passed on the command line (as
// opposed to taking its default). Call after Parse.
func flagExplicit(fs *flag.FlagSet, name string) bool {
	found := false
	fs.Visit(func(f *flag.Flag) {
		if f.Name == name {
			found = true
		}
	})
	return found
}

// errEnvBoolUnparseable carries the operator-facing reason a TA_* boolean env
// var was rejected. Split out from envBool so the parse contract is testable
// without the process-exit that the real call site needs (#1599).
var errEnvBoolUnparseable = errors.New("not a boolean")

// parseEnvBool interprets one raw env-var value as a flag default.
//
// Unset — or whitespace only, which is what a YAML scalar carrying nothing but
// layout produces — means "operator said nothing", so the flag keeps its own
// default. Everything else goes through strconv.ParseBool, which is the exact
// parser flag.Bool uses for the command line: a value the command line would
// reject is rejected here too, instead of being silently downgraded.
//
// ADR-034: these switches decide whether a check RUNS (e.g. the dev auth
// bypass), so "false" must not double as the
// value an unrecognized input lands on — a typo would then be byte-identical
// to a deliberate opt-out. Two shapes the pre-#1599 parser accepted are gone
// on purpose: "yes"/"on" (the command line never took them either) and
// mixed case like "tRuE" (ParseBool already accepts true/True/TRUE).
//
// The one deliberate divergence from flag.Bool is the surrounding TrimSpace:
// a flag value is passed through the shell verbatim, while an env var is
// routinely produced by YAML or Compose, where trailing whitespace is carrier
// noise rather than operator intent. Trimming cannot turn an unrecognized
// value into a legal one — " ture " is still rejected — so it does not
// reopen the gap ADR-034 closes.
func parseEnvBool(raw string) (bool, error) {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return false, nil
	}
	v, err := strconv.ParseBool(trimmed)
	if err != nil {
		return false, errEnvBoolUnparseable
	}
	return v, nil
}

// envBool resolves a TA_* boolean env var into a flag default, and refuses to
// start on a value it cannot parse.
//
// ⚠️ It is called while flags are being DEFINED, so it fires before
// flag.Parse: an unparseable env var is fatal even when the operator also
// passes the matching command-line flag explicitly. That is intended — the
// broken value is still a statement of intent nobody can act on — but it
// means the process cannot reach --help either.
func envBool(key string) bool {
	v, err := parseEnvBool(os.Getenv(key))
	if err != nil {
		log.Fatalf("FATAL: %s=%q is %v — accepted: 1, t, T, TRUE, true, True, 0, f, F, FALSE, false, False "+
			"(and unset for the flag default). Refusing to start rather than silently treating it as false, "+
			"because this switch decides whether a check runs (ADR-034).", key, os.Getenv(key), err)
	}
	return v
}

// pathExists reports whether a filesystem path exists (used by the
// dev-bypass Kubernetes poison-pill guard to probe the SA token mount).
func pathExists(p string) bool {
	_, err := os.Stat(p)
	return err == nil
}

// formatClaimHeaders renders a claim-name→headerName map as deterministic
// (key-sorted) "claim=Header-Name" CSV for the startup INFO log. This is
// startup config only — no request-carried claim values are ever logged.
func formatClaimHeaders(m map[string]string) string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	pairs := make([]string, 0, len(keys))
	for _, k := range keys {
		pairs = append(pairs, k+"="+m[k])
	}
	return strings.Join(pairs, ",")
}

// recipePreviewer is the recipe-preview client for socket, or nil (the
// interface's nil, not a typed nil) when the socket is not configured.
func recipePreviewer(socket string) handler.RecipePreviewer {
	if socket == "" {
		return nil
	}
	slog.Info("recipe-preview container configured (ADR-027 §5)", "socket", socket)
	return recipepreview.NewClient(socket)
}

// configManager is what main does with every hot-reloading config manager:
// install the reload observer, then run its WatchLoop. Label is the component
// the manager reports its reloads under. It holds the method values rather
// than the manager behind an interface: converting the managers to an
// interface would make every exported method of their method sets look
// reachable to deadcode (tests/ops/test_tenant_api_deadcode_ratchet.py),
// hiding unused ones.
type configManager struct {
	Label             string
	SetReloadObserver func(configwatcher.ReloadObserver)
	WatchLoop         func(interval time.Duration, stopCh <-chan struct{})
}

// reloadingManager is the methods configManagerOf takes the values of.
type reloadingManager interface {
	Label() string
	SetReloadObserver(configwatcher.ReloadObserver)
	WatchLoop(interval time.Duration, stopCh <-chan struct{})
}

// configManagerOf captures m's label and methods. Instantiated per concrete
// manager type, so no manager is converted to an interface value.
func configManagerOf[M reloadingManager](m M) configManager {
	return configManager{Label: m.Label(), SetReloadObserver: m.SetReloadObserver, WatchLoop: m.WatchLoop}
}

// configManagers is the one list of config managers main runs. Both the
// reload-observer wiring and the WatchLoop goroutines range over it, so a
// manager cannot get one without the other. Its parameters name each manager
// type, so a new manager that main builds is added here by the compiler's
// help rather than by remembering several places.
func configManagers(rbacMgr *rbac.Manager, tenantOrgMgr *tenantorg.Manager,
	federationPolicyMgr *fedpolicy.Manager, groupMgr *groups.Manager, viewMgr *views.Manager,
) []configManager {
	return []configManager{
		configManagerOf(rbacMgr),
		configManagerOf(tenantOrgMgr),
		configManagerOf(federationPolicyMgr),
		configManagerOf(groupMgr),
		configManagerOf(viewMgr),
	}
}

// configManagerLabels is the component set of the config-reload metrics: the
// label of every manager in managers.
func configManagerLabels(managers []configManager) []string {
	labels := make([]string, len(managers))
	for i, m := range managers {
		labels[i] = m.Label
	}
	return labels
}

// wireConfigReloadObserver installs the one shared reload observer into every
// config manager. Each SetReloadObserver replays that manager's initial-load
// outcome, which is what moves its last-reload-successful gauge off the
// observer's starting 0 ("not yet confirmed", #1073); a component that never
// reports keeps reading 0 and fires TenantApiConfigReloadStale.
// TestWireConfigReloadObserver_CoversEveryComponent compares the components
// wired here against the observer's component set. Split out of main (and not
// inlined there) so that test can call the wiring main actually runs.
func wireConfigReloadObserver(obs configwatcher.ReloadObserver, managers []configManager) {
	for _, m := range managers {
		m.SetReloadObserver(obs)
	}
}

// startupTree is the part of *gitops.Writer settleTreeThenLoadRBAC drives.
type startupTree interface {
	RecoverBatchPublish() error
	LeavePRBranch() error
	PruneBatchWorktrees() error
	PruneCommitIndexes() error
	PruneAtomicTemps() error
	CheckHEAD() error
}

// settleTreeThenLoadRBAC runs the startup settling of the serving tree and
// only then loads the RBAC policy (#4967): a --rbac path inside that tree
// must be read as the base branch has it, not as an interrupted publish or
// a stranded PR branch left it. Every settling step only warns on failure;
// an RBAC load error is returned.
func settleTreeThenLoadRBAC(writer startupTree, configDir, gitDir, rbacPath string, claimHeaders map[string]string) (*rbac.Manager, error) {
	// #2900: a batch runs in a staging worktree; one a killed process left
	// behind is removed here, before serving and outside the writer lock. A
	// publish the process was killed in (branch advanced, worktree not yet)
	// is finished first: the worktree is brought up to the branch. #3173: a
	// direct write whose outcome was unknown is settled here too.
	if err := writer.RecoverBatchPublish(); err != nil {
		slog.Warn("could not finish an interrupted publish", "error", err)
	}
	// #1723: a serving tree a PR branch was left checked out in (by a
	// version that wrote PR branches there) goes back on base once; on
	// failure the first direct write tries again and refuses itself.
	if err := writer.LeavePRBranch(); err != nil {
		slog.Warn("could not return the config worktree from a PR branch to base", "error", err)
	}
	if err := writer.PruneBatchWorktrees(); err != nil {
		slog.Warn("could not prune leftover batch worktrees", "error", err)
	}
	// #1535: a direct write's temporary commit index a killed process left
	// in the git dir — before serving, outside the writer lock, likewise.
	if err := writer.PruneCommitIndexes(); err != nil {
		slog.Warn("could not prune leftover temporary commit indexes", "error", err)
	}
	// #1070: writeFileAtomic's temp files a killed process left beside the
	// files it was replacing — conf.d on a PVC keeps them across restarts.
	if err := writer.PruneAtomicTemps(); err != nil {
		slog.Warn("could not prune leftover temp files of interrupted writes", "error", err)
	}
	// #1535 item 6: every tenant write samples HEAD before it reads or
	// judges anything, so without a readable HEAD every write fails with
	// 500 — say so once at startup rather than only per request.
	if err := writer.CheckHEAD(); err != nil {
		slog.Warn("config dir has no readable git HEAD: every tenant write will fail with an internal error until it is a git repository with a commit",
			"config_dir", configDir, "git_dir", gitDir, "error", err)
	}
	return rbac.NewManager(rbacPath, claimHeaders)
}
