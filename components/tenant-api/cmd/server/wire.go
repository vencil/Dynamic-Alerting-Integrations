package main

// PR-mode backend bootstrap (ADR-011).
//
// `direct` write-back is the boring default — no platform integration
// at all. The two PR-mode variants (GitHub PRs, GitLab MRs) each need
// to: validate required token / repo / project flags, build the
// platform Client, optionally point it at a self-hosted API endpoint,
// run a startup ValidateToken probe, and create the matching Tracker.
//
// In v2.7.0 this lived inline in main(); the resulting 50+ lines of
// switch-case made main() hard to read. PR-5 extracts it here so
// main() shows the wiring shape (flag-parse → managers → backend →
// router) without a paragraph of GitHub vs GitLab branching in the
// middle.

import (
	"errors"
	"fmt"
	"log"
	"log/slog"
	"os"
	"strings"
	"time"

	"github.com/vencil/tenant-api/internal/federation/history"
	"github.com/vencil/tenant-api/internal/federation/token"
	gh "github.com/vencil/tenant-api/internal/github"
	gl "github.com/vencil/tenant-api/internal/gitlab"
	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/tenant-api/internal/platform"
	"k8s.io/client-go/kubernetes"
	"k8s.io/client-go/rest"
)

// prBackendFlags are the CLI-flag values consumed by wirePRBackend.
// Bundling them avoids passing 6 positional args to the helper and
// makes the contract obvious at the call site in main.go.
type prBackendFlags struct {
	Mode           string        // raw value of --write-mode / TA_WRITE_MODE
	GitHubRepo     string        // owner/repo
	GitHubBase     string        // PR target branch
	GitLabProject  string        // group/project or numeric ID
	GitLabBranch   string        // MR target branch
	GitHubToken    string        // TA_GITHUB_TOKEN
	GitHubAPIURL   string        // TA_GITHUB_API_URL; empty = github.com
	GitLabToken    string        // TA_GITLAB_TOKEN
	GitLabAPIURL   string        // TA_GITLAB_API_URL; empty = gitlab.com
	ReloadInterval time.Duration // tracker poll cadence
}

// errWriteModeUnknown carries the operator-facing reason a --write-mode /
// TA_WRITE_MODE value was rejected. Split out from wirePRBackend so the
// parse contract is testable without the process-exit the real call site
// needs (#1559), the same split parseEnvBool makes for the bool settings
// (settings.go).
var errWriteModeUnknown = errors.New("not one of the three write-back modes")

// writeModeLegalValues is the set the --write-mode INPUT is checked against.
// The values already existed as constants in internal/handler; what was
// missing was any code comparing the input to them.
//
// ⛔ "pr" is NOT an input (#1594): it gave the binary a fourth spelling the
// Helm chart never wired (the chart keys its GitHub flags on pr-github). The
// one SSOT for "what an operator may write" is this three-value set, and
// helm/tenant-api/values.schema.json is pinned to it by chart_schema_test.go.
// Downstream code asks WriteMode.IsPRMode(), never for one PR spelling.
var writeModeLegalValues = []handler.WriteMode{
	handler.WriteModeDirect,
	handler.WriteModePRGitHub,
	handler.WriteModePRGitLab,
}

