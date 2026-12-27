package main

// The settings table: every setting tenant-api reads from a command-line flag
// or an environment variable, declared once.
//
// Each row names the flag, the environment variable, the type, the default
// (in the variable's own syntax) and the usage text. Everything else is
// derived from it:
//
//   - the flags: registerServerFlags and the subcommands register them through
//     envSource, which takes the flag's default from the variable and its
//     usage from the row (so `--help` names the variable);
//   - the variables read without a flag: envSource.envOnly, which refuses a
//     name the table does not declare;
//   - the names checkTAEnv accepts (knownTAEnv);
//   - REFERENCE.md's settings table (reference_doc_test.go), and the Helm chart
//     test, which reads the Env/Flag pairs of this file
//     (tests/helm/_render_baseline.py).
//
// Code under internal/ reads no TA_* variable: main resolves the values here
// and hands them over (internal_env_test.go keeps it that way).

import (
	"errors"
	"flag"
	"fmt"
	"log"
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/vencil/tenant-api/internal/federation/history"
	"github.com/vencil/tenant-api/internal/federation/token"
	"github.com/vencil/tenant-api/internal/gitops"
	"github.com/vencil/tenant-api/internal/handler"
)

// settingType is how a setting's text is parsed. The zero value is no type,
// so a row that forgets it fails TestSettings_RowsAreWellFormed.
type settingType int

const (
	typeString settingType = iota + 1
	// typeOpenString is a string whose "" must not read as unset (--write-mode,
	// whose default commits without review; --rbac): unset keeps the default,
	// set to "" or whitespace only refuses the start (#2491). An unrendered
	// Helm/Kustomize/Compose variable produces exactly that, and landing on
	// the default from it is indistinguishable from choosing it (the failure shape dev-rules §14 forbids).
	typeOpenString
	typeBool
	typeDuration
	typeInt
)

// settingRange is the lowest value a duration or int setting accepts. A
// negative value is never accepted. The zero value is no range, which only a
// string or bool setting may have.
type settingRange int

const (
	rangeNonNegative settingRange = iota + 1
	rangePositive
)

// setting is one row of the table.
type setting struct {
	Env     string // environment variable; "" when the setting has none
	Flag    string // command-line flag; "" when the setting has none
	Type    settingType
	Default string       // the value when unset, in the variable's own syntax
	Range   settingRange // durations and ints
	Max     int64        // ints: the highest value accepted; 0 = no ceiling
	Usage   string
}

