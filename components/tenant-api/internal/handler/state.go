package handler

import (
	"context"
	"errors"
	"fmt"
	"net/http"

	"github.com/vencil/tenant-api/internal/errkind"
	"github.com/vencil/tenant-api/internal/groups"
	"github.com/vencil/tenant-api/internal/statestore"
	"github.com/vencil/tenant-api/internal/views"
	"gopkg.in/yaml.v3"
)

// mutateGroups is mutateState on _groups.yaml, read as parseGroupsFile reads
// it: change is handed the stored config and reports whether it changed it.
// A changed config is written back (groups.MarshalConfig), an unchanged one
// writes nothing; change's error aborts the write, as a transform's does.
func (d *Deps) mutateGroups(ctx context.Context, author string, change func(*groups.GroupsConfig) (bool, error)) error {
	return d.mutateState(ctx, statestore.KeyGroups, "groups", author,
		configTransform(parseGroupsFile, groups.MarshalConfig, change))
}

// mutateViews is mutateGroups for _views.yaml (parseViewsFile,
// views.MarshalConfig).
func (d *Deps) mutateViews(ctx context.Context, author string, change func(*views.ViewsConfig) (bool, error)) error {
	return d.mutateState(ctx, statestore.KeyViews, viewsEntity, author,
		configTransform(parseViewsFile, views.MarshalConfig, change))
}

// configTransform is mutateState's transform for a record read as a config
// (parse) and written back whole (marshal) when change reports a change;
// nil, the "no change" answer, when it does not.
func configTransform[T any](parse func([]byte) (T, error), marshal func(T) ([]byte, error), change func(T) (bool, error)) func([]byte) ([]byte, error) {
	return func(current []byte) ([]byte, error) {
		cfg, err := parse(current)
		if err != nil {
			return nil, err
		}
		changed, err := change(cfg)
		if err != nil || !changed {
			return nil, err
		}
		return marshal(cfg)
	}
}

// parseStateRecord decodes a keyed state record (file, e.g. _groups.yaml)
// as read inside the state store's read-modify-write, for a write that
// rebuilds the whole record from what it read. A missing record (current ==
// nil, the first-ever write) starts from empty(); an existing but
// unparseable record is an ERROR, never an empty start — silently treating a
// malformed record as "no entries" would let one bad edit wipe every entry on
// the next unrelated write.
//
// "Unparseable" has to mean more than "yaml.Unmarshal returned an error".
// yaml.v3 is not strict by default, so a document that is valid YAML but the
// wrong SHAPE — a typo'd top-level key, someone's ConfigMap wrapper, another
// file entirely — decodes cleanly into a zero config. That is
// indistinguishable from "no entries" to the code above, and rebuilding the
// record from it is precisely the one-bad-edit wipe this function exists to
// refuse. So the top-level key has to be probed for PRESENCE, not read for
// its value. An explicit `<key>:` with a null or empty value stays legal: the
// shape is recognised and the record is genuinely declaring zero entries.
// parse (groups.ParseConfig / views.ParseConfig) returns a config whose map
// is never nil.
func parseStateRecord[T any](current []byte, file, key string, parse func([]byte) (*T, error), empty func() *T) (*T, error) {
	if len(current) == 0 {
		return empty(), nil
	}
	if err := requireTopLevelKey(current, key); err != nil {
		return nil, &configFileParseError{fmt.Errorf("read current %s: %w", file, err)}
	}
	parsed, err := parse(current)
	if err != nil {
		return nil, &configFileParseError{fmt.Errorf("read current %s: %w", file, err)}
	}
	return parsed, nil
}

// requireTopLevelKey fails unless data is a YAML mapping carrying key at its
// top level (parseStateRecord: a write that rebuilds a whole record from what
// it read needs the shape of what it read to be the shape it thinks it is).
func requireTopLevelKey(data []byte, key string) error {
	var doc map[string]yaml.Node
	if err := yaml.Unmarshal(data, &doc); err != nil {
		return err
	}
	if _, present := doc[key]; !present {
		return fmt.Errorf("no top-level %q key — refusing to rebuild the file from a document "+
			"whose shape is not recognised (a wipe of every existing entry would look identical "+
			"to a legitimate write)", key)
	}
	return nil
}

