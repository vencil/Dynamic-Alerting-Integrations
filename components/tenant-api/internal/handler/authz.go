package handler

// ============================================================
// v2.8.0 Phase B Track C (B-6) PR-2 — tenant-scoped authz helpers.
//
// The chi-route-level RBAC middleware grants PermRead/PermWrite on
// the route's primary tenant (extracted from `{id}` path param).
// But several endpoints accept a LIST of tenant IDs in the request
// body or operate on a stored list (groups.Members, view filters)
// — for those, route-level auth alone leaves an info-disclosure
// surface ("if you can hit `PUT /api/v1/groups/{id}`, you can
// rewrite that group to reference any tenants you can see in the
// platform"). These helpers close that gap.
//
// Design contract:
//   - Always check using the **request's** verified principal
//     (rbac.RequestPrincipal — attached by the auth middleware),
//     not the route handler's idea of who the user is. Single
//     source of truth; never hand-build a principal from parts.
//   - Return the FULL list of forbidden tenant IDs to the caller
//     (not just the first). Operators fixing their permission
//     misalignment shouldn't have to retry-and-discover.
//   - These are write-side checks — the read-side filtering helpers
//     in group.go (`hasAccessibleMember`, `filterAccessibleMembers`)
//     handle the symmetrical read concern.
// ============================================================

