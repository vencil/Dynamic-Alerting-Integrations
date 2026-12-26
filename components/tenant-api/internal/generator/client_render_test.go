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

// #4570: every path of a rendered answer is checked before tenant-api may
// commit it: clean relative paths, files below out_dir, sorted, none twice.
func TestValidate_RenderedPathsAreChecked(t *testing.T) {
	t.Parallel()
	file := func(p string) map[string]any {
		return testutil.FakeRendered("da-render.yaml", "o", map[string][]byte{p: []byte("x")})["files"].([]map[string]any)[0]
	}
	ok := func() map[string]any {
		return testutil.FakeRendered("da-render.yaml", "k/r", map[string][]byte{"k/r/a.yaml": []byte("a"), "k/r/b.yaml": []byte("b")})
	}
	for _, tc := range []struct {
		name   string
		mutate func(r map[string]any)
	}{
		{"dotdot file", func(r map[string]any) { r["files"] = []map[string]any{file("k/r/../x.yaml")} }},
		{"absolute file", func(r map[string]any) { r["files"] = []map[string]any{file("/k/r/a.yaml")} }},
		{"empty segment", func(r map[string]any) { r["files"] = []map[string]any{file("k/r//a.yaml")} }},
		{"dot segment", func(r map[string]any) { r["files"] = []map[string]any{file("k/r/./a.yaml")} }},
		{"backslash", func(r map[string]any) { r["files"] = []map[string]any{file("k/r/a\\b.yaml")} }},
		// The publish marker keeps one path per line.
		{"line break", func(r map[string]any) { r["files"] = []map[string]any{file("k/r/a\nconf.d/t-b.yaml")} }},
		{"DEL", func(r map[string]any) { r["files"] = []map[string]any{file("k/r/a\x7f.yaml")} }},
		{"control char out_dir", func(r map[string]any) { r["out_dir"] = "k/r\t" }},
		{"outside out_dir", func(r map[string]any) { r["files"] = []map[string]any{file("k/other/a.yaml")} }},
		{"out_dir prefix only", func(r map[string]any) { r["files"] = []map[string]any{file("k/rx/a.yaml")} }},
		{"out_dir itself", func(r map[string]any) { r["files"] = []map[string]any{file("k/r")} }},
		{"unsorted", func(r map[string]any) {
			fs := r["files"].([]map[string]any)
			r["files"] = []map[string]any{fs[1], fs[0]}
		}},
		{"twice", func(r map[string]any) {
			fs := r["files"].([]map[string]any)
			r["files"] = []map[string]any{fs[0], fs[0]}
		}},
		{"dirty out_dir", func(r map[string]any) { r["out_dir"] = "k/../r" }},
		{"absolute out_dir", func(r map[string]any) { r["out_dir"] = "/k/r" }},
		{"empty out_dir", func(r map[string]any) { r["out_dir"] = "" }},
		{"dirty render_config", func(r map[string]any) { r["render_config"] = "../da-render.yaml" }},
		{"absolute render_config", func(r map[string]any) { r["render_config"] = "/da-render.yaml" }},
		{"backslash render_config", func(r map[string]any) { r["render_config"] = "a\\da-render.yaml" }},
		{"bad digest", func(r map[string]any) { r["files"].([]map[string]any)[0]["sha256"] = "00" }},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			fake := testutil.StartFakeGenerator(t)
			fake.SetValidate(func(_ int, req testutil.FakeValidateRequest) (int, any) {
				v := testutil.PassVerdict(req, nil)
				r := ok()
				tc.mutate(r)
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
		})
	}
	// the untouched answer is taken: the cases above fail for their change alone
	fake := testutil.StartFakeGenerator(t)
	fake.SetValidate(func(_ int, req testutil.FakeValidateRequest) (int, any) {
		v := testutil.PassVerdict(req, nil)
		v["rendered"] = ok()
		return 200, v
	})
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	if _, err := NewClient(fake.Socket).Validate(ctx, testBase, nil, 10*time.Second, ValidateOptions{Render: true}); err != nil {
		t.Fatalf("a clean answer refused: %v", err)
	}
}

// #4570: only a service listing the render capability takes `render`.
func TestStatus_Supports(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		caps []string
		want bool
	}{{nil, false}, {[]string{}, false}, {[]string{"other"}, false}, {[]string{"other", "render"}, true}} {
		fake := testutil.StartFakeGenerator(t)
		caps := tc.caps
		fake.SetStatus(func() (int, any) {
			doc := map[string]any{"policy": map[string]any{"configured": false, "available": true}, "tool_fault": nil, "ready": true}
			if caps != nil {
				doc["capabilities"] = caps
			}
			return 200, doc
		})
		ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
		st, err := NewClient(fake.Socket).Status(ctx)
		cancel()
		if err != nil || st.Supports(CapabilityRender) != tc.want {
			t.Errorf("capabilities %v: supports render %v, err %v", tc.caps, st != nil && st.Supports(CapabilityRender), err)
		}
	}
	if CapabilityRender != "render" {
		t.Error("the capability is the service's string (_gsvc_proto.CAPABILITIES)")
	}
}
