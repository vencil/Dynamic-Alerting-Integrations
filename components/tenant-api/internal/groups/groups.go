// Package groups manages custom tenant groups, stored as the state-store
// record statestore.KeyGroups (outside conf.d, so they never affect metric
// production).
//
// Schema (statestore.KeyGroups):
//
//	# Each group has a unique ID, display label, optional description,
//	# filter criteria, and a static member list.
//	groups:
//	  production-dba:
//	    label: "Production DBA"
//	    description: "All production database tenants managed by DBA team"
//	    filters:
//	      environment: "production"
//	      domain: "finance"
//	    members:
//	      - db-a
//	      - db-b
//	  staging-all:
//	    label: "All Staging"
//	    members:
//	      - staging-pg-01
//	      - staging-redis-01
//
// Concurrency: reads are lock-free (the embedded configwatcher.Watcher).
// Writes are a read-modify-write of the record through the state store
// (handler mutateState). How a concurrent write is kept out depends on the
// backend: the ConfigMap backend is compare-and-swap on the object's
// resourceVersion and reports statestore.ErrConflict once its retries run
// out; the directory backend takes a process mutex and an advisory lock,
// so a writer outside tenant-api that skips the lock is not detected.
package groups

import (
	"fmt"
	"log/slog"
	"sort"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/configwatcher"
	"github.com/vencil/tenant-api/internal/statestore"
	"gopkg.in/yaml.v3"
)

// Group represents a single tenant group definition.
type Group struct {
	Label       string            `yaml:"label"       json:"label"`
	Description string            `yaml:"description" json:"description,omitempty"`
	Filters     map[string]string `yaml:"filters"     json:"filters,omitempty"`
	Members     []string          `yaml:"members"     json:"members"`
}

// GroupsConfig is the top-level _groups.yaml structure.
type GroupsConfig struct {
	Groups map[string]Group `yaml:"groups" json:"groups"`
}

// Manager handles hot-reloadable group config. The hot-reload
// machinery (atomic.Value + SHA-256 dedup + Reload) lives in the
// embedded configwatcher.Watcher; this type only adds the
// domain-specific list/get methods.
type Manager struct {
	*configwatcher.Watcher[GroupsConfig]
}

// NewManager creates a Manager that reads the groups record from the state
// store (#2856: no longer conf.d/_groups.yaml). A missing record is an empty
// config.
func NewManager(s statestore.Store) *Manager {
	desc := s.Describe() + " " + statestore.KeyGroups
	w, err := configwatcher.NewWithReader(desc, "groups", statestore.ReadFunc(s, statestore.KeyGroups), ParseConfig, emptyConfig)
	if err != nil {
		slog.Warn("groups: initial load failed", "error", err)
	}
	return &Manager{Watcher: w}
}

// emptyConfig returns the empty fallback config used when the file
// is missing or initial load fails.
func emptyConfig() *GroupsConfig {
	return &GroupsConfig{Groups: make(map[string]Group)}
}

// ListGroups returns all groups sorted by ID.
func (m *Manager) ListGroups() []GroupWithID {
	cfg := m.Get()
	result := make([]GroupWithID, 0, len(cfg.Groups))
	for id, g := range cfg.Groups {
		result = append(result, GroupWithID{ID: id, Group: g})
	}
	sort.Slice(result, func(i, j int) bool {
		return result[i].ID < result[j].ID
	})
	return result
}

// GetGroup returns a single group by ID, or false if not found.
func (m *Manager) GetGroup(id string) (Group, bool) {
	cfg := m.Get()
	g, ok := cfg.Groups[id]
	return g, ok
}

// GroupWithID pairs a group with its ID for list responses.
type GroupWithID struct {
	ID string `json:"id"`
	Group
}

// ValidateGroupID checks that a group ID is safe (statestore.ValidateEntryID).
func ValidateGroupID(id string) error {
	return statestore.ValidateEntryID("group", id)
}

