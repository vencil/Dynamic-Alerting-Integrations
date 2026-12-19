package main

import (
	"context"
	"flag"
	"fmt"
	"path/filepath"
	"runtime/debug"
	"strings"
	"time"

	"k8s.io/client-go/kubernetes"

	"github.com/vencil/tenant-api/internal/proxyconfig"
	"github.com/vencil/tenant-api/internal/statestore"
)

// stateFlags are the CLI-flag values consumed by wireStateStore (#2856).
type stateFlags struct {
	Kind          string // --state-store: "configmap" or "dir"
	ConfigMapName string // --state-configmap
	Namespace     string // --state-namespace (empty → pod's own namespace)
	Dir           string // --state-dir
	ConfigDir     string // --config-dir: the state dir must lie outside it
}

// registerStateFlags registers --config-dir and the state-store flags on fs.
// The server and `tenant-api state restore` (#2884) both call it, so the
// two read the same settings from the same TA_* variables.
func registerStateFlags(fs *flag.FlagSet, env envSource) *stateFlags {
	f := &stateFlags{}
	env.String(fs, &f.ConfigDir, "config-dir")
	env.String(fs, &f.Kind, "state-store")
	env.String(fs, &f.ConfigMapName, "state-configmap")
	env.String(fs, &f.Namespace, "state-namespace")
	env.String(fs, &f.Dir, "state-dir")
	return f
}

// registerFederationStoreFlags registers the federation key and token-store
// flags on fs, shared like registerStateFlags: the restore reads live logs
// tokens from the store the server writes them to. TTL is the server's own.
func registerFederationStoreFlags(fs *flag.FlagSet, env envSource) *federationFlags {
	f := &federationFlags{}
	env.String(fs, &f.KeyPath, "federation-key")
	env.String(fs, &f.ConfigMapName, "federation-store")
	env.String(fs, &f.Namespace, "federation-namespace")
	return f
}

// wireStateStore builds the store for tenant-api's own records (groups,
// views, the federation whitelist and subsets, the AccountID registry).
//
// There is deliberately no default: the old default — files in the conf.d
// git tree, committed and never pushed — is what lost these records on
// every emptyDir restart, and a silent fallback to any local directory
// would bring that back. The Helm chart passes `configmap`; try-local's
// docker compose passes `dir` with a volume outside conf.d.
func wireStateStore(f stateFlags) (statestore.Store, error) {
	t, err := resolveStateTarget(f, buildInClusterClientset)
	if err != nil {
		return nil, err
	}
	if t.Kind == "configmap" {
		return statestore.NewConfigMap(t.Client, t.Namespace, t.ConfigMap)
	}
	return statestore.NewDir(t.Dir)
}

// stateTarget is the store stateFlags select, judged: a ConfigMap (with the
// client and the resolved namespace) or a directory.
type stateTarget struct {
	Kind      string // "configmap" or "dir"
	Client    kubernetes.Interface
	Namespace string
	ConfigMap string
	Dir       string
}

// resolveStateTarget judges f — the server, `state show` and `log-projection
// run` all judge the settings here. A ConfigMap store's client is built
// from newClient; nothing is opened.
func resolveStateTarget(f stateFlags, newClient func() (kubernetes.Interface, error)) (stateTarget, error) {
	switch f.Kind {
	case "configmap":
		client, err := newClient()
		if err != nil {
			return stateTarget{}, fmt.Errorf("state store: %w", err)
		}
		ns, err := namespaceOr(f.Namespace)
		if err != nil {
			return stateTarget{}, fmt.Errorf("state store: resolve namespace (or set --state-namespace): %w", err)
		}
		return stateTarget{Kind: f.Kind, Client: client, Namespace: ns, ConfigMap: f.ConfigMapName}, nil
	case "dir":
		if f.Dir == "" {
			return stateTarget{}, fmt.Errorf("state store: --state-store=dir needs --state-dir")
		}
		if within(f.Dir, f.ConfigDir) {
			// Inside conf.d the records would be read as tenant config and
			// swept into git commits — the arrangement #2856 removed.
			return stateTarget{}, fmt.Errorf("state store: --state-dir %q must lie outside --config-dir %q", f.Dir, f.ConfigDir)
		}
		return stateTarget{Kind: f.Kind, Dir: f.Dir}, nil
	case "":
		return stateTarget{}, fmt.Errorf("state store: --state-store is required (configmap for Kubernetes, dir for a single host); " +
			"groups, views, federation settings and the AccountID registry no longer live in conf.d (#2856)")
	default:
		return stateTarget{}, fmt.Errorf("state store: --state-store must be configmap or dir, got %q", f.Kind)
	}
}