// settings is the table. Keep a row's Env and Flag on its first line: the
// Helm chart test reads the pairs from this file.
var settings = []setting{
	// ── basics ──
	{Env: "TA_CONFIG_DIR", Flag: "config-dir", Type: typeString, Default: "/conf.d",
		Usage: "Path to conf.d/ directory containing tenant YAML files"},
	{Env: "TA_GIT_DIR", Flag: "git-dir", Type: typeString,
		Usage: "Git repository root for commit-on-write (defaults to config-dir)"},
	{Env: "TA_STATE_STORE", Flag: "state-store", Type: typeString,
		Usage: "Required. Where tenant-api keeps its own records (groups, saved views, federation settings, the AccountID registry): configmap (Kubernetes) or dir (one host, for development)."},
	{Env: "TA_STATE_CONFIGMAP", Flag: "state-configmap", Type: typeString, Default: "tenant-api-state",
		Usage: "Name of the state ConfigMap (--state-store=configmap). The Helm chart pre-creates it."},
	{Env: "TA_STATE_NAMESPACE", Flag: "state-namespace", Type: typeString,
		Usage: "Namespace of the state ConfigMap. Empty uses the pod's own namespace."},
	{Env: "TA_STATE_DIR", Flag: "state-dir", Type: typeString,
		Usage: "State directory (--state-store=dir). Must be outside --config-dir. Another program that edits its files must hold an exclusive flock on the .lock file in it."},
	{Env: "TA_RBAC_PATH", Flag: "rbac", Type: typeOpenString,
		Usage: "Path to _rbac.yaml. Without one — or with one that has no rules — every request is denied (ADR-305 §7: no open mode). An empty value refuses the start"},
	{Env: "TA_ADDR", Flag: "addr", Type: typeString, Default: ":8080",
		Usage: "HTTP listen address"},
	{Env: "", Flag: "reload-interval", Type: typeDuration, Default: "30s", Range: rangePositive,
		Usage: "How often to re-read config files and state and, in PR mode, to ask the remote for its base branch (below 10s: every 30s)"},
	{Env: "TA_RECIPE_PREVIEW_SOCKET", Flag: "recipe-preview-socket", Type: typeString,
		Usage: "ADR-305 §5: Unix socket of the recipe-preview container in this pod, which answers would-fire previews (POST /api/v1/tenants/{id}/recipe-preview) after tenant-api has authorized the caller. Empty = that route answers 503 PREVIEW_NOT_CONFIGURED"},
	{Env: "TA_GENERATOR_SOCKET", Flag: "generator-socket", Type: typeString,
		Usage: "Unix socket of the generator container (`da-tools generator-service`), which judges every content-changing conf.d write before it is committed (ADR-203 §3). Required: tenant-api refuses to start without it. The generator must run as the same uid"},
	{Env: "TA_DEPLOY_POLICY", Flag: "deploy-policy", Type: typeString,
		Usage: "Path of the deployment policy file the generator container judges with (its --policy). tenant-api hashes it to check that the generator judged with the same file. Empty = the generator runs without one (both sides must agree)"},
	{Env: "TA_HUMAN_SOCKET", Flag: "human-socket", Type: typeString,
		Usage: "ADR-305 §2: path of the pod-internal Unix domain socket the API is served on, behind the same pod's oauth2-proxy. Required: tenant-api refuses to start without it. The TCP --addr listener serves only /health, /ready and /metrics"},
	{Env: "TA_LOG_LEVEL", Flag: "", Type: typeString, Default: "info",
		Usage: "debug / info / warn / error; any other value is info"},

	// ── request limits and timeouts ──
	{Env: "TA_RATE_LIMIT_PER_MIN", Flag: "rate-limit-per-min", Type: typeInt, Default: strconv.Itoa(handler.DefaultRequestsPerMinute), Range: rangeNonNegative,
		Usage: "Per-caller rate limit (requests / 60s rolling window). 0 disables."},
	{Env: "TA_MAX_BODY_BYTES", Flag: "", Type: typeInt, Default: strconv.FormatInt(handler.DefaultMaxBodyBytes, 10), Range: rangePositive,
		Usage: "Request body cap of the non-batch endpoints (bytes)"},
	{Env: "TA_MAX_BATCH_BODY_BYTES", Flag: "", Type: typeInt, Default: strconv.FormatInt(handler.DefaultMaxBatchBodyBytes, 10), Range: rangePositive,
		Usage: "Request body cap of the two batch endpoints, POST /tenants/batch and POST /groups/{id}/batch (bytes)"},
	{Env: "TA_MAX_TENANT_DOC_BYTES", Flag: "", Type: typeInt, Default: strconv.FormatInt(gitops.DefaultMaxTenantDocBytes, 10), Range: rangePositive,
		Usage: "Largest tenant file a write may produce (bytes); for a partial write this is the merged file, not the patch"},
	{Env: "TA_READ_TIMEOUT", Flag: "read-timeout", Type: typeDuration, Default: "15s", Range: rangeNonNegative,
		Usage: "HTTP server read timeout"},
	{Env: "TA_WRITE_TIMEOUT", Flag: "write-timeout", Type: typeDuration, Default: "30s", Range: rangeNonNegative,
		Usage: "HTTP server write timeout"},
	{Env: "TA_IDLE_TIMEOUT", Flag: "idle-timeout", Type: typeDuration, Default: "60s", Range: rangeNonNegative,
		Usage: "HTTP server idle timeout"},

	// ── write-back ──
	{Env: "TA_WRITE_MODE", Flag: "write-mode", Type: typeOpenString, Default: "direct",
		Usage: "Write-back mode: 'direct' (commit-on-write), 'pr-github' (GitHub PR), 'pr-gitlab' (GitLab MR). Any other value refuses the start"},
	{Env: "TA_WRITES_NOT_DELIVERED", Flag: "", Type: typeBool, Default: "false",
		Usage: "Nothing carries this server's writes to threshold-exporter (the Helm chart's direct mode): GET /api/v1/me says so and the portal does not offer changes that would never take effect"},
	{Env: "TA_WRITE_QUEUE_DEPTH", Flag: "", Type: typeInt, Default: strconv.Itoa(gitops.DefaultWriteQueueDepth), Range: rangeNonNegative, Max: gitops.MaxWriteQueueDepth,
		Usage: "Writes that may wait behind the one in flight; more are refused. 0 = no queue"},
	{Env: "TA_GIT_BASE_BRANCH", Flag: "git-base-branch", Type: typeString, Default: "main",
		Usage: "The config repository's base branch in PR mode: reads follow it, changes are cut from it, PRs/MRs target it"},
	{Env: "TENANT_API_GIT_TIMEOUT", Flag: "", Type: typeDuration, Default: gitops.DefaultGitTimeout.String(), Range: rangePositive,
		Usage: "Deadline of one git command"},
	{Env: "TA_GIT_FETCH_TIMEOUT", Flag: "", Type: typeDuration, Default: gitops.DefaultGitFetchTimeout.String(), Range: rangePositive,
		Usage: "Deadline of the fetch of the base branch before a PR write; past it the write answers 503"},
	{Env: "TA_GITHUB_TOKEN", Flag: "", Type: typeString,
		Usage: "GitHub token (required for pr-github mode)"},
	{Env: "TA_GITHUB_REPO", Flag: "github-repo", Type: typeString,
		Usage: "GitHub repository in owner/repo format (required for pr-github mode)"},
	{Env: "TA_GITHUB_API_URL", Flag: "", Type: typeString,
		Usage: "GitHub API base URL (GitHub Enterprise); empty = github.com"},
	{Env: "TA_GITLAB_TOKEN", Flag: "", Type: typeString,
		Usage: "GitLab token (required for pr-gitlab mode)"},
	{Env: "TA_GITLAB_PROJECT", Flag: "gitlab-project", Type: typeString,
		Usage: "GitLab project path (group/project) or numeric ID (required for pr-gitlab mode)"},
	{Env: "TA_GITLAB_API_URL", Flag: "", Type: typeString,
		Usage: "GitLab API base URL (self-hosted); empty = gitlab.com"},
	{Env: "GIT_COMMITTER_NAME", Flag: "", Type: typeString,
		Usage: "Committer name of tenant-api's commits; empty = the author"},
	{Env: "GIT_COMMITTER_EMAIL", Flag: "", Type: typeString,
		Usage: "Committer email of tenant-api's commits; empty = the author"},

	// ── federation ──
	{Env: "TA_FEDERATION_KEY", Flag: "federation-key", Type: typeString,
		Usage: "Path to the RS256 private key (PEM) for signing federation tokens. Empty: the token endpoints are not registered."},
	{Env: "TA_FEDERATION_STORE", Flag: "federation-store", Type: typeString, Default: "tenant-federation-store",
		Usage: "Name of the ConfigMap holding the federation token record store (ADR-404 §Token). The Helm chart pre-creates it."},
	{Env: "TA_FEDERATION_NAMESPACE", Flag: "federation-namespace", Type: typeString,
		Usage: "Namespace of the federation store ConfigMap. Empty uses the pod's own namespace."},
	{Env: "TA_FEDERATION_TOKEN_TTL", Flag: "federation-token-ttl", Type: typeDuration, Default: token.DefaultTTL.String(), Range: rangeNonNegative,
		Usage: "Federation token lifetime (ADR-404 §Token); 0 = the default"},
	{Env: "TA_FEDERATION_HISTORY_STORE", Flag: "federation-history-store", Type: typeString, Default: "tenant-federation-history",
		Usage: "Name of the ConfigMap holding the best-effort federation token history (revoked / expired tokens), in the federation store's namespace. The Helm chart pre-creates it; when it is missing the history is off and everything else works."},
	{Env: "TA_FEDERATION_HISTORY_RETENTION", Flag: "federation-history-retention", Type: typeDuration, Default: history.DefaultRetention.String(), Range: rangeNonNegative,
		Usage: "How long an ended federation token stays in the history; 0 = the default"},
	{Env: "TA_FEDERATION_HISTORY_MAX_REVOKED", Flag: "federation-history-max-revoked", Type: typeInt, Default: strconv.Itoa(history.DefaultMaxRevoked), Range: rangePositive,
		Usage: "Most revoked tokens the history keeps across all tenants, newest first"},
	{Env: "TA_FEDERATION_HISTORY_MAX_EXPIRED", Flag: "federation-history-max-expired", Type: typeInt, Default: strconv.Itoa(history.DefaultMaxExpired), Range: rangePositive,
		Usage: "Most expired tokens the history keeps across all tenants, newest first; separate from the revoked cap"},
	{Env: "TA_FEDERATION_PROMETHEUS_URL", Flag: "federation-prometheus-url", Type: typeString,
		Usage: "Base URL of the Prometheus/VictoriaMetrics tenant-api queries: version reconciliation (GET /tenants/{id}/versions), metric discovery (GET /tenants/{id}/metrics) and the federation admission validator. Empty: the first two answer 503, admission is off."},
	{Env: "TA_FEDERATION_HEARTBEAT_INTERVAL", Flag: "federation-heartbeat-interval", Type: typeDuration, Default: token.DefaultHeartbeatInterval.String(), Range: rangeNonNegative,
		Usage: "ADR-406 evidence channel: cadence of the federation revocation evidence-channel liveness canary (must stay well below the reconciler's 30m heartbeat window); 0 = the default"},

	// ── identity and RBAC ──
	{Env: "TA_OAUTH2_PROXY_CONFIG", Flag: "oauth2-proxy-config", Type: typeString,
		Usage: "ADR-305 §2: path of the oauth2-proxy structured config file (--alpha-config) the same pod's oauth2-proxy runs with. Its injectRequestHeaders decide which headers carry email, groups and each extra claim; a file whose shape is ambiguous stops tenant-api. Required by the server; for `config check` it is optional (empty = no extra claims)."},

	// ── local development only (ADR-303) ──
	{Env: "TA_DEV_BYPASS_AUTH", Flag: "dev-bypass-auth", Type: typeBool, Default: "false",
		Usage: "LOCAL DEV ONLY: give a request on the Unix socket that has no identity, and whose Host is a localhost name, a dev identity. Panics when run in Kubernetes"},
	{Env: "TA_DEV_BYPASS_EMAIL", Flag: "dev-bypass-email", Type: typeString, Default: "dev@local",
		Usage: "Identity email injected by --dev-bypass-auth"},
	{Env: "TA_DEV_BYPASS_GROUPS", Flag: "dev-bypass-groups", Type: typeString, Default: "demo-admins",
		Usage: "Comma-separated IdP groups injected by --dev-bypass-auth (must map to tenants in _rbac.yaml)"},
}

