// Package statestore holds the state tenant-api itself maintains — groups,
// saved views, the federation whitelist, per-tenant federation subsets,
// per-tenant log visibility selections and the AccountID registry — outside the conf.d git tree (ADR-300).
//
// These used to be files in conf.d committed to the pod's local base branch.
// Nothing ever pushed those commits (PR mode pushes tenant PR branches only),
// so with the chart's default emptyDir they vanished on every restart, and
// with a PVC the local base diverged from origin. They are tenant-api's own
// records, not customer-authored config, so they now live in one Kubernetes
// ConfigMap (Kubernetes deployments) or one plain directory (try-local).
//
// Each record keeps the YAML text it had as a file, so the existing parse and
// marshal code is reused unchanged; only where the bytes live moves.
//
// Accepted cost (ADR-300): these records lose git history and
// PR review. Every write logs a structured `state_write` event instead.
package statestore

import (
	"context"
	"errors"
	"fmt"
	"strings"
)

// Record keys. They are the old conf.d file names, so an operator who knew
// the files recognises them, and the AccountID registry keeps the key the
// Vector projection gate already mounts (`_account_registry.yaml`).
const (
	KeyGroups           = "_groups.yaml"
	KeyViews            = "_views.yaml"
	KeyFederationPolicy = "_federation_policy.yaml"
	KeyAccountRegistry  = "_account_registry.yaml"

	// subsetPrefix + tenant id + subsetSuffix is a per-tenant federation
	// subset. A ConfigMap key cannot hold the old `_federation/` directory's
	// slash; tenant ids are DNS-1123 labels, which every key charset allows.
	subsetPrefix = "_federation."
	subsetSuffix = ".yaml"
)

// SubsetKey is the record key of tenantID's federation subset.
func SubsetKey(tenantID string) string { return subsetPrefix + tenantID + subsetSuffix }

// SubsetTenant is SubsetKey's inverse: the tenant id of a subset key, and
// false for any other key.
func SubsetTenant(key string) (string, bool) {
	if !strings.HasPrefix(key, subsetPrefix) || !strings.HasSuffix(key, subsetSuffix) {
		return "", false
	}
	id := strings.TrimSuffix(strings.TrimPrefix(key, subsetPrefix), subsetSuffix)
	if id == "" {
		return "", false
	}
	return id, true
}

// SubsetPrefix is the Keys prefix that lists every federation subset.
const SubsetPrefix = subsetPrefix

// LogVisibilityPrefix + tenant id + ".yaml" is a tenant's log visibility
// selection (ADR-405 §租戶自選的可見度子集): the fields of its tenant log
// copy it chose to keep. Same key shape as a federation subset, a different
// prefix, so neither key family can be mistaken for the other.
const LogVisibilityPrefix = "_log_visibility."

// LogVisibilityKey is the record key of tenantID's log visibility selection.
func LogVisibilityKey(tenantID string) string { return LogVisibilityPrefix + tenantID + subsetSuffix }

// LogVisibilityTenant is LogVisibilityKey's inverse: the tenant id of a log
// visibility key, and false for any other key.
func LogVisibilityTenant(key string) (string, bool) {
	if !strings.HasPrefix(key, LogVisibilityPrefix) || !strings.HasSuffix(key, subsetSuffix) {
		return "", false
	}
	id := strings.TrimSuffix(strings.TrimPrefix(key, LogVisibilityPrefix), subsetSuffix)
	if id == "" {
		return "", false
	}
	return id, true
}

// logVisibilityEntityPrefix + tenant id is the Meta.Entity of a log
// visibility write.
const logVisibilityEntityPrefix = "log-visibility/"

// LogVisibilityEntity is the Meta.Entity of a write to tenantID's log
// visibility selection.
func LogVisibilityEntity(tenantID string) string { return logVisibilityEntityPrefix + tenantID }

// subsetEntityPrefix + tenant id is the Meta.Entity of a federation subset
// write.
const subsetEntityPrefix = "federation/"

// SubsetEntity is the Meta.Entity of a write to tenantID's federation subset.
func SubsetEntity(tenantID string) string { return subsetEntityPrefix + tenantID }

