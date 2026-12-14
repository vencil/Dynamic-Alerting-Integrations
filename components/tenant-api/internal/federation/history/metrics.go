package history

import "sync/atomic"

// Metrics counts what happened to history writes. /metrics renders the
// process-wide instance (Process); a test passes its own to a store and a
// Recorder, so parallel tests never share counters and nothing global is
// swapped or restored.
type Metrics struct {
	writeErrors    atomic.Int64
	writesSkipped  atomic.Int64
	droppedRevoked atomic.Int64
	droppedExpired atomic.Int64
}

// Counts is a snapshot of Metrics.
type Counts struct {
	// WriteErrors: writes that failed, timed out or panicked.
	WriteErrors int64
	// WritesSkipped: writes not attempted or refused because the history is
	// unavailable on this deployment (ErrUnavailable).
	WritesSkipped int64
	// DroppedRevoked / DroppedExpired: entries evicted by their kind's cap
	// (ageing out of the retention is not counted).
	DroppedRevoked int64
	DroppedExpired int64
}

var process = &Metrics{}

// Process is the instance /metrics renders and every store or Recorder
// built with a nil *Metrics counts into.
func Process() *Metrics { return process }

func metricsOr(m *Metrics) *Metrics {
	if m != nil {
		return m
	}
	return process
}

// Snapshot returns the current counts.
func (m *Metrics) Snapshot() Counts {
	return Counts{
		WriteErrors:    m.writeErrors.Load(),
		WritesSkipped:  m.writesSkipped.Load(),
		DroppedRevoked: m.droppedRevoked.Load(),
		DroppedExpired: m.droppedExpired.Load(),
	}
}

func (m *Metrics) addDropped(d dropCounts) {
	m.droppedRevoked.Add(int64(d.revoked))
	m.droppedExpired.Add(int64(d.expired))
}