// parseWriteMode resolves one raw --write-mode / TA_WRITE_MODE value against
// the legal-value set.
//
// ADR-034: `direct` is both a legal value and — before #1559 — the `default:`
// arm every unrecognized input landed on, running the same code and printing
// the same startup line as a deliberate `--write-mode=direct`. A deployment
// that believed every write went through review had no signal at startup that
// it did not. So an input outside the set must be rejected, not resolved.
//
// Two deliberate calls about what counts as "outside the set":
//
//   - Surrounding whitespace is trimmed, matching parseEnvBool (settings.go) and
//     for the same reason: env vars are routinely produced by YAML or Compose,
//     where trailing whitespace is carrier noise rather than operator intent.
//     Trimming cannot turn an unrecognized value into a legal one — " pr-guthub "
//     is still rejected — so it does not reopen the gap ADR-034 closes.
//   - Case is NOT folded. "PR" and "DIRECT" are rejected. Unlike the bool path,
//     where strconv.ParseBool's own contract already accepts TRUE/True, there is
//     no standard-library parser here whose case handling to inherit, and every
//     legal value in the chart, the README and the flag's own usage string is
//     lowercase. Folding case would be this code guessing at intent, which is
//     the habit ADR-034 argues against.
//
// An empty value is rejected too. It cannot mean "operator said nothing" at
// this point: an unset TA_WRITE_MODE has already become "direct", and a
// set-but-empty one was refused by the settings table (typeOpenString) before flags were
// parsed (#2491). Empty here means someone passed --write-mode= explicitly.
func parseWriteMode(raw string) (handler.WriteMode, error) {
	wm := handler.WriteMode(strings.TrimSpace(raw))
	for _, legal := range writeModeLegalValues {
		if wm == legal {
			return wm, nil
		}
	}
	return "", errWriteModeUnknown
}

// forgeClient is what wirePRBackend does with a forge's client.
type forgeClient interface {
	platform.Client
	SetBaseURL(url string)
	ValidateToken() error
	ListOpenPRs() ([]platform.PRInfo, error)
}

// forgeSpec is one PR-mode write-back forge: how its client is built from
// prBackendFlags and what its startup lines and refusals name.
type forgeSpec struct {
	provider  string // "github" / "gitlab": the tracker's provider label and the log prefix
	change    string // "PR" / "MR"
	tokenEnv  string // the variable holding the token
	targetArg string // the flag and variable naming the repository / project
	targetKey string // the startup line's key for the target
	branchKey string // the startup line's key for the branch
	// settings picks the forge's token, target, branch and API URL out of f.
	settings  func(f prBackendFlags) (token, target, branch, apiURL string)
	newClient func(token, target, branch string) (forgeClient, error)
}

// forgeSpecs are the PR modes' forges. TestForgeSpecsCoverThePRModes holds
// them to the PR modes of writeModeLegalValues.
var forgeSpecs = map[handler.WriteMode]forgeSpec{
	handler.WriteModePRGitHub: {
		provider: "github", change: "PR", tokenEnv: "TA_GITHUB_TOKEN",
		targetArg: "--github-repo (or TA_GITHUB_REPO)", targetKey: "repo", branchKey: "base",
		settings: func(f prBackendFlags) (string, string, string, string) {
			return f.GitHubToken, f.GitHubRepo, f.GitHubBase, f.GitHubAPIURL
		},
		newClient: func(token, target, branch string) (forgeClient, error) { return gh.NewClient(token, target, branch) },
	},
	handler.WriteModePRGitLab: {
		provider: "gitlab", change: "MR", tokenEnv: "TA_GITLAB_TOKEN",
		targetArg: "--gitlab-project (or TA_GITLAB_PROJECT)", targetKey: "project", branchKey: "target",
		settings: func(f prBackendFlags) (string, string, string, string) {
			return f.GitLabToken, f.GitLabProject, f.GitLabBranch, f.GitLabAPIURL
		},
		newClient: func(token, target, branch string) (forgeClient, error) { return gl.NewClient(token, target, branch) },
	},
}

