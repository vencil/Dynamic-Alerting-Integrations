package account

// Creating the AccountID registry on a platform that already has tenants
// (#5236).
//
// The startup guard (VerifyRegistryNotResetWithFleet) refuses a blank registry
// while tenants exist, because it cannot tell a lost ledger from a platform
// turning federation on for the first time. `tenant-api state init-registry`
// is the operator saying it is the latter. It is refused wherever something
// still shows that ids were allocated before; the guard itself stays as it is.

import (
	"context"
	"fmt"
	"sort"
	"strings"

	"github.com/vencil/tenant-api/internal/statestore"
)

// InitEvidence is what outside the registry record can show that AccountIDs
// were allocated before.
type InitEvidence struct {
	// Mark is the AccountID high-water mark (#2928).
	Mark Mark
	// Tokens are the ids live logs tokens carry.
	Tokens []TokenAllocation
}

// initialRegistry returns an empty registry whose counter starts margin above
// FirstTenantAccountID, or refuses because ids were allocated before: the
// current record is not blank (whether or not it parses), a high-water mark is
// recorded, or a live logs token carries an id.
//
// ⛔ The counter never starts at FirstTenantAccountID. Passing these checks
// does not prove nothing was ever allocated: the registry and the token store
// may have been lost together and expired token records are pruned, while the
// log store still holds the old ids' logs. The margin skips them, as it does
// in MergeForRestore.
func initialRegistry(current []byte, ev InitEvidence, margin uint32) (*Registry, error) {
	if !isBlank(current) {
		return nil, fmt.Errorf("account: %s already exists; nothing to create (to merge a backup into it, use `tenant-api state restore`)", RegistryFileName)
	}
	if ev.Mark != (Mark{}) {
		return nil, fmt.Errorf("account: AccountIDs up to %d have been allocated here (high-water mark), so %s was lost, not never created; "+
			"use `tenant-api state restore --from <backup>`, or `tenant-api state restore --no-backup` when there is no backup", ev.Mark.Max, RegistryFileName)
	}
	if len(ev.Tokens) > 0 {
		held := make([]string, len(ev.Tokens))
		for i, tk := range ev.Tokens {
			held[i] = fmt.Sprintf("token %s of tenant %q carries account_id %d", tk.TokenID, tk.TenantID, tk.AccountID)
		}
		sort.Strings(held)
		return nil, fmt.Errorf("account: %d live logs token(s) carry an AccountID, so %s was lost, not never created; "+
			"use `tenant-api state restore --from <backup>`, or `tenant-api state restore --no-backup` when there is no backup:\n  %s",
			len(held), RegistryFileName, strings.Join(held, "\n  "))
	}
	next := uint64(FirstTenantAccountID) + uint64(margin)
	if next >= uint64(^uint32(0)) {
		return nil, fmt.Errorf("account: a margin of %d exhausts the id space", margin)
	}
	reg := newRegistry()
	reg.NextAccountID = uint32(next)
	return reg, nil
}

// InitRegistry writes initialRegistry's registry into s and returns its
// next_account_id. A dry run judges the same and writes nothing. The record is
// judged again inside the write, so a registry that appears in between is
// never overwritten.
func InitRegistry(ctx context.Context, s statestore.Store, ev InitEvidence, margin uint32, dryRun bool, author string) (uint32, error) {
	if dryRun {
		cur, _, err := s.Get(ctx, RegistryFileName)
		if err != nil {
			return 0, err
		}
		reg, err := initialRegistry(cur, ev, margin)
		if err != nil {
			return 0, err
		}
		return reg.NextAccountID, nil
	}
	var next uint32
	_, err := s.Mutate(ctx, RegistryFileName,
		statestore.Meta{Entity: commitEntity, Author: author, Notes: []string{"state init-registry"}},
		func(cur []byte) ([]byte, error) {
			reg, err := initialRegistry(cur, ev, margin)
			if err != nil {
				return nil, err
			}
			next = reg.NextAccountID
			return reg.Marshal()
		})
	return next, err
}
