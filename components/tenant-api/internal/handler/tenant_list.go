package handler

import (
	"fmt"
	"net/http"
	"path"
	"path/filepath"
	"sort"
	"strings"
	"time"

	"gopkg.in/yaml.v3"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/errkind"
	"github.com/vencil/tenant-api/internal/gitops"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/tenantorg"
	"github.com/vencil/threshold-exporter/pkg/confedit"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
	"github.com/vencil/threshold-exporter/pkg/parsetree"
)

// TenantSummary is the list-view representation of a single tenant.
// v2.5.0: Extended with metadata fields for UI grouping and filtering.
type TenantSummary struct {
	ID string `json:"id"`
	// Raw `_silent_mode` value from the tenant's own config file, not the tenant's state (see config_derived); omitted when config_derived cannot be derived.
	SilentMode string `json:"silent_mode,omitempty"`
	// Raw `_state_maintenance` value from the tenant's own config file, not the tenant's state (see config_derived); omitted when config_derived cannot be derived.
	Maintenance string `json:"maintenance,omitempty"`
	Profile     string `json:"profile,omitempty"`
	Environment string `json:"environment,omitempty"`
	Region      string `json:"region,omitempty"`
	Tier        string `json:"tier,omitempty"`
	Domain      string `json:"domain,omitempty"`
	// The entries the tenant declares in `_expected_exporters`, as written and in the order written — an exporter kind (`mariadb`) or `kind@cluster` (`mariadb@east`) — as threshold-exporter reads them through the tenant's layers (root platform files' entry, the tenant file over it, else its profile's): the entries tenant_expected_exporter is served for, so what TenantExporterAbsent watches. Omitted when none is declared, or when the value is one the exporter does not read (an unknown kind, a repeat, a kind written both with and without a cluster, not a list).
	ExpectedExporters []string `json:"expected_exporters,omitempty"`
	Owner             string   `json:"owner,omitempty"`
	Tags              []string `json:"tags,omitempty"`
	Groups            []string `json:"groups,omitempty"`

	// ConfigError is set on a DEGRADED row (#1680): the tenant's conf.d file
	// exists but is not usable, so every other field except ID is empty —
	// its metadata is UNKNOWN, not unlabeled. Absent on a healthy row.
	// Values: unreadable (stat/read failed, e.g. an unresolvable symlink —
	// dangling, looping or through a non-directory — or a permission
	// error), not_regular_file (e.g. a symlink to a directory),
	// malformed_yaml (not parseable as YAML), invalid_config (parses as YAML
	// at the syntax level but cannot be loaded as a tenant config — wrong
	// shape, errors the YAML library only detects on a typed decode, such
	// as duplicate keys, or a declared tenant id that is not valid UTF-8,
	// which threshold-exporter rejects the whole file for). The first three
	// come from confd.FileProblem; invalid_config is decided by this handler.
	ConfigError string `json:"config_error,omitempty" enums:"unreadable,not_regular_file,malformed_yaml,invalid_config"`
	// Silent-mode / maintenance state DERIVED FROM CONFIG (「依設定推算」) at request time — what threshold-exporter would emit for this conf.d, not a reading from Alertmanager. Absent when it cannot be derived: a degraded row (config_error), a file the exporter skips, or conf.d not loading (see config_derivation on the search response).
	ConfigDerived *ConfigDerivedState `json:"config_derived,omitempty"`

	// Set when the row's metadata is unknown: the conf.d root platform files could not be read (the metadata fields then carry only the tenant file's own `_metadata` values), the tenant's `_metadata` does not decode (the metadata fields are then empty, as threshold-exporter reads them), or the file is git-managed and does not declare the row's id (git_managed_reason id_mismatch, or any other git-managed file whose decoded tenants leave the row's id out; the metadata fields are then empty) and no one other file declares it (when one does, #4623, the row's fields are read from that file's block for the id and the flag follows that block). The row's visibility is that of a degraded row (only callers whose matching RBAC rule does not restrict environments or domains see it); the search metadata filters do not match it. Absent otherwise.
	MetadataIncomplete bool `json:"metadata_incomplete,omitempty"`

	// ManagedBy says who changes the tenant (#3064, #3157): the verdict GET /api/v1/tenants/{id} gives for the same file
	// (confd.TenantFileManagement on the file the row's id names), with the same values — "api" for an API-shaped file,
	// "git" for any other (git_managed_reason says why; every write to it is refused with 409 TENANT_GIT_MANAGED).
	// Absent on a row whose file cannot be read at all (config_error unreadable or not_regular_file), for which GET
	// answers no tenant either.
	ManagedBy string `json:"managed_by,omitempty" enums:"api,git"`
	// GitManagedReason is why the tenant is git-managed (managed_by: git), the code GET /api/v1/tenants/{id} gives:
	// not_tenant_document (not YAML, its root or tenants: is not a mapping, or its root has a key other than
	// tenants), several_documents, yaml_indirection,
	// tenant_count (several tenants), id_mismatch (the one tenant the file declares is not the file's name — nothing in
	// the file is the row's: its fields are read from the one other file that declares the row's id, if any, #4623,
	// else empty). A fixed code: it names no tenant. Absent when managed_by is api. A git-managed row whose file does
	// not declare the row's id (always so for id_mismatch), and that no one other file declares, is marked
	// metadata_incomplete: its metadata is unknown, not unlabeled.
	// no_own_file (#4623): a tenant threshold-exporter serves that no root file is named for (declared in a subdirectory,
	// in a file shared with other tenants or named for another id); its fields are read from its own block of that file.
	GitManagedReason string `json:"git_managed_reason,omitempty" enums:"not_tenant_document,several_documents,yaml_indirection,tenant_count,id_mismatch,no_own_file"`
}