// settingIndex finds a row by its flag or its variable name.
var settingIndex = func() map[string]*setting {
	m := make(map[string]*setting, 2*len(settings))
	for i := range settings {
		s := &settings[i]
		for _, k := range []string{s.Flag, s.Env} {
			if k == "" {
				continue
			}
			if _, dup := m[k]; dup {
				panic("BUG: settings table declares " + k + " twice")
			}
			m[k] = s
		}
	}
	return m
}()

// knownTAEnv is every TA_* variable this build reads: the table's (env_check.go).
var knownTAEnv = func() []string {
	var out []string
	for _, s := range settings {
		if strings.HasPrefix(s.Env, "TA_") {
			out = append(out, s.Env)
		}
	}
	return out
}()

// lookupSetting is the row named name, of type want; a missing row or another
// type is a bug in the caller, not an operator error.
func lookupSetting(name string, want settingType) *setting {
	s, ok := settingIndex[name]
	if !ok {
		panic("BUG: " + name + " is not in the settings table (settings.go)")
	}
	got := s.Type
	if got == typeOpenString {
		got = typeString // read as a string; only its unset/empty rule differs
	}
	if got != want {
		panic(fmt.Sprintf("BUG: setting %s is read as type %d but declared as %d", name, want, s.Type))
	}
	return s
}

