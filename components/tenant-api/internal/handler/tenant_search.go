package handler

import (
	"math"
	"net/http"
	"sort"
	"strings"
	"time"

	"github.com/vencil/tenant-api/internal/rbac"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
	"github.com/vencil/threshold-exporter/pkg/strictquery"
)

// SearchTenants is the v2.8.0 Phase .c C-1 server-side search /
// filter / pagination endpoint for the tenant list.
//
// Why this exists:
//   - The current `GET /api/v1/tenants` (tenant_list.go) returns the
//     entire RBAC-visible set in one shot. At 500+ tenants the
//     downstream JSX `filtered.map(...)` in the Tenant Manager UI
//     (docs/interactive/tools/tenant-manager.jsx L1260) freezes the
//     DOM — both because of the JSON payload size and because the
//     React reconciler can't keep up with a 500+ row diff.
//   - C-2 (the JSX virtualization PR) consumes this endpoint to
//     populate a windowed list. The endpoint MUST keep p99 latency
//     under ~200ms at 1000-tenant scale to make the UX coherent.
//   - Server-side filtering also lets URL-shareable tenant-manager
//     bookmarks decode to the same view across sessions, which the
//     pure-client filter doesn't support.
//
// Built-in defenses (planning §C-1):
//   1. Hard pagination cap: page_size ≤ 500. Excess returns 400.
//   2. Rate limiting: relies on the chi-level RateLimit middleware
//      already wired in cmd/server/main.go (PR #135 / Track C).
//   3. RBAC filtering: same `filterTenantsByRBAC()` used by ListTenants.
//   4. p99 latency budget: in-memory snapshot cache w/ 30s TTL (see
//      tenantSnapshotCache below). At 1000 tenants the post-cache
//      filter+sort is sub-millisecond; cache miss is a one-time
//      disk scan amortised across the next 30s of requests.
//
// Honest scope (this PR / PR-1 of the C-1+C-2+C-2a bundle):
//   - free-text search is a simple case-insensitive substring match
//     across id / owner / domain / expected_exporters[] / tags[]. Inverted index
//     / fuzzy matching is out of scope; revisit if a customer needs
//     it (rare in practice — operators search by exact id prefix).
//   - DEGRADED rows (#1680 — a tenant whose conf.d file is not usable,
//     carrying only id + config_error) are part of the snapshot on
//     purpose, and go through the same filterTenantsByRBAC (so only
//     metadata-unrestricted callers see them). The exact-match metadata
//     filters (environment / tier / domain / expected_exporters / tag) never match
//     one: its metadata is UNKNOWN, and matching "unknown" against a
//     requested value would be a guess. Free-text q still matches its id
//     — the only field it has — so an operator searching for a tenant by
//     name finds it broken rather than absent. Sorting treats its empty
//     metadata like any unlabeled row (sorts first, id tiebreaker).
//     Pinned by TestSearchTenants_DegradedRows.
//   - #2370: when the conf.d root platform layer cannot be read, every
//     healthy row's metadata is unknown too (TenantSummary.MetadataIncomplete)
//     and is handled as a degraded row's: the same RBAC decision, no
//     metadata filter matches it, free-text q matches its id only. The row
//     still shows (and sorts by) the tenant file's own `_metadata`.
//   - #2830: a row whose `_metadata` does not decode is marked the same way
//     (MetadataIncomplete), with empty metadata fields.
//   - cursor-style pagination uses a numeric offset for v1. Opaque
//     cursor tokens (resilient to ordering changes between pages)
//     are a future enhancement.

// ── pagination + sort defaults / hard caps ─────────────────────────

