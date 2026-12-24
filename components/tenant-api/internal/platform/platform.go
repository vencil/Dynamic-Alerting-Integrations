// Package platform defines provider-agnostic interfaces for PR/MR-based write-back.
//
// Both GitHub (Pull Requests) and GitLab (Merge Requests) implement these
// interfaces. Handlers depend only on these interfaces, not on provider-specific
// types. This enables seamless switching between providers via --write-mode flag.
//
// Design: ADR-301 — PR-based write-back supports multiple Git hosting platforms.
package platform

import (
	"context"
	"strings"
	"time"
)

// MergeableState is a provider-neutral tri-state for a PR/MR's mergeability
// (#632 / #646). Surfaced for conflict visibility — see the constant docs for
// why the actionable surface is near-zero by construction.
type MergeableState string

const (
	// MergeableUnknown means the provider did not report a mergeability status
	// for this PR/MR (or it is still being computed). GitHub's list-PRs
	// endpoint never populates mergeability, so GitHub PRs are always Unknown
	// here — computing it would cost one extra GET per PR per poll cycle,
	// which the #646 "narrow surface" caveat does not justify.
	MergeableUnknown MergeableState = ""
	// MergeableOK means the PR/MR has no merge conflict against its base.
	MergeableOK MergeableState = "mergeable"
	// MergeableConflict means the PR/MR cannot merge cleanly (conflict with
	// base). For tenant-api this is near-impossible by construction (one PR
	// per tenant via ClaimTenants dedup, each touching a unique
	// {tenantID}.yaml; shared _groups/_views are direct-commit, never PRs) —
	// it only arises from out-of-band edits (manual PR commits, base-branch
	// force-push). Tracked purely as defense-in-depth observability.
	MergeableConflict MergeableState = "conflict"
)

// BranchPrefix is the namespace of every feature branch tenant-api cuts for
// a PR/MR (gitops.PutPR / WritePRBatch name theirs "<prefix><tenant>/<ts>"
// and "<prefix>batch/<ts>", where <ts> is the UTC second plus a random hex
// suffix since #1724). It is ONE constant because three things must
// agree on it: the writer that creates the branches, the forge clients that
// recognise tenant-api's own PRs/MRs among all open ones, and the writer's
// direct-commit guard that detects a worktree stranded on such a branch
// (#1723). A second spelling anywhere would let one of them silently stop
// matching the others.
const BranchPrefix = "tenant-api/"

// BatchTenantID is the second segment of every batch branch
// ("<prefix>batch/<ts>"). A batch branch names no tenant, so this id is
// reserved: a tenant called "batch" would cut "<prefix>batch/<ts>" too, and
// the two could not be told apart (#3123). ReservedTenantID is the predicate
// the write gates check.
const BatchTenantID = "batch"

// BatchBranchPrefix is the namespace of batch branches (gitops.WritePRBatch).
const BatchBranchPrefix = BranchPrefix + BatchTenantID + "/"

// IsBatchBranch reports whether ref is a batch branch: a PR/MR covering
// several tenants, which its branch name does not list.
func IsBatchBranch(ref string) bool { return strings.HasPrefix(ref, BatchBranchPrefix) }

// ReservedTenantID reports whether id is reserved by tenant-api's branch
// namespace and so cannot be written as a tenant (#3123).
func ReservedTenantID(id string) bool { return id == BatchTenantID }

// TenantIDFromBranch is the tenant a tenant-api branch was cut for
// ("<prefix><tenant>/<ts>"; only the segment after the prefix is read, so
// <ts>'s shape — a random suffix since #1724 — does not matter), and "" for
// a batch branch or any other ref. The
// forge clients set PRInfo.TenantID from it. A batch branch used to yield
// "batch", which made every batch PR readable by whoever may read a tenant
// called "batch" (#3123); its covered tenants are PRInfo.Tenants instead.
func TenantIDFromBranch(ref string) string {
	rest, ok := strings.CutPrefix(ref, BranchPrefix)
	if !ok || IsBatchBranch(ref) {
		return ""
	}
	id, _, _ := strings.Cut(rest, "/")
	return id
}

