package confd

import (
	"fmt"
	"path/filepath"
	"strings"

	"github.com/vencil/tenant-api/internal/platform"
	"github.com/vencil/threshold-exporter/pkg/tenantid"
)

// The two validators below live here, not in the HTTP handler layer, because
// the HTTP handlers are not their only caller: groups.ParseConfig judges every
// stored group member with ValidateTenantID — the rule a read holds a tenant
// id to, the same one DELETE /groups/{id}/members/{tenant} takes its member
// by — and groups cannot import the handler layer (it is the other way
// round). A NEW member is held to ValidateWritableTenantID (PUT /groups, the
// member PUT). One copy of each rule, every caller.

// ValidateTenantID checks that a tenant ID is safe for use as a filename.
// Rejects path traversal sequences, slashes, and non-base names.
func ValidateTenantID(id string) error {
	if id == "" {
		return fmt.Errorf("tenant ID must not be empty")
	}
	if strings.ContainsAny(id, "/\\") {
		return fmt.Errorf("tenant ID must not contain path separators")
	}
	if strings.Contains(id, "..") {
		return fmt.Errorf("tenant ID must not contain '..'")
	}
	// After cleaning, must equal the original (catches hidden traversal)
	if filepath.Base(id) != id {
		return fmt.Errorf("tenant ID must be a simple filename")
	}
	// The id must name a file the conf.d scanners would pick up as a tenant.
	// Gating on the SAME predicate the scanners skip on keeps the
	// write-accepted namespace structurally equal to the scanned one: a
	// reserved control file (_defaults.yaml, _rbac.yaml, _domain_policy.yaml,
	// ...) can never be addressed as a tenant — a writable "_" id would let a
	// caller overwrite platform config (e.g. blank out the domain policy gate)
	// — and any future scanner skip rule propagates here for free.
	if !IsTenantConfigFile(id + ".yaml") {
		return fmt.Errorf("tenant ID must not name a reserved control file")
	}
	// These checks must keep agreeing with IsAddressableTenantID, the
	// predicate the write plane gates on; that is asserted by
	// TestValidateTenantIDAgreesWithTheSharedPredicate, not by a branch here.
	return nil
}

// ValidateWritableTenantID is ValidateTenantID for a request that writes the
// tenant (PUT, its dry-run, custom-alerts PUT, batch ops, the federation
// subset PUT, a group member), plus one more refusal (#2341 R8, ADR-035): an
// id the tenant-id rule refuses — tenantid.Valid, the predicate da-guard
// reports as invalid_tenant_id; the route generator refuses a tree that
// declares one. It is the early 400; the writer enforces the same rule again
// (gitops.ErrInvalidTenantID). Reads keep ValidateTenantID alone, so an
// existing tenant with such an id can still be looked at.
func ValidateWritableTenantID(id string) error {
	if err := ValidateTenantID(id); err != nil {
		return err
	}
	if !tenantid.Valid(id) {
		return fmt.Errorf("tenant ID %q is not valid: %s", id, tenantid.Description)
	}
	// #3123: "batch" is the second segment of every batch PR branch
	// (tenant-api/batch/<ts>); a tenant of that name would cut the same branch
	// names, and its PRs could not be told from a batch. Reads keep accepting
	// it, so an existing tenant of that name can still be looked at.
	if platform.ReservedTenantID(id) {
		return fmt.Errorf("tenant ID %q is reserved: tenant-api names its batch PR branches %s<timestamp>", id, platform.BatchBranchPrefix)
	}
	return nil
}
