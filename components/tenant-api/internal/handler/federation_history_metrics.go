package handler

// Federation token history (#4828): its writes never fail a revocation or an
// issuance, so these counters are the only place a broken history shows (a
// failed write is also logged at Warn). Read from the process-wide
// history.Metrics; every series is rendered from process start (0),
// federation enabled or not.

import (
	"fmt"
	"io"

	"github.com/vencil/tenant-api/internal/federation/history"
)

func writeFederationHistoryMetrics(w io.Writer) {
	c := history.Process().Snapshot()
	famFederationTokenHistoryWriteErrorsTotal.writeHeader(w)
	_, _ = fmt.Fprintf(w, "tenant_api_federation_token_history_write_errors_total %d\n", c.WriteErrors)
	famFederationTokenHistoryWritesSkippedTotal.writeHeader(w)
	_, _ = fmt.Fprintf(w, "tenant_api_federation_token_history_writes_skipped_total %d\n", c.WritesSkipped)
	famFederationTokenHistoryDroppedTotal.writeHeader(w)
	_, _ = fmt.Fprintf(w, "tenant_api_federation_token_history_dropped_total{end_reason=\"revoked\"} %d\n", c.DroppedRevoked)
	_, _ = fmt.Fprintf(w, "tenant_api_federation_token_history_dropped_total{end_reason=\"expired\"} %d\n", c.DroppedExpired)
}