const (
	// defaultPageSize is what the UI gets when it doesn't pass
	// page_size — chosen to fit one virtualized list "screen" plus
	// a small lookahead.
	defaultPageSize = 50

	// maxPageSize is the hard cap. Requests beyond this get 400.
	// The cap exists to prevent any one client from extracting the
	// full tenant set in a single call — that's a DoS vector both
	// for the response size and for the cache-miss disk scan if
	// repeated.
	maxPageSize = 500

	// snapshotTTL is how long a cached tenant snapshot is reused
	// before it's rebuilt from disk. 30s balances "fresh enough for
	// the UI" against "1 disk scan per N second window".
	snapshotTTL = 30 * time.Second
)

// ── public response shape ──────────────────────────────────────────

// SearchResponse is the body returned by GET /api/v1/tenants/search.
//
// Contract guarantees (pinned by tests):
//   - `items` is page-sized, sorted by `sort` query param (default
//     "id"), with `id` always serving as the secondary tiebreaker
//     so pagination is deterministic.
//   - `total_matched` reflects the count AFTER all filters but
//     BEFORE pagination — the UI uses it to render "Showing 1–50
//     of N" affordances.
//   - `next_offset` is null when the current page reaches the end
//     of the matched set; otherwise it's the offset for the next
//     page (so client can `?offset=<value>` directly).
//   - `page_size` echoes back the effective page size (after
//     defaulting to 50 when omitted, and after clamping rejection).
//   - `config_derivation` (#1988) says when the items' config_derived
//     states were evaluated and which conf.d files the load skipped
//     as unparseable. Their tenants have no config_derived: a root
//     tenant file shows as a degraded item (config_error, #1680); a
//     subdirectory tenant or a platform `_` file is named only here.
//
// next_offset carries `x-nullable`: Swagger 2.0 has no `nullable`, and the
// schemathesis contract test rejects a null it was not told about.
type SearchResponse struct {
	Items        []TenantSummary `json:"items"`
	TotalMatched int             `json:"total_matched"`
	PageSize     int             `json:"page_size"`
	// Offset of the next page; null on the last page.
	NextOffset       *int              `json:"next_offset" extensions:"x-nullable"`
	ConfigDerivation ConfigDerivedMeta `json:"config_derivation"`
}

// ── handler ────────────────────────────────────────────────────────

// The parameters of GET /tenants/search. Text values are taken as given —
// not trimmed: "exact" is exact, and a tag is a canonical label.
var (
	searchTextParam        = strictquery.Text("q").Describe("Case-insensitive substring over id / owner / domain / expected_exporters / tags")
	environmentParam       = strictquery.Text("environment").Describe("Exact environment")
	tierParam              = strictquery.Text("tier").Describe("Exact tier")
	domainParam            = strictquery.Text("domain").Describe("Exact domain")
	expectedExportersParam = strictquery.Text("expected_exporters").Describe("An exporter kind the tenant declares in _expected_exporters, " +
		"alone or per cluster (mariadb matches a tenant declaring mariadb or mariadb@east); or a whole kind@cluster entry, matched exactly. " +
		"Replaces db_type, which is refused with 400.")
	tagParam      = strictquery.Text("tag").Describe("A tag the tenant must carry (case-sensitive)")
	pageSizeParam = strictquery.Int("page_size", 1, maxPageSize).Default(defaultPageSize).Describe("Page size")
	offsetParam   = strictquery.Int("offset", 0, math.MaxInt32).Default(0).Describe("Offset")
	// The sort keys are kept narrow on purpose: each new key needs its
	// secondary-key tiebreaker tested, or pagination becomes
	// non-deterministic at the boundary.
	sortParam = strictquery.Enum("sort", "id", "environment", "tier", "domain").Default("id").Describe("Sort key")
)

// SearchQuery is the query SearchTenants takes.
var SearchQuery = strictquery.Declare(searchTextParam, environmentParam, tierParam, domainParam,
	expectedExportersParam, tagParam, pageSizeParam, offsetParam, sortParam,
	// db_type was renamed, not aliased: ignoring it would answer a v2.9
	// client's filtered query with every tenant, so it is refused.
	strictquery.Removed("db_type", "it went with _metadata.db_type; use expected_exporters=<kind> (the kinds a tenant declares in _expected_exporters)"))

