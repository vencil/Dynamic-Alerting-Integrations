package handler

// PR-mode write flow helper shared between PutTenant (single tenant
// per PR) and BatchTenants (multiple tenants per PR).
//
// Before the write: claimForPR reserves every tenant the PR will cover, so a
// tenant never has two open PRs. After it: build PR title/body →
// d.PRClient.CreatePR(...) → register it in d.PRTracker. A single-tenant PR
// is one entry with TenantID set; a batch PR is ONE entry with TenantID empty
// and Tenants listing every tenant it covers, so the read side can require
// all of them (#3123). Either way the entry is a copy of the upstream `*pr`, so
// CreatedAt / Title / HeadRef match the forge's.
//
// What's NOT in here:
//   - PutPR / WritePRBatch (different gitops methods)
//   - PR title / body construction (caller-specific phrasing)
//   - HTTP response shape (PutTenantResponse vs BatchResponse)

import (
	"context"
	"fmt"
	"log/slog"
	"slices"
	"time"

	"github.com/vencil/tenant-api/internal/platform"
	"github.com/vencil/tenant-api/internal/rbac"
)

// claimForPR atomically claims every tenant one PR/MR will cover, all or none
// (Tracker.ClaimTenants), and returns the tenants that have a pending PR or
// are being written by another request; nothing is claimed unless there are
// none. The claim (not the async poll cache) is what makes two concurrent
// writes of one tenant safe. On success the caller must defer
// d.PRTracker.ReleaseClaims for the same ids.
//
// #644: a claim that fails BECAUSE the cache says a PR is open (HasPendingPR —
// vs the in-flight-claim case, where it is false) may be refused by a cache up
// to ~30 s stale after a merge. Force a single bounded refresh and retry the
// claim ONCE. The 2 s ctx stops a degraded forge from extending the refusal's
// latency (a slower refresh continues in background and populates the cache
// for the next request).
func claimForPR(d *Deps, tenantIDs []string) (blocked []string) {
	blocked = d.PRTracker.ClaimTenants(tenantIDs)
	if !slices.ContainsFunc(blocked, d.PRTracker.HasPendingPR) {
		return blocked
	}
	// Detached from the request's context on purpose (#644): if the client
	// cancelled (browser close / TCP RST) that context is already Done by the
	// time we get here → RefreshNow would skip Sync → we'd return the stale
	// refusal the fix is meant to kill.
	refreshCtx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	d.PRTracker.RefreshNow(refreshCtx)
	return d.PRTracker.ClaimTenants(tenantIDs)
}

// pendingPRFor is the PR/MR that blocks a write to tenantID, as p may see it:
// the zero PRInfo while the PR is still being created or unconfirmed
// (Tracker.RegisterPR), and also when p could not see it on GET /prs (#3123) —
// a batch PR/MR covering tenantID also covers others, and to a caller who
// cannot read all of them it is not named.
func pendingPRFor(d *Deps, p *rbac.VerifiedPrincipal, tenantID string) platform.PRInfo {
	pr, ok := d.PRTracker.PendingPRForTenant(tenantID)
	if !ok || !prVisibleTo(d, p, pr) {
		return platform.PRInfo{}
	}
	return pr
}

// msgPendingPR is the text of a write refused because tenantID already has a
// pending PR/MR: a PUT's 409 and a batch op's result.
func msgPendingPR(tenantID string) string {
	return fmt.Sprintf("A pending PR/MR for %s already exists or is being created. Merge or close it first.", tenantID)
}

// createPRAndRegister calls d.PRClient.CreatePR with the supplied
// title / body / branch / labels, then registers the tracker entry: one
// entry per tenantID for a single-tenant branch, one entry carrying all
// tenantIDs for a batch branch (platform.IsBatchBranch).
//
// Returns the *platform.PRInfo (caller wraps into the HTTP response
// shape; this helper deliberately stays HTTP-agnostic so unit tests
// can drive it without httptest).
//
// Caller MUST have already pushed the branch via d.Writer.PutPR or
// d.Writer.WritePRBatch — this helper only handles the PR creation +
// tracker registration step.
//
// When the forge refused to open the PR/MR (platform.CreateRefused), the
// pushed branch is deleted from origin again, in the background: the answer
// does not wait for it. When it is not known whether one was opened, the
// branch stays — deleting it would close a PR/MR that exists, or on GitLab
// leave one that cannot be merged — and the PR/MR is registered as
// unconfirmed, so a retry is let through only once a sync shows there is none.
//
// All tenantIDs MUST be non-empty. Empty input is a caller bug
// (would register a no-tenant PR that PendingPRForTenant cannot
// resolve, leaving the PR un-trackable).
func createPRAndRegister(ctx context.Context, d *Deps,
	title, body, branchName string,
	labels []string,
	tenantIDs []string,
) (*platform.PRInfo, error) {
	pr, err := d.PRClient.CreatePR(title, body, branchName, labels)
	if err != nil {
		if platform.CreateRefused(err) {
			go deleteUnusedBranch(context.WithoutCancel(ctx), d, branchName)
			return nil, err
		}
		slog.Warn("PR-mode write: not known whether the forge opened the PR/MR — its branch stays on origin",
			"branch", branchName, "error", err)
		registerPR(d, platform.PRInfo{HeadRef: branchName}, branchName, tenantIDs)
		return nil, err
	}
	registerPR(d, *pr, branchName, tenantIDs)
	return pr, nil
}

// deleteUnusedBranch deletes a pushed branch the forge opened no PR/MR for.
// A failure is only logged: the branch then stays on origin.
func deleteUnusedBranch(ctx context.Context, d *Deps, branch string) {
	err := d.Writer.DeletePRBranch(ctx, branch)
	if err != nil {
		slog.Warn("PR-mode write: the forge opened no PR/MR and its branch could not be deleted — it stays on origin",
			"branch", branch, "error", err)
	}
	if d.hooks.afterBranchDelete != nil {
		d.hooks.afterBranchDelete(err)
	}
}

// registerPR registers pr as the PR/MR covering tenantIDs. #3123: a batch
// PR/MR is one tracker entry carrying every tenant it covers, so the read side
// can require ALL of them; registering it once per tenant listed it to anyone
// who could read any one tenant.
func registerPR(d *Deps, pr platform.PRInfo, branchName string, tenantIDs []string) {
	if platform.IsBatchBranch(branchName) {
		pr.TenantID = ""
		pr.Tenants = append([]string(nil), tenantIDs...)
		d.PRTracker.RegisterPR(pr)
		return
	}
	for _, tid := range tenantIDs {
		pr.TenantID = tid
		d.PRTracker.RegisterPR(pr)
	}
}