// setManagement marks row with confd.TenantFileManagement's verdict on its
// file (gitReason "" = API-shaped), as GET /tenants/{id} reports it.
func (t *TenantSummary) setManagement(gitReason string) {
	if gitReason == "" {
		t.ManagedBy = managedByAPI
		return
	}
	t.ManagedBy, t.GitManagedReason = managedByGit, gitReason
}

// metadataIsUnknown reports whether the row's environment/domain (and the
// rest of its metadata) are unknown rather than read: a degraded row
// (ConfigError, #1680), a healthy row read while the root platform layer
// could not be (#2370), or one whose `_metadata` does not decode (#2830).
func (t TenantSummary) metadataIsUnknown() bool {
	return t.ConfigError != "" || t.MetadataIncomplete
}

// ListTenants handles GET /api/v1/tenants
//
// v2.5.0 Phase C: Permission-filtered — only returns tenants the user has
// access to based on RBAC group rules (tenant patterns + environments + domains).
//
// #1680: a tenant whose conf.d file is not usable is returned as a degraded
// row (ID + config_error) instead of being dropped. Its environment/domain
// are unknown, so it is visible ONLY to a caller whose matching rule places
// no restriction on either metadata axis (rbac.ScopeAllowedUnknownMetadata).
//
// #1988: served from the snapshot cache shared with SearchTenants, and each
// tenant carries config_derived — its silent-mode / maintenance state as
// threshold-exporter would compute it from the same conf.d (config.LoadDirAt).
// The list has no envelope: the files the exporter skips as unparseable are
// named on the search response (a degraded row's config_error says the same
// thing per tenant, for the files this list reads).
//
// @Summary     List tenants
// @Description Returns tenants visible to the authenticated user, filtered by RBAC.
// @Description config_derived is derived from config at request time (「依設定推算」), not observed from Alertmanager.
// @Description A tenant whose config file is not usable is returned as a degraded row carrying only `id` and `config_error`
// @Description (unreadable | not_regular_file | malformed_yaml | invalid_config — parses as YAML at the syntax level but cannot be
// @Description loaded as a tenant config: wrong shape, errors only a typed decode detects, such as duplicate keys, or a declared
// @Description tenant id that is not valid UTF-8 — threshold-exporter skips such a file whole).
// @Description Its environment/domain are unknown, so the
// @Description row is visible only to callers whose matching RBAC rule does not restrict environments or domains.
// @Description When the conf.d root platform files cannot be read, every other row's metadata carries only the tenant file's own `_metadata`
// @Description values and the row is marked `metadata_incomplete`; its visibility is that of a degraded row.
// @Description A row whose `_metadata` does not decode is marked `metadata_incomplete` the same way, with empty metadata fields.
// @Description Each row carries `managed_by` (api | git) and, for git, `git_managed_reason` — the verdict and codes
// @Description GET /api/v1/tenants/{id} gives for the same file (absent on an unreadable / not_regular_file row). A file
// @Description that declares one tenant under another name is listed under its name with git_managed_reason id_mismatch;
// @Description nothing in it is that row's (the declared id has a row of its own). When no other file declares the row's
// @Description id, the row is marked `metadata_incomplete` with no other field, and so is any git-managed row whose file
// @Description does not declare the row's id; its visibility is that of a degraded row. When one other file declares it,
// @Description the row's fields and metadata are read from that file's block, as for the rows below.
// @Description Besides one row per conf.d root tenant file (by its name), the list holds every tenant threshold-exporter
// @Description serves that no root file is named for (#4623) — declared in a subdirectory, in a file shared with other
// @Description tenants or named for another id — with managed_by git, git_managed_reason no_own_file, and its fields and
// @Description metadata read from its own block of the file that declares it; its visibility is that of any labelled row.
// @Description When two files declare it, the row is the marker and metadata_incomplete alone.
// @Description While no load of conf.d has finished (the first timed out, or a write holds the tree), the list holds the
// @Description root files' rows alone, read without walking below the root: no no_own_file row and no field read from
// @Description another file (the search response's config_derivation.load_error says why).
// @Tags        tenants
// @Produce     json
// @Success     200 {array}  TenantSummary
// @Failure     500 {object} ErrorResponse
// @Router      /api/v1/tenants [get]
func ListTenants(d *Deps) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		p := rbac.RequestPrincipal(r)

		snap, err := d.SearchCache.snapshot(r.Context(), d.ConfigDir)
		if err != nil {
			WriteJSONError(w, r, http.StatusInternalServerError, err.Error())
			return
		}

		// v2.5.0: Filter by RBAC (tenant pattern + env/domain metadata).
		// P4: also feeds the org-scope axis from _tenant_orgs.yaml (d.TenantOrg).
		filtered := filterTenantsByRBAC(snap.summaries, d.RBAC, d.TenantOrg, p)

		writeJSON(w, http.StatusOK, snap.withConfigDerived(filtered, time.Now()))
	}
}