// errEnvSetButEmpty is the reason a typeOpenString variable set to "" is refused.
var errEnvSetButEmpty = errors.New("set but empty")

// errEnvBoolUnparseable is the reason a typeBool variable is refused.
var errEnvBoolUnparseable = errors.New("not a boolean")

// resolveNonEmptyEnv is typeOpenString's parse contract: unset keeps def,
// set to "" or whitespace only is errEnvSetButEmpty, anything else is kept as
// given (its own parser trims it).
func resolveNonEmptyEnv(raw string, set bool, def string) (string, error) {
	if !set {
		return def, nil
	}
	if strings.TrimSpace(raw) == "" {
		return "", errEnvSetButEmpty
	}
	return raw, nil
}

// parseEnvBool interprets one raw env-var value as a flag default.
//
// Unset — or whitespace only, which is what a YAML scalar carrying nothing but
// layout produces — means "operator said nothing", so the flag keeps its own
// default. Everything else goes through strconv.ParseBool, which is the exact
// parser flag.Bool uses for the command line: a value the command line would
// reject is rejected here too, instead of being silently downgraded.
//
// dev-rules §14: these switches decide whether a check RUNS (e.g. the dev auth
// bypass), so "false" must not double as the value an unrecognized input lands
// on — a typo would then be byte-identical to a deliberate opt-out. "yes"/"on"
// and mixed case like "tRuE" are refused (the command line never took them).
//
// The one deliberate divergence from flag.Bool is the surrounding TrimSpace:
// an env var is routinely produced by YAML or Compose, where trailing
// whitespace is carrier noise rather than operator intent. Trimming cannot turn
// an unrecognized value into a legal one — " ture " is still rejected.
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