import (
	"errors"
	"log/slog"
	"net/http"
	"path/filepath"
	"sort"
	"strings"
	"sync"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/gitops"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/tenantorg"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// ScopeMetaFunc resolves one tenant's (environment, domain) for a write-plane
// scope decision (#1597).
//
// Resolution happens at DECISION TIME, straight from the tenant's own file. A
// stale authorization input on the plane that MUTATES state is a real (if
// small) window, and the cost argument for caching does not hold here: the same
// request is about to run a git commit, which is orders of magnitude more
// expensive than one file read. (The read/collection filters deliberately do
// NOT take one of these — they are per-item loops, and binding the metadata
// axis there is a separate plane with its own migration, out of scope here.)
//
// #2370, #2830: the metadata read is the one the list reads
// (cfg.MetadataResolver), which is /metrics' reading: the root platform files'
// `tenants.<id>._metadata` with the tenant document's own `_metadata` merged
// over it per key, else the elected profile's. The root platform files are
// read once per resolver, on first use. When they cannot be read
// (platformMetadataOrNone) no label can be read: every tenant is unlabeled,
// as the list marks its metadata unknown (#4648) — never the tenant
// document's own `_metadata` alone, a reading the list and the offline check
// do not make.
//
// A tenant file that is absent or unusable fails SOFT to the empty pair — an
// unlabeled tenant — which is exactly what the pre-#1597 metadata-blind write
// plane behaved like. Resolution never invents a label it could not read.
type ScopeMetaFunc func(tenantID string) (environment, domain string)

// platformMetadataSource reads configDir's root platform layer once, on first
// use, for one resolver.
type platformMetadataSource struct {
	configDir string
	// read reads the root platform layer; nil is platformMetadataOrNone. A
	// test sets it to make the layer's reads disagree (treeJudge.platform).
	read     func(configDir string) (cfg.RootPlatform, bool)
	once     sync.Once
	metadata cfg.MetadataResolver
	// unread: the root platform layer could not be read (#4648).
	unread bool
}

// environmentDomainOf is a ScopeMetaFunc's answer for a tenant document data that
// declares tenantID (or that the caller proposes to write for it).
func (s *platformMetadataSource) environmentDomainOf(data []byte, tenantID string) (string, string) {
	// No configDir: the document's own `_metadata` alone (declaredIn).
	// Labels that cannot be read read as the empty pair, as an unusable
	// file does.
	e, dm, _, _ := s.declaredIn(data, tenantID)
	return e, dm
}

// declaredIn is environmentDomainOf that also reports whether data declares
// tenantID, and whether its labels can be read: its `_metadata` decodes
// (ResolveFile's decoded) and the root platform layer was read. Labels that
// cannot be read come back empty.
func (s *platformMetadataSource) declaredIn(data []byte, tenantID string) (environment, domain string, ok, known bool) {
	meta, ok, decoded := s.resolver().ResolveFile(tenantID, data)
	if !decoded || s.platformUnread() {
		return "", "", ok, false
	}
	return meta.Environment, meta.Domain, ok, true
}

// resolver is the root platform layer's metadata resolver, read on first use;
// with no configDir, the zero resolver (the tenant document's own `_metadata`
// alone).
func (s *platformMetadataSource) resolver() cfg.MetadataResolver {
	if s.configDir == "" {
		return cfg.MetadataResolver{}
	}
	s.once.Do(func() {
		read := s.read
		if read == nil {
			read = func(configDir string) (cfg.RootPlatform, bool) {
				return platformMetadataOrNone(configDir, "write")
			}
		}
		root, known := read(s.configDir)
		s.metadata = root.MetadataResolver()
		s.unread = !known
	})
	return s.metadata
}

// platformUnread reports whether the root platform layer could not be read,
// reading it on first use. No configDir reads no layer: nothing is unread.
func (s *platformMetadataSource) platformUnread() bool {
	s.resolver()
	return s.unread
}

// labelOrigin is where a tenant's scope labels are read from (#4628).
type labelOrigin int

const (
	// labelsUnknown: nothing of the tenant's labels can be read. The list
	// marks its metadata unknown; the write plane reads it as unlabeled.
	// Either way a rule restricting environments or domains does not grant it.
	labelsUnknown labelOrigin = iota
	// labelsFromRootFile: the root file named for the tenant declares it.
	labelsFromRootFile
	// labelsFromDeclaringFile: the tenant's own block in the one file the
	// exporter's walk finds declaring it (cfg.TenantSet.Files) — what /metrics
	// reads for it.
	labelsFromDeclaringFile
)

// labelOriginOf is THE precedence every plane reads a tenant's labels by
// (#4628): GET /tenants and its derived planes (listTenants), and the write
// plane's scope (WriteScopeMeta), so the offline `config check --kind scope`
// that follows the list predicts both. rootFound: a root file is named for
// the id (confd.ResolveTenantFile); rootUsable: it was read and parses;
// rootDeclares: it declares the id.
//
//   - no root file → the declaring file (a tenant in a subdirectory or in a
//     shared file);
//   - a root file that parses but does not declare the id (a `tenants: {}`
//     shell, id_mismatch) → the declaring file, as with no root file;
//   - a root file that declares the id → that file;
//   - ⛔ a root file that cannot be read or does not parse (or a name that
//     resolves to two files) → unknown, and NEVER the declaring file: the
//     walk skips a file the decode rejects, so another file declaring the id
//     would otherwise lend it its labels whenever its own file breaks — a
//     file's author scoping a tenant they do not own.
func labelOriginOf(rootFound, rootUsable, rootDeclares bool) labelOrigin {
	switch {
	case !rootFound:
		return labelsFromDeclaringFile
	case !rootUsable:
		return labelsUnknown
	case rootDeclares:
		return labelsFromRootFile
	default:
		return labelsFromDeclaringFile
	}
}

// declaringLookup finds, for the write plane, the file that declares a tenant
// with no root file declaring it (labelsFromDeclaringFile): ONE walk of conf.d
// per lookup, taken on first need (Tenants: the Writer's own bounded walk, as
// the AccountID backfill takes it), and each declaring file read and decoded
// once (declaringBlocks, the list's). A resolver asked for every member of a
// group, or a batch's ops, walks once; a resolver whose tenants are each
// declared by the root file named for them walks not at all (a root file that
// is only a shell still walks). A walk that fails reads as no declaring
// file: unlabeled, never more than that.
type declaringLookup struct {
	configDir string
	tenants   func() (cfg.TenantSet, error)

	mu     sync.Mutex
	walked bool
	blocks *declaringBlocks // nil: the walk failed
}

func newDeclaringLookup(configDir string, w *gitops.Writer) *declaringLookup {
	d := &Deps{ConfigDir: configDir, Writer: w}
	return &declaringLookup{configDir: configDir, tenants: func() (cfg.TenantSet, error) { return Tenants(d) }}
}

// block is the decode of the one file that declares tenantID, false when no
// one file does or the walk failed (see declaringBlocks.block).
func (l *declaringLookup) block(tenantID string) (cfg.ThresholdConfig, bool) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if !l.walked {
		l.walked = true
		set, err := l.tenants()
		if err != nil {
			slog.Warn("write scope: conf.d walk for declaring files failed; tenants with no root file read as unlabeled", "error", err)
		} else {
			l.blocks = &declaringBlocks{configDir: l.configDir, files: set.Files()}
		}
	}
	if l.blocks == nil {
		return cfg.ThresholdConfig{}, false
	}
	return l.blocks.block(tenantID)
}