// filterTenantsByRBAC returns only the tenants the caller has scope access to
// (metadata env/domain axis + org axis). An empty rule set returns no tenant
// (ADR-027 §7: there is no open mode). tenantOrg supplies each tenant's org
// list for the org axis; a nil manager is tolerated (OrgsForTenant is
// nil-receiver-safe) and yields unlabeled orgs, which with no org-scoped rule
// is the metadata-only filter.
//
// A DEGRADED row (ConfigError != "", #1680) — and, alike, a healthy row whose
// metadata is unknown because the root platform layer could not be read
// (#2370, metadataIsUnknown) — is decided by ScopeAllowedUnknownMetadata
// instead of ScopeAllowed. ⛔ Passing its empty
// Environment/Domain to ScopeAllowed would conflate two states: ScopeAllowed
// reads an empty value as UNLABELED. Unknown is not unlabeled — the decision
// must not depend on a label that merely cannot be read right now.
// The org list still comes from _tenant_orgs.yaml, which the broken file does
// not affect, so the org axis is evaluated normally.
func filterTenantsByRBAC(tenants []TenantSummary, rbacMgr *rbac.Manager, tenantOrg *tenantorg.Manager, p *rbac.VerifiedPrincipal) []TenantSummary {
	filtered := make([]TenantSummary, 0, len(tenants))
	for _, t := range tenants {
		orgs, _ := tenantOrg.OrgsForTenant(t.ID)
		if t.metadataIsUnknown() {
			if rbacMgr.ScopeAllowedUnknownMetadata(p, t.ID, orgs) {
				filtered = append(filtered, t)
			}
			continue
		}
		if rbacMgr.ScopeAllowed(p, t.ID, t.Environment, t.Domain, orgs) {
			filtered = append(filtered, t)
		}
	}
	return filtered
}

// configErrorInvalidConfig is the one TenantSummary.ConfigError reason the
// handler decides rather than package confd: the bytes parse as YAML at the
// syntax level (confd.ReadTenantFile's generic yaml.Node parse calls the file
// usable — confd deliberately knows nothing about the threshold-exporter
// schema) but they cannot be loaded as a tenant config by the typed decode
// into cfg.ThresholdConfig. That covers a wrong shape (e.g. `tenants:`
// holding a list instead of a map) AND errors the YAML library only detects
// on a typed decode, such as a duplicate mapping key (`tenants:` twice).
// Same stability contract as the confd.FileProblem values.
//
// #2373: the typed decode is cfg.ParseTenantFile — the exact verdict
// threshold-exporter gives a tenant file — so it also covers a file that
// declares a tenant id that is not valid UTF-8 (#2266), which the exporter,
// /effective and da-guard reject WHOLE. A plain yaml.Unmarshal (the
// ParseConfigFile judgement) accepted it, so the list showed the file's other
// tenants as healthy although nothing serves them.
const configErrorInvalidConfig = "invalid_config"

// tenantConfigError is the config_error for a tenant file's bytes that were
// read successfully: malformed_yaml, invalid_config, or "" when the file is a
// usable tenant config. GET /tenants/{id} uses it; loadAllTenants reaches the
// same verdict through confd.ReadTenantFile + cfg.ParseTenantFile (one parse
// fewer per file on the snapshot rebuild).
func tenantConfigError(data []byte) string {
	if p := confd.YAMLProblem(data); p != confd.ProblemNone {
		return string(p)
	}
	if _, err := cfg.ParseTenantFile(data); err != nil {
		return configErrorInvalidConfig
	}
	return ""
}