// parseNumber parses text as s's duration or int (the nanosecond count for a
// duration) and checks it against s's range.
func parseNumber(s *setting, text string) (int64, error) {
	var n int64
	switch s.Type {
	case typeDuration:
		d, err := time.ParseDuration(text)
		if err != nil {
			return 0, fmt.Errorf("not a duration (e.g. 30s, 5m)")
		}
		n = int64(d)
	case typeInt:
		// strconv.IntSize, not 64: callers hand the value to an int (flag.IntVar,
		// the write queue depth), so a value that does not fit int on this
		// platform must be refused here rather than wrap around there.
		v, err := strconv.ParseInt(text, 10, strconv.IntSize)
		if err != nil {
			return 0, fmt.Errorf("not an integer")
		}
		n = v
	default:
		panic("BUG: parseNumber on a non-numeric setting")
	}
	switch {
	case n < 0:
		return 0, fmt.Errorf("negative")
	case n == 0 && s.Range == rangePositive:
		return 0, fmt.Errorf("must be positive")
	case s.Max > 0 && n > s.Max:
		return 0, fmt.Errorf("above the ceiling %d", s.Max)
	}
	return n, nil
}

// envSource resolves settings from an environment. Every value is read when a
// caller asks for it, so a subcommand reads only the variables of the
// settings it has.
type envSource struct {
	lookup func(string) (string, bool)
	// fail stops the process on a value that cannot be used.
	fail func(error)
}