// SearchTenants handles GET /api/v1/tenants/search.
//
// The query parameters, all optional, are SearchQuery's declarations above:
// the route judges them (WithQuery) and they are the OpenAPI document's.
//
// Response: SearchResponse (see above) on 200, structured JSON error
// otherwise. RBAC filtering is applied identically to ListTenants —
// callers without metadata access see fewer rows.
//
// @Summary     Search tenants
// @Description Server-side filter / sort / pagination over the tenants visible to the caller (RBAC-filtered). Each item's config_derived is derived from config at request time (「依設定推算」), not observed from Alertmanager; the response's config_derivation names the conf.d files skipped as unparseable.
// @Description When the conf.d root platform files cannot be read, an item's metadata carries only the tenant file's own `_metadata` values and the item is marked `metadata_incomplete`: like a degraded item (config_error) it is visible only to callers whose matching RBAC rule does not restrict environments or domains, no metadata filter (environment / tier / domain / expected_exporters / tag) matches it, and q matches its id only.
// @Description An item whose `_metadata` does not decode is marked `metadata_incomplete` the same way, with empty metadata fields.
// @Tags        tenants
// @Produce     json
// @Success     200 {object} SearchResponse
// @Failure     400 {object} ErrorResponse
// @Failure     500 {object} ErrorResponse
// @Router      /api/v1/tenants/search [get]
func SearchTenants(d *Deps) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		p := rbac.RequestPrincipal(r)

		params := parseSearchParams(r)

		snap, err := d.SearchCache.snapshot(r.Context(), d.ConfigDir)
		if err != nil {
			WriteJSONError(w, r, http.StatusInternalServerError, err.Error())
			return
		}

		// Apply RBAC FIRST so the "total matched" count reflects what
		// THIS user can see, not what exists globally. UI consumers
		// expect total_matched to equal "rows the user could ever
		// reach by paging".
		visible := filterTenantsByRBAC(snap.summaries, d.RBAC, d.TenantOrg, p)
		matched := applyFilters(visible, params)
		sortTenants(matched, params.sort)

		page, nextOffset := paginate(matched, params.offset, params.pageSize)

		now := time.Now()
		resp := SearchResponse{
			Items:            snap.withConfigDerived(page, now),
			TotalMatched:     len(matched),
			PageSize:         params.pageSize,
			NextOffset:       nextOffset,
			ConfigDerivation: snap.configDerivedMeta(d, p, now),
		}

		writeJSON(w, http.StatusOK, resp)
	}
}

// ── query-param parsing ────────────────────────────────────────────

type searchParams struct {
	q           string
	environment string
	tier        string
	domain      string
	kind        string
	tag         string
	pageSize    int
	offset      int
	sort        string
}

func parseSearchParams(r *http.Request) *searchParams {
	q := QueryValues(r)
	text := func(p *strictquery.Param[string]) string {
		v, _ := p.From(q) // absent: "", no constraint (a given one is never empty)
		return v
	}
	return &searchParams{
		q:           text(searchTextParam),
		environment: text(environmentParam),
		tier:        text(tierParam),
		domain:      text(domainParam),
		kind:        text(expectedExportersParam),
		tag:         text(tagParam),
		pageSize:    pageSizeParam.Get(q),
		offset:      offsetParam.Get(q),
		sort:        sortParam.Get(q),
	}
}