// tenantFileNotLoadableError refuses a PARTIAL write (PUT .../custom-alerts,
// the tenant and group batch patches) into an existing tenant file that
// tenantConfigError rejects (#2373 review F1). Those writes merge the client's
// change into the file's current content, and GET cannot vouch for that
// content — it answers such a file with config_error and without the derived
// fields — so a client editing from GET (the portal's custom-alerts modal
// reads the missing list as []) would write its partial view back over the
// real one. The whole-file PUT /tenants/{id} does not go through here.
//
// The message says who can repair the file through the API, which is not
// every caller: since #3064 a git-managed file (one that is not YAML, say) is
// refused first with TENANT_GIT_MANAGED and repaired in git, so only an
// API-shaped file gets here, and the whole-file PUT replaces rather than
// merges — but when that PUT's end-of-life guard cannot read the current
// file, only a caller with write permission on all tenants may replace it,
// the file counted as having no end-of-life usage (#2405), and any other
// caller is refused with 400. A file parse-tree refuses is always such a file
// (#3206: eolGuardErrs judges the base first), so for it the message says so
// outright and names the kind (Kind); for another unloadable file it says
// the PUT replaces it unless that guard refuses, and what to do then
// (gitops.MsgPlatformWriteRepair, the same text the guard's 400 gives).
// Pinned by TestPutTenant_RepairsFileExporterRejects and
// TestTenantFileNotLoadable_SaysWhoCanRepair.
type tenantFileNotLoadableError struct {
	TenantID string
	Reason   string
	// Kind is parse-tree's kind when parse-tree refuses the file ("" when
	// it reads it and only the typed decode fails).
	Kind parsetree.Kind
	// Detail (configErrorNotRoundTrippable only): where the merged file
	// first differs from the base with the edit applied — a path in the
	// tenant's own block, never another tenant's (verifyPartialWrite).
	Detail string
}

func (e *tenantFileNotLoadableError) Error() string {
	if e.Reason == configErrorNotRoundTrippable {
		return fmt.Sprintf("tenant %s: a partial update re-encodes the config file, and here it would also "+
			"change content the update does not edit (config_error: %s; first difference: %s); nothing was "+
			"written. Rewrite the tenant file in plain form (a whole-file PUT /api/v1/tenants/{id} replaces it)",
			e.TenantID, e.Reason, e.Detail)
	}
	head := fmt.Sprintf("tenant %s: its config file cannot be loaded as a tenant config (config_error: %s",
		e.TenantID, e.Reason)
	if e.Kind != "" {
		return fmt.Sprintf("%s; parse-tree kind %s), so threshold-exporter skips it and a partial update is "+
			"refused; nothing was written. Repair the tenant file first: %s", head, e.Kind, gitops.MsgPlatformWriteRepair)
	}
	return fmt.Sprintf("%s), so threshold-exporter skips it and a partial update is refused; nothing was "+
		"written. Repair the tenant file first: a whole-file PUT /api/v1/tenants/{id} replaces it, unless its "+
		"end-of-life check cannot read the current file — then %s", head, gitops.MsgPlatformWriteRepair)
}

// ErrorKind: TENANT_CONFIG_NOT_LOADABLE (#3226) — the per-op result of a
// batch op refused for it.
func (e *tenantFileNotLoadableError) ErrorKind() errkind.Kind { return errkind.TenantConfigNotLoadable }

// Unwrap lets package gitops recognise the refusal (errors.Is) without
// importing this package: WritePRBatch's pre-flight tolerates it.
func (e *tenantFileNotLoadableError) Unwrap() error { return gitops.ErrMergeBaseNotLoadable }

// checkPartialWriteBase returns a *tenantFileNotLoadableError when existing —
// tenantID's file that a partial write would merge into — is not a usable
// tenant config. Empty bytes (no file yet) are not refused: that is a new
// tenant. (Whether the merge itself kept everything else is checked after
// it, on its result: verifyPartialWrite, #2903.)
func checkPartialWriteBase(tenantID string, existing []byte) error {
	if reason := tenantConfigError(existing); reason != "" {
		kind, _ := cfg.UnreadableKindOf(confd.Judge(existing))
		return &tenantFileNotLoadableError{TenantID: tenantID, Reason: reason, Kind: kind}
	}
	return nil
}