// within reports whether path is dir or lies under it (lexically, after
// making both absolute). An empty dir contains nothing.
func within(path, dir string) bool {
	if dir == "" {
		return false
	}
	p, err1 := filepath.Abs(path)
	d, err2 := filepath.Abs(dir)
	if err1 != nil || err2 != nil {
		return false
	}
	rel, err := filepath.Rel(d, p)
	return err == nil && rel != ".." && !strings.HasPrefix(rel, ".."+string(filepath.Separator))
}

// readStateSnapshot reads every record of the store f selects, read-only, for
// `tenant-api state show` (ADR-036 §12). The settings are judged as
// wireStateStore judges them, but the store is never opened for writing: a
// state directory is not created and a missing one — like a missing
// ConfigMap — is an error, never an empty store.
func readStateSnapshot(f stateFlags) (map[string][]byte, error) {
	read, err := stateSnapshotReader(f, buildInClusterClientset)
	if err != nil {
		return nil, err
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	return read(ctx)
}

// stateSnapshotReader judges f once and returns a reader of every record of
// the store it selects, as readStateSnapshot reads them. A ConfigMap store's
// client is built here, once, from newClient: `log-projection run` reads the
// store every interval through the one reader, and each read is cancelled
// with the ctx it is given (the run's, which SIGTERM ends).
func stateSnapshotReader(f stateFlags, newClient func() (kubernetes.Interface, error)) (func(context.Context) (map[string][]byte, error), error) {
	t, err := resolveStateTarget(f, newClient)
	if err != nil {
		return nil, err
	}
	if t.Kind == "configmap" {
		return func(ctx context.Context) (map[string][]byte, error) {
			return statestore.ReadConfigMapSnapshot(ctx, t.Client, t.Namespace, t.ConfigMap)
		}, nil
	}
	return func(context.Context) (map[string][]byte, error) { return statestore.ReadDirSnapshot(t.Dir) }, nil
}

// registerOAuth2ProxyConfigFlag registers --oauth2-proxy-config on fs for
// `tenant-api config check` (ADR-036 §12), from the same row the server's flag
// is: an RBAC file is checked against the claims the deployment's oauth2-proxy
// injects, read from the same flag or TA_OAUTH2_PROXY_CONFIG.
func registerOAuth2ProxyConfigFlag(fs *flag.FlagSet, env envSource) *string {
	var p string
	env.String(fs, &p, "oauth2-proxy-config")
	return &p
}

// loadProxyIdentity reads the identity headers from the oauth2-proxy config
// file at path; "" gives proxyconfig.Default(). Only the offline `config
// check` commands pass ""; the server refuses to start without the file
// (checkIdentityPlaneFlags).
func loadProxyIdentity(path string) (proxyconfig.Identity, error) {
	if path == "" {
		return proxyconfig.Default(), nil
	}
	return proxyconfig.Load(path)
}

// version is set at build time (-ldflags "-X main.version=..."); when it is
// empty the module's build information names the build.
var version string

// tenantAPIVersion is the version `state show` and `config check` print, so
// a reader can tell which tenant-api judged the records.
func tenantAPIVersion() string {
	if version != "" {
		return version
	}
	bi, ok := debug.ReadBuildInfo()
	if !ok {
		return "unknown"
	}
	v := bi.Main.Version
	for _, s := range bi.Settings {
		if s.Key == "vcs.revision" && s.Value != "" {
			return v + "+" + s.Value
		}
	}
	if v == "" {
		return "unknown"
	}
	return v
}