// wirePRBackend resolves the PR-mode variant, builds the
// corresponding platform.Client + platform.Tracker, and returns the
// WriteMode as parsed. Direct mode returns (nil, nil, WriteModeDirect).
//
// On an unrecognized write mode, or missing required settings, the helper
// calls log.Fatalf. Token-validation failures are logged at WARN (the
// deployment may have a deferred secret rotation; PR ops will surface the
// auth failure when actually invoked).
func wirePRBackend(f prBackendFlags) (platform.Client, platform.Tracker, handler.WriteMode) {
	wm, err := parseWriteMode(f.Mode)
	if err != nil {
		log.Fatalf("FATAL: --write-mode (or TA_WRITE_MODE) = %q is %v — accepted: direct, pr-github, pr-gitlab. "+
			"Refusing to start rather than falling back to direct commit-on-write, because that fallback is "+
			"indistinguishable from a deliberate --write-mode=direct, down to the startup log line (ADR-034).",
			f.Mode, err)
	}
	if wm == handler.WriteModeDirect {
		slog.Info("direct write mode (commit-on-write)")
		return nil, nil, handler.WriteModeDirect
	}
	spec, ok := forgeSpecs[wm]
	if !ok {
		// Unreachable while writeModeLegalValues and forgeSpecs agree. It
		// stops them silently disagreeing: a PR mode added to the legal-value
		// set but given no forge here would otherwise land on direct
		// commit-on-write — the exact ADR-034 shape #1559 is about.
		log.Fatalf("BUG: write-mode %q passed validation but has no wiring arm (ADR-034)", wm)
	}
	token, target, branch, apiURL := spec.settings(f)
	if token == "" {
		log.Fatalf("FATAL: %s is required when write-mode=%s", spec.tokenEnv, wm)
	}
	if target == "" {
		log.Fatalf("FATAL: %s is required when write-mode=%s", spec.targetArg, wm)
	}
	client, err := spec.newClient(token, target, branch)
	if err != nil {
		log.Fatalf("FATAL: %s client: %v", spec.provider, err)
	}
	if apiURL != "" {
		client.SetBaseURL(apiURL)
	}
	if err := client.ValidateToken(); err != nil {
		slog.Warn(spec.provider+" token validation failed", "error", err, "note", spec.change+" operations may fail")
	}
	slog.Info(spec.provider+" "+spec.change+" write-back mode enabled", spec.targetKey, target, spec.branchKey, branch)
	return client, platform.NewPollingTracker(client.ListOpenPRs, spec.provider, f.ReloadInterval), wm
}

// federationFlags are the CLI-flag values consumed by wireFederation.
type federationFlags struct {
	KeyPath       string        // --federation-key (empty disables the endpoint)
	ConfigMapName string        // --federation-store (the store ConfigMap name)
	Namespace     string        // --federation-namespace (empty → pod's own namespace)
	TTL           time.Duration // --federation-token-ttl
}

// wireFederation builds the federation-token Manager backed by the
// ConfigMap store (ADR-020 §Token). It also returns the
// resolved store namespace so the caller can log where the store
// actually lives (it may have been derived, not passed explicitly).
//
// An empty KeyPath disables the feature: it returns (nil, "", nil)
// *before* touching Kubernetes, so a deployment that does not use
// federation needs neither an in-cluster client nor any ConfigMap RBAC.
//
// The store ConfigMap must already exist — the Helm chart pre-creates
// it (sub-issue IV-2m) so tenant-api's RBAC can be get+update on one
// resourceName with no namespace-wide create. NewConfigMapStore fails
// loud on NotFound.
//
// The AccountID high-water mark (#2928) lives on the same ConfigMap and is
// returned alongside, nil when federation is off.
func wireFederation(f federationFlags) (*token.Manager, *token.HighWater, string, error) {
	if f.KeyPath == "" {
		return nil, nil, "", nil
	}
	client, err := buildInClusterClientset()
	if err != nil {
		return nil, nil, "", fmt.Errorf("federation: %w", err)
	}
	ns, err := namespaceOr(f.Namespace)
	if err != nil {
		return nil, nil, "", fmt.Errorf("federation: resolve namespace: %w", err)
	}
	store, err := token.NewConfigMapStore(client, ns, f.ConfigMapName)
	if err != nil {
		return nil, nil, "", err
	}
	mgr, err := token.NewManager(f.KeyPath, store, f.TTL)
	if err != nil {
		return nil, nil, "", err
	}
	return mgr, token.NewHighWater(client, ns, f.ConfigMapName), ns, nil
}