// MarshalConfig serializes the groups config back to YAML.
func MarshalConfig(cfg *GroupsConfig) ([]byte, error) {
	return yaml.Marshal(cfg)
}

// ParseConfig parses a _groups.yaml document.
//
// ⛔ parse-tree's verdict first (ADR-203 §7 step 7, #3206; confd.Judge): the
// record came from conf.d/_groups.yaml (statemigrate imports it verbatim) or
// from MarshalConfig, and a document parse-tree refuses — a second document,
// even an empty one, a `!!binary` or `!` tag, a null key — is a parse error
// here (the watcher keeps its last good snapshot; a write refuses to rebuild
// the record from it), never the empty config.
//
// Then every group's members are cleaned (#4866): a member that names no
// tenant a read would accept, or one listed a second time, is dropped and
// logged. See dropInvalidMembers.
func ParseConfig(data []byte) (*GroupsConfig, error) {
	return parseConfig(data, slog.Default())
}

// parseConfig is ParseConfig with the logger the dropped members and the
// unread keys (confd.DecodeRecord) are reported to — the seam a test asserts
// the log lines through, without swapping the process-wide default.
func parseConfig(data []byte, log *slog.Logger) (*GroupsConfig, error) {
	var cfg GroupsConfig
	if err := confd.DecodeRecord(statestore.KeyGroups, data, &cfg, log); err != nil {
		return nil, err
	}
	if cfg.Groups == nil {
		cfg.Groups = make(map[string]Group)
	}
	dropInvalidMembers(&cfg, log)
	return &cfg, nil
}

// dropInvalidMembers holds every stored member to the rule a READ holds a
// tenant id to (#4866): confd.ValidateTenantID — a bare file-name stem that
// names no reserved control file — and no tenant listed twice. A record can
// still carry a member that fails it: one written before PUT judged members,
// a ConfigMap edited by hand, or a conf.d/_groups.yaml that statemigrate
// imported verbatim. Such a member ("../x", "_defaults", "") can name no
// tenant at all, yet DELETE of the group demands write permission on it, so
// without this nobody but an admin could get rid of the group.
//
// ⛔ The read rule, not the write rule (confd.ValidateWritableTenantID). The
// write rule also refuses ids a tenant that already exists may carry — one
// outside the DNS-1123 grammar (ADR-202: `Team_A`) and the reserved `batch`
// — and those tenants are still read and still members: dropping them here
// would hide the group from their readers, loosen DELETE of the group (it no
// longer asks for write on them), and, since the next write stores this
// parse, remove them for good. New members are still held to the write rule
// by PUT /groups (memberViolations) and the member route.
//
// Each drop is one log line naming the group, the member, its position and
// why. Nothing is migrated: the next write of the record — any group's, as a
// write rebuilds the whole record from this parse — stores the cleaned list.
// The first occurrence of a duplicate is the one kept, so the order of the
// remaining members does not change. A group left with no member is an empty
// group, which only an unrestricted platform admin can see (and so delete).
func dropInvalidMembers(cfg *GroupsConfig, log *slog.Logger) {
	ids := make([]string, 0, len(cfg.Groups))
	for id := range cfg.Groups {
		ids = append(ids, id)
	}
	sort.Strings(ids) // one log order for one record
	for _, id := range ids {
		g := cfg.Groups[id]
		kept := make([]string, 0, len(g.Members))
		first := make(map[string]int, len(g.Members))
		for i, m := range g.Members {
			reason := ""
			if err := confd.ValidateTenantID(m); err != nil {
				reason = err.Error()
			} else if j, dup := first[m]; dup {
				reason = fmt.Sprintf("tenant %q is already members[%d]; a group lists each tenant once", m, j)
			}
			if reason != "" {
				log.Warn("groups: dropped a stored member that names no tenant or repeats one",
					"group", id, "member", m, "index", i, "reason", reason)
				continue
			}
			first[m] = i
			kept = append(kept, m)
		}
		if len(kept) != len(g.Members) {
			g.Members = kept
			cfg.Groups[id] = g
		}
	}
}