// mutateState writes one of tenant-api's own records (#2856). transform has
// MutateConfigFile's shape and contract — it reads the current bytes (nil
// when the record does not exist) and returns the next ones, or nil for "no
// change" — with one addition: a store may run it more than once, against
// fresher content, when a concurrent write wins a race.
//
// After the write it re-reads the in-memory snapshot of the record
// (reloadState) according to what the outcome says about the store (#1535):
//
//   - Success: reload synchronously, before the caller answers, so a GET that
//     follows the 2xx sees the write. When that reload fails, the write is
//     saved but reads do not show it: mutateState returns a
//     *stateReloadError (503 STATE_RELOAD_FAILED, committed: true — #1073)
//     instead of nil, so the caller does not answer 2xx for a write the
//     server is not serving. The snapshot keeps its last good content until
//     a later reload succeeds: a resend of the request, or the next
//     WatchLoop tick.
//   - An error that proves the store was not changed: no reload. These are
//     the transform's own error (the handler's validation refusal — 404, 409,
//     a parse error: both backends return it before any write), ErrConflict
//     (the compare-and-swap kept losing; a lost CAS writes nothing),
//     ErrTooLarge (checked before the update is sent) and ErrUnavailable (the
//     store was not reached, or refused the update). See notApplied.
//   - Any other error — ErrOutcomeUnknown or an unclassified one: the outcome
//     is unknown. A ConfigMap update can reach the API server and its response
//     be lost, so the caller answers 503 for a write that happened; without a
//     reload GET would miss it, and a DELETE of it answer 404, until the next
//     WatchLoop tick. The reload runs in the background (reloadStateAsync) so
//     the error answer does not wait for it: it reads through
//     statestore.ReadFunc, whose context is not the request's and allows a
//     full k8sCallTimeout, and it queues behind every other reload on the
//     watcher's mutex — exactly when the API server is already slow. The
//     snapshot converges shortly after the answer, not before it; at the
//     latest on the next WatchLoop tick. Background reloads are coalesced
//     (configwatcher.ReloadAsync), so an outage's stream of failed writes
//     queues one reload per record, not one per write.
//
// A reload that finds nothing changed is a no-op (the watcher's hash dedup).
func (d *Deps) mutateState(ctx context.Context, key, entity, author string, transform func(current []byte) ([]byte, error), notes ...string) error {
	if d.State == nil {
		return errors.New("tenant-api state store is not configured")
	}
	// transformErr is the error the transform returned on its LAST run (a
	// store may run it more than once). Mutate runs the transforms in the
	// calling goroutine, so no lock is needed.
	var transformErr error
	_, err := d.State.Mutate(ctx, key, statestore.Meta{Entity: entity, Author: author, Notes: notes},
		func(current []byte) ([]byte, error) {
			next, terr := transform(current)
			transformErr = terr
			return next, terr
		})
	switch {
	case err == nil:
		if rerr := d.reloadState(key); rerr != nil {
			return &stateReloadError{key: key, err: rerr}
		}
	case notApplied(err, transformErr):
		// The store is as it was; the snapshot needs nothing.
	default:
		d.reloadStateAsync(key)
	}
	return err
}

// notApplied reports whether err, returned by Store.Mutate, proves the
// record was not written. It is deliberately a closed list; an error not on
// it counts as "unknown" and gets a reload.
//   - transformErr: both backends return the transform's error before
//     writing anything (statestore/dir.go and statestore/configmap.go return
//     it straight from t(cur)). A ConfigMap retry runs it again only after a
//     lost CAS, which wrote nothing either.
//   - ErrConflict: the ConfigMap backend returns it once RetryOnConflict gives
//     up — every attempt's Update was refused with 409 Conflict.
//   - ErrTooLarge: the ConfigMap backend returns it from the size check that
//     runs before the Update is sent.
//   - ErrUnavailable: both backends return it only for a failure before the
//     record is replaced, or a store that refused to (statestore.Store).
func notApplied(err, transformErr error) bool {
	if transformErr != nil && errors.Is(err, transformErr) {
		return true
	}
	return errors.Is(err, statestore.ErrConflict) || errors.Is(err, statestore.ErrTooLarge) ||
		errors.Is(err, statestore.ErrUnavailable)
}

// stateSnapshot is the reload handle of an in-memory snapshot served from the
// state store. It holds method values rather than the manager behind an
// interface, for the deadcode reason cmd/server's configManager gives.
type stateSnapshot struct {
	reload      func() error
	reloadAsync func()
}