// writeTenantFileNotLoadable answers a refused partial write: 409 with its own
// code (not CONFLICT: a refresh-and-retry cannot succeed), naming the tenant,
// the config_error and, when parse-tree refuses the file, its kind
// (parse_tree_kind, #3206).
func writeTenantFileNotLoadable(w http.ResponseWriter, r *http.Request, e *tenantFileNotLoadableError) {
	extra := map[string]any{"tenant_id": e.TenantID, "config_error": e.Reason}
	if e.Kind != "" {
		extra["parse_tree_kind"] = string(e.Kind)
	}
	WriteErrorEnvelope(w, r, http.StatusConflict, ErrorResponse{
		Error: e.Error(),
		Code:  errcode.TenantConfigNotLoadable,
		Extra: extra,
	})
}

// loadAllTenants scans configDir for tenant config files and extracts tenant
// summaries: one row per root tenant file (by its name), then one per tenant
// of the exporter's tenant set that no root file is named for (#4623,
// tenantWithNoOwnFile), sorted by id.
//
// Enumeration is confd.ListTenantFiles and usability is confd.ReadTenantFile
// — the one loop and the one classifier every conf.d caller shares (#1680).
// A file that is listed but not usable becomes a DEGRADED row (ID +
// ConfigError, no metadata) instead of being dropped. Dropping it used to make
// a tenant whose file broke vanish from GET /api/v1/tenants with a 200, while
// the federation planes, the startup guard and the write plane all still
// counted it — so the portal read "offboarded" for a tenant that was merely
// broken, and that no one could see needed repair.
func loadAllTenants(configDir string) ([]TenantSummary, error) {
	return listTenants(configDir, true)
}

// loadRootTenants is loadAllTenants without the exporter's tenant set: the
// root tenant files alone, read without walking conf.d below its root. It is
// the listing of an unknown snapshot with no earlier one to fall back on
// (unknownSnapshot): that answer is given because the bounded full load did
// not finish, so it must not run the walk that load could not finish — an
// unbounded walk there would block the request, and the startup prime
// (WireTenantSnapshots) with it. The rows a walk would add (no_own_file, and
// the fields of a root row served from another file) wait for a load that
// finishes.
func loadRootTenants(configDir string) ([]TenantSummary, error) {
	return listTenants(configDir, false)
}

