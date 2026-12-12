package config

import (
	"math"
	"testing"

	"gopkg.in/yaml.v3"
)

// TestTheScalarFastPathMatchesTheRoundTrip pins the one property that makes
// the fast path in `scheduledValueFromRaw` safe.
//
// ⛔ WHY THIS EXISTS. The function's contract is "render the value exactly as
// a tenant file's own value would have been parsed", which it gets by handing
// the value to the same `ScheduledValue.UnmarshalYAML` the tenant path uses.
// A fast path is a SECOND implementation of that contract, and a second
// implementation that silently disagrees is how the overlay's first version
// went wrong. So the reference is computed here, in the test, and compared.
//
// ⛔ float64 IS ASSERTED TO STAY ON THE SLOW PATH. Measured: YAML renders 1e6
// as "1e+06" while `strconv.FormatFloat(…, 'f', -1, 64)` renders "1000000",
// and at MaxFloat64 the latter is a 300-digit string. Adding `case float64`
// to the fast path is exactly the mistake this half of the test catches.
func TestTheScalarFastPathMatchesTheRoundTrip(t *testing.T) {
	t.Parallel()

	// The reference: what the function did before the fast path existed.
	roundTrip := func(raw any) (string, bool) {
		encoded, err := yaml.Marshal(raw)
		if err != nil {
			return "", false
		}
		var sv ScheduledValue
		if err := yaml.Unmarshal(encoded, &sv); err != nil {
			return "", false
		}
		return sv.Default, true
	}

	// Every shape a defaults file can hold that the fast path claims.
	// The odd-looking strings are the ones YAML would otherwise reinterpret.
	for _, raw := range []any{
		"80", "80:critical", "disable", "yes", "no", "on", "off", "null", "~",
		"", " 80 ", "1e6", "0x10", "007", "true",
		int(60), int(0), int(-5), int(1000000),
		int64(60), int64(math.MaxInt64), int64(math.MinInt64),
	} {
		want, wantOK := roundTrip(raw)
		got, gotOK := scheduledValueFromRaw(raw)
		if !wantOK || !gotOK {
			t.Errorf("%#v: ok mismatch (round-trip=%v fast=%v)", raw, wantOK, gotOK)
			continue
		}
		if got.Default != want {
			t.Errorf("%#v: fast path gives %q, the round-trip gives %q — the two "+
				"implementations of one contract disagree", raw, got.Default, want)
		}
	}

	// And the type the fast path must NOT claim.
	for raw, want := range map[float64]string{
		1e6:  "1e+06",
		1e21: "1e+21",
		60.5: "60.5",
	} {
		got, ok := scheduledValueFromRaw(raw)
		if !ok {
			t.Fatalf("%v: rejected outright", raw)
		}
		if got.Default != want {
			t.Errorf("%v rendered as %q, want %q — float64 was added to the scalar "+
				"fast path, where strconv and YAML disagree", raw, got.Default, want)
		}
	}
}
