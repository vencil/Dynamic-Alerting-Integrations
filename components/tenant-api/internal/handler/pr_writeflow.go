package handler

// PR-mode write flow helper shared between PutTenant (single tenant
// per PR) and BatchTenants (multiple tenants per PR).
//
// The post-write glue: build PR title/body → d.PRClient.CreatePR(...) →
// register it in d.PRTracker. A single-tenant PR is one entry with
// TenantID set; a batch PR is ONE entry with TenantID empty and Tenants
// listing every tenant it covers, so the read side can require all of
// them (#3123). Either way the entry is a copy of the upstream `*pr`, so
// CreatedAt / Title / HeadRef match the forge's.
//
// What's NOT in here:
//   - PutPR / WritePRBatch (different gitops methods)
//   - HasPendingPR check (only single-tenant uses it)
//   - PR title / body construction (caller-specific phrasing)
//   - HTTP response shape (PutTenantResponse vs BatchResponse)

import (
	"github.com/vencil/tenant-api/internal/platform"
)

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
// All tenantIDs MUST be non-empty. Empty input is a caller bug
// (would register a no-tenant PR that PendingPRForTenant cannot
// resolve, leaving the PR un-trackable).
func createPRAndRegister(d *Deps,
	title, body, branchName string,
	labels []string,
	tenantIDs []string,
) (*platform.PRInfo, error) {
	pr, err := d.PRClient.CreatePR(title, body, branchName, labels)
	if err != nil {
		return nil, err
	}
	// #3123: a batch PR/MR is one tracker entry carrying every tenant it
	// covers, so the read side can require ALL of them; registering it once
	// per tenant listed it to anyone who could read any one tenant.
	if platform.IsBatchBranch(branchName) {
		entry := *pr
		entry.TenantID = ""
		entry.Tenants = append([]string(nil), tenantIDs...)
		d.PRTracker.RegisterPR(entry)
		return pr, nil
	}
	for _, tid := range tenantIDs {
		// Defensive copy: tracker stores by value, but make the
		// copy explicit so future readers don't wonder whether
		// concurrent register calls could alias the same struct.
		entry := *pr
		entry.TenantID = tid
		d.PRTracker.RegisterPR(entry)
	}
	return pr, nil
}
