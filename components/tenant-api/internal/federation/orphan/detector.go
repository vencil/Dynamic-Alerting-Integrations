package orphan

import (
	"context"
	"log/slog"
	"sort"
	"sync/atomic"
	"time"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/federation/token"
	"github.com/vencil/tenant-api/internal/statestore"
)

// orphanedTokens / orphanedSubsets hold the most recent Detector
// scan result, exposed to the /metrics handler via OrphanCounts. They
// are gauges — each scan overwrites them; both are 0 before the first
// scan and when no detector runs.
var (
	orphanedTokens  atomic.Int64
	orphanedSubsets atomic.Int64
	// unreadFiles is how many conf.d files the latest pass that read
	// conf.d could not read for their tenants (#4609). Non-zero means that
	// pass gave no verdict, so the two counts above are older than it (0
	// when no pass has judged yet).
	unreadFiles atomic.Int64
)

// OrphanCounts returns the federation-artifact orphan counts from the
// most recent Detector scan: live token Records, and subset
// files, whose owning tenant is no longer present in conf.d. Consumed
// by the tenant-api /metrics endpoint (handler.MetricsHandler).
func OrphanCounts() (tokens, subsetFiles int64) {
	return orphanedTokens.Load(), orphanedSubsets.Load()
}

// UnreadFiles returns how many conf.d files the most recent pass could not
// read for their tenants; while it is non-zero the detector gives no verdict
// and OrphanCounts holds the last pass that did (#4609).
func UnreadFiles() int64 { return unreadFiles.Load() }

// ResetGaugesForTest puts the three gauges above back to their
// fresh-process zero. Test-only: production runs one detector for the life of
// the process and has no reason to call it.
//
// Call it from t.Cleanup in any test that runs a Detector: the gauges outlive
// the test that wrote them, and a later test in the same binary reads them
// (handler.TestMetricsHandler_Golden requires all three to be 0). It is an
// idempotent reset, not save-then-restore, for the reason given at
// platform.ResetMetricsRegistriesForTest. ⛔ It gives no isolation: two
// parallel tests that each read their own counts still race.
func ResetGaugesForTest() {
	orphanedTokens.Store(0)
	orphanedSubsets.Store(0)
	unreadFiles.Store(0)
}

// OrphanReport is the result of one orphan scan.
type OrphanReport struct {
	Tokens  []string // token_id of each live token whose tenant left conf.d
	Subsets []string // tenant id of each stale federation subset record (state store, #2856)
}

// empty reports whether the scan found nothing.
func (r OrphanReport) empty() bool {
	return len(r.Tokens) == 0 && len(r.Subsets) == 0
}

// scanOrphans diffs federation artifacts against the set of tenants
// currently present in conf.d. Pure function — no I/O — so the diff
// logic is unit-testable without a filesystem or a ConfigMap.
func scanOrphans(known map[string]struct{}, records []token.Record, subsetTenants []string) OrphanReport {
	var rep OrphanReport
	for _, r := range records {
		if _, ok := known[r.TenantID]; !ok {
			rep.Tokens = append(rep.Tokens, r.TokenID)
		}
	}
	for _, t := range subsetTenants {
		if _, ok := known[t]; !ok {
			rep.Subsets = append(rep.Subsets, t)
		}
	}
	sort.Strings(rep.Tokens)
	sort.Strings(rep.Subsets)
	return rep
}

// knownTenants returns the set of tenants conf.d declares, as the exporter
// reads them (confd.TenantsFunc, #4609) — at any depth and several to a
// file — and the files the walk could not read for their tenants. On an
// error it returns all nil and err; callers MUST treat the error as "skip
// this pass" and never as "no tenants exist", which would flag every
// artifact as orphaned.
//
// ⛔ A NON-EMPTY unread MEANS THE SET MAY BE SHORT (#1680). A tenant whose
// file broke declares nothing on the exporter, yet it is not an offboarded
// tenant; diffing against the declared set would flag its artifacts, which
// is the direction this detector must never err in. scanOnce skips the
// verdict instead.
//
// ⛔ THE SET IS conf.d AS IT IS NOW, AND NOTHING ELSE (#4633). A file that
// reads fine but declares nothing (TenantSet.Empty: emptied, truncated, a
// shell made ahead of a tenant) holds no tenant on the exporter, so it
// holds none here: no history of what it once declared, no guess from its
// name. Either would keep a tenant offboarded by emptying its file "live"
// for good — the miss this safety net exists to catch — and would make the
// verdict depend on how long this process has run. A truncated file's
// tenants are reported, the same before and after a restart; the runbook
// has the reader confirm the offboarding before revoking anything.
func knownTenants(tenants confd.TenantsFunc) (known map[string]struct{}, unread []string, err error) {
	set, err := tenants()
	if err != nil {
		return nil, nil, err
	}
	known = make(map[string]struct{}, len(set.IDs))
	for _, id := range set.IDs {
		known[id] = struct{}{}
	}
	return known, set.Unread, nil
}

