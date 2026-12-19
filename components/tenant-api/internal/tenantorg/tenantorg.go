// Package tenantorg maps tenants to the organizations they belong to
// (ADR-027 §7). It backs the org-scope authorization axis: an
// org-scoped RBAC rule grants a tenant to a caller only when the caller's
// verified org claim is one of the tenant's organizations.
//
// SSOT: the admin-only _tenant_orgs.yaml file under conf.d. Like the other
// _-prefixed platform state files (_rbac.yaml / _domain_policy.yaml /
// _account_registry.yaml) the leading underscore makes every tenant-file
// scanner skip it — the threshold-exporter loader, the federation orphan
// detector, and the tenant-api list scanner all skip _-prefixed names — so
// it is never mistaken for a tenant. There is NO write API: the org→tenant
// mapping is administered out-of-band (a human commits the file); tenant-api
// only reads it.
//
// Schema (_tenant_orgs.yaml):
//
//	tenant_orgs:
//	  db-a: [ORG-4821]                 # 1:N — a tenant may belong to many orgs
//	  db-b: [ORG-4821, ORG-1900]
//	  db-c: []                          # created-but-unassigned (labeled, empty)
//
// Parsing is STRICT (yaml KnownFields), like rbac.go and UNLIKE the lenient
// policy.go: this file defines an authorization boundary, so a typo'd top-level
// key (`tenant_org:` for `tenant_orgs:`) must be a load error, not a silently
// empty map that would make every org-scoped rule behave as if no tenant has
// any org. An empty or comment-only file is the one benign empty case and
// decodes to the empty config (mirroring the rbac io.EOF special-case).
//
// Concurrency: reads are lock-free (atomic.Value in the embedded
// configwatcher.Watcher); the file hot-reloads on SHA-256 change.
package tenantorg

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/configwatcher"
)

// Config is the parsed _tenant_orgs.yaml structure: tenant ID → org list.
type Config struct {
	TenantOrgs map[string][]string `yaml:"tenant_orgs" json:"tenant_orgs"`
}

// Manager holds the hot-reloadable tenant→orgs mapping. The hot-reload
// machinery (atomic.Value + SHA-256 dedup + WatchLoop) lives in the embedded
// configwatcher.Watcher; this type only adds the OrgsForTenant lookup.
type Manager struct {
	*configwatcher.Watcher[Config]
}

// NewManager creates a Manager that reads _tenant_orgs.yaml from configDir.
// An initial-load error (a malformed / typo'd file — NOT a missing or empty
// one, which decode to the empty config) is returned so main.go can treat it
// as fatal: an unparseable org-boundary file is not safe to serve, exactly as
// with _rbac.yaml. A missing file leaves the manager in the empty-config state
// (no tenant has any org), which is the correct default for a deployment that
// does not use org-scope.
func NewManager(configDir string) (*Manager, error) {
	path := filepath.Join(configDir, "_tenant_orgs.yaml")
	w, err := configwatcher.New(path, "tenantorg", parseConfig, emptyConfig)
	if err != nil {
		return &Manager{Watcher: w}, fmt.Errorf("tenantorg: initial load failed: %w", err)
	}
	return &Manager{Watcher: w}, nil
}

// OrgsForTenant returns the organizations tenant tenantID belongs to.
//
// known reports whether the tenant appears in the mapping at all:
//   - known=false: the tenant is not in _tenant_orgs.yaml (orgs is nil).
//   - known=true, len(orgs)==0: the tenant IS listed but with an empty list
//     (created-but-unassigned).
//
// For the org-scope evaluation the two "no orgs" states behave identically
// (an org-scoped rule denies both), but they are reported
// separately so P6's reverse lookup can distinguish "never onboarded" from
// "onboarded, no org yet". A nil receiver (a Deps built without wiring the
// manager, e.g. a handler test literal) reports (nil, false) rather than
// panicking, so callers do not each need a nil guard.
func (m *Manager) OrgsForTenant(tenantID string) (orgs []string, known bool) {
	if m == nil {
		return nil, false
	}
	cfg := m.Get()
	orgs, known = cfg.TenantOrgs[tenantID]
	return orgs, known
}

// OrgsForTenantAnchored is OrgsForTenant together with hash, the SHA-256 of
// the _tenant_orgs.yaml bytes the answer was read from. Both come from one
// snapshot read (configwatcher.Watcher.Snapshot), so a reload landing between
// them cannot pair one load's organizations with another load's hash. hash is
// "" when the served mapping is not the parse of any bytes (no file, a
// missing file) — and for a nil receiver, which reports (nil, false, "").
func (m *Manager) OrgsForTenantAnchored(tenantID string) (orgs []string, known bool, hash string) {
	if m == nil {
		return nil, false, ""
	}
	cfg, hash := m.Snapshot()
	orgs, known = cfg.TenantOrgs[tenantID]
	return orgs, known, hash
}

func emptyConfig() *Config {
	return &Config{TenantOrgs: make(map[string][]string)}
}

// parseConfig parses _tenant_orgs.yaml STRICTLY (yaml.Decoder.KnownFields):
// an unknown top-level or nested key is a load error, never a silently-ignored
// key — a typo in this authorization-boundary file must fail loud. An empty or
// comment-only file decodes to the empty config (the strict decoder surfaces
// io.EOF where a lenient Unmarshal would return a zero struct).
//
// ⛔ parse-tree's verdict first (ADR-036 §7 step 7, #3206; confd.Judge): a
// file it refuses — a second document, even an empty one, a `!!binary` or
// `!` tag, a null key — is a load error like any other, never the empty
// mapping. yaml.v3 alone reads the first document and ignores the rest, so a
// mapping split over two documents silently lost every org of the second.
func parseConfig(data []byte) (*Config, error) {
	var cfg Config
	if err := confd.DecodeDoc(data, &cfg, true); err != nil {
		return nil, err
	}
	if cfg.TenantOrgs == nil {
		cfg.TenantOrgs = make(map[string][]string)
	}
	return &cfg, nil
}

// ParseConfig is the parse function the server reads _tenant_orgs.yaml with
// (parseConfig), exported for `tenant-api config check --kind tenant-orgs`
// (ADR-036 §12): a file it accepts is one the server loads, one it refuses
// the server refuses too.
func ParseConfig(data []byte) (*Config, error) {
	return parseConfig(data)
}

// OrgsInTree reads tenantID's organizations from the `_tenant_orgs.yaml` in
// configDir as it is on disk now, not from the Manager's hot-reloaded copy.
// A PR-mode write re-judges its scope on the fresh base its branch is cut
// from (#2857): the copy follows the pod's local tree, which may lag it. A
// missing file is the empty mapping, as for NewManager; a file that does not
// parse is an error (it is the org boundary, so it is not read as empty).
func OrgsInTree(configDir, tenantID string) ([]string, error) {
	data, err := os.ReadFile(filepath.Join(configDir, "_tenant_orgs.yaml"))
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	cfg, err := parseConfig(data)
	if err != nil {
		return nil, err
	}
	return cfg.TenantOrgs[tenantID], nil
}
