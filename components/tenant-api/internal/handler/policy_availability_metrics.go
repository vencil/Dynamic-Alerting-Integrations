package handler

// The generator container on /metrics (ADR-203 §5, §6, #2903). The container
// has only a Unix socket, so tenant-api is its scrape path.
// famPolicyAvailable is Status.ReadyForVerdicts, read live at scrape time
// within generator.ScrapeTimeout; its name is kept (an alert reads it), its
// meaning is ADR-203 §5's, no longer "a usable or last good
// _domain_policy.yaml".

import (
	"context"
	"fmt"
	"io"
	"log/slog"
	"sync/atomic"

	"github.com/vencil/tenant-api/internal/generator"
)

var activeGenerator atomic.Pointer[generator.Gate]

// SetGeneratorSource installs the gate /metrics reads the generator families
// from. Called once at startup; nil (tests) renders them as "cannot read".
func SetGeneratorSource(g *generator.Gate) { activeGenerator.Store(g) }

func writePolicyAvailabilityMetrics(ctx context.Context, w io.Writer) {
	available := 0
	if g := activeGenerator.Load(); g != nil {
		sctx, cancel := context.WithTimeout(ctx, generator.ScrapeTimeout)
		st, err := g.Client().Status(sctx)
		cancel()
		switch {
		case err != nil:
			slog.Warn("generator status not read for tenant_api_policy_available", "error", err)
		case st.ReadyForVerdicts():
			available = 1
		}
	}
	famPolicyAvailable.writeHeader(w)
	_, _ = fmt.Fprintf(w, "tenant_api_policy_available %d\n", available)
}

// writeGeneratorMetrics renders the rejection counter and the scrape
// success gauge, then appends the container's own /metrics as it is. It is
// the LAST block of MetricsHandler: the appended text is the container's
// and is not parsed here.
func writeGeneratorMetrics(ctx context.Context, w io.Writer) {
	g := activeGenerator.Load()
	var counts map[string]int64
	if g != nil {
		counts = g.Rejections()
	}
	famGeneratorRejectionsTotal.writeHeader(w)
	for _, reason := range generator.RejectionReasons {
		_, _ = fmt.Fprintf(w, "tenant_api_generator_rejections_total{reason=%q} %d\n", reason, counts[reason])
	}
	var body []byte
	if g != nil {
		sctx, cancel := context.WithTimeout(ctx, generator.ScrapeTimeout)
		b, err := g.Client().Metrics(sctx)
		cancel()
		if err != nil {
			slog.Warn("generator /metrics not read", "error", err)
		} else {
			body = b
		}
	}
	ok := 0
	if body != nil {
		ok = 1
	}
	famGeneratorScrapeSuccess.writeHeader(w)
	_, _ = fmt.Fprintf(w, "tenant_api_generator_scrape_success %d\n", ok)
	if body != nil {
		_, _ = w.Write(body)
		if len(body) > 0 && body[len(body)-1] != '\n' {
			_, _ = io.WriteString(w, "\n")
		}
	}
}