// WriteScopeMeta builds the write-plane resolver: a tenant's labels by
// labelOriginOf — one targeted read of its root file (confd.ResolveTenantFile,
// so a `<id>.yml` tenant is not silently treated as unlabeled — #1673), and,
// when that file is absent or does not declare it, its block in the file that
// declares it (#4628), as GET /tenants reads it.
func WriteScopeMeta(d *Deps) ScopeMetaFunc {
	return writeScopeMetaWith(d.ConfigDir, newDeclaringLookup(d.ConfigDir, d.Writer))
}

// writeScopeMetaWith is WriteScopeMeta over a declaringLookup the caller
// shares across resolvers (a batch: one per op, one walk per request).
func writeScopeMetaWith(configDir string, declaring *declaringLookup) ScopeMetaFunc {
	src := &platformMetadataSource{configDir: configDir}
	return func(tenantID string) (string, string) {
		if configDir == "" {
			return "", ""
		}
		if src.platformUnread() {
			// #4648: no tenant's labels can be read; the list marks every
			// row's metadata unknown. Unlabeled, and no walk.
			return "", ""
		}
		var environment, domain string
		rootFound, rootUsable, rootDeclares := true, false, false
		path, err := confd.ResolveTenantFile(configDir, tenantID)
		switch {
		case errors.Is(err, confd.ErrTenantFileNotFound):
			rootFound = false
		case err != nil:
			// ambiguous or unsafe id: unknown
		default:
			// #2477: confd.ReadTenantFile, not os.ReadFile — it opens
			// without blocking and refuses a non-regular file on the opened
			// fd, so the write gate answers at once whatever kind of file is
			// at the path. Any problem → unknown.
			data, problem := confd.ReadTenantFile(filepath.Dir(path), filepath.Base(path))
			if problem == confd.ProblemNone {
				environment, domain, rootDeclares, _ = src.declaredIn(data, tenantID)
				if rootDeclares {
					rootUsable = true
				} else {
					_, perr := cfg.ParseTenantFile(data)
					rootUsable = perr == nil
				}
			}
		}
		switch labelOriginOf(rootFound, rootUsable, rootDeclares) {
		case labelsFromRootFile:
			return environment, domain
		case labelsFromDeclaringFile:
			block, ok := declaring.block(tenantID)
			if !ok {
				return "", ""
			}
			own, declared := block.Tenants[tenantID]
			if !declared {
				return "", ""
			}
			meta, _ := src.resolver().Resolve(tenantID, own)
			return meta.Environment, meta.Domain
		}
		return "", ""
	}
}

