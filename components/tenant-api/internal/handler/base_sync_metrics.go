package handler

import (
	"fmt"
	"io"
	"sync/atomic"
	"time"
)

// baseSyncSource is what the gauge below reads: *gitops.Writer.
type baseSyncSource interface{ BaseSynced() time.Time }

var activeBaseSync atomic.Pointer[baseSyncSource]

// SetBaseSyncSource installs the Writer whose sync with the remote base
// /metrics reports. Called once at startup, in PR mode only: direct mode
// follows no remote. nil takes it out again (tests).
func SetBaseSyncSource(s baseSyncSource) {
	if s == nil {
		activeBaseSync.Store(nil)
		return
	}
	activeBaseSync.Store(&s)
}

func writeBaseSyncMetrics(w io.Writer) {
	src := activeBaseSync.Load()
	if src == nil {
		return
	}
	// 0 until the first success: the alert reads "never" as "long ago".
	var at int64
	if t := (*src).BaseSynced(); !t.IsZero() {
		at = t.Unix()
	}
	famBaseSyncLastSuccessTimestampSeconds.writeHeader(w)
	_, _ = fmt.Fprintf(w, "tenant_api_base_sync_last_success_timestamp_seconds %d\n", at)
}