// listTenants is loadAllTenants, with the exporter's tenant set only when
// served (see loadRootTenants).
func listTenants(configDir string, served bool) ([]TenantSummary, error) {
	files, err := confd.ListTenantFiles(configDir)
	if err != nil {
		return nil, err
	}
	// #2370, #2830: a tenant's metadata is what /metrics reads for it
	// (cfg.MetadataResolver): the root platform files' `tenants.<id>._metadata`
	// merged per key under the tenant file's own, else the elected
	// profile's. One root read per
	// listing; when it cannot be read the rows carry the tenant files'
	// own `_metadata` alone and their metadata is unknown (MetadataIncomplete):
	// a key the platform layer would have set is missing, not unset — the
	// same as a degraded row's metadata (#1680).
	platform, platformKnown := platformMetadataOrNone(configDir, "list")
	// One resolver per listing: what every tenant shares (the profiles,
	// the carrier's optional_overrides) is computed once here (#2830).
	metadata := platform.MetadataResolver()
	// #4623: the exporter's tenant set — the rows below the root names,
	// and the file each tenant's fields are read from when the file named
	// for it does not declare it.
	var set cfg.TenantSet
	if served {
		if set, err = confd.ScanTenants(configDir); err != nil {
			return nil, err
		}
	}
	declaring := declaringBlocks{configDir: configDir, files: set.Files()}

	summaries := []TenantSummary{}
	seen := make(map[string]string, len(files)) // tenant id → the file that claimed it

	for _, f := range files {
		tenantID, name := f.ID, f.Name

		// #1673: claim the id on the FILENAME alone, before any read or parse.
		// An unreadable or malformed sibling used to be skipped without ever
		// reserving its id, so a valid `<id>.yml` beside a broken `<id>.yaml`
		// was listed here while confd.ResolveTenantFile — which matches
		// names, not contents — answered 409 for the same tenant. Name-based
		// claiming keeps the two planes agreeing, which is the whole point of
		// this change.
		//
		// Refusing the whole listing rather than returning the tenant twice:
		// the two files can disagree on `_metadata` (so on env/domain scope)
		// and on thresholds, and a whole-file PUT silently drops whichever one
		// loses. threshold-exporter already hard-rejects this shape with a
		// typed *DuplicateTenantError.
		if prev, dup := seen[tenantID]; dup {
			return nil, fmt.Errorf("conf.d holds more than one config file for tenant %q: %s and %s", tenantID, prev, name)
		}
		seen[tenantID] = name

		data, problem := confd.ReadTenantFile(configDir, name)
		if problem != confd.ProblemNone {
			row := TenantSummary{ID: tenantID, ConfigError: string(problem)}
			if problem == confd.ProblemMalformedYAML {
				// #3157: bytes that are not YAML are git-managed
				// (not_tenant_document) — ReadTenantFile does not hand
				// them back, and TenantFileManagement's YAML walk fails
				// on them exactly where this syntax check did. Pinned
				// against GET by TestListTenants_ManagementMatchesGet.
				row.setManagement(confd.GitManagedNotTenantDocument)
			}
			summaries = append(summaries, row)
			continue
		}

		partial, err := cfg.ParseTenantFile(data)

		// #3157: the list says who manages the tenant, as GET /tenants/{id}
		// does — the one predicate, on the same bytes, handed the typed
		// decode just made. It is asked of every file: a file that
		// declares only stem can still be git-managed (several documents,
		// an anchor or merge key at the top level), which the typed decode
		// cannot see. One more YAML node walk per file, paid on the
		// snapshot rebuild only (tenantSnapshotCache), not per request.
		gitReason := confd.TenantFileManagementParsed(data, tenantID, partial, err)

		if err != nil {
			row := TenantSummary{ID: tenantID, ConfigError: configErrorInvalidConfig}
			row.setManagement(gitReason)
			summaries = append(summaries, row)
			continue
		}

		summary := TenantSummary{ID: tenantID}
		summary.setManagement(gitReason)
		declared, decoded := summary.fillDeclared(&partial, metadata)
		// #3157: a git-managed file that does not declare the row's id
		// (id_mismatch; tenant_count, several_documents or yaml_indirection
		// whose decoded tenants leave this id out) holds metadata — but
		// another id's, not this one's. The empty fields are then unknown,
		// not unlabeled: the row is decided as a degraded row is
		// (ScopeAllowedUnknownMetadata), so an environment- or
		// domain-restricted caller does not see it.
		// An API-shaped file declaring no tenant yet (a shell) stays as it
		// was: nothing in it belongs to anyone else.
		summary.MetadataIncomplete = !platformKnown || !decoded || (gitReason != "" && !declared)
		// #4623: the file named for the tenant does not declare it (a
		// shell, id_mismatch, …) but the exporter serves it from another
		// file: the row reads the tenant's own block there, as /metrics
		// does, and keeps the root file's management marker (that file is
		// what the write plane addresses). The precedence is labelOriginOf,
		// the write plane's too (#4628); a root file that cannot be read or
		// parsed never gets here (its row is degraded above).
		if labelOriginOf(true, true, declared) == labelsFromDeclaringFile {
			if block, ok := declaring.block(tenantID); ok {
				fromBlock, blockDecoded := summary.fillDeclared(&block, metadata)
				summary.MetadataIncomplete = !platformKnown || !fromBlock || !blockDecoded
			}
		}

		summaries = append(summaries, summary)
	}

	// #4623: the tenants the exporter serves that no root file is named for
	// — declared in a subdirectory, in a file shared with other tenants or
	// named for another id. The rows above are the root files the write
	// plane addresses (a broken one among them still listed, so that it
	// can be repaired, #1680); these are the rest of the exporter's tenant
	// set, the one set every tenant-api reader of "which tenants" now
	// shares (#4609), each read from the one file that declares it.
	for _, tenantID := range set.IDs {
		if _, listed := seen[tenantID]; listed || confd.ValidateTenantID(tenantID) != nil {
			// An id the API cannot address (GET answers 400) gets no row.
			continue
		}
		summaries = append(summaries, tenantWithNoOwnFile(tenantID, &declaring, metadata, platformKnown))
	}
	sort.Slice(summaries, func(i, j int) bool { return summaries[i].ID < summaries[j].ID })
	return summaries, nil
}

// tenantWithNoOwnFile is the list row of a tenant of the exporter's tenant
// set that no root file is named for (#4623): git-managed, no_own_file, as
// GET /tenants/{id} answers it, with the fields read from the tenant's own
// block of the one file that declares it. Its metadata is /metrics' reading
// of that block, so its visibility is that of any labelled row. With no one
// file (two declare it, which the exporter rejects the tree for) or a file
// that no longer declares it when read again, nothing of it is known: the
// row is the marker alone, metadata_incomplete, visible as a degraded row
// is.
func tenantWithNoOwnFile(tenantID string, declaring *declaringBlocks, metadata cfg.MetadataResolver, platformKnown bool) TenantSummary {
	row := TenantSummary{ID: tenantID}
	row.setManagement(confd.GitManagedNoOwnFile)
	var block cfg.ThresholdConfig
	ok := false
	if labelOriginOf(false, false, false) == labelsFromDeclaringFile {
		block, ok = declaring.block(tenantID)
	}
	if !ok {
		row.MetadataIncomplete = true
		return row
	}
	declared, decoded := row.fillDeclared(&block, metadata)
	row.MetadataIncomplete = !platformKnown || !declared || !decoded
	return row
}