// federationHistoryFlags are the CLI-flag values consumed by
// wireFederationHistory (#4828).
type federationHistoryFlags struct {
	ConfigMapName string        // --federation-history-store
	Retention     time.Duration // --federation-history-retention
	MaxRevoked    int           // --federation-history-max-revoked
	MaxExpired    int           // --federation-history-max-expired
	// ServerWriteTimeout is --write-timeout: a history write is bounded by
	// history.WriteTimeoutFor(it), so the history cannot hold a revocation's
	// response past the server's write deadline.
	ServerWriteTimeout time.Duration
}

// wireFederationHistory builds the best-effort token history (#4828) in the
// federation store's namespace and hooks it to mgr's expiry prune.
//
// It never fails the start: the history is a convenience, not part of the
// revocation path. The ConfigMap store is opened lazily (no API call here),
// so a missing ConfigMap or missing RBAC shows up per request as a skipped
// write and a 503 on the history endpoint. Only a client that cannot be
// built at all — which wireFederation already did successfully — returns
// nil, and the feature is then off.
func wireFederationHistory(f federationHistoryFlags, namespace string, mgr *token.Manager) *history.Recorder {
	if mgr == nil {
		return nil
	}
	client, err := buildInClusterClientset()
	if err != nil {
		slog.Warn("federation token history disabled: no Kubernetes client", "error", err)
		return nil
	}
	lim := history.Limits{Retention: f.Retention, MaxRevoked: f.MaxRevoked, MaxExpired: f.MaxExpired}
	rec := history.NewRecorder(history.NewConfigMapStore(client, namespace, f.ConfigMapName, lim, nil), history.WriteTimeoutFor(f.ServerWriteTimeout), nil)
	mgr.SetExpiredObserver(func(recs []token.Record) { rec.Record("expired", history.Expired(recs)) })
	slog.Info("federation token history enabled (best effort)",
		"configmap", f.ConfigMapName, "namespace", namespace,
		"retention", f.Retention, "max_revoked", f.MaxRevoked, "max_expired", f.MaxExpired,
		"write_timeout", history.WriteTimeoutFor(f.ServerWriteTimeout))
	return rec
}

// namespaceOr is ns, or the pod's own namespace (inClusterNamespace) when ns
// is empty.
func namespaceOr(ns string) (string, error) {
	if ns != "" {
		return ns, nil
	}
	return inClusterNamespace()
}

// inClusterNamespace reads the pod's own namespace from the
// service-account projected volume — the standard path every
// in-cluster pod carries. An operator can bypass this with
// --federation-namespace (e.g. running the store ConfigMap in a
// dedicated monitoring namespace).
func inClusterNamespace() (string, error) {
	const saNamespacePath = "/var/run/secrets/kubernetes.io/serviceaccount/namespace"
	b, err := os.ReadFile(saNamespacePath)
	if err != nil {
		return "", fmt.Errorf("read %s (set --federation-namespace to override): %w", saNamespacePath, err)
	}
	ns := strings.TrimSpace(string(b))
	if ns == "" {
		return "", fmt.Errorf("%s is empty", saNamespacePath)
	}
	return ns, nil
}

// buildInClusterClientset builds a Kubernetes clientset from the in-cluster
// service-account config, shared by the federation token store and the state
// store — with one fail-loud contract: an in-cluster config that cannot be
// loaded is an error the caller turns fatal, never a silent skip.
func buildInClusterClientset() (kubernetes.Interface, error) {
	cfg, err := rest.InClusterConfig()
	if err != nil {
		return nil, fmt.Errorf("in-cluster k8s config: %w", err)
	}
	client, err := kubernetes.NewForConfig(cfg)
	if err != nil {
		return nil, fmt.Errorf("build k8s client: %w", err)
	}
	return client, nil
}
