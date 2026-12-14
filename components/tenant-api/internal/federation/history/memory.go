package history

import (
	"context"
	"sync"
	"time"
)

// MemoryStore is an in-process Store with the same merge rules as
// ConfigMapStore. It backs unit tests (handler tests construct one directly)
// and is not wired by the server.
type MemoryStore struct {
	mu      sync.Mutex
	entries []Entry
	limits  Limits
	metrics *Metrics
	now     func() time.Time
}

// NewMemoryStore returns an empty MemoryStore. m receives the cap-eviction
// counts; nil counts into the process-wide Metrics.
func NewMemoryStore(lim Limits, m *Metrics) *MemoryStore {
	return &MemoryStore{limits: lim.normalized(), metrics: m, now: time.Now}
}

// Append merges entries.
func (s *MemoryStore) Append(_ context.Context, entries []Entry) error {
	if len(entries) == 0 {
		return nil
	}
	s.mu.Lock()
	merged, drops := merge(s.entries, entries, s.now(), s.limits)
	s.entries = merged
	s.mu.Unlock()
	metricsOr(s.metrics).addDropped(drops)
	return nil
}

// List returns tenantID's entries within the retention, newest first.
func (s *MemoryStore) List(_ context.Context, tenantID string) ([]Entry, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return forTenant(s.entries, tenantID, s.now(), s.limits), nil
}
