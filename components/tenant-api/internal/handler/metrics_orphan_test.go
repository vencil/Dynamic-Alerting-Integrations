package handler

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/federation/orphan"
	"github.com/vencil/tenant-api/internal/federation/token"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// TestMetricsHandler_OrphanGauges renders /metrics after real Detector passes.
// The golden pins these three families at 0 only, so a handler that printed a
// constant, or the wrong one of the three, would still match it.
//
// NOT parallel: it reads the counts it published. The reset on cleanup is what
// keeps TestMetricsHandler_Golden's preconditions true under -count=N.
func TestMetricsHandler_OrphanGauges(t *testing.T) {
	t.Cleanup(orphan.ResetGaugesForTest)

	set := cfg.TenantSet{IDs: []string{"tenant-live"}}
	d := orphan.NewDetector(
		func() (cfg.TenantSet, error) { return set, nil },
		func() ([]string, error) { return []string{"gone-1", "gone-2", "tenant-live"}, nil },
		func() ([]token.Record, error) {
			return []token.Record{{TokenID: "ftk_live", TenantID: "tenant-live"}, {TokenID: "ftk_zombie", TenantID: "gone-1"}}, nil
		},
	)
	// A closed stopCh makes Run do its immediate pass and return.
	stop := make(chan struct{})
	close(stop)
	wantLines := func(when string, lines ...string) {
		t.Helper()
		w := httptest.NewRecorder()
		MetricsHandler(w, httptest.NewRequest(http.MethodGet, "/metrics", nil))
		for _, l := range lines {
			if !strings.Contains(w.Body.String(), "\n"+l+"\n") {
				t.Errorf("%s: /metrics has no line %q", when, l)
			}
		}
	}

	d.Run(time.Hour, stop)
	wantLines("after a verdict",
		"tenant_api_federation_orphaned_tokens 1",
		"tenant_api_federation_orphaned_subset_files 2",
		"tenant_api_federation_orphan_unread_files 0")

	// An unreadable file: the pass gives no verdict and the counts stay.
	set.Unread = []string{"broken-1.yaml", "broken-2.yaml", "broken-3.yaml"}
	d.Run(time.Hour, stop)
	wantLines("after a pass with unread files",
		"tenant_api_federation_orphaned_tokens 1",
		"tenant_api_federation_orphaned_subset_files 2",
		"tenant_api_federation_orphan_unread_files 3")
}
