package history

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"sync/atomic"
	"time"
)

// DefaultWriteTimeout bounds one best-effort history write, unless the
// server's own write timeout is short enough that WriteTimeoutFor lowers it.
// The write runs after the token-store commit, so a slow history ConfigMap is
// latency, never a different answer.
const DefaultWriteTimeout = 5 * time.Second

// WriteTimeoutFor returns the history write timeout for a server whose HTTP
// write timeout is serverWrite: DefaultWriteTimeout, but never more than a
// quarter of serverWrite. One request can wait on two history writes — a
// revocation's own entry and the expired tokens the same token-store write
// pruned — so the history can take at most half the response's budget and
// the rest is left to the token-store write itself. A non-positive
// serverWrite (no limit) is DefaultWriteTimeout.
func WriteTimeoutFor(serverWrite time.Duration) time.Duration {
	if serverWrite <= 0 {
		return DefaultWriteTimeout
	}
	return min(DefaultWriteTimeout, serverWrite/4)
}

// Recorder is the only way the server writes the history: best effort,
// bounded, and unable to fail its caller.
//
// A nil *Recorder is valid: Record does nothing and List answers
// ErrUnavailable (the history was not wired).
type Recorder struct {
	store   Store
	timeout time.Duration
	metrics *Metrics
	// logger, when nil, is slog.Default(). A test passes a buffer-backed one
	// instead of swapping the global default.
	logger *slog.Logger
	// unavailableLogged makes the "history unavailable" warning fire once per
	// process: the condition is a deployment state and does not change
	// between writes, so repeating it carries no information. Each skip is
	// still counted.
	unavailableLogged atomic.Bool
}

// NewRecorder returns a Recorder over store. A non-positive timeout is
// DefaultWriteTimeout; a nil m counts into the process-wide Metrics.
func NewRecorder(store Store, timeout time.Duration, m *Metrics) *Recorder {
	if timeout <= 0 {
		timeout = DefaultWriteTimeout
	}
	return &Recorder{store: store, timeout: timeout, metrics: m}
}

// WithLogger sets the logger (tests).
func (r *Recorder) WithLogger(l *slog.Logger) *Recorder {
	r.logger = l
	return r
}

func (r *Recorder) log() *slog.Logger {
	if r.logger != nil {
		return r.logger
	}
	return slog.Default()
}

// Record appends entries to the history and returns once that is done, has
// failed, or has run out of time — never later than the timeout. It never
// returns an error and never panics: a failure, a timeout and a panic inside
// the store are each logged at Warn and counted in write errors; an
// unavailable history is counted as skipped. The store call runs on its own
// goroutine so even a store that ignores its context cannot hold the caller
// past the timeout (the goroutine is left to finish on its own; its context
// is already cancelled).
//
// op names the write in the log ("revoked" / "expired"); the entries
// themselves are not logged — they carry tenant ids and operator emails.
func (r *Recorder) Record(op string, entries []Entry) {
	if r == nil || len(entries) == 0 {
		return
	}
	m := metricsOr(r.metrics)
	ctx, cancel := context.WithTimeout(context.Background(), r.timeout)
	defer cancel()
	done := make(chan error, 1) // buffered: a late goroutine never blocks
	go func() {
		defer func() {
			if p := recover(); p != nil {
				done <- fmt.Errorf("panic: %v", p)
			}
		}()
		done <- r.store.Append(ctx, entries)
	}()
	var err error
	select {
	case err = <-done:
	case <-ctx.Done():
		err = fmt.Errorf("timed out after %s: %w", r.timeout, ctx.Err())
	}
	switch {
	case err == nil:
	case errors.Is(err, ErrUnavailable):
		m.writesSkipped.Add(1)
		if r.unavailableLogged.CompareAndSwap(false, true) {
			r.log().Warn("federation: token history unavailable; history writes are skipped (revocation and issuance are unaffected)",
				"event", "federation_token_history_unavailable", "op", op, "error", err)
		}
	default:
		m.writeErrors.Add(1)
		r.log().Warn("federation: token history write failed (revocation and issuance are unaffected)",
			"event", "federation_token_history_write_failed", "op", op, "entries", len(entries), "error", err)
	}
}

// List returns tenantID's history, newest first. A nil Recorder answers
// ErrUnavailable.
func (r *Recorder) List(ctx context.Context, tenantID string) ([]Entry, error) {
	if r == nil {
		return nil, ErrUnavailable
	}
	return r.store.List(ctx, tenantID)
}
