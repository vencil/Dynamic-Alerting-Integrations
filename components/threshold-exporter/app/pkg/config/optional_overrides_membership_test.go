package config

// Membership pins for the third slot (`optional_overrides`). ValidateTenantKeys consults the
// field, so a key the platform declares without a value is something a tenant
// can set.
//
// The membership universe is TWO sets, and the interesting content of this
// file is where they are deliberately NOT unioned:
//
//	flat        accepted   — the point of the field, and
//	                         resolveDeclaredRows EMITS it (State 1 only: a
//	                         row exists iff the tenant supplied a value)
//	dimensional accepted   — resolveDimensionalRows does not need defaults[base],
//	                         so the row emits once root `dimensions:` declares
//	                         its labels
//	_critical   REFUSED    — resolveCriticalRows keys off defaults[base] and
//	                         drops the row otherwise; accepting would mean
//	                         "write succeeds, nothing emits, log-only signal".
//	                         resolveDeclaredRows skips this shape too, so the
//	                         emission loop cannot route around the refusal
//	expires:    REFUSED    — for a DECLARED-ONLY key: nothing to fail-safe back
//	                         to, so on lapse the threshold would have no value
//	                         at all. ⚠️ Not unconditional: membership is
//	                         defaults-first, so a key in BOTH sets keeps its
//	                         time-box and still fires its expiry event —
//	                         TestDeclaredKey_AlsoValuedKeepsExpiryWorkingAndEmitting
//	                         pins exactly that; this row is not a blanket
//	                         refusal
//
// So the rule this file pins is: never accept what the resolver will silently
// drop. A change that widens membership "for consistency" has to delete a test
// that says why not.

import (
	"strings"
	"testing"
)

// declaredCfg builds a config whose platform surface is exactly one valued key
// and one declared-without-value key, with a single tenant's overrides.
func declaredCfg(declared []string, overrides map[string]ScheduledValue) *ThresholdConfig {
	return &ThresholdConfig{
		Defaults:          map[string]float64{"mysql_connections": 80},
		OptionalOverrides: declared,
		Tenants:           map[string]map[string]ScheduledValue{"t-1": overrides},
	}
}

func TestDeclaredKey_FlatOverrideIsAccepted(t *testing.T) {
	t.Parallel()
	cfg := declaredCfg(
		[]string{"oracle_wait_time_rate"},
		map[string]ScheduledValue{"oracle_wait_time_rate": {Default: "5"}},
	)

	kv := cfg.ValidateTenantKeys()

	if len(kv.Errors) != 0 {
		t.Fatalf("a declared key must be settable, got errors: %v", kv.Errors)
	}
	if len(kv.Notices) != 0 {
		t.Fatalf("no deprecation involved, want 0 notices, got: %v", kv.Notices)
	}
}

// resolveDimensionalRows does not need defaults[base], so a dimensional
// override on a declared base resolves and emits once root `dimensions:`
// declares its labels.
// Accepting it promises nothing the resolver won't deliver.
func TestDeclaredKey_DimensionalOverrideIsAccepted(t *testing.T) {
	t.Parallel()
	cfg := declaredCfg(
		[]string{"oracle_wait_time_rate"},
		map[string]ScheduledValue{`oracle_wait_time_rate{db="ORCL"}`: {Default: "5"}},
	)

	kv := cfg.ValidateTenantKeys()

	if len(kv.Errors) != 0 {
		t.Fatalf("dimensional override on a declared base must be accepted: %v", kv.Errors)
	}
}

// ⛔ An expiry must not silence an alert. `expires:` reverts an override TO the platform default; a
// declared key has none, so a lapse leaves NO value and the alert goes quiet.
// Declared keys are the fourth member of the "nothing to fall back to" family
// that resolveCriticalRows and resolveDimensionalRows already refuse.
func TestDeclaredKey_ExpiresIsExplicitlyRefused(t *testing.T) {
	t.Parallel()
	cfg := declaredCfg(
		[]string{"oracle_wait_time_rate"},
		map[string]ScheduledValue{
			"oracle_wait_time_rate": {
				Default: "5",
				Expiry:  &ExpiryMeta{Expires: "2027-01-01T00:00:00Z", Reason: "tuning"},
			},
		},
	)

	kv := cfg.ValidateTenantKeys()

	if len(kv.Errors) != 1 {
		t.Fatalf("expected exactly 1 error, got %d: %v", len(kv.Errors), kv.Errors)
	}
	e := kv.Errors[0]
	for _, want := range []string{"oracle_wait_time_rate", "expires", "optional_overrides", "no default to revert to"} {
		if !strings.Contains(e, want) {
			t.Errorf("error should mention %q, got %q", want, e)
		}
	}
	// A well-formed RFC3339 instant must not be what saves it — the refusal is
	// about the key's tier, not the timestamp's syntax.
	if strings.Contains(e, "RFC3339") {
		t.Errorf("refusal must not read as a format complaint, got %q", e)
	}
}

// ⭐ Cross-function contract. The `expires:` scope predicate exists TWICE:
// ValidateTenantKeys (author-facing refusal) and ResolveThresholdExpiriesAt
// (which emits da_config_event{event="threshold_expired"}). They are two
// hand-copies of one rule and must agree — if membership ever widens in the
// validator alone, a declared key would become writable with an expiry that
// silently never fires an event. This pins them together.
func TestDeclaredKey_ExpiryRefusalAndEventSuppressionAgree(t *testing.T) {
	t.Parallel()
	cfg := declaredCfg(
		[]string{"oracle_wait_time_rate"},
		map[string]ScheduledValue{
			"oracle_wait_time_rate": {
				Default: "5",
				Expiry:  &ExpiryMeta{Expires: "2020-01-01T00:00:00Z"}, // already lapsed
			},
		},
	)

	if len(cfg.ValidateTenantKeys().Errors) == 0 {
		t.Fatal("validator must refuse expires on a declared key")
	}
	if got := cfg.ResolveThresholdExpiriesAt(fixedNow); len(got) != 0 {
		t.Fatalf("no expiry event may be emitted for a key the validator refuses, got %+v", got)
	}
}

// The other direction of the same contract, and the case that first broke it.
// Nothing forbids a key from being in BOTH sets — mergePartialInto only unions
// the list, and no schema or loader cross-checks it against defaults. A key
// that HAS a platform value has something to revert to no matter what else
// names it, so `expires:` must keep working and its event must keep firing.
//
// Checking the declared set first refused this override while telling the
// author "there is no default to revert to" about a key whose default is right
// there — and refused it while ResolveThresholdExpiriesAt (which gates on
// canonDefaults alone) still emitted the event. The refusal and the event have
// to move together in BOTH directions or the pair above is only half pinned.
func TestDeclaredKey_AlsoValuedKeepsExpiryWorkingAndEmitting(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults:          map[string]float64{"mysql_connections": 80},
		OptionalOverrides: []string{"mysql_connections"}, // in BOTH sets
		Tenants: map[string]map[string]ScheduledValue{"t-1": {
			"mysql_connections": {
				Default: "200",
				Expiry:  &ExpiryMeta{Expires: "2020-01-01T00:00:00Z", Reason: "migration"},
			},
		}},
	}

	if errs := cfg.ValidateTenantKeys().Errors; len(errs) != 0 {
		t.Fatalf("a key that also has a platform value must keep its time-box: %v", errs)
	}
	if got := cfg.ResolveThresholdExpiriesAt(fixedNow); len(got) != 1 {
		t.Fatalf("the expiry event must still fire for a valued key, got %+v", got)
	}
}