// OrgAllowed is the single composition point of tenantorg.OrgsForTenant and
// rbac.AllowedInOrg (ADR-027 §7): it resolves the target tenant's
// organization list AT DECISION TIME and feeds it to the org-scope-aware
// write-plane permission check. Every per-tenant write/admin authorization
// decision in the handler tree goes through here (or through the
// RequireOrgWrite wrapper below) — never through the org-blind rbac.Allowed;
// the org_write_guard tripwire pins that. A pure predicate so batch/member
// loops can call it per item and shape their own per-item error.
//
// tenantOrg may be nil (a Deps built without wiring the manager, e.g. a
// handler test literal): OrgsForTenant is nil-receiver-safe and reports the
// tenant as unlabeled, which with no org-scoped rule is byte-identical to
// the pre-P4b permission check.
func OrgAllowed(rbacMgr *rbac.Manager, tenantOrg *tenantorg.Manager,
	p *rbac.VerifiedPrincipal, tenantID string, want rbac.Permission, meta ScopeMetaFunc) bool {
	orgs, _ := tenantOrg.OrgsForTenant(tenantID)
	var environment, domain string
	if meta != nil {
		environment, domain = meta(tenantID)
	}
	return rbacMgr.AllowedInOrg(p, tenantID, want, orgs, environment, domain)
}

// OrgAllowedRead is the READ/VISIBILITY-plane sibling of OrgAllowed (ADR-027 /
// LD-6 P4c): it resolves the tenant's org list and routes through
// rbac.AllowedInOrgRead, which records a scope denial on axis="org" (the same
// series the list-plane ScopeAllowed uses) rather than the write plane's
// axis="org_write". Used by the collection read filters (filterByRBAC over
// PR lists / task results, and hasAccessibleMember/filterAccessibleMembers for
// the ListGroups and GetGroup member lists) so those reads stop being a
// cross-org tenant-reference oracle — the read plane closes in lockstep with
// read-by-id. Like OrgAllowed, tenantOrg may be nil
// (nil-receiver-safe → unlabeled).
func OrgAllowedRead(rbacMgr *rbac.Manager, tenantOrg *tenantorg.Manager,
	p *rbac.VerifiedPrincipal, tenantID string, want rbac.Permission) bool {
	orgs, _ := tenantOrg.OrgsForTenant(tenantID)
	return rbacMgr.AllowedInOrgRead(p, tenantID, want, orgs)
}

// RequireOrgWrite is the top-of-handler convenience wrapper over OrgAllowed
// for single-tenant write handlers: it answers "may the request's verified
// principal perform `want` on tenantID?" and, when the answer is no, writes
// the canonical 403 envelope (same WriteJSONErrorWithCode shape as the
// federation handlers) and returns false so the caller can bail with a bare
// `return`. The message names the org axis so an operator denied by an
// org-scoped rule knows which knob to look at, but deliberately reveals
// neither the tenant's org list nor any principal claim value (principal.go
// logging discipline — the org names are an enumeration oracle).
func RequireOrgWrite(w http.ResponseWriter, r *http.Request, d *Deps, tenantID string, want rbac.Permission) bool {
	_, ok := requireOrgWriteAt(w, r, d, tenantID, want)
	return ok
}

// requireOrgWriteAt is RequireOrgWrite that also returns what it judged, for
// a write to pass to its in-lock re-judgement (treeJudge.scopeAllowed).
func requireOrgWriteAt(w http.ResponseWriter, r *http.Request, d *Deps, tenantID string, want rbac.Permission) (writeGate, bool) {
	pair := scopePairOf(WriteScopeMeta(d), tenantID)
	return writeGate{pair, gateOrgs(d, tenantID)}, requireOrgWriteWithMeta(w, r, d, tenantID, want, fixedScopeMeta(pair),
		orgWriteDeniedText(tenantID))
}

// orgWriteDeniedText is requireOrgWriteAt's refusal text.
func orgWriteDeniedText(tenantID string) string {
	return "insufficient permissions for tenant " + tenantID +
		" (permission and organization-scope checks, ADR-027)"
}

// orgWriteAt is requireOrgWriteAt for PermWrite without the answer: what it
// judged, and whether the caller may write (#3062's planPut, which decides
// where a refusal goes). The same predicate as canSeeCredentials.
func orgWriteAt(r *http.Request, d *Deps, tenantID string) (writeGate, bool) {
	pair := scopePairOf(WriteScopeMeta(d), tenantID)
	gate := writeGate{pair, gateOrgs(d, tenantID)}
	if d.RBAC == nil {
		return gate, true // test-only state, see requireOrgWriteWithMeta
	}
	return gate, OrgAllowed(d.RBAC, d.TenantOrg, rbac.RequestPrincipal(r), tenantID, rbac.PermWrite, fixedScopeMeta(pair))
}

