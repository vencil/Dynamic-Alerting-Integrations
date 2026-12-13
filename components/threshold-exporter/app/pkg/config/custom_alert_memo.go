//config:layer value

package config

import "sync"

// CustomAlertMemo keeps, per tenant, what resolving its `_custom_alerts`
// gave (resolveCustomAlertSpecs): the rows, the slo objectives, the
// malformed-entry count and the rejected-alert lines it logged. The resolve
// reads the value's text and nothing else — not the instant, not the rest of
// the config — so a tenant whose value is the text the entry was taken from
// gets the entry back, with its lines written again to the caller's sink in
// the order the walk wrote them. A value whose text moved is resolved again
// and replaces the entry; an entry is never served for other text.
//
// One memo serves one reader of a sequence of configs (the exporter's
// collector, scrape after scrape): it holds one entry per tenant, and drops
// the entries of tenants the config being resolved no longer holds once it
// holds more entries than that config has tenants. Safe for concurrent use;
// the zero value is not — use NewCustomAlertMemo.
type CustomAlertMemo struct {
	mu sync.Mutex
	m  map[string]*customAlertResolved
}

// NewCustomAlertMemo is an empty memo.
func NewCustomAlertMemo() *CustomAlertMemo {
	return &CustomAlertMemo{m: make(map[string]*customAlertResolved)}
}

// customAlertResolved is one tenant's entry: the value it was taken from
// (present: the key was there; text and structured: what customAlertSpecsOf
// reads of it) and what the resolve gave. Never written after it is stored.
type customAlertResolved struct {
	present    bool
	text       string
	structured bool

	rows       []ResolvedThreshold
	objectives []ResolvedSloObjective
	errCount   int
	lines      []loggedLine
}

// loggedLine is one call of a resolver's log sink.
type loggedLine struct {
	format string
	args   []any
}

func (e *customAlertResolved) of(sv ScheduledValue, present bool) bool {
	return e.present == present && e.text == sv.Default && e.structured == sv.structured
}

// resolve is resolveTenantCustomAlertsLogf through the memo. The slices
// returned are the caller's own (the resolver filters the objectives in
// place); the rows' label maps are shared and only read.
func (m *CustomAlertMemo) resolve(tenant string, overrides map[string]ScheduledValue, logf func(format string, args ...any)) ([]ResolvedThreshold, []ResolvedSloObjective, int) {
	sv, present := overrides["_custom_alerts"]
	m.mu.Lock()
	e, ok := m.m[tenant]
	m.mu.Unlock()
	if !ok || !e.of(sv, present) {
		e = &customAlertResolved{present: present, text: sv.Default, structured: sv.structured}
		record := func(format string, args ...any) {
			e.lines = append(e.lines, loggedLine{format: format, args: args})
		}
		e.rows, e.objectives, e.errCount, _ = resolveCustomAlertSpecs(tenant, overrides, record)
		m.mu.Lock()
		m.m[tenant] = e
		m.mu.Unlock()
	}
	if logf != nil {
		for _, l := range e.lines {
			logf(l.format, l.args...)
		}
	}
	return cloneOrNil(e.rows), cloneOrNil(e.objectives), e.errCount
}

// prune drops the entries of tenants tenants does not hold, once the memo
// holds more entries than tenants has.
func (m *CustomAlertMemo) prune(tenants map[string]map[string]ScheduledValue) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if len(m.m) <= len(tenants) {
		return
	}
	for t := range m.m {
		if _, held := tenants[t]; !held {
			delete(m.m, t)
		}
	}
}

func cloneOrNil[T any](s []T) []T {
	if s == nil {
		return nil
	}
	return append(make([]T, 0, len(s)), s...)
}