// SubsetTenants lists the tenants that have a federation subset record in
// the state store (#2856; they used to be conf.d/_federation/<id>.yaml).
func SubsetTenants(s statestore.Store) func() ([]string, error) {
	return func() ([]string, error) {
		ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		keys, err := s.Keys(ctx, statestore.SubsetPrefix)
		if err != nil {
			return nil, err
		}
		out := make([]string, 0, len(keys))
		for _, k := range keys {
			if id, ok := statestore.SubsetTenant(k); ok {
				out = append(out, id)
			}
		}
		return out, nil
	}
}

// Detector periodically reports federation artifacts left behind
// by an incomplete tenant offboarding — live token Records and
// federation subset records whose owning tenant is no longer in conf.d
// (ADR-404 #521).
//
// It only OBSERVES: it emits a WARN log and updates the orphan gauges
// (OrphanCounts). It never revokes a token or deletes a file — cleanup
// is the offboarding runbook's job. An auto-revoking reconciler would
// risk misfiring on a transient conf.d glitch (a GitOps sync in flight,
// a broken file); a warn-only detector gives the same safety net with
// zero misfire risk. See docs/internal/tenant-offboarding-runbook.md.
type Detector struct {
	tenants confd.TenantsFunc
	subsets func() ([]string, error)
	records func() ([]token.Record, error)
}

// NewDetector builds a detector. tenants is conf.d's tenant set
// (gitops.Writer.Tenants); subsets lists the tenants that have a
// federation subset (SubsetTenants); records lists every live token
// Record across all tenants (Manager.ListAllRecords).
func NewDetector(tenants confd.TenantsFunc, subsets func() ([]string, error), records func() ([]token.Record, error)) *Detector {
	return &Detector{tenants: tenants, subsets: subsets, records: records}
}

// scanOnce runs one detection pass: it updates the orphan gauges and
// emits a WARN log if anything is orphaned. A read error on conf.d or
// on the token store aborts the pass WITHOUT touching the gauges — a
// transient failure must never be read as "everything is orphaned".
func (d *Detector) scanOnce() {
	known, unread, err := knownTenants(d.tenants)
	if err != nil {
		slog.Warn("federation orphan detector: cannot scan conf.d, skipping pass", "error", err)
		return
	}
	unreadFiles.Store(int64(len(unread)))
	if len(unread) > 0 {
		// #4609: a file that cannot be read for its tenants may hide a live
		// one; a verdict now could only err toward "orphaned".
		slog.Warn("federation orphan detector: conf.d files cannot be read for their tenants, skipping pass",
			"unread_files", unread)
		return
	}
	subsets, err := d.subsets()
	if err != nil {
		slog.Warn("federation orphan detector: cannot list federation subsets, skipping pass", "error", err)
		return
	}
	records, err := d.records()
	if err != nil {
		slog.Warn("federation orphan detector: cannot list token records, skipping pass", "error", err)
		return
	}
	rep := scanOrphans(known, records, subsets)
	orphanedTokens.Store(int64(len(rep.Tokens)))
	orphanedSubsets.Store(int64(len(rep.Subsets)))
	if !rep.empty() {
		slog.Warn("federation offboarding incomplete: orphaned artifacts found — see docs/internal/tenant-offboarding-runbook.md",
			"orphaned_tokens", rep.Tokens,
			"orphaned_subset_files", rep.Subsets) // key kept: log queries read it
	}
}

// Run scans once immediately, then every interval, until stopCh closes.
func (d *Detector) Run(interval time.Duration, stopCh <-chan struct{}) {
	d.scanOnce()
	ticker := time.NewTicker(interval)
	defer ticker.Stop()
	for {
		select {
		case <-stopCh:
			return
		case <-ticker.C:
			d.scanOnce()
		}
	}
}