func applyFilters(in []TenantSummary, p *searchParams) []TenantSummary {
	out := make([]TenantSummary, 0, len(in))
	qLower := strings.ToLower(p.q)
	metadataFiltered := p.environment != "" || p.tier != "" || p.domain != "" || p.kind != "" || p.tag != ""
	for _, t := range in {
		if t.MetadataIncomplete {
			// Metadata unknown (#2370, #2830): handled as a degraded row's (#1680) —
			// no metadata filter matches it, and free text matches its id only.
			if metadataFiltered || (qLower != "" && !strings.Contains(strings.ToLower(t.ID), qLower)) {
				continue
			}
			out = append(out, t)
			continue
		}
		if p.environment != "" && t.Environment != p.environment {
			continue
		}
		if p.tier != "" && t.Tier != p.tier {
			continue
		}
		if p.domain != "" && t.Domain != p.domain {
			continue
		}
		if p.kind != "" && !declaresExporter(t.ExpectedExporters, p.kind) {
			continue
		}
		if p.tag != "" && !containsString(t.Tags, p.tag) {
			continue
		}
		if qLower != "" && !matchesFreeText(t, qLower) {
			continue
		}
		out = append(out, t)
	}
	return out
}

// declaresExporter reports whether entries — a tenant's `_expected_exporters`
// as written, `kind` or `kind@cluster` — answer the expected_exporters
// filter. A filter that is a kind matches BY KIND, the part of an entry
// before `@`, so `mariadb` finds a tenant that declares `mariadb@east`: the
// question "who runs mariadb" does not depend on how it was declared. A
// filter with `@` is a whole entry and matches only that entry — it does not
// match the bare kind, which makes no claim about that cluster.
func declaresExporter(entries []string, filter string) bool {
	whole := strings.Contains(filter, "@")
	for _, entry := range entries {
		if entry == filter || !whole && cfg.ExpectedExporterKind(entry) == filter {
			return true
		}
	}
	return false
}

// matchesFreeText returns true when any indexed text field on the
// tenant contains qLower as a case-insensitive substring. We
// intentionally restrict the search surface to a closed list of
// fields — full-tree-scan over the YAML body would be a DoS vector
// and would surface internal metadata (passwords, etc. if anyone
// ever stored them in tenant.yaml) to clients without write access.
func matchesFreeText(t TenantSummary, qLower string) bool {
	if strings.Contains(strings.ToLower(t.ID), qLower) {
		return true
	}
	if strings.Contains(strings.ToLower(t.Owner), qLower) {
		return true
	}
	if strings.Contains(strings.ToLower(t.Domain), qLower) {
		return true
	}
	for _, kind := range t.ExpectedExporters {
		if strings.Contains(strings.ToLower(kind), qLower) {
			return true
		}
	}
	for _, tag := range t.Tags {
		if strings.Contains(strings.ToLower(tag), qLower) {
			return true
		}
	}
	return false
}

func containsString(haystack []string, needle string) bool {
	for _, s := range haystack {
		if s == needle {
			return true
		}
	}
	return false
}

// ── deterministic sort ─────────────────────────────────────────────

// sortTenants orders `in` in place according to the requested key.
// `id` is ALWAYS the secondary tiebreaker so pagination is
// deterministic — without it, two tenants with the same primary
// value could appear in different positions across requests, and a
// naïve offset-based paginator would skip or duplicate them.
func sortTenants(in []TenantSummary, key string) {
	sort.SliceStable(in, func(i, j int) bool {
		var a, b string
		switch key {
		case "environment":
			a, b = in[i].Environment, in[j].Environment
		case "tier":
			a, b = in[i].Tier, in[j].Tier
		case "domain":
			a, b = in[i].Domain, in[j].Domain
		default: // "id" path
			return in[i].ID < in[j].ID
		}
		if a != b {
			return a < b
		}
		return in[i].ID < in[j].ID // tiebreaker
	})
}

// ── pagination ─────────────────────────────────────────────────────

func paginate(in []TenantSummary, offset, pageSize int) ([]TenantSummary, *int) {
	if offset >= len(in) {
		return []TenantSummary{}, nil
	}
	end := offset + pageSize
	if end >= len(in) {
		return in[offset:], nil
	}
	next := end
	return in[offset:end], &next
}
