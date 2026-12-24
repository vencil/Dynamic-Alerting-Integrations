package fedpolicy

// Federation policy — the 2-tier metric allowlist (ADR-404 §隔離與治理的分界).
//
// Two tiers, deliberately in SEPARATE state-store records:
//
//   - Platform whitelist — statestore.KeyFederationPolicy,
//     maintainer-managed. The platform-curated catalogue of metrics
//     offered for federation.
//   - Tenant subset — statestore.SubsetKey(tenant), one record per
//     tenant, tenant-self-managed. The metrics one tenant selected;
//     every entry must be contained in the platform whitelist.
//
// The whitelist is a GOVERNANCE / discovery mechanism, not a
// query-time security boundary. prom-label-proxy enforces only
// `{tenant="<X>"}` label injection and has no metric-name allowlist,
// so cross-tenant isolation holds regardless of the whitelist — a
// tenant querying a non-whitelisted metric simply gets its own series
// for it. The whitelist drives the UI catalogue, the admission
// validator, and tenant-subset curation. See ADR-404 §隔離與治理的分界.
//
// Why one record per tenant and not a single shared document: a write is
// a read-modify-write of one record, so a shared subsets record would make
// every tenant's self-service edit rewrite every other tenant's content.
// One record per tenant confines each mutation to that tenant's own
// content. It does not make writes concurrent: the state store's
// backends serialise writes across records (see statestore).
//
// Hot-reload: the platform whitelist is served through the embedded
// configwatcher.Watcher (atomic snapshot reads, SHA-256 dedup) — the same
// machinery every config manager uses. Per-tenant subset records are
// read on demand by the handler, not watched: a subset is only needed
// at its own write time (to check containment) and on a direct GET.

import (
	"fmt"
	"log/slog"
	"regexp"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/configwatcher"
	"github.com/vencil/tenant-api/internal/statestore"
)

// WhitelistEntry is one metric the platform allows tenants to federate.
// It is an object (not a bare string) so future per-metric constraints
// — label caps, retention hints — can be added without a schema break.
type WhitelistEntry struct {
	Metric string `yaml:"metric" json:"metric"`
}

// Config is the parsed _federation_policy.yaml: the
// platform-wide federation whitelist.
type Config struct {
	Whitelist []WhitelistEntry `yaml:"whitelist" json:"whitelist"`
}

// Subset is the parsed statestore.SubsetKey(tenant) record: the
// metric subset one tenant selected for federation. Every metric must
// be present in the platform whitelist (the 2-tier containment rule).
type Subset struct {
	// Metrics is required, and not null, in a PUT body — `{}` must not be
	// read as "clear the subset" (#4821); `[]` clears.
	Metrics []string `yaml:"metrics" json:"metrics" binding:"required"`
}

// PolicyViolation is a single schema or containment failure, shaped to
// render directly into the API's validation-error envelope.
type PolicyViolation struct {
	Field  string `json:"field"`
	Reason string `json:"reason"`
}

// metricNameRE is the Prometheus metric-name grammar. The `:` is
// allowed because recording-rule outputs (e.g. tenant:cpu:rate5m) are
// legitimate federation targets.
var metricNameRE = regexp.MustCompile(`^[a-zA-Z_:][a-zA-Z0-9_:]*$`)

// Manager holds the hot-reloadable platform whitelist. The
// reload machinery lives in the embedded configwatcher.Watcher; this
// type only adds the whitelist-specific lookup.
type Manager struct {
	*configwatcher.Watcher[Config]
}

// NewManager creates a Manager reading the federation whitelist record from
// the state store (#2856). A
// missing record is not an error — an empty whitelist simply means no metric
// is federatable yet.
func NewManager(s statestore.Store) *Manager {
	desc := s.Describe() + " " + statestore.KeyFederationPolicy
	w, err := configwatcher.NewWithReader(desc, "federation-policy", statestore.ReadFunc(s, statestore.KeyFederationPolicy), ParsePolicyConfig, emptyPolicyConfig)
	if err != nil {
		slog.Warn("federation policy: initial load failed", "error", err)
	}
	return &Manager{Watcher: w}
}

func emptyPolicyConfig() *Config {
	return &Config{Whitelist: []WhitelistEntry{}}
}