// stateSnapshotFor is the one table of which in-memory snapshot serves a
// state-store record: groups, views and the federation whitelist. A
// federation subset and the AccountID registry are read from the store on
// every request and have none (ok = false), as does a record whose manager
// this Deps was built without.
func (d *Deps) stateSnapshotFor(key string) (stateSnapshot, bool) {
	switch {
	case key == statestore.KeyGroups && d.Groups != nil:
		return stateSnapshot{d.Groups.Reload, d.Groups.ReloadAsync}, true
	case key == statestore.KeyViews && d.Views != nil:
		return stateSnapshot{d.Views.Reload, d.Views.ReloadAsync}, true
	case key == statestore.KeyFederationPolicy && d.FederationPolicy != nil:
		return stateSnapshot{d.FederationPolicy.Reload, d.FederationPolicy.ReloadAsync}, true
	}
	return stateSnapshot{}, false
}

// reloadState re-reads the in-memory snapshot that serves key, when one does
// (stateSnapshotFor). It returns the reload's error (nil for a key with no
// snapshot); the reload metrics record it too (configwatcher.ReloadObserver).
// On failure the snapshot keeps its last good content, as on a WatchLoop tick.
// It is safe to call from several goroutines at once, and beside a
// background reload: Reload holds the watcher's mutex for the whole read, so
// concurrent reloads run one after another and each reads the store as it is
// when its turn comes.
func (d *Deps) reloadState(key string) error {
	if snap, ok := d.stateSnapshotFor(key); ok {
		return snap.reload()
	}
	return nil
}

// stateReloadError is mutateState's answer to a write that the store applied
// and whose snapshot reload then failed (#1073): errkind.StateReloadFailed.
// It deliberately does not unwrap to the reload's error: that error may carry
// a state-store sentinel (statestore.ErrUnavailable from the reload's read),
// and the write must not be answered as that — it says nothing was written,
// and this write IS saved. The
// reload's error is in Error() for the server log only; the client text is
// msgStateReloadFailed.
type stateReloadError struct {
	key string
	err error
}

func (e *stateReloadError) Error() string {
	return fmt.Sprintf("state record %q written, but reloading the snapshot that serves it failed: %v", e.key, e.err)
}

// ErrorKind is errkind.StateReloadFailed.
func (e *stateReloadError) ErrorKind() errkind.Kind { return errkind.StateReloadFailed }

// msgStateReloadFailed is the fixed client text of STATE_RELOAD_FAILED.
const msgStateReloadFailed = "the change was saved, but this server could not load it yet, so reads may not show it until the next reload; " +
	"do not resend it, reload to check (a resent PUT overwrites changes made in between; " +
	"a resent DELETE answers 404 once a reload has loaded it)"

// msgStateOutcomeUnknown is the fixed client text of a state-store write whose
// outcome is unknown (statestore.ErrOutcomeUnknown). Reads catch up in the
// background (reloadStateAsync), so it says that a first read may be stale.
const msgStateOutcomeUnknown = "the change may have been saved, but the server could not confirm it; " +
	"reload to check before you send it again, and wait a moment first: reads may still show the old content " +
	"(a resent PUT overwrites changes made in between)"

// reloadStateAsync is reloadState in the background, coalesced per record
// (configwatcher.ReloadAsync: a call while a background reload of the same
// record is still waiting to read is covered by it and dropped).
func (d *Deps) reloadStateAsync(key string) {
	if snap, ok := d.stateSnapshotFor(key); ok {
		snap.reloadAsync()
	}
}

// MutateState is mutateState for the handler subpackages (federation).
func (d *Deps) MutateState(ctx context.Context, key, entity, author string, transform func(current []byte) ([]byte, error), notes ...string) error {
	return d.mutateState(ctx, key, entity, author, transform, notes...)
}

// WriteStateError answers a state-store failure, or reports false when err
// is not one (the caller then applies its own mapping) — kindsState:
//   - statestore.ErrConflict    → 409 (the write kept losing a race; retry)
//   - statestore.ErrUnavailable → 503 + Retry-After / retry_after_s
//     (Kubernetes API or the state directory unreachable, or the update
//     refused: nothing was written)
//   - statestore.ErrOutcomeUnknown → 503 WRITE_OUTCOME_UNKNOWN, no
//     Retry-After (it may be saved; remedy refresh)
//   - statestore.ErrTooLarge    → 507 (the ConfigMap's size budget)
//   - *stateReloadError         → 503 STATE_RELOAD_FAILED, committed: true,
//     no Retry-After (saved, not yet served; remedy refresh — #1073)
//
// The bodies are fixed strings: err names the ConfigMap (namespace/name)
// and its byte counts, which are for the operator's log, not the caller.
func WriteStateError(w http.ResponseWriter, r *http.Request, err error) bool {
	handled, _ := writeErr(w, r, nil, err, errCtx{accept: kindsState})
	return handled
}