// Meta describes one write for the audit event.
type Meta struct {
	// Entity names what changed in the audit event ("groups",
	// "views", "federation-policy", "federation/<id>", "log-visibility/<id>",
	// "account-registry").
	Entity string
	// Author is the caller's identity (email); empty for system writes.
	Author string
	// Notes are extra audit lines, e.g. the federation `--force` reason that
	// used to ride in a commit trailer.
	Notes []string
}

// Transform computes a record's next content from its current one. cur is
// nil when the record does not exist. Returning nil next means "no change"
// and nothing is written. A transform may run more than once (a backend
// retries it against fresher content on a concurrent write), so it must not
// keep state across calls other than what it re-derives from cur.
type Transform func(cur []byte) (next []byte, err error)

// Store is where tenant-api's own state lives.
type Store interface {
	// Get returns a record's content; exists is false when it was never
	// written.
	Get(ctx context.Context, key string) (data []byte, exists bool, err error)
	// Mutate applies t to the record atomically with respect to every other
	// Mutate on the same store. changed reports whether anything was written
	// (false when t returned nil or the same bytes).
	//
	// Error contract: when t returns an error, Mutate writes nothing and
	// returns that error as is (or wrapped with %w, so errors.Is finds it);
	// ErrConflict, ErrTooLarge and ErrUnavailable likewise mean nothing was
	// written. ErrOutcomeUnknown means the write may have taken effect (a lost
	// response); treat an error that is none of these the same way.
	// tenant-api's handler relies on this twice: mutateState skips the
	// post-write reload for a write that provably did not happen, and only
	// such a write is answered with a code that tells the client to resend.
	Mutate(ctx context.Context, key string, m Meta, t Transform) (changed bool, err error)
	// Keys lists the record keys starting with prefix, sorted.
	Keys(ctx context.Context, prefix string) ([]string, error)
	// Describe names the backing object for logs, e.g. "configmap ns/name".
	Describe() string
}

// ErrConflict means a write kept losing to concurrent writes and gave up.
// The caller may retry the request.
var ErrConflict = errors.New("statestore: concurrent update, retry the request")

// ErrTooLarge means the write would push the backing object past its size
// budget (a ConfigMap holds at most 1 MiB in total).
var ErrTooLarge = errors.New("statestore: state would exceed the store's size limit")

// ErrUnavailable wraps a failure to reach the backing store (the Kubernetes
// API, the state directory), or its refusal of a write. From Mutate it means
// nothing was written, so the request can be sent again later.
var ErrUnavailable = errors.New("statestore: state store unavailable")

// ErrOutcomeUnknown means the backing store was sent a write and gave no
// answer that says whether it applied it: the response was lost, or the
// Kubernetes API answered an error it can also give after storing the object.
// The record may hold the write, so the caller has to read it before sending
// the request again. It does not wrap ErrUnavailable, which says the opposite.
var ErrOutcomeUnknown = errors.New("statestore: whether the state was written is unknown")

// ReadFunc adapts one record of s to configwatcher.ReadFunc's shape, so a
// hot-reloading manager can read it the way it read its file.
func ReadFunc(s Store, key string) func() ([]byte, bool, error) {
	return func() ([]byte, bool, error) {
		ctx, cancel := context.WithTimeout(context.Background(), k8sCallTimeout)
		defer cancel()
		return s.Get(ctx, key)
	}
}

// ValidateEntryID checks the id of one entry of a keyed record (a group in
// _groups.yaml, a saved view in _views.yaml): 1–128 characters of a-z, 0-9,
// '-' and '_'. noun names the entry kind in the error ("group ID must not be
// empty").
func ValidateEntryID(noun, id string) error {
	if id == "" {
		return fmt.Errorf("%s ID must not be empty", noun)
	}
	if len(id) > 128 {
		return fmt.Errorf("%s ID must not exceed 128 characters", noun)
	}
	for _, c := range id {
		if !isEntryIDChar(c) {
			return fmt.Errorf("%s ID contains invalid character: %c (allowed: a-z, 0-9, -, _)", noun, c)
		}
	}
	return nil
}

func isEntryIDChar(c rune) bool {
	return (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '-' || c == '_'
}