// processEnv is the process's own environment.
var processEnv = envSource{
	lookup: os.LookupEnv,
	fail:   func(err error) { log.Fatalf("FATAL: %v", err) },
}

// text is s's value as text: the variable's, or the default when it is unset
// (or, except for typeOpenString, set to "" or whitespace only).
func (e envSource) text(s *setting) string {
	if s.Env == "" {
		return s.Default
	}
	raw, set := e.lookup(s.Env)
	switch s.Type {
	case typeOpenString:
		v, err := resolveNonEmptyEnv(raw, set, s.Default)
		if err != nil {
			e.fail(fmt.Errorf("%s is %v (%q). Refusing to start: unset it for the default, or give it a value. "+
				"An empty value is not read as unset: it is what a template variable that did not render leaves behind, "+
				"and starting on the default would hide that (#2491)",
				s.Env, err, raw))
		}
		return v
	case typeString:
		if raw == "" {
			return s.Default
		}
		return raw
	default:
		if strings.TrimSpace(raw) == "" {
			return s.Default
		}
		return strings.TrimSpace(raw)
	}
}

// number is s's duration (in nanoseconds) or int. A value that does not
// parse, is negative, or is outside the row's range refuses the start: it is
// never replaced with the default, which would make a typo indistinguishable
// from leaving the variable unset.
func (e envSource) number(s *setting) int64 {
	t := e.text(s)
	n, err := parseNumber(s, t)
	if err != nil {
		if t == s.Default {
			panic(fmt.Sprintf("BUG: the default %q of %s is %v", s.Default, s.Env+s.Flag, err))
		}
		e.fail(fmt.Errorf("%s=%q is %v. Refusing to start: unset it for the default (%s), or give it a usable value",
			s.Env, t, err, s.Default))
	}
	return n
}

func (e envSource) boolean(s *setting) bool {
	if s.Env == "" {
		return s.Default == "true"
	}
	raw, _ := e.lookup(s.Env)
	if strings.TrimSpace(raw) == "" {
		return s.Default == "true"
	}
	v, err := parseEnvBool(raw)
	if err != nil {
		e.fail(fmt.Errorf("%s=%q is %v — accepted: 1, t, T, TRUE, true, True, 0, f, F, FALSE, false, False "+
			"(and unset for the flag default). Refusing to start rather than silently treating it as false: "+
			"this switch decides whether a check runs, and a typo would look the same as a deliberate false", s.Env, raw, err))
	}
	return v
}

// usage is s's usage text with the variable that sets the flag's default.
func (s *setting) usage() string {
	if s.Env == "" {
		return s.Usage
	}
	return s.Usage + " [$" + s.Env + "]"
}

// String registers flag name (a string setting) on fs into p.
func (e envSource) String(fs *flag.FlagSet, p *string, name string) {
	s := lookupSetting(name, typeString)
	fs.StringVar(p, s.Flag, e.text(s), s.usage())
}

// Bool registers flag name (a bool setting) on fs into p.
func (e envSource) Bool(fs *flag.FlagSet, p *bool, name string) {
	s := lookupSetting(name, typeBool)
	fs.BoolVar(p, s.Flag, e.boolean(s), s.usage())
}

// Duration registers flag name (a duration setting) on fs into p.
func (e envSource) Duration(fs *flag.FlagSet, p *time.Duration, name string) {
	s := lookupSetting(name, typeDuration)
	fs.DurationVar(p, s.Flag, time.Duration(e.number(s)), s.usage())
}

