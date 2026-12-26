package account

// Startup integrity guard + the fleet size the empty-fleet checks read (#609 / ADR-405).
//
// Threat: the registry file is truncated to 0 bytes (a botched mount, an
// interrupted write, a disk-full). Parse() treats blank input as a brand-new
// Day-0 file and primes a FRESH registry at the reserved floor (newRegistry,
// next_account_id=1000) — correct for a genuine Day-0, but catastrophic for a
// CORRUPTED one: the first logs-token issuance after the truncation re-hands id
// 1000 to whatever tenant asks first, silently re-issuing ids the (now-erased)
// ledger had already given other tenants → cross-tenant log leak. The runtime
// allocator's fail-closed checks cannot catch this, because a blank file is
// indistinguishable from Day-0 at the allocator level.
//
// The distinguisher is the FLEET: a blank/missing registry is legitimate ONLY
// when no tenant exists yet. If conf.d already holds ≥1 tenant, a blank registry
// is corruption — those tenants were onboarded against a ledger that is now
// gone. So tenant-api refuses to start (fail-loud) in that state rather than
// boot into silent re-issuance. The account package KEEPS its blank→newRegistry
// behaviour (genuine Day-0 must just work); this guard runs once at startup and
// uses fleet-nonemptiness to tell Day-0 from corruption.

import (
	"context"
	"fmt"
	"sort"
	"strings"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/statestore"
)

// FleetSizeOf is the FleetSize every empty-fleet check reads (#4609): the
// tenants conf.d declares (confd.TenantsFunc, the exporter's own set) plus
// one for every file the walk could not read for declarations and one for
// every tenant file that declares none (TenantSet.Empty).
//
// ⛔ AN UNREAD OR EMPTY FILE COUNTS. The checks behind it (the startup guard, the
// allocator's reset check, the legacy registry import) refuse to treat a
// blank AccountID ledger as Day 0 while tenants exist; a tenant whose file
// broke was onboarded against that ledger all the same, and reading it as
// absent would let a lost ledger re-issue its id (#1680: err toward "still
// live"). An empty tenant file counts for the threat these checks name: a
// botched mount that truncates the ledger can truncate the tenant files
// with it, and before #4609 every such file still counted. The count is therefore an upper bound, fit for "is it zero" and
// for nothing that needs the exact number.
func FleetSizeOf(tenants confd.TenantsFunc) FleetSize {
	return func() (int, error) {
		set, err := tenants()
		if err != nil {
			return 0, err
		}
		return len(set.IDs) + len(set.Unread) + len(set.Empty), nil
	}
}

// VerifyRegistryNotResetWithFleet is the startup self-check for the
// blank-registry-but-fleet-nonempty corruption (Gemini #2). It returns a
// non-nil error — for the caller to treat as FATAL — when the AccountID
// registry record in the state store is blank/missing BUT conf.d already
// holds ≥1 tenant. fleet is FleetSizeOf the exporter's tenant set (#4609): a
// file the walk could not read counts as a tenant.
//
// Decision table:
//   - registry present and non-blank        → OK (nil). Parse's own
//     fail-closed checks guard its content at issuance time.
//   - registry blank/missing, fleet EMPTY   → OK (nil). Genuine Day-0.
//   - registry blank/missing, fleet NON-EMPTY → ERROR: the ledger those
//     tenants were allocated against is gone; booting would re-issue ids.
//
// An unreadable conf.d or state store is an error too (a misconfigured mount
// or RBAC must not boot silently). Run it after statemigrate.Import, so a
// registry still in its old conf.d home has been carried over first.
func VerifyRegistryNotResetWithFleet(ctx context.Context, fleet FleetSize, s statestore.Store) error {
	// The registry first: a present one ends the check, so a normal boot
	// never walks conf.d (#4609 — the walk decodes every tenant file, under
	// the Writer's bound, and a slow mount must not crash-loop a server whose
	// ledger is intact).
	data, ok, err := s.Get(ctx, RegistryFileName)
	if err != nil {
		return fmt.Errorf("account: cannot read %s from %s for registry integrity check: %w", RegistryFileName, s.Describe(), err)
	}
	if ok && !isBlank(data) {
		return nil
	}
	n, err := fleet()
	if err != nil {
		return fmt.Errorf("account: cannot enumerate conf.d's tenants for registry integrity check: %w", err)
	}
	switch {
	case n == 0:
		return nil
	case !ok:
		return registryResetError(s.Describe(), n, "is missing")
	default:
		return registryResetError(s.Describe(), n, "is blank (0 bytes / whitespace only)")
	}
}

