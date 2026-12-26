// tenant-api: Tenant Management API server for the Dynamic Alerting Platform.
//
// Architecture: ADR-301 — commit-on-write GitOps + oauth2-proxy sidecar auth.
//
// Usage: `tenant-api --help` lists every flag with its environment variable;
// the README's 環境變數 table is the same list.
//
// @title          Tenant API
// @version        v2.9.25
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
	"strings"
	"syscall"
	"time"

	"github.com/vencil/tenant-api/internal/async"
	"github.com/vencil/tenant-api/internal/configwatcher"
	"github.com/vencil/tenant-api/internal/federation/account"
	"github.com/vencil/tenant-api/internal/federation/fedpolicy"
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
)

// configureLogger wires slog's default to a JSON handler on stderr.
// Called before any other startup work so even early-init failures
// emit structured lines. levelName is TA_LOG_LEVEL (debug / info / warn /
// error; any other value is info).
func configureLogger(levelName string) {
	level := slog.LevelInfo
	switch levelName {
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
	// `tenant-api state|config|log-projection ...` runs in place of the
	// server, with its own flags (subcommand.go).
	if run := subcommandOf(os.Args); run != nil {
		os.Exit(run(os.Args[2:], os.Stdin, os.Stdout, os.Stderr))
	}

	// ── Flags ──────────────────────────────────────────────────────────────────
	// Every setting is a row of the settings table (settings.go); a flag takes
	// its default from the row's TA_* variable.
	f := registerServerFlags(flag.CommandLine, processEnv)
	envOnly := readServerEnv(processEnv)

	flag.Parse()
	// ADR-203 §12: an unknown TA_* variable is a usage error, like an unknown
	// flag (env_check.go).
	if !checkTAEnv(os.Environ(), os.Stderr) {
		os.Exit(2)
	}
	// A numeric flag outside its setting's range is a usage error, exit 2
	// like a value the flag package rejects (a non-positive
	// --reload-interval would panic every WatchLoop's ticker).
	if err := checkFlagRanges(flag.CommandLine); err != nil {
		fmt.Fprintf(os.Stderr, "tenant-api: %v\n", err)
		os.Exit(2)
	}
	if err := checkRBACFlag(flagExplicit(flag.CommandLine, "rbac"), f.RBACPath); err != nil {
		log.Fatalf("FATAL: %v (#2491)", err)
	}
	if err := checkGeneratorSocketFlag(f.GeneratorSocket); err != nil {
		log.Fatalf("FATAL: %v", err)
	}
	if err := checkIdentityPlaneFlags(f.HumanSocket, f.OAuth2ProxyConfig); err != nil {
		log.Fatalf("FATAL: %v", err)
	}

	// Structured (JSON) logging via slog. Configure before
	// any Manager / Writer / Tracker construction so their initial-
	// load logs go through the same pipeline.
	configureLogger(envOnly.LogLevel)

	slog.Info("tenant-api starting", "config_dir", f.State.ConfigDir, "addr", f.Addr)

	// ── dev-auth-bypass safety (ADR-303) ──────────────────────────────────────
	// Layer 3: runtime poison pill — refuse (panic) to start with the bypass
	// inside a Kubernetes cluster. Layer 2: loud WARN + /metrics tripwire gauge.
	if f.DevBypassAuth {
		if err := checkDevBypassEmail(f.DevBypassEmail); err != nil {
			log.Fatalf("FATAL: %v", err)
		}
		rbac.DevBypassK8sGuard(os.Getenv, pathExists)
		handler.SetDevBypassActive(true)
		slog.Warn("⚠️  DEV AUTH BYPASS ACTIVE — a dev identity is injected on the Unix-socket (API) plane for requests oauth2-proxy sent without one. LOCAL DEV ONLY; never enable in production.",
			"inject_email", f.DevBypassEmail, "inject_groups", f.DevBypassGroups)
	}

	// ── Dependencies ──────────────────────────────────────────────────────────
	// ADR-305 §2: the oauth2-proxy config file the same pod's oauth2-proxy
	// runs with decides which headers carry email, groups and each extra
	// claim; tenant-api reads that file rather than keeping a list of its own.
	// A file whose shape is ambiguous stops the start. Read BEFORE the RBAC
	// manager because the injected claims participate in _rbac.yaml
	// validation (a match.claims rule on a claim no header carries is
	// rejected at load — initial load fatal below, hot-reload keeps
	// last-good). The INFO line logs claim and header NAMES only.
	proxyIdentity, err := loadProxyIdentity(f.OAuth2ProxyConfig)
	if err != nil {
		log.Fatalf("FATAL: --oauth2-proxy-config: %v", err)
	}
	claimHeaders := proxyIdentity.ClaimHeaders
	slog.Info("identity headers from the oauth2-proxy config", "config", f.OAuth2ProxyConfig,
		"email", proxyIdentity.EmailHeader, "groups", proxyIdentity.GroupsHeader, "claims", formatClaimHeaders(claimHeaders))

	writer := gitops.NewWriter(f.State.ConfigDir, f.GitDir)
	writer.SetBaseBranch(f.GitBaseBranch) // #638: explicit PR-mode base
	envOnly.applyToWriter(writer)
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
	// #2903 (ADR-203 §4): every content-changing write asks the generator
	// container before it commits; /metrics reads its state and appends its
	// own metrics.
	generatorGate := generator.NewGate(generator.NewClient(f.GeneratorSocket), strings.TrimSpace(f.DeployPolicy))
	writer.SetValidator(generatorGate)
	handler.SetGeneratorSource(generatorGate)
	slog.Info("generator container configured (ADR-203 §3)", "socket", f.GeneratorSocket, "deploy_policy", f.DeployPolicy)
	// #4967: the serving tree is settled (an interrupted publish finished, a
	// stranded PR branch left) BEFORE _rbac.yaml is loaded: --rbac may name a
	// file tracked in that tree, and loading it first would serve the policy
	// of the old branch until the first watcher poll. #5106: in PR mode the
	// tree is brought to the remote base there too.
	rbacMgr, err := settleTreeThenLoadRBAC(writer, followsRemoteBase(f.WriteMode), f.State.ConfigDir, f.GitDir, f.RBACPath, claimHeaders)
	if err != nil {
		log.Fatalf("FATAL: rbac init: %v", err)
	}
	if len(rbacMgr.Get().Groups) == 0 {
		slog.Warn("_rbac.yaml is absent or has no rules: every request is denied (ADR-305 §7: there is no open mode)")
	}

	// ADR-305 §7: every scope axis (metadata read, metadata write, org) is
	// enforced; there is no shadow mode. The recorder is wired unconditionally
	// so tenant_api_scope_denied_total is always present (0-series) and counts
	// decisions a scope axis denied.
	rbacMgr.SetScopeAuditor(handler.NewScopeDeniedRecorder())

	// #2856: the state store, and the one-time move of these records out of
	// conf.d. Import never overwrites a record the store already holds.
	stateStore, err := wireStateStore(*f.State)
	if err != nil {
		log.Fatalf("FATAL: %v", err)
	}
	{
		// The AccountID floor reads the registry's git history — when conf.d is
		// a git repository at all. A plain directory (gitRepoUrl unset, a
		// pre-populated volume) has no history to read, so it is skipped
		// rather than failing the boot.
		var hist statemigrate.History
		repoDir := f.GitDir
		if repoDir == "" {
			repoDir = f.State.ConfigDir
		}
		if _, err := os.Stat(filepath.Join(repoDir, ".git")); err == nil {
			hist = writer
		}
		ictx, cancel := context.WithTimeout(context.Background(), f.WriteTimeout)
		rep, ierr := statemigrate.Import(ictx, stateStore, f.State.ConfigDir, hist, statemigrate.FleetSize(account.FleetSizeOf(writer.Tenants)))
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

	// #2903 (ADR-203 §4): the domain policy (_domain_policy.yaml in conf.d)
	// is judged by the route generator container on every write; tenant-api
	// no longer reads it.

	// ADR-305 §7: tenant→organization mapping (_tenant_orgs.yaml) backing
	// the org-scope authorization axis. Admin-only (no write API) and strict-
	// parsed: a malformed org-boundary file is FATAL (an unparseable file is not
	// safe to serve, like _rbac.yaml), but a missing/empty file is the benign
	// default (no tenant has any org — org-scope simply grants nothing extra).
	// The axis covers list visibility (P4a, ScopeAllowed), per-tenant write
	// authorization (P4b, AllowedInOrg via handler.OrgAllowed) and read-by-id
	// (P4c, AllowedInOrgRead via the resolver wired below); an org-scoped rule
	// grants nothing on an unlabeled tenant (ADR-305 §7).
	tenantOrgMgr, err := tenantorg.NewManager(f.State.ConfigDir)
	if err != nil {
		log.Fatalf("FATAL: tenantorg init: %v", err)
	}

	// ADR-305 §7: wire the tenant→orgs resolver into the RBAC manager so
	// the read-by-id middleware gate can evaluate the org axis (rbac does not
	// import tenantorg — the resolver is a func value, mirroring SetScopeAuditor).
	rbacMgr.SetOrgResolver(func(tid string) []string {
		orgs, _ := tenantOrgMgr.OrgsForTenant(tid)
		return orgs
	})

	// Saved Views for tenant-manager UI
	viewMgr := views.NewManager(stateStore)

	// ADR-404 §隔離與治理的分界: federation 2-tier policy — the platform
	// metric whitelist and the per-tenant subsets, both records in the
	// state store; the handler reads a tenant's subset on demand.
	federationPolicyMgr := fedpolicy.NewManager(stateStore)

	// ADR-404 §白名單收錄檢查: federation admission validator. nil when
	// --federation-prometheus-url is unset — admission is then disabled
	// and whitelist edits are schema-checked only.
	federationValidator := fedpolicy.NewAdmissionValidator(f.FederationPrometheusURL)
	if federationValidator == nil {
		slog.Info("federation admission validator disabled — set --federation-prometheus-url to enable")
	}

	// ADR-105 §3 (#741): metric discovery catalog backing the
	// portal recipe-authoring UX. Shares the same Prometheus backend as
	// the admission validator; nil (→ HTTP 503) when the URL is unset.
	metricDiscoverer := fedpolicy.NewMetricDiscoverer(f.FederationPrometheusURL)
	if metricDiscoverer == nil {
		slog.Info("metric discovery disabled — set --federation-prometheus-url to enable")
	}
	// ADR-102 §3 (#716): per-tenant version reconciliation, same backend.
	versionProber := fedpolicy.NewVersionProber(f.FederationPrometheusURL)

	// Async task manager for batch operations
	taskMgr := async.NewManager(async.DefaultWorkerCount)
	// #2913: /metrics reads how many of its tasks panicked (recovered, failed).
	handler.SetAsyncTaskSource(taskMgr)
	// #2939 D3c: /metrics reads the store faults of the Writer's last conf.d walk.
	handler.SetStoreUnreadableSource(writer)

	// PR-based write-back mode (ADR-301) — supports GitHub + GitLab. The
	// backend selection is wirePRBackend (wire.go).
	prClient, prTracker, wm := wirePRBackend(prBackendFlags{
		Mode:           f.WriteMode,
		GitHubRepo:     f.GitHubRepo,
		BaseBranch:     f.GitBaseBranch,
		GitLabProject:  f.GitLabProject,
		GitHubToken:    envOnly.GitHubToken,
		GitHubAPIURL:   envOnly.GitHubAPIURL,
		GitLabToken:    envOnly.GitLabToken,
		GitLabAPIURL:   envOnly.GitLabAPIURL,
		ReloadInterval: f.ReloadInterval,
	})

	// ADR-404 §Token: federation token signer. Optional — when
	// --federation-key is unset wireFederation returns nil and the
	// /federation routes below stay unregistered. Token
	// records live in a Kubernetes ConfigMap so tenant-api stays
	// stateless and can run multi-replica.
	federationMgr, accountHighWater, federationNS, err := wireFederation(*f.Federation)
	if err != nil {
		log.Fatalf("FATAL: federation init: %v", err)
	}
	// #4828: after wireFederation, so the history hooks the token store's
	// expiry prune before anything can write.
	f.History.ServerWriteTimeout = f.WriteTimeout
	federationHistory := wireFederationHistory(f.History, federationNS, federationMgr)
	// ADR-405 (#609): monotonic AccountID allocator for log
	// federation. Shares federation's --federation-key gate — it is only
	// consulted for capability=logs token issuance and the backfill
	// endpoint. The registry is a record in the state store (stateStore).
	var accountAllocator *account.Allocator
	if federationMgr != nil {
		accountAllocator = account.NewAllocator(stateStore, account.FleetSizeOf(writer.Tenants)).WithHighWater(accountHighWater)
		// #609 fail-loud startup guard: if the AccountID registry is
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
			"store_configmap", f.Federation.ConfigMapName, "store_namespace", federationNS,
			"account_registry", account.RegistryFileName)
		if len(rbacMgr.Get().Groups) == 0 {
			slog.Warn("federation endpoint enabled but _rbac.yaml has no rules — ALL access is denied, including token issuance; fix the _rbac.yaml referenced by --rbac")
		}
	}

	// Wire all handler dependencies into a single struct.
	// #1988: the tenant list / search snapshot (a config.LoadDirAt of conf.d)
	// loads only under the writer's tree lock, never waits for it, and goes
	// stale whenever a write section ends — see handler.WireTenantSnapshots.
	tenantSnapshots := handler.WireTenantSnapshots(writer, f.State.ConfigDir, wm.IsPRMode())

	deps := &handler.Deps{
		ConfigDir:          f.State.ConfigDir,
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
		WritesNotDelivered: envOnly.WritesNotDelivered,
		HumanSocketPath:    f.HumanSocket,
		SearchCache:        tenantSnapshots,
		RecipePreview:      recipePreviewer(f.RecipePreviewSocket),
		// #609 CodeRabbit: the fleet-wide AccountID backfill must be bounded by
		// the operator's --write-timeout, NOT the global 30s request Timeout
		// middleware — the handler detaches from the request deadline and uses
		// this instead (see federation.BackfillAccounts).
		BackfillTimeoutDur: f.WriteTimeout,
		// #2903: an async batch's deadline (the generator gets what is left).
		WriteTimeoutDur: f.WriteTimeout,
	}

	// #1056: one shared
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
		go m.WatchLoop(f.ReloadInterval, stopCh)
	}
	if prTracker != nil {
		go prTracker.WatchLoop(stopCh)
	}
	if wm.IsPRMode() {
		followRemoteBase(writer, f.ReloadInterval, stopCh)
	}

	// ADR-404 #521: federation offboarding orphan detector.
	// Warn-only — flags zombie tokens / stale subset records for the
	// offboarding runbook; never auto-revokes (a transient conf.d
	// glitch must not nuke live tenants' tokens).
	if federationMgr != nil {
		go orphan.NewDetector(writer.Tenants, orphan.SubsetTenants(stateStore), federationMgr.ListAllRecords).
			Run(f.ReloadInterval, stopCh)
		// ADR-406 §證據通道 / #1234: evidence-channel liveness canary. Gated on the
		// SAME `federationMgr != nil` condition as the orphan detector on
		// purpose — the canary asserts that the federation REVOCATION evidence
		// path works, and with federation disabled there is no revocation
		// producer to assert anything about. Emitting it anyway would report a
		// healthy evidence channel on a deployment that cannot produce evidence.
		go token.NewHeartbeater().Run(f.FederationHeartbeatInterval, stopCh)
	}

	// ── Router ────────────────────────────────────────────────────────────────
	// Per-caller rate limiter config. The middleware is
	// mounted inside buildRouter after ResolveIdentity, so the limiter keys
	// on the resolved caller (ADR-305 §2).
	rlCfg := handler.DefaultRateLimit()
	rlCfg.RequestsPerMinute = f.RateLimitPerMin

	deps.MaxBodyBytes = envOnly.MaxBodyBytes
	slog.Info("request body size limit", "max_bytes", envOnly.MaxBodyBytes)
	deps.MaxBatchBodyBytes = envOnly.MaxBatchBodyBytes
	// ⛔ Log the EFFECTIVE value, not just the configured one: MaxBatchBody()
	// clamps to the global TA_MAX_BODY_BYTES, so an operator who lowers the
	// global cap below this one would otherwise read a startup line stating a
	// budget the server never enforces.
	slog.Info("batch request body size limit",
		"max_bytes", envOnly.MaxBatchBodyBytes,
		"effective_max_bytes", deps.MaxBatchBody())
	slog.Info("tenant document size limit", "max_bytes", gitops.MaxTenantDocBytes())
	if rlCfg.RequestsPerMinute > 0 {
		slog.Info("rate limiter enabled", "per_min_per_caller", rlCfg.RequestsPerMinute)
	} else {
		slog.Info("rate limiter disabled", "hint", "set TA_RATE_LIMIT_PER_MIN > 0 to enable")
	}
	// stopCh terminates the limiter's bucket-sweeper
	// goroutine alongside the rbac/policy/tracker WatchLoops.
	// The second return value (limiter handle) is for tests;
	// /metrics finds the limiter via activeLimiter, set inside
	// RateLimit().
	rlMw, _ := handler.RateLimit(rlCfg, stopCh)

	// The middleware chain is routes.go::buildRouter and the API routes are
	// the table in routes_table.go, so the route-manifest tests can build the
	// same router and enumerate every route against the org-gate manifests.
	r := buildRouter(routerDeps{
		Deps:            deps,
		RBAC:            rbacMgr,
		Identity:        rbac.HeaderResolver{Identity: proxyIdentity},
		DevBypass:       f.DevBypassAuth,
		DevBypassEmail:  f.DevBypassEmail,
		DevBypassGroups: f.DevBypassGroups,
		RateLimit:       rlMw,
	})

	// ── HTTP servers with graceful shutdown ───────────────────────────────────
	// Timeouts come from TA_{READ,WRITE,IDLE}_TIMEOUT.
	//
	// ADR-305 §2, §3: two listeners, two routers. The network TCP listener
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
		Addr:         f.Addr,
		Handler:      buildTCPRouter(deps, proxyIdentity),
		ReadTimeout:  f.ReadTimeout,
		WriteTimeout: f.WriteTimeout,
		IdleTimeout:  f.IdleTimeout,
		ConnContext: func(ctx context.Context, _ net.Conn) context.Context {
			return rbac.WithListener(ctx, rbac.ListenerTCP)
		},
	}
	slog.Info("http server timeouts",
		"read", f.ReadTimeout, "write", f.WriteTimeout, "idle", f.IdleTimeout)

	// The API's Unix socket. A bind failure is fatal (fail-loud): without it
	// tenant-api has no API at all.
	udsListener, err := listenUnix(f.HumanSocket)
	if err != nil {
		log.Fatalf("FATAL: human socket: %v", err)
	}
	// Emit the tenant_api_human_socket_up gauge (the Ready self-dial drives
	// its value).
	handler.SetHumanSocketConfigured(true)
	srvUDS := &http.Server{
		Handler:      r,
		ReadTimeout:  f.ReadTimeout,
		WriteTimeout: f.WriteTimeout,
		IdleTimeout:  f.IdleTimeout,
		ConnContext: func(ctx context.Context, _ net.Conn) context.Context {
			return rbac.WithListener(ctx, rbac.ListenerUDS)
		},
	}
	slog.Info("API served on the Unix socket (ADR-305 §2)", "path", f.HumanSocket)

	// Graceful shutdown on SIGTERM / SIGINT
	quit := make(chan os.Signal, 1)
	signal.Notify(quit, syscall.SIGTERM, syscall.SIGINT)

	go func() {
		slog.Info("tenant-api listening", "addr", f.Addr)
		if err := srvTCP.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			log.Fatalf("FATAL: listen: %v", err)
		}
	}()

	go func() {
		slog.Info("tenant-api listening (API)", "socket", f.HumanSocket)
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

// errRBACFlagEmpty is checkRBACFlag's rejection.
var errRBACFlagEmpty = errors.New("--rbac was given an empty path; give it the path to _rbac.yaml (without one every request is denied)")

// checkRBACFlag rejects --rbac passed explicitly with an empty or whitespace
// value (#2491, R3): an explicit empty value is the same accident
// the settings table rejects for TA_RBAC_PATH (typeOpenString).
func checkRBACFlag(explicit bool, v string) error {
	if explicit && strings.TrimSpace(v) == "" {
		return errRBACFlagEmpty
	}
	return nil
}

// errGeneratorSocketMissing is checkGeneratorSocketFlag's rejection.
var errGeneratorSocketMissing = errors.New("--generator-socket (TA_GENERATOR_SOCKET) is required: every content-changing conf.d write " +
	"is judged by the generator container (`da-tools generator-service`, ADR-203 §3) on that Unix socket, and without it " +
	"no write could be judged (#2903)")

// checkIdentityPlaneFlags refuses a start without the API's Unix socket or
// without the oauth2-proxy config file that says which headers carry
// identity (ADR-305 §2: neither is optional).
func checkIdentityPlaneFlags(humanSocket, oauth2ProxyConfig string) error {
	if strings.TrimSpace(humanSocket) == "" {
		return errors.New("--human-socket (TA_HUMAN_SOCKET) is required: the API is served only on this Unix socket, behind the same pod's oauth2-proxy (ADR-305 §2)")
	}
	if strings.TrimSpace(oauth2ProxyConfig) == "" {
		return errors.New("--oauth2-proxy-config (TA_OAUTH2_PROXY_CONFIG) is required: the oauth2-proxy config file decides which headers carry the caller's identity (ADR-305 §2)")
	}
	return nil
}

// checkDevBypassEmail refuses a dev bypass whose identity has no email: the
// injected principal would pass the RBAC gate on its groups alone while
// carrying no caller to log, rate-limit or attribute commits to.
func checkDevBypassEmail(email string) error {
	if strings.TrimSpace(email) == "" {
		return errors.New("--dev-bypass-email (TA_DEV_BYPASS_EMAIL) is empty: the dev bypass needs an email for the identity it injects (ADR-303)")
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
	slog.Info("recipe-preview container configured (ADR-305 §5)", "socket", socket)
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
	SyncBase() error
	ClearStaleGitLocks()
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
//
// followRemote (PR mode, #5106): the tree is then brought to the remote base,
// which is what the git-clone init container's pull does in direct mode. A
// remote that cannot be reached does not stop the start: the tree serves what
// it has, WatchBase keeps trying, and the metric shows it.
func settleTreeThenLoadRBAC(writer startupTree, followRemote bool, configDir, gitDir, rbacPath string, claimHeaders map[string]string) (*rbac.Manager, error) {
	if followRemote {
		writer.ClearStaleGitLocks()
	}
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
	if followRemote {
		if err := writer.SyncBase(); err != nil {
			slog.Error("could not bring the config worktree to the remote base — reads may answer old content until it can", "error", err)
		}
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

// followsRemoteBase reports whether the --write-mode input is a PR mode. An
// input that is no mode at all is refused later, by wirePRBackend.
func followsRemoteBase(rawMode string) bool {
	wm, err := parseWriteMode(rawMode)
	return err == nil && wm.IsPRMode()
}

// followRemoteBase keeps reads at the remote base from here on (#5106) and
// has /metrics say since when.
func followRemoteBase(writer *gitops.Writer, interval time.Duration, stopCh <-chan struct{}) {
	handler.SetBaseSyncSource(writer)
	go writer.WatchBase(interval, stopCh)
}