// ParsePolicyConfig decodes the whitelist record.
//
// ⛔ parse-tree's verdict first (ADR-203 §7 step 7, #3206; confd.Judge): the
// record came from conf.d/_federation_policy.yaml (statemigrate imports it
// verbatim) or from tenant-api's own write, and a document parse-tree refuses
// is a parse error (the watcher keeps its last good whitelist), never the
// whitelist of its first document.
func ParsePolicyConfig(data []byte) (*Config, error) {
	var cfg Config
	if err := confd.DecodeRecord(statestore.KeyFederationPolicy, data, &cfg, slog.Default()); err != nil {
		return nil, err
	}
	if cfg.Whitelist == nil {
		cfg.Whitelist = []WhitelistEntry{}
	}
	return &cfg, nil
}

// ParseSubset decodes the per-tenant subset record stored under key. An empty document
// yields an empty (non-nil) subset. parse-tree's verdict first, as for the
// whitelist (#3206): the record may be a conf.d subset file imported verbatim.
func ParseSubset(key string, data []byte) (*Subset, error) {
	var s Subset
	if err := confd.DecodeRecord(key, data, &s, slog.Default()); err != nil {
		return nil, err
	}
	if s.Metrics == nil {
		s.Metrics = []string{}
	}
	return &s, nil
}

// MetricSet returns the set of metric names the whitelist lists.
func (c *Config) MetricSet() map[string]bool {
	set := make(map[string]bool, len(c.Whitelist))
	for _, e := range c.Whitelist {
		set[e.Metric] = true
	}
	return set
}

// ValidateWhitelist checks a proposed platform whitelist: every entry
// must carry a non-empty, syntactically valid metric name, and no
// metric may appear twice. Returns an empty slice when the whitelist
// is well-formed.
func ValidateWhitelist(cfg *Config) []PolicyViolation {
	var v []PolicyViolation
	seen := make(map[string]bool, len(cfg.Whitelist))
	for i, e := range cfg.Whitelist {
		field := fmt.Sprintf("whitelist[%d].metric", i)
		switch {
		case e.Metric == "":
			v = append(v, PolicyViolation{field, "metric name must not be empty"})
		case !metricNameRE.MatchString(e.Metric):
			v = append(v, PolicyViolation{field, fmt.Sprintf("%q is not a valid Prometheus metric name", e.Metric)})
		case seen[e.Metric]:
			v = append(v, PolicyViolation{field, fmt.Sprintf("duplicate whitelist entry %q", e.Metric)})
		default:
			seen[e.Metric] = true
		}
	}
	return v
}

// EffectiveSubset returns subset filtered to metrics still present in
// the platform whitelist — read-repair (ADR-404 §隔離與治理的分界).
//
// The stored per-tenant subset file can go stale: a metric valid when
// the tenant selected it may later be removed from the platform
// whitelist. Rather than scan and rewrite every tenant file when the
// whitelist shrinks (a GitOps mass-commit hazard), readers intersect
// the stored subset against the live whitelist. The file itself is
// left alone — it self-heals on the tenant's next write, which is
// re-validated against the current whitelist.
//
// The whitelist is a governance mechanism, not a query-time security
// boundary (see ADR-404 §隔離與治理的分界 — cross-tenant isolation is enforced
// solely by the proxy's `tenant` label injection), so an over-broad
// stored subset is a consistency wart, not a breach.
func EffectiveSubset(subset *Subset, whitelist *Config) *Subset {
	allowed := whitelist.MetricSet()
	out := &Subset{Metrics: []string{}}
	for _, m := range subset.Metrics {
		if allowed[m] {
			out.Metrics = append(out.Metrics, m)
		}
	}
	return out
}

// ValidateSubset checks a tenant's proposed subset against the platform
// whitelist. Every metric must be syntactically valid, unique within
// the subset, and present in the whitelist — the 2-tier containment
// rule: a tenant subset can never exceed the platform whitelist.
// Returns an empty slice when the subset is valid.
func ValidateSubset(subset *Subset, whitelist *Config) []PolicyViolation {
	allowed := whitelist.MetricSet()
	var v []PolicyViolation
	seen := make(map[string]bool, len(subset.Metrics))
	for i, metric := range subset.Metrics {
		field := fmt.Sprintf("metrics[%d]", i)
		switch {
		case metric == "":
			v = append(v, PolicyViolation{field, "metric name must not be empty"})
		case !metricNameRE.MatchString(metric):
			v = append(v, PolicyViolation{field, fmt.Sprintf("%q is not a valid Prometheus metric name", metric)})
		case seen[metric]:
			v = append(v, PolicyViolation{field, fmt.Sprintf("duplicate metric %q", metric)})
		case !allowed[metric]:
			seen[metric] = true
			v = append(v, PolicyViolation{field, fmt.Sprintf("metric %q is not in the platform federation whitelist", metric)})
		default:
			seen[metric] = true
		}
	}
	return v
}
