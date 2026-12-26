package account

import (
	"context"
	"testing"

	"github.com/vencil/tenant-api/internal/statestore"
)

// racingStore is a store whose record appears between the caller's own read
// and the write: only a judgement made inside Mutate sees it.
type racingStore struct {
	statestore.Store
	appears []byte
}

func (s racingStore) Get(context.Context, string) ([]byte, bool, error) { return nil, false, nil }

func (s racingStore) Mutate(_ context.Context, _ string, _ statestore.Meta, t statestore.Transform) (bool, error) {
	next, err := t(s.appears)
	return err == nil && next != nil, err
}

func TestInitRegistry_NeverOverwritesARegistryThatAppears(t *testing.T) {
	s := racingStore{appears: mustMarshal(t, reg(1001, map[string]uint32{"t-a": 1000}))}
	if next, err := InitRegistry(context.Background(), s, InitEvidence{}, minRestoreMargin, false, "op"); err == nil {
		t.Fatalf("overwrote a registry that appeared before the write (next_account_id %d)", next)
	}
}

func TestInitialRegistry_MarkAndCounter(t *testing.T) {
	// A mark with only its base set is still a mark.
	if _, err := initialRegistry(nil, InitEvidence{Mark: Mark{Base: 1000}}, minRestoreMargin); err == nil {
		t.Error("a recorded base was taken as no mark")
	}
	r, err := initialRegistry(nil, InitEvidence{}, DefaultRestoreMargin(6000))
	if err != nil || r.NextAccountID != 13000 {
		t.Errorf("fleet of 6000: %+v, %v; want next_account_id 13000", r, err)
	}
	if _, err := initialRegistry(nil, InitEvidence{}, ^uint32(0)-1); err == nil {
		t.Error("a margin past the id space was accepted")
	}
}
