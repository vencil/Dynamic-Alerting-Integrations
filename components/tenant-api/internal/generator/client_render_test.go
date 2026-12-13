package generator

import (
	"context"
	"errors"
	"reflect"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/testutil"
)

// #4570: the validate request carries `render` only when asked, and a
// verdict's `rendered` decodes into Rendered (content from base64).
func TestValidate_RenderOption(t *testing.T) {
	t.Parallel()
	files := map[string][]byte{"k/r/values.yaml": []byte("v: 1\n"), "k/r/configmaps.yaml": []byte("kind: ConfigMap\n")}
	fake := testutil.StartFakeGenerator(t)
	fake.SetValidate(func(_ int, req testutil.FakeValidateRequest) (int, any) {
		v := testutil.PassVerdict(req, nil)
		if req.Render {
			v["rendered"] = testutil.FakeRendered("da-render.yaml", "k/r", files)
		}
		return 200, v
	})
	c := NewClient(fake.Socket)
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()

	plain, err := c.Validate(ctx, testBase, nil, 10*time.Second)
	if err != nil || plain.Rendered != nil {
		t.Fatalf("no render asked: %+v, %v", plain, err)
	}
	off, err := c.Validate(ctx, testBase, nil, 10*time.Second, ValidateOptions{})
	if err != nil || off.Rendered != nil {
		t.Fatalf("render false: %+v, %v", off, err)
	}
	on, err := c.Validate(ctx, testBase, nil, 10*time.Second, ValidateOptions{Render: true})
	if err != nil || on.Rendered == nil {
		t.Fatalf("render asked: %+v, %v", on, err)
	}
	reqs := fake.Requests()
	if len(reqs) != 3 || reqs[0].Render || reqs[1].Render || !reqs[2].Render {
		t.Fatalf("render sent: %+v", reqs)
	}
	got := map[string][]byte{}
	var order []string
	for _, f := range on.Rendered.Files {
		got[f.Path] = f.Content
		order = append(order, f.Path)
	}
	if !reflect.DeepEqual(got, files) || on.Rendered.RenderConfig != "da-render.yaml" || on.Rendered.OutDir != "k/r" {
		t.Fatalf("rendered = %+v", on.Rendered)
	}
	if !reflect.DeepEqual(order, []string{"k/r/configmaps.yaml", "k/r/values.yaml"}) {
		t.Fatalf("order = %v", order)
	}
	if _, err := c.Validate(ctx, testBase, nil, time.Second, ValidateOptions{}, ValidateOptions{}); err == nil {
		t.Fatal("two ValidateOptions accepted")
	}
}

// A rendered file whose sha256 is not its content's is no answer to rely on.
func TestValidate_RenderedDigestMismatchIsBadResponse(t *testing.T) {
	t.Parallel()
	fake := testutil.StartFakeGenerator(t)
	fake.SetValidate(func(_ int, req testutil.FakeValidateRequest) (int, any) {
		v := testutil.PassVerdict(req, nil)
		r := testutil.FakeRendered("da-render.yaml", "o", map[string][]byte{"o/a": []byte("x")})
		r["files"].([]map[string]any)[0]["sha256"] = "00"
		v["rendered"] = r
		return 200, v
	})
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	_, err := NewClient(fake.Socket).Validate(ctx, testBase, nil, 10*time.Second, ValidateOptions{Render: true})
	var u *UnavailableError
	if !errors.As(err, &u) || u.Reason != ReasonBadResponse {
		t.Fatalf("err = %v", err)
	}
}

// The service's two render reasons are known to tenant-api and not retryable.
func TestRenderReasons(t *testing.T) {
	t.Parallel()
	for _, r := range []string{ReasonRenderConfig, ReasonUnshippable} {
		if ClientReason(r) != r || Retryable(r) {
			t.Errorf("%s: client reason %q, retryable %v", r, ClientReason(r), Retryable(r))
		}
	}
	if ReasonRenderConfig != "render_config" || ReasonUnshippable != "unshippable" {
		t.Error("the reasons are the service's strings (_gsvc_proto.REJECT_REASONS)")
	}
}
