// Package history keeps a bounded, best-effort record of federation tokens
// that have ENDED — revoked or expired — so a tenant admin can see what
// happened to a token after it left the live listing (#4828).
//
// ⛔ THIS IS NOT EVIDENCE. The history is written by the same process that
// writes the revoked set (tenant-api), so whoever can rewrite the revoked set
// can rewrite this too. Incident handling must never use it to decide that a
// token was or was not revoked, and the reconciler never reads it (ADR-028
// §事件不帶租戶識別碼). The revocation path does not depend on it in any way:
//
//   - it lives in its OWN ConfigMap, not in the token store, so its size can
//     never push the security-critical store.json toward the 1 MiB ceiling;
//   - every write happens AFTER the token-store write it describes has
//     committed, through Recorder, which bounds it in time, recovers a panic
//     and swallows every error — a broken history cannot fail, slow beyond its
//     timeout, or change the answer of a revocation or an issuance;
//   - a missing ConfigMap or missing RBAC degrades the feature (writes are
//     skipped and counted, the endpoint answers 503); it never stops
//     tenant-api from starting.
//
// Bounds: revoked and expired entries each have their own global cap (so a
// flood of expiries can never evict a revocation), and every entry is dropped
// once it ended longer ago than the retention. Within a cap the newest
// entries win. What the history holds is therefore always "a recent subset",
// never a complete record, and the API says so (best_effort: true).
package history

import (
	"context"
	"encoding/json"
	"errors"
	"sort"
	"time"

	"github.com/vencil/tenant-api/internal/federation/token"
)

// EndReason says how a token left the live set.
type EndReason string

const (
	// ReasonRevoked: an admin revoked the token (DELETE).
	ReasonRevoked EndReason = "revoked"
	// ReasonExpired: the token reached its expiry without being revoked and
	// was pruned from the token store.
	ReasonExpired EndReason = "expired"
)

// Entry is one ended token. It deliberately carries no description: the
// free-text label is the one field an operator may have put something
// sensitive in, and the history keeps only what identifies the token and
// how it ended.
type Entry struct {
	TokenID    string    `json:"token_id"`
	TenantID   string    `json:"tenant_id"`
	Capability string    `json:"capability"`
	AccountID  uint32    `json:"account_id,omitempty"` // logs-plane tokens only
	IssuedBy   string    `json:"issued_by"`
	IssuedAt   time.Time `json:"issued_at"`
	ExpiresAt  time.Time `json:"expires_at"`
	EndedAt    time.Time `json:"ended_at"`
	EndReason  EndReason `json:"end_reason"`
	RevokedBy  string    `json:"revoked_by,omitempty"` // revoked entries only
}

// capabilityOf is the record's plane; an absent capability is metrics (a
// pre-ADR-021 record), as everywhere else.
func capabilityOf(r token.Record) string {
	if r.Capability == token.CapLogs {
		return string(token.CapLogs)
	}
	return string(token.CapMetrics)
}

func fromRecord(r token.Record) Entry {
	e := Entry{
		TokenID:    r.TokenID,
		TenantID:   r.TenantID,
		Capability: capabilityOf(r),
		IssuedBy:   r.IssuedBy,
		IssuedAt:   r.IssuedAt.UTC(),
		ExpiresAt:  r.ExpiresAt.UTC(),
	}
	if r.Capability == token.CapLogs {
		e.AccountID = r.AccountID
	}
	return e
}

// Revoked is the entry for r revoked by `by` at `at`.
func Revoked(r token.Record, by string, at time.Time) Entry {
	e := fromRecord(r)
	e.EndedAt = at.UTC()
	e.EndReason = ReasonRevoked
	e.RevokedBy = by
	return e
}

// Expired is the entries for records the token store pruned because they
// expired. A token ends at its expiry, not when the prune happened to run,
// so EndedAt is ExpiresAt.
func Expired(recs []token.Record) []Entry {
	out := make([]Entry, 0, len(recs))
	for _, r := range recs {
		e := fromRecord(r)
		e.EndedAt = e.ExpiresAt
		e.EndReason = ReasonExpired
		out = append(out, e)
	}
	return out
}

// Limits bounds what the history keeps.
type Limits struct {
	// Retention: an entry that ended longer ago than this is dropped.
	Retention time.Duration
	// MaxRevoked / MaxExpired: the most entries of each kind kept, across
	// all tenants. Separate on purpose — expiries are far more frequent than
	// revocations and must never evict one.
	MaxRevoked int
	MaxExpired int
}

// Defaults: 7 days, 500 of each kind. 1000 entries of a few hundred bytes
// stay far below a ConfigMap's ~1 MiB ceiling.
const (
	DefaultRetention  = 168 * time.Hour // 7 days
	DefaultMaxRevoked = 500
	DefaultMaxExpired = 500
)

// DefaultLimits is the limits with every default.
func DefaultLimits() Limits {
	return Limits{Retention: DefaultRetention, MaxRevoked: DefaultMaxRevoked, MaxExpired: DefaultMaxExpired}
}