// registryResetError formats the fail-loud message for a blank/missing registry
// alongside a non-empty fleet, naming the remediation.
func registryResetError(store string, tenantCount int, state string) error {
	return fmt.Errorf(
		"account: refusing to start — %s in %s %s, but conf.d already holds %d tenant(s) "+
			"(a tenant file that cannot be read, or that declares no tenant, counts as one); "+
			"booting would silently re-issue account_ids from %d (cross-tenant log leak). "+
			"If federation was enabled here before, restore %s from a backup with `tenant-api state restore`. "+
			"If this platform is enabling federation for the first time, create it with `tenant-api state init-registry`. "+
			"(The pod cannot start, so run either in a copy of the pod: see the tenant-api README, state store backup and restore.) "+
			"Only if this is a genuine fresh install with no prior allocations and the tenant files are stale, remove those files instead",
		RegistryFileName, store, state, tenantCount, FirstTenantAccountID, RegistryFileName,
	)
}

// VerifyLiveTokensAgainstRegistry is the startup check that a live logs
// token agrees with the registry (#2884). Every logs token still valid
// carries the account_id it was issued for; the registry must hold that same
// id for that tenant, below next_account_id. A token the registry does not
// account for means the registry went back in time — typically an older
// backup put back with `kubectl apply` — and the next allocation would
// re-issue an id a tenant's live token already uses (ADR-405 cross-tenant
// log leak). tenant-api refuses to start until the registry is restored
// through `tenant-api state restore`, which merges these tokens back in.
//
// Token records are kept only until the token expires, so an id whose
// tokens have all expired is outside this check.
func VerifyLiveTokensAgainstRegistry(ctx context.Context, s statestore.Store, tokens []TokenAllocation) error {
	if len(tokens) == 0 {
		return nil
	}
	data, _, err := s.Get(ctx, RegistryFileName)
	if err != nil {
		return fmt.Errorf("account: cannot read %s from %s for the live-token check: %w", RegistryFileName, s.Describe(), err)
	}
	reg, err := Parse(data)
	if err != nil {
		return fmt.Errorf("account: %s in %s: %w", RegistryFileName, s.Describe(), err)
	}
	var problems []string
	for _, tk := range tokens {
		got, ok := reg.Lookup(tk.TenantID)
		switch {
		case tk.AccountID >= reg.NextAccountID:
			problems = append(problems, fmt.Sprintf("token %s of tenant %q carries account_id %d, at/above next_account_id %d",
				tk.TokenID, tk.TenantID, tk.AccountID, reg.NextAccountID))
		case !ok:
			problems = append(problems, fmt.Sprintf("token %s of tenant %q carries account_id %d, but the registry has no allocation for the tenant",
				tk.TokenID, tk.TenantID, tk.AccountID))
		case got != tk.AccountID:
			problems = append(problems, fmt.Sprintf("token %s of tenant %q carries account_id %d, but the registry allocates %d",
				tk.TokenID, tk.TenantID, tk.AccountID, got))
		}
	}
	if len(problems) == 0 {
		return nil
	}
	sort.Strings(problems)
	return fmt.Errorf("account: refusing to start — %s in %s disagrees with %d live logs token(s); "+
		"the next allocation could re-issue an id in use (cross-tenant log leak). "+
		"Restore the registry with `tenant-api state restore`, which merges these tokens' ids back in "+
		"(the pod cannot start, so run it in a copy of the pod: see the tenant-api README, state store backup and restore):\n  %s",
		RegistryFileName, s.Describe(), len(problems), strings.Join(problems, "\n  "))
}

// VerifyRegistryAgainstHighWater is the startup check against the AccountID
// high-water mark (#2928). A registry counter below the base of the last
// reservation means an older registry was put back; tenant-api refuses to start
// until `tenant-api state restore` merges it, which also lifts the counter
// above the mark. Otherwise a lagging mark — the first start after the mark
// was introduced, or its ConfigMap restored older — is raised to what the
// registry accounts for.
//
// ⚠️ The first start after upgrade therefore takes the registry as it is: a
// registry already rolled back at that moment becomes the baseline.
func VerifyRegistryAgainstHighWater(ctx context.Context, s statestore.Store, hw HighWater) error {
	data, _, err := s.Get(ctx, RegistryFileName)
	if err != nil {
		return fmt.Errorf("account: cannot read %s from %s for the high-water check: %w", RegistryFileName, s.Describe(), err)
	}
	reg, err := Parse(data)
	if err != nil {
		return fmt.Errorf("account: %s in %s: %w", RegistryFileName, s.Describe(), err)
	}
	mark, err := hw.Get(ctx)
	if err != nil {
		return fmt.Errorf("account: read the AccountID high-water mark: %w", err)
	}
	if judgeHighWater(reg.NextAccountID, mark) == hwBehind {
		return fmt.Errorf("account: refusing to start — %s in %s has next_account_id %d, but AccountIDs up to %d have been allocated "+
			"from next_account_id %d (high-water mark); an older registry was put back, and the next allocation could re-issue an id in use (cross-tenant log leak). "+
			"Restore the registry with `tenant-api state restore`, which lifts next_account_id above the mark "+
			"(the pod cannot start, so run it in a copy of the pod: see the tenant-api README, state store backup and restore)",
			RegistryFileName, s.Describe(), reg.NextAccountID, mark.Max, mark.Base)
	}
	return raiseHighWater(ctx, hw, reg.NextAccountID)
}