// RequireOrgWriteProposed is the POST-STATE half of the write gate (#1597
// follow-up). RequireOrgWrite authorizes against the tenant's metadata as it is
// ON DISK; that is the right question to ask before reading the body, but it is
// not the only one, because `_metadata` lives INSIDE the file a whole-file PUT
// replaces. A caller authorized for environment=production could therefore
// submit a body setting environment=dev and have it committed — the write would
// be checked against production and land in dev, planting configuration in a
// scope the caller does not administer (and removing the tenant from their own
// reach).
//
// This is specific to the metadata axis. The org axis cannot be attacked this
// way: org membership lives in the admin-only `_tenant_orgs.yaml`, a separate
// file this path cannot write. The batch path reaches the metadata axis
// through `_profile` alone (a batch cannot set `_metadata`, #2859:
// cfg.PatchableAsString) and runs the same post-state check per op
// (gateBatchOpPostStateAt).
//
// The check runs the SAME predicate against the PROPOSED metadata. Call it AFTER
// the body is read and BEFORE any write; RequireOrgWrite still runs first so a
// denied caller learns nothing from a body it was never allowed to submit.
func RequireOrgWriteProposed(w http.ResponseWriter, r *http.Request, d *Deps,
	tenantID string, want rbac.Permission, proposedYAML string) bool {
	_, ok := requireOrgWriteProposedAt(w, r, d, tenantID, want, proposedYAML)
	return ok
}

// requireOrgWriteProposedAt is RequireOrgWriteProposed that also returns what
// it judged (see requireOrgWriteAt).
func requireOrgWriteProposedAt(w http.ResponseWriter, r *http.Request, d *Deps,
	tenantID string, want rbac.Permission, proposedYAML string) (writeGate, bool) {
	pair := scopePairOf(proposedScopeMeta(d.ConfigDir, proposedYAML), tenantID)
	return writeGate{pair, gateOrgs(d, tenantID)}, requireOrgWriteWithMeta(w, r, d, tenantID, want, fixedScopeMeta(pair),
		proposedScopeDeniedText(tenantID, true))
}

// proposedScopeMeta reads environment/domain from the content the caller is
// proposing to write, rather than from disk. Same extractor the list plane
// uses, so a body and a stored file are read identically — the body's
// `_metadata` merged per key over configDir's root platform layer (#2370),
// the value the tenant will have once the body is written.
func proposedScopeMeta(configDir, yamlContent string) ScopeMetaFunc {
	return (&platformMetadataSource{configDir: configDir}).scopeMetaOver([]byte(yamlContent))
}

// scopeMetaOver is a ScopeMetaFunc over data, a tenant document, through
// src's one read of the root platform layer.
func (s *platformMetadataSource) scopeMetaOver(data []byte) ScopeMetaFunc {
	return func(tenantID string) (string, string) {
		return s.environmentDomainOf(data, tenantID)
	}
}

// scopePair is one tenant's (environment, domain) as a ScopeMetaFunc reads it.
type scopePair struct{ environment, domain string }

func scopePairOf(meta ScopeMetaFunc, tenantID string) scopePair {
	e, dm := meta(tenantID)
	return scopePair{e, dm}
}

// writeGate is what a gate on the local tree judged a tenant on: its
// (environment, domain) and its organizations (orgsKey). A write passes it
// down to the in-lock re-judgement, which counts a scope denial only
// for a value that differs there (treeJudge.scopeAllowed).
type writeGate struct {
	pair scopePair
	orgs string
}

// orgsKey is a comparable form of an organization list (order-insensitive).
func orgsKey(orgs []string) string {
	s := append([]string(nil), orgs...)
	sort.Strings(s)
	return strings.Join(s, "\n")
}