// normalized replaces every non-positive limit with its default.
func (l Limits) normalized() Limits {
	if l.Retention <= 0 {
		l.Retention = DefaultRetention
	}
	if l.MaxRevoked <= 0 {
		l.MaxRevoked = DefaultMaxRevoked
	}
	if l.MaxExpired <= 0 {
		l.MaxExpired = DefaultMaxExpired
	}
	return l
}

// ErrUnavailable: the history cannot be used on this deployment — its
// ConfigMap is missing, or tenant-api has no RBAC on it. A deployment
// state, not a passing failure: writes are skipped, the endpoint answers 503.
var ErrUnavailable = errors.New("federation token history is not available on this deployment")

// Store persists the history.
type Store interface {
	// Append merges entries into the history (see merge for the rules).
	Append(ctx context.Context, entries []Entry) error
	// List returns tenantID's entries within the retention, newest first.
	List(ctx context.Context, tenantID string) ([]Entry, error)
}

// dropCounts is how many entries of each kind a merge evicted by its cap.
type dropCounts struct {
	revoked, expired int
}

// merge folds incoming into entries and applies the limits as of now. It is
// pure, so both stores share one set of rules:
//
//   - one entry per token_id, and a revocation wins: a revoked entry
//     replaces an expired one for the same token, an expired entry never
//     replaces a revoked one, and a duplicate of the same kind is ignored;
//   - an entry that ended before now-Retention is dropped (ageing, not
//     counted as a drop);
//   - each kind is cut to its own cap, newest EndedAt kept; those cut are
//     counted.
//
// The result is ordered newest first.
func merge(entries, incoming []Entry, now time.Time, lim Limits) ([]Entry, dropCounts) {
	lim = lim.normalized()
	byID := make(map[string]int, len(entries)+len(incoming))
	out := make([]Entry, 0, len(entries)+len(incoming))
	add := func(e Entry) {
		if i, ok := byID[e.TokenID]; ok {
			if out[i].EndReason != ReasonRevoked && e.EndReason == ReasonRevoked {
				out[i] = e
			}
			return
		}
		byID[e.TokenID] = len(out)
		out = append(out, e)
	}
	for _, e := range entries {
		add(e)
	}
	for _, e := range incoming {
		add(e)
	}

	cutoff := now.Add(-lim.Retention)
	kept := out[:0]
	for _, e := range out {
		if !e.EndedAt.Before(cutoff) {
			kept = append(kept, e)
		}
	}
	sortNewestFirst(kept)

	var drops dropCounts
	var revokedN, expiredN int
	final := kept[:0]
	for _, e := range kept {
		switch e.EndReason {
		case ReasonRevoked:
			revokedN++
			if revokedN > lim.MaxRevoked {
				drops.revoked++
				continue
			}
		default:
			expiredN++
			if expiredN > lim.MaxExpired {
				drops.expired++
				continue
			}
		}
		final = append(final, e)
	}
	return final, drops
}

// fitBytes trims entries (newest first, as merge returns them) until the
// document they make marshals to at most maxBytes: the oldest expired entries
// go first, then the oldest revoked ones, so a revocation outlives an expiry
// as merge's dedup already has it. The count caps alone cannot promise this —
// an entry's size follows its emails and tenant id — and a ConfigMap refuses
// an update over ~1 MiB, which would turn every later write into an error.
// Each entry is sized by marshalling it alone, plus one byte for its comma,
// so the estimate is never smaller than the real document. Those trimmed are
// counted with the cap evictions.
func fitBytes(entries []Entry, maxBytes int) ([]Entry, dropCounts) {
	var drops dropCounts
	base, _ := json.Marshal(doc{SchemaVersion: schemaVersion, Entries: []Entry{}})
	sizes := make([]int, len(entries))
	total := len(base)
	for i, e := range entries {
		raw, _ := json.Marshal(e)
		sizes[i] = len(raw) + 1
		total += sizes[i]
	}
	if total <= maxBytes {
		return entries, drops
	}
	drop := make([]bool, len(entries))
	for _, revoked := range []bool{false, true} {
		for i := len(entries) - 1; i >= 0 && total > maxBytes; i-- {
			if drop[i] || (entries[i].EndReason == ReasonRevoked) != revoked {
				continue
			}
			drop[i] = true
			total -= sizes[i]
			if revoked {
				drops.revoked++
			} else {
				drops.expired++
			}
		}
	}
	out := make([]Entry, 0, len(entries))
	for i, e := range entries {
		if !drop[i] {
			out = append(out, e)
		}
	}
	return out, drops
}

// forTenant returns tenantID's entries within the retention as of now,
// newest first, as a fresh slice.
func forTenant(entries []Entry, tenantID string, now time.Time, lim Limits) []Entry {
	cutoff := now.Add(-lim.normalized().Retention)
	out := make([]Entry, 0)
	for _, e := range entries {
		if e.TenantID == tenantID && !e.EndedAt.Before(cutoff) {
			out = append(out, e)
		}
	}
	sortNewestFirst(out)
	return out
}

func sortNewestFirst(es []Entry) {
	sort.SliceStable(es, func(i, j int) bool {
		if !es[i].EndedAt.Equal(es[j].EndedAt) {
			return es[i].EndedAt.After(es[j].EndedAt)
		}
		return es[i].TokenID < es[j].TokenID
	})
}
