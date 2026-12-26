package generator

import (
	"errors"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/testutil"
)

// ADR-203 §10: explain asks about one tenant, writes nothing, and a tree the
// generator cannot read is an answer (nil), not an error.
func TestExplainRouting(t *testing.T) {
	t.Parallel()
	answers := map[string]any{
		"t-a": map[string]any{
			"final":     map[string]any{"group_wait": "30s"},
			"inherited": map[string]any{},
			"profiles":  []map[string]any{{"name": "p", "inherited": map[string]any{"group_wait": "1m"}}},
		},
		"t-unread": nil,
	}
	fake := testutil.StartFakeGenerator(t)
	fake.SetValidate(func(_ int, req testutil.FakeValidateRequest) (int, any) {
		return 200, map[string]any{"result": ResultExplained, "base_commit": req.BaseCommit, "explained": answers[req.Explain]}
	})
	g := fastGate(t, fake, "")
	got, err := g.ExplainRouting(ctxFor(t, 20*time.Second), testBase, "t-a")
	if err != nil || got == nil || got.Final["group_wait"] != "30s" || len(got.Profiles) != 1 || got.Profiles[0].Inherited["group_wait"] != "1m" {
		t.Fatalf("explained = %+v, %v", got, err)
	}
	got, err = g.ExplainRouting(ctxFor(t, 20*time.Second), testBase, "t-unread")
	if err != nil || got != nil {
		t.Fatalf("unread tree = %+v, %v; want nil, nil", got, err)
	}
	for _, r := range fake.Requests() {
		if r.Explain == "" || r.Render || len(r.Writes) != 0 || r.BaseCommit != testBase {
			t.Errorf("request = %+v", r)
		}
	}
}

// A 400 from an image that does not list the capability is the container
// being too old (503 generator_too_old), as for `render`.
func TestExplainRouting_A400FromAnImageWithoutExplainIsTooOld(t *testing.T) {
	t.Parallel()
	for name, tc := range map[string]struct {
		caps       []string
		wantTooOld bool
	}{
		"without explain": {[]string{CapabilityRender}, true},
		"with explain":    {[]string{CapabilityRender, CapabilityExplain}, false},
	} {
		fake := testutil.StartFakeGenerator(t)
		fake.SetValidate(func(int, testutil.FakeValidateRequest) (int, any) {
			return 400, map[string]any{"error": "invalid_request", "reason": "invalid_request"}
		})
		caps := tc.caps
		fake.SetStatus(func() (int, any) {
			return 200, map[string]any{"tool_fault": nil, "ready": true, "capabilities": caps,
				"policy": map[string]any{"configured": false, "available": true}}
		})
		_, err := fastGate(t, fake, "").ExplainRouting(ctxFor(t, 20*time.Second), testBase, "t-a")
		var un *UnavailableError
		if tooOld := errors.As(err, &un) && un.Reason == ReasonGeneratorTooOld; tooOld != tc.wantTooOld || err == nil {
			t.Errorf("%s: err = %v, want too old %v", name, err, tc.wantTooOld)
		}
	}
}