// Int registers flag name (an int setting) on fs into p.
func (e envSource) Int(fs *flag.FlagSet, p *int, name string) {
	s := lookupSetting(name, typeInt)
	fs.IntVar(p, s.Flag, int(e.number(s)), s.usage())
}

// EnvString is the value of variable name, a string setting with no flag.
func (e envSource) EnvString(name string) string {
	return e.text(lookupSetting(name, typeString))
}

// EnvInt is the value of variable name, an int setting with no flag.
func (e envSource) EnvInt(name string) int64 {
	return e.number(lookupSetting(name, typeInt))
}

// EnvDuration is the value of variable name, a duration setting with no flag.
func (e envSource) EnvDuration(name string) time.Duration {
	return time.Duration(e.number(lookupSetting(name, typeDuration)))
}

// checkFlagRanges refuses a numeric flag of fs given on the command line with
// a value outside its setting's range (a negative timeout, a zero
// --reload-interval, whose ticker would panic): the flag package checks the
// syntax, this the range, with the flag package's message shape.
func checkFlagRanges(fs *flag.FlagSet) error {
	var err error
	fs.Visit(func(f *flag.Flag) {
		s, ok := settingIndex[f.Name]
		if !ok || err != nil || (s.Type != typeDuration && s.Type != typeInt) {
			return
		}
		if _, perr := parseNumber(s, f.Value.String()); perr != nil {
			err = fmt.Errorf("invalid value %q for flag -%s: %v", f.Value.String(), f.Name, perr)
		}
	})
	return err
}

// serverFlags are the server's flags (registerServerFlags).
type serverFlags struct {
	State             *stateFlags
	Federation        *federationFlags
	History           federationHistoryFlags
	OAuth2ProxyConfig string

	GitDir         string
	RBACPath       string
	Addr           string
	ReloadInterval time.Duration

	// dev-auth-bypass (ADR-303): default off; a runtime poison pill panics in
	// Kubernetes, a /metrics tripwire shows it, and SAST forbids the variable
	// in manifests (#448).
	DevBypassAuth   bool
	DevBypassEmail  string
	DevBypassGroups string

	// Write-back (ADR-301). "pr" is not a mode (#1594).
	WriteMode     string
	GitHubRepo    string
	GitBaseBranch string // PR mode's one base branch (#638, #5106)
	GitLabProject string

	RateLimitPerMin int
	ReadTimeout     time.Duration
	WriteTimeout    time.Duration
	IdleTimeout     time.Duration

	FederationPrometheusURL     string
	FederationHeartbeatInterval time.Duration

	HumanSocket         string // ADR-305 §2: the API's only listener; required
	GeneratorSocket     string // #2903 (ADR-203 §3): required
	RecipePreviewSocket string // ADR-305 §5: optional
	DeployPolicy        string
}

