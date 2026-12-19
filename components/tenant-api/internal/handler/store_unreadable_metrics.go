package handler

// tenant-api's own copy of conf.d (#2939 D3c): a store fault refuses every
// write with 500 TENANT_STORE_FAULT (gitops.ErrTenantStoreFault) and nothing
// a client sends can clear it, so it is exposed for the operator. The walk
// is gitops.Writer.StoreUnreadable (classification only, with a minimum
// interval); the label values are the walker's reasons. Alerts:
// TenantApiStoreUnreadable, TenantApiStoreScanStale.
//
// ⛔ UNKNOWN IS NOT ZERO. Until a walk has succeeded neither family is
// exported (Prometheus convention: no sample when the value is not known),
// so "not measured" can never read as "no fault"; a walk that fails later
// keeps the last counts and does NOT move the timestamp.

import (
	"fmt"
	"io"
	"sync/atomic"

	"github.com/vencil/tenant-api/internal/gitops"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// storeUnreadableReasons are the label values, always emitted, in order.
var storeUnreadableReasons = []string{
	cfg.UnreadableSpecialFile, cfg.UnreadableReadError, cfg.UnreadableWalkError, cfg.UnreadableStatError,
}

// storeUnreadableSource is what the gauges read: *gitops.Writer.
type storeUnreadableSource interface {
	StoreUnreadable() gitops.StoreScan
}

var activeStoreUnreadable atomic.Pointer[gitops.Writer]

// SetStoreUnreadableSource installs the Writer /metrics reads the gauge
// above from. Called once at startup.
func SetStoreUnreadableSource(w *gitops.Writer) { activeStoreUnreadable.Store(w) }

func writeStoreUnreadableMetrics(w io.Writer) {
	var src storeUnreadableSource
	if wr := activeStoreUnreadable.Load(); wr != nil {
		src = wr
	}
	writeStoreUnreadableMetricsFrom(w, src)
}

// writeStoreUnreadableMetricsFrom renders both families from src — nothing
// at all when src is nil (no Writer installed) or no walk has succeeded.
func writeStoreUnreadableMetricsFrom(w io.Writer, src storeUnreadableSource) {
	if src == nil {
		return
	}
	scan := src.StoreUnreadable()
	if !scan.OK {
		return
	}
	famStoreUnreadableEntries.writeHeader(w)
	for _, reason := range storeUnreadableReasons {
		_, _ = fmt.Fprintf(w, "tenant_api_store_unreadable_entries{reason=%q} %d\n", reason, scan.Counts[reason])
	}
	famStoreScanLastSuccessTimestampSeconds.writeHeader(w)
	_, _ = fmt.Fprintf(w, "tenant_api_store_scan_last_success_timestamp_seconds %d\n", scan.LastSuccess.Unix())
}