func gateOrgs(d *Deps, tenantID string) string {
	return tenantOrgsKey(d.TenantOrg, tenantID)
}

// tenantOrgsKey is tenantID's organizations in m (the hot-reloaded copy), as
// orgsKey.
func tenantOrgsKey(m *tenantorg.Manager, tenantID string) string {
	orgs, _ := m.OrgsForTenant(tenantID)
	return orgsKey(orgs)
}

func fixedScopeMeta(pair scopePair) ScopeMetaFunc {
	return func(string) (string, string) { return pair.environment, pair.domain }
}

// freshWriteScope is WriteScopeMeta on the fresh base a PR-mode write lands
// on (#2857), with one difference: judged is false when the tenant's file
// there exists but cannot be read for its metadata (ambiguous, not a regular
// file, does not decode, does not declare the tenant). WriteScopeMeta reads
// such a file as unlabeled, which on the base would turn a broken file into a
// scope refusal; the write is refused for what it is further on (the merge
// or the writer's validation). A file absent on the base is unlabeled and
// judged, as a new tenant is; so is every tenant when the base's root
// platform layer cannot be read (#4648) — that is the platform's state, not
// the tenant file's, and WriteScopeMeta reads it the same way.
//
// The root platform layer is read through src, the one read the rest of the
// in-lock verdict reads (treeJudge.platformSource, #4668): the pre-state, the
// post-state and the labels before the write all answer from one read.
func freshWriteScope(src *platformMetadataSource, tenantID string) (pair scopePair, judged bool) {
	configDir := src.configDir
	path, err := confd.ResolveTenantFile(configDir, tenantID)
	if errors.Is(err, confd.ErrTenantFileNotFound) {
		return scopePair{}, true
	}
	if err != nil {
		return scopePair{}, false
	}
	data, problem := confd.ReadTenantFile(filepath.Dir(path), filepath.Base(path))
	if problem != confd.ProblemNone {
		return scopePair{}, false
	}
	meta, ok, decoded := src.resolver().ResolveFile(tenantID, data)
	if !ok || !decoded {
		return scopePair{}, false
	}
	if src.platformUnread() {
		return scopePair{}, true
	}
	return scopePair{meta.Environment, meta.Domain}, true
}

func requireOrgWriteWithMeta(w http.ResponseWriter, r *http.Request, d *Deps,
	tenantID string, want rbac.Permission, meta ScopeMetaFunc, denyMsg string) bool {
	// A Deps literal without an RBAC manager is a TEST-ONLY state (nil-safe
	// contract, mirroring TenantOrg above): main.go always wires a non-nil
	// manager — even with no _rbac.yaml — and the route-level
	// RBAC middleware dereferences the same manager, so a nil here can never
	// be reached by a routed production request. Treating it as "no RBAC
	// layer configured" preserves the pre-P4b behavior of the handlers these
	// wrappers guard, which performed no in-handler permission check.
	if d.RBAC == nil {
		return true
	}
	if OrgAllowed(d.RBAC, d.TenantOrg, rbac.RequestPrincipal(r), tenantID, want, meta) {
		return true
	}
	WriteJSONErrorWithCode(w, r, http.StatusForbidden, errcode.Forbidden, denyMsg)
	return false
}

// withReplaceUnparseable returns r carrying gitops.WithReplaceUnparseable when
// the caller may replace a current tenant file that cannot be parsed (#2405):
// such a file's content — including which tenants it declares — cannot be
// read, so replacing it needs write permission on ALL tenants, not only on the
// URL's tenant.
//
// "All tenants" is rbac.PlatformUnrestricted(p, PermWrite): a matching rule
// whose tenant list holds the literal "*" (a prefix pattern such as "svc-*" is
// not all tenants) and that carries no org-scope, environments or domains: a
// file that cannot be parsed has no labels to check, so a scoped caller never
// passes. RequireOrgWrite has already authorized the URL
// tenant; this only decides the extra bit. A Deps without an RBAC manager (a
// test-only state, see requireOrgWriteWithMeta) does not get the bit — the
// refusal is the fail-closed side.
func withReplaceUnparseable(r *http.Request, d *Deps) *http.Request {
	if !mayReplaceUnparseable(r, d) {
		return r
	}
	return r.WithContext(gitops.WithReplaceUnparseable(r.Context()))
}