// PRInfo holds metadata about a created or existing pull/merge request.
// The fields are intentionally provider-neutral; "Number" maps to GitHub PR
// number or GitLab MR IID (project-scoped).
type PRInfo struct {
	Number    int    `json:"number"`               // GitHub PR number or GitLab MR IID
	WebURL    string `json:"web_url"`              // Browser-accessible URL
	State     string `json:"state"`                // "open"/"opened", "closed", "merged"
	Title     string `json:"title"`                // PR/MR title
	HeadRef   string `json:"head_ref"`             // Source branch name
	CreatedAt string `json:"created_at,omitempty"` // ISO 8601 timestamp
	TenantID  string `json:"tenant_id,omitempty"`  // Extracted from branch name; empty for a batch PR/MR
	// Tenants are the tenants a batch PR/MR covers, as tenant-api recorded
	// them when it created the PR/MR (#3123). Empty for a single-tenant PR/MR,
	// and for a batch PR/MR this process did not create (e.g. after a
	// restart): such a PR/MR is shown only to callers who read every tenant.
	Tenants []string `json:"tenants,omitempty"`
	// Mergeable is the conflict-visibility tri-state (#646). GitLab populates
	// it from the list-MR response's detailed_merge_status (free); GitHub
	// leaves it MergeableUnknown (list-PRs API omits it). See MergeableState.
	Mergeable MergeableState `json:"mergeable,omitempty"`
}

// Client is what the write handlers need from a Git hosting platform: open a
// PR/MR, and name the platform in error text. Implementations: github.Client,
// gitlab.Client. Token validation, base-URL override and the open-PR listing
// the tracker polls are methods on the concrete clients, used where those are
// built (cmd/server/wire.go).
type Client interface {
	// CreatePR creates a pull/merge request and returns its metadata.
	CreatePR(title, body, headBranch string, labels []string) (*PRInfo, error)

	// ProviderName returns the platform name ("GitHub" or "GitLab").
	ProviderName() string
}

// Tracker maintains an in-memory cache of pending PRs/MRs, periodically
// syncing with the platform API. Implementation: PollingTracker.
type Tracker interface {
	// WatchLoop periodically syncs the pending PR/MR list.
	// Call in a goroutine. Stops when stopCh is closed.
	WatchLoop(stopCh <-chan struct{})

	// PendingPRs returns all tracked pending PRs/MRs, unconfirmed ones
	// (RegisterPR) excepted.
	PendingPRs() []PRInfo

	// PendingPRForTenant returns the pending PR/MR for a specific tenant,
	// unless it is unconfirmed.
	PendingPRForTenant(tenantID string) (PRInfo, bool)

	// HasPendingPR checks if a tenant has an open PR/MR pending review, or an
	// unconfirmed one.
	HasPendingPR(tenantID string) bool

	// ClaimTenants atomically reserves every tenant one PR/MR will cover, or
	// none of them: it returns the tenants that already have a pending PR
	// (cached/registered) OR an in-flight claim — i.e. another request is
	// mid-creation — and claims nothing unless that list is empty. This is a
	// *synchronous* check-and-set that does NOT depend on the async poll
	// cadence, closing the check-then-RegisterPR race for concurrent writes
	// of one tenant. The caller MUST ReleaseClaims on any failure
	// (RegisterPR clears the claims on success).
	ClaimTenants(tenantIDs []string) (blocked []string)

	// ReleaseClaims drops in-flight claims taken by ClaimTenants. Safe to
	// call when no claim is held (no-op). Call it when PR/MR creation fails
	// so a retry isn't blocked by a stuck claim.
	ReleaseClaims(tenantIDs []string)

	// RegisterPR adds a newly created PR/MR to the tracker immediately. With
	// Number 0 it is unconfirmed: the forge may or may not have opened it, and
	// until the next successful sync says which, its tenants stay blocked.
	RegisterPR(pr PRInfo)

	// LastSyncTime returns when the tracker last synced with the platform.
	LastSyncTime() time.Time

	// RefreshNow forces a synchronous out-of-cadence refresh of the pending PR/MR
	// cache, bounded by ctx (#644). On the 409/pending_pr_exists path the handler
	// uses this to close the polling-staleness window: after a merge, the cache
	// shows the PR as still open for up to ~30 s and would return a spurious 409
	// until the next periodic sync. The ctx bound is what stops a degraded forge
	// from extending the 409's response latency — if ctx expires, the underlying
	// refresh may continue in the background but RefreshNow returns immediately
	// and the handler falls through to the stale 409 (safe fallback).
	RefreshNow(ctx context.Context)
}
