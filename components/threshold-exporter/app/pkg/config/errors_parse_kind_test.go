package config

import (
	"errors"
	"fmt"
	"testing"
)

// ChainParseIndex and IsTenantParseError see the merge's decode failures
// through DecodeError and fmt wrapping, and the error text stays the one
// both types have always printed.
func TestParseErrorAccessors(t *testing.T) {
	t.Parallel()
	cause := errors.New("yaml: line 1: did not find expected key")
	chain := error(&chainParseError{index: 2, err: cause})
	tenant := error(&tenantParseError{err: cause})

	if got, want := chain.Error(), "parse defaults[2]: "+cause.Error(); got != want {
		t.Errorf("chain text = %q, want %q", got, want)
	}
	if got, want := tenant.Error(), "parse tenant: "+cause.Error(); got != want {
		t.Errorf("tenant text = %q, want %q", got, want)
	}
	for _, wrap := range []func(error) error{
		func(e error) error { return e },
		func(e error) error { return &DecodeError{Path: "a/_defaults.yaml", Err: e} },
		func(e error) error { return fmt.Errorf("merge: %w", e) },
	} {
		if i, ok := ChainParseIndex(wrap(chain)); !ok || i != 2 {
			t.Errorf("ChainParseIndex(%v) = %d, %v; want 2, true", wrap(chain), i, ok)
		}
		if IsTenantParseError(wrap(chain)) {
			t.Errorf("IsTenantParseError(%v) = true", wrap(chain))
		}
		if !IsTenantParseError(wrap(tenant)) {
			t.Errorf("IsTenantParseError(%v) = false", wrap(tenant))
		}
		if _, ok := ChainParseIndex(wrap(tenant)); ok {
			t.Errorf("ChainParseIndex(%v) ok", wrap(tenant))
		}
	}
	// A message that merely reads like one is neither.
	lookalike := errors.New("parse defaults[0]: parse tenant: x")
	if _, ok := ChainParseIndex(lookalike); ok || IsTenantParseError(lookalike) {
		t.Error("an untyped error with the same text was classified")
	}
}