// declaringBlocks reads, for a listing, the file that declares each tenant
// (cfg.TenantSet.Files) — each file read and decoded ONCE however many
// tenants it declares: a file declaring N tenants decoded per tenant would
// cost the listing N decodes of the whole file (#4623 review).
type declaringBlocks struct {
	configDir string
	files     map[string]string // tenant id → root-relative slash path
	decoded   map[string]*cfg.ThresholdConfig
}

// block returns the decode of the one file that declares tenantID, false
// when no one file does, or the file can no longer be read or decoded.
// Whether it still declares tenantID is the caller's question
// (fillDeclared).
func (b *declaringBlocks) block(tenantID string) (cfg.ThresholdConfig, bool) {
	key, ok := b.files[tenantID]
	if !ok {
		return cfg.ThresholdConfig{}, false
	}
	if b.decoded == nil {
		b.decoded = map[string]*cfg.ThresholdConfig{}
	}
	partial, seen := b.decoded[key]
	if !seen {
		data, problem := confd.ReadTenantFile(filepath.Join(b.configDir, filepath.FromSlash(path.Dir(key))), path.Base(key))
		if problem == confd.ProblemNone {
			if p, err := cfg.ParseTenantFile(data); err == nil {
				partial = &p
			}
		}
		b.decoded[key] = partial // nil: unreadable now, not retried
	}
	if partial == nil {
		return cfg.ThresholdConfig{}, false
	}
	return *partial, true
}

// fillDeclared sets the row's fields from the block partial (a tenant file,
// decoded by cfg.ParseTenantFile) declares for the row's id: the raw
// `_silent_mode`, `_state_maintenance` and `_profile` values, and the
// metadata and expected exporters metadata reads through the tenant's
// layers. declared is whether partial declares the id at all (nothing is
// set when not); decoded is false when its `_metadata` is written but does
// not decode (the metadata fields are then empty, as on /metrics, and the
// row is metadata_incomplete, like an unreadable root platform layer).
func (t *TenantSummary) fillDeclared(partial *cfg.ThresholdConfig, metadata cfg.MetadataResolver) (declared, decoded bool) {
	overrides, declared := partial.Tenants[t.ID]
	if !declared {
		return false, true
	}
	if sv, exists := overrides["_silent_mode"]; exists {
		t.SilentMode = sv.Default
	}
	if sv, exists := overrides["_state_maintenance"]; exists {
		t.Maintenance = sv.Default
	}
	if sv, exists := overrides["_profile"]; exists {
		t.Profile = sv.Default
	}
	// v2.5.0: _metadata for filtering and UI display. partial is
	// ParseConfigFile's decode (ParseTenantFile), the one the resolver
	// reads, so the file is not decoded a second time.
	meta, decoded := metadata.Resolve(t.ID, overrides)
	setMetadata(t, meta)
	// #4097: the declared exporter kinds, through the same layers (the
	// exporter's own reading; an unread value lists none).
	t.ExpectedExporters = metadata.ExpectedExporters(t.ID, overrides)
	return true, decoded
}

// setMetadata copies the metadata a cfg.MetadataResolver read for the tenant
// (#2830: /metrics' reading — the root platform files'
// `tenants.<id>._metadata` and the tenant document's own merged per key
// (#2370), else the elected profile's; the string form not read (#3638);
// a non-string scalar read as its text) into summary's metadata fields.
func setMetadata(summary *TenantSummary, meta cfg.ResolvedMetadata) {
	summary.Environment = meta.Environment
	summary.Region = meta.Region
	summary.Tier = meta.Tier
	summary.Domain = meta.Domain
	summary.Owner = meta.Owner
	if len(meta.Tags) > 0 {
		summary.Tags = meta.Tags
	}
	if len(meta.Groups) > 0 {
		summary.Groups = meta.Groups
	}
}