// registerServerFlags registers every server flag on fs, each with its
// default from env.
func registerServerFlags(fs *flag.FlagSet, env envSource) *serverFlags {
	f := &serverFlags{
		// Shared with `tenant-api state` (#2884) and `config check` (ADR-203 §12).
		State:      registerStateFlags(fs, env),
		Federation: registerFederationStoreFlags(fs, env),
	}
	env.String(fs, &f.OAuth2ProxyConfig, "oauth2-proxy-config")
	env.String(fs, &f.GitDir, "git-dir")
	env.String(fs, &f.RBACPath, "rbac")
	env.String(fs, &f.Addr, "addr")
	env.Duration(fs, &f.ReloadInterval, "reload-interval")
	env.Bool(fs, &f.DevBypassAuth, "dev-bypass-auth")
	env.String(fs, &f.DevBypassEmail, "dev-bypass-email")
	env.String(fs, &f.DevBypassGroups, "dev-bypass-groups")
	env.String(fs, &f.WriteMode, "write-mode")
	env.String(fs, &f.GitHubRepo, "github-repo")
	env.String(fs, &f.GitBaseBranch, "git-base-branch")
	env.String(fs, &f.GitLabProject, "gitlab-project")
	env.Int(fs, &f.RateLimitPerMin, "rate-limit-per-min")
	env.Duration(fs, &f.ReadTimeout, "read-timeout")
	env.Duration(fs, &f.WriteTimeout, "write-timeout")
	env.Duration(fs, &f.IdleTimeout, "idle-timeout")
	env.Duration(fs, &f.Federation.TTL, "federation-token-ttl")
	env.String(fs, &f.History.ConfigMapName, "federation-history-store")
	env.Duration(fs, &f.History.Retention, "federation-history-retention")
	env.Int(fs, &f.History.MaxRevoked, "federation-history-max-revoked")
	env.Int(fs, &f.History.MaxExpired, "federation-history-max-expired")
	env.String(fs, &f.FederationPrometheusURL, "federation-prometheus-url")
	env.Duration(fs, &f.FederationHeartbeatInterval, "federation-heartbeat-interval")
	env.String(fs, &f.HumanSocket, "human-socket")
	env.String(fs, &f.GeneratorSocket, "generator-socket")
	env.String(fs, &f.RecipePreviewSocket, "recipe-preview-socket")
	env.String(fs, &f.DeployPolicy, "deploy-policy")
	return f
}

// serverEnv are the server's settings that have no flag (readServerEnv).
type serverEnv struct {
	LogLevel          string
	MaxBodyBytes      int64
	MaxBatchBodyBytes int64
	MaxTenantDocBytes int64
	WriteQueueDepth   int
	GitTimeout        time.Duration
	GitFetchTimeout   time.Duration
	CommitterName     string
	CommitterEmail    string
	GitHubToken       string
	GitHubAPIURL      string
	GitLabToken       string
	GitLabAPIURL      string

	WritesNotDelivered bool
}

// readServerEnv reads every setting of the table that has no flag.
func readServerEnv(env envSource) serverEnv {
	return serverEnv{
		LogLevel:          env.EnvString("TA_LOG_LEVEL"),
		MaxBodyBytes:      env.EnvInt("TA_MAX_BODY_BYTES"),
		MaxBatchBodyBytes: env.EnvInt("TA_MAX_BATCH_BODY_BYTES"),
		MaxTenantDocBytes: env.EnvInt("TA_MAX_TENANT_DOC_BYTES"),
		WriteQueueDepth:   int(env.EnvInt("TA_WRITE_QUEUE_DEPTH")),
		GitTimeout:        env.EnvDuration("TENANT_API_GIT_TIMEOUT"),
		GitFetchTimeout:   env.EnvDuration("TA_GIT_FETCH_TIMEOUT"),
		CommitterName:     env.EnvString("GIT_COMMITTER_NAME"),
		CommitterEmail:    env.EnvString("GIT_COMMITTER_EMAIL"),
		GitHubToken:       env.EnvString("TA_GITHUB_TOKEN"),
		GitHubAPIURL:      env.EnvString("TA_GITHUB_API_URL"),
		GitLabToken:       env.EnvString("TA_GITLAB_TOKEN"),
		GitLabAPIURL:      env.EnvString("TA_GITLAB_API_URL"),

		WritesNotDelivered: env.boolean(lookupSetting("TA_WRITES_NOT_DELIVERED", typeBool)),
	}
}

// applyToWriter hands the Writer's settings to w and the per-document
// ceiling to gitops, before anything writes.
func (e serverEnv) applyToWriter(w *gitops.Writer) {
	w.SetGitTimeout(e.GitTimeout)
	w.SetFetchTimeout(e.GitFetchTimeout)
	w.SetWriteQueueDepth(e.WriteQueueDepth)
	w.SetCommitter(e.CommitterName, e.CommitterEmail)
	gitops.SetMaxTenantDocBytes(e.MaxTenantDocBytes)
}
