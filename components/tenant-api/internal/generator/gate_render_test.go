package generator

// #4570: every write asks the service for the split of the judged tree
// (`render`), the second attempt included; a preview never does; a pass's
// `rendered` reaches the Writer as gitops.RenderedSplit; and a service
// without the capability is not ready for verdicts.

import (
	"context"
	"errors"
	"reflect"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/gitops"
	"github.com/vencil/tenant-api/internal/testutil"
)

func TestValidateWrites_EveryWriteRequestAsksForTheSplit(t *testing.T) {
	t.Parallel()
	split := map[string][]byte{"kustomize/base/rendered/configmaps.yaml": []byte("a: 1\n"),
		"kustomize/base/rendered/values.yaml": []byte("b: 2\n")}
	fake := testutil.StartFakeGenerator(t)
	fake.SetValidate(func(n int, req testutil.FakeValidateRequest) (int, any) {
		v := testutil.PassVerdict(req, nil)
		if n == 1 { // a mismatch: the gate asks again
			v["validated"].(map[string]any)["base_commit"] = "ff"
		}
		v["rendered"] = testutil.FakeRendered("da-render.yaml", "kustomize/base/rendered", split)
		return 200, v
	})
	j, err := fastGate(t, fake, "").ValidateWrites(ctxFor(t, 20*time.Second), testBase, testFiles())
	if err != nil {
		t.Fatalf("pass: %v", err)
	}
	reqs := fake.Requests()
	if len(reqs) != 2 {
		t.Fatalf("requests = %d, want 2", len(reqs))
	}
	for i, r := range reqs {
		if !r.Render {
			t.Errorf("request %d did not ask for the split", i+1)
		}
	}
	want := &gitops.RenderedSplit{RenderConfig: "da-render.yaml", OutDir: "kustomize/base/rendered",
		Files: []gitops.RenderedFile{
			{Path: "kustomize/base/rendered/configmaps.yaml", Content: []byte("a: 1\n")},
			{Path: "kustomize/base/rendered/values.yaml", Content: []byte("b: 2\n")},
		}}
	if j == nil || !reflect.DeepEqual(j.Rendered, want) {
		t.Fatalf("rendered = %+v, want %+v", j, want)
	}
	if j.KeyVerdict == nil || j.KeyVerdict.Status != gitops.KeyVerdictComplete {
		t.Errorf("key verdict = %+v", j.KeyVerdict)
	}
}

func TestValidateWrites_NoSplitIsNil(t *testing.T) {
	t.Parallel()
	fake := testutil.StartFakeGenerator(t) // PassVerdict: "rendered": null
	j, err := fastGate(t, fake, "").ValidateWrites(ctxFor(t, 20*time.Second), testBase, testFiles())
	if err != nil || j == nil || j.Rendered != nil {
		t.Fatalf("judgement %+v, err %v: want a pass without a split", j, err)
	}
}

func TestValidateWrites_APreviewDoesNotAskForTheSplit(t *testing.T) {
	t.Parallel()
	fake := testutil.StartFakeGenerator(t)
	g := fastGate(t, fake, "")
	if _, err := g.ValidateWrites(gitops.WithPreview(ctxFor(t, 20*time.Second)), testBase, testFiles()); err != nil {
		t.Fatalf("preview: %v", err)
	}
	if reqs := fake.Requests(); len(reqs) != 1 || reqs[0].Render {
		t.Fatalf("a preview asked for the split: %+v", reqs)
	}
}

// A findings verdict judges the base again without the write: that request
// judges nothing to commit and asks for no split.
func TestValidateWrites_TheBaseJudgementDoesNotAskForTheSplit(t *testing.T) {
	t.Parallel()
	fake := testutil.StartFakeGenerator(t)
	fake.SetValidate(func(n int, req testutil.FakeValidateRequest) (int, any) {
		if n == 1 {
			return 200, testutil.FindingsVerdict(req, "/w", testutil.Finding("route", "db-a", "db-a.yaml", "x"))
		}
		return 200, testutil.PassVerdict(req, nil)
	})
	if _, err := fastGate(t, fake, "").ValidateWrites(ctxFor(t, 20*time.Second), testBase, testFiles()); err == nil {
		t.Fatal("findings passed")
	}
	reqs := fake.Requests()
	if len(reqs) != 2 || !reqs[0].Render || reqs[1].Render {
		t.Fatalf("requests = %+v: want the write's asking for the split, the base's not", reqs)
	}
}

func TestStatus_ReadyForVerdictsNeedsTheRenderCapability(t *testing.T) {
	t.Parallel()
	for name, tc := range map[string]struct {
		doc  map[string]any
		want bool
	}{
		"render":         {map[string]any{"tool_fault": nil, "ready": true, "capabilities": []string{"render"}}, true},
		"no render":      {map[string]any{"tool_fault": nil, "ready": true, "capabilities": []string{}}, false},
		"none":           {map[string]any{"tool_fault": nil, "ready": true}, false},
		"not ready":      {map[string]any{"tool_fault": nil, "ready": false, "capabilities": []string{"render"}}, false},
		"no key verdict": {map[string]any{"ready": true, "capabilities": []string{"render"}}, false},
	} {
		fake := testutil.StartFakeGenerator(t)
		doc := tc.doc
		doc["policy"] = map[string]any{"configured": false, "available": true}
		fake.SetStatus(func() (int, any) { return 200, doc })
		ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
		st, err := NewClient(fake.Socket).Status(ctx)
		cancel()
		if err != nil || st.ReadyForVerdicts() != tc.want {
			t.Errorf("%s: ready for verdicts %v, err %v; want %v", name, st != nil && st.ReadyForVerdicts(), err, tc.want)
		}
	}
}

// An image older than #4570 refuses `render` as malformed (400). That is the
// container being too old — 503 generator_too_old — not the write being
// invalid; a 400 from an image that does list the capability stays the
// write's own refusal.
func TestValidateWrites_A400FromAnImageWithoutRenderIsTooOld(t *testing.T) {
	t.Parallel()
	for name, tc := range map[string]struct {
		caps       []string
		wantTooOld bool
	}{
		"without render": {[]string{}, true},
		"with render":    {[]string{"render"}, false},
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
		_, err := fastGate(t, fake, "").ValidateWrites(ctxFor(t, 20*time.Second), testBase, testFiles())
		var un *UnavailableError
		var rej *RejectedError
		tooOld := errors.As(err, &un) && un.Reason == ReasonGeneratorTooOld
		invalid := errors.As(err, &rej) && rej.Reason == ReasonInvalidRequest
		switch {
		case tc.wantTooOld && !tooOld:
			t.Errorf("%s: err = %v, want 503 %s", name, err, ReasonGeneratorTooOld)
		case !tc.wantTooOld && !invalid:
			t.Errorf("%s: err = %v, want the 400's own %s", name, err, ReasonInvalidRequest)
		}
	}
}

// A split tenant-api cannot commit is the gate's GENERATOR_REJECTED
// render_config: not retryable, counted.
func TestRefuseRenderedSplit_IsRenderConfigCounted(t *testing.T) {
	t.Parallel()
	g := fastGate(t, testutil.StartFakeGenerator(t), "")
	err := g.RefuseRenderedSplit("out_dir is inside conf.d")
	var rej *RejectedError
	if !errors.As(err, &rej) || rej.Reason != ReasonRenderConfig {
		t.Fatalf("err = %v, want a %s rejection", err, ReasonRenderConfig)
	}
	if n := g.Rejections()[ReasonRenderConfig]; n != 1 {
		t.Errorf("rejections[%s] = %d, want 1", ReasonRenderConfig, n)
	}
}