// --- the partial-write invariant -------------------------------------
//
// #2903 (ADR-036 §4): a partial write — a batch patch (mergePatchYAML), PUT
// .../custom-alerts (customalerts.MergeCustomAlerts) — decodes the tenant
// file into yaml.v3 nodes, edits tenants.<id> and re-encodes the WHOLE file.
// The route generator only judges the result; it cannot tell a value the
// edit meant to change from one the re-encode changed on its own (a block
// scalar's leading blank line, a plain scalar the encoder now quotes, an
// alias that now names another anchor, an anchored block another tenant
// aliases).
//
// So the result must keep, outside what the edit replaces, the very same
// written YAML: parsed back into nodes, every node has the same kind, style
// (flow or block, plain or which quotes), tag as written (explicit or
// implicit), scalar text, anchor and — for an alias — the same target, node
// for node; the documents are as many, and the file defines the same anchors
// in the same order (yaml.v3 lets an anchor be defined twice, so removing one
// definition can re-point an alias to an equal-looking node). The same
// characters mean the same to every reader, whichever one reads them. On top
// of that, the edited keys of the tenant's block must, decoded, be exactly
// what the edit says (a set key holds its new value, an unset key is gone) —
// a `<<` merge key can still supply a key whose explicit entry was removed.
// Comments and positions are not compared.
//
// Anything else is refused before the write: config_error
// not_round_trippable, the first difference named only inside the written
// tenant's own block. The parser's own error text never reaches the client.

// configErrorNotRoundTrippable is the config_error of a partial write whose
// re-encode would change content the write does not edit.
const configErrorNotRoundTrippable = "not_round_trippable"

// partialEdit is one key of tenants.<id> a partial write changes. set with
// checkValue: the merged file must hold value there (a batch patch value,
// always a string, written double-quoted); set without checkValue: the key
// must be there, its value is the write's own (custom alerts, validated
// elsewhere); !set: the key must be gone.
type partialEdit struct {
	key        string
	set        bool
	checkValue bool
	value      string
}

// verifyPartialWrite returns a *tenantFileNotLoadableError (Reason
// configErrorNotRoundTrippable) unless merged keeps base's written YAML
// everywhere outside the edits to tenants.<tenantID>, and the edited keys
// read as the edits say. An empty base (a new file) has nothing to keep.
// names is the caller's tenantNamesFor: which other tenants' paths the
// refusal may name (describePath).
//
// The invariant itself is confedit.Verify (ADR-036 §4: the one writer's
// check, shared with `da-guard write`); this maps the edits onto it and its
// first difference onto the refusal's text.
func verifyPartialWrite(base, merged []byte, tenantID string, edits []partialEdit, names gitops.TenantNames) error {
	// The tenant's block: a batch patch for a tenant the file does not hold
	// yet adds it (confedit.OpEnsure); one the file holds is compared, all
	// but its edited keys.
	ce := make([]confedit.Edit, 0, len(edits)+1)
	ce = append(ce, confedit.Edit{Path: []string{"tenants", tenantID}, Op: confedit.OpEnsure})
	for _, e := range edits {
		ed := confedit.Edit{Path: []string{"tenants", tenantID, e.key}, Op: confedit.OpSet}
		switch {
		case !e.set:
			ed.Op = confedit.OpUnset
		case e.checkValue:
			v := e.value
			ed.Value = &v
		}
		ce = append(ce, ed)
	}
	d := confedit.Verify(base, merged, ce)
	if d == nil {
		return nil
	}
	var detail string
	switch d.Kind {
	case confedit.DiffBaseUnparseable:
		detail = "the current file does not parse" // the parser's text may quote other tenants' values
	case confedit.DiffMergedUnparseable:
		detail = "the merged file would not parse"
	case confedit.DiffNode:
		detail = describePath(d.Path, tenantID, names)
	case confedit.DiffEditParent:
		detail = fmt.Sprintf("tenants.%s would not be a mapping", tenantID)
	case confedit.DiffEditDecode:
		detail = fmt.Sprintf("tenants.%s would not decode", tenantID)
	case confedit.DiffEditKey:
		detail = strings.Join(d.Path, ".") // an edited key of the tenant's own block
	default: // the document count, no document, the anchors: no path
		detail = d.String()
	}
	return &tenantFileNotLoadableError{TenantID: tenantID, Reason: configErrorNotRoundTrippable, Detail: detail}
}

// parseAllDocs decodes every document of data (confedit.ParseAll).
func parseAllDocs(data []byte) ([]*yaml.Node, error) { return confedit.ParseAll(data) }

// describePath names a difference for the refusal message: a path in the
// written tenant's own block, or in the block of a tenant names shows
// (tenantNamesFor: one the caller may read), in full; anything else only as
// "another place in the file".
func describePath(path []string, tenantID string, names gitops.TenantNames) string {
	if len(path) >= 2 && path[0] == "tenants" && (path[1] == tenantID || names.Shown(path[1])) {
		return strings.Join(path, ".")
	}
	return "another place in the file"
}
