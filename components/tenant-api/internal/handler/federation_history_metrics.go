package handler

// Federation token history (#4828): the best-effort record of revoked and
// expired tokens. Its writes never fail a revocation or an issuance, so these
// counters are the only place a broken history shows:
//
//   - tenant_api_federation_token_history_write_errors_total — history writes
//     that failed, timed out or panicked (each also logged at Warn).
//   - tenant_api_federation_token_history_writes_skipped_total — writes skipped
//     because this deployment has no usable history (ConfigMap missing, or no
//     RBAC on it).
//   - tenant_api_federation_token_history_dropped_total{end_reason} — entries
//     evicted by their kind's cap (ageing out of the retention is not counted).
//
// Read from the process-wide history.Metrics; every series is rendered from
// process start (0), federation enabled or not.

import (
	"fmt"
	"io"

	"github.com/vencil/tenant-api/internal/federation/history"
)

func writeFederationHistoryMetrics(w io.Writer) {
	c := history.Process().Snapshot()
	_, _ = fmt.Fprintf(w, "# HELP tenant_api_federation_token_history_write_errors_total Federation token history writes that failed, timed out or panicked. The revocation or issuance the write followed is unaffected; the history just misses that entry.\n")
	_, _ = fmt.Fprintf(w, "# TYPE tenant_api_federation_token_history_write_errors_total counter\n")
	_, _ = fmt.Fprintf(w, "tenant_api_federation_token_history_write_errors_total %d\n", c.WriteErrors)
	_, _ = fmt.Fprintf(w, "# HELP tenant_api_federation_token_history_writes_skipped_total Federation token history writes skipped because the history ConfigMap is missing or tenant-api has no access to it.\n")
	_, _ = fmt.Fprintf(w, "# TYPE tenant_api_federation_token_history_writes_skipped_total counter\n")
	_, _ = fmt.Fprintf(w, "tenant_api_federation_token_history_writes_skipped_total %d\n", c.WritesSkipped)
	_, _ = fmt.Fprintf(w, "# HELP tenant_api_federation_token_history_dropped_total Federation token history entries evicted by their kind's cap (revoked and expired are capped separately); entries ageing out of the retention are not counted.\n")
	_, _ = fmt.Fprintf(w, "# TYPE tenant_api_federation_token_history_dropped_total counter\n")
	_, _ = fmt.Fprintf(w, "tenant_api_federation_token_history_dropped_total{end_reason=\"revoked\"} %d\n", c.DroppedRevoked)
	_, _ = fmt.Fprintf(w, "tenant_api_federation_token_history_dropped_total{end_reason=\"expired\"} %d\n", c.DroppedExpired)
}