// mayReplaceUnparseable is the #2405 bit withReplaceUnparseable sets, for a
// preview that answers as the write would (planPut).
func mayReplaceUnparseable(r *http.Request, d *Deps) bool {
	return d.RBAC != nil && d.RBAC.PlatformUnrestricted(rbac.RequestPrincipal(r), rbac.PermWrite)
}

// tenantsLackingPermission returns the subset of `tenantIDs` for
// which the caller (identified by principal `p`) does NOT have
// `want` permission. An empty slice means "all good — caller may
// proceed". A nil principal is the anonymous caller (no groups) —
// it produces a forbidden list equal to `tenantIDs` (anonymous →
// cannot write anything).
//
// The check is org-scope-aware (ADR-027 §7): each tenant is
// evaluated through OrgAllowed, so an org-scoped rule only grants a
// member tenant it covers. tenantOrg may be nil (test literals) —
// see OrgAllowed.
//
// No rules (no `_rbac.yaml`, or one without rules): every tenant is
// denied, so this helper returns the full input list (ADR-027 §7).
//
// Edge cases:
//   - tenantIDs is nil/empty → empty result (nothing to check)
//   - duplicate ids in input → de-duplicated output (forbidden ids
//     aren't repeated; matches what an operator wants to see)
func tenantsLackingPermission(rbacMgr *rbac.Manager, tenantOrg *tenantorg.Manager, p *rbac.VerifiedPrincipal, tenantIDs []string, want rbac.Permission, meta ScopeMetaFunc) []string {
	if len(tenantIDs) == 0 {
		return nil
	}
	seen := make(map[string]bool, len(tenantIDs))
	forbidden := make([]string, 0)
	for _, tid := range tenantIDs {
		if tid == "" || seen[tid] {
			continue
		}
		seen[tid] = true
		if !OrgAllowed(rbacMgr, tenantOrg, p, tid, want, meta) {
			forbidden = append(forbidden, tid)
		}
	}
	return forbidden
}

// filterByRBAC returns the subset of `items` whose tenant ID
// (extracted via `tenantID(item)`) the caller has the given
// permission on. Items with empty tenant IDs are passed through
// — that's how administrative entries (e.g. PRs not bound to a
// single tenant) end up surfacing to readers without false-403'ing
// on a missing tag.
//
// Empty / nil input → returned as-is. No rules (no _rbac.yaml) →
// OrgAllowedRead denies every tenant, so the result is empty.
//
// Org-aware read filter (ADR-027 §7): each item's tenant is checked
// through OrgAllowedRead, so a group-member / PR / task entry belonging to a
// tenant outside the caller's org is filtered out — the read plane closes in
// lockstep with read-by-id (P4c converted this from the pre-P4c org-blind
// Allowed, removing its org_write_guard exemption). A scope denial records on
// axis="org" (read/visibility plane). tenantOrg may be
// nil (test literals) — OrgsForTenant is nil-receiver-safe → unlabeled.
//
// Generic over the slice element type so it covers the four
// near-identical filter wrappers below (members []string,
// PRInfo, async.TaskResult, etc.) without copy-paste drift on
// the loop body.
func filterByRBAC[T any](
	rbacMgr *rbac.Manager,
	tenantOrg *tenantorg.Manager,
	p *rbac.VerifiedPrincipal,
	items []T,
	tenantID func(T) string,
	perm rbac.Permission,
) []T {
	if len(items) == 0 {
		return items
	}
	out := make([]T, 0, len(items))
	for _, item := range items {
		tid := tenantID(item)
		if tid == "" || OrgAllowedRead(rbacMgr, tenantOrg, p, tid, perm) {
			out = append(out, item)
		}
	}
	return out
}
