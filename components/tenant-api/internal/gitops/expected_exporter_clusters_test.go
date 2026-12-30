package gitops

// ADR-401: a write may not add an `_expected_exporters` entry naming a cluster
// the platform's `clusters:` does not list. Judged entry by entry, on what the
// tenant writes itself: an entry the file already holds, or one a profile or
// a platform file supplies, is a notice.

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

const (
	ecRoot = "clusters: [edge-asia-1, edge-europe-1]\n"
	ecOff  = "names a cluster the platform's `clusters:` does not list"
)

func ecBody(entries string) string {
	return "tenants:\n  ec-t:\n    _expected_exporters: [" + entries + "]\n"
}

func TestValidate_ExpectedExporterClusters(t *testing.T) {
	t.Parallel()
	cases := map[string]struct {
		root, base, body string
		// platform: a second root platform file's content.
		platform string
		// refused, told: the off-list entries among errs and notices, in full.
		refused, told []string
	}{
		"new tenant, off the list": {root: ecRoot, body: ecBody("mariadb@edge-asia-99"),
			refused: []string{"mariadb@edge-asia-99"}},
		"added to a tenant that had none": {root: ecRoot, base: "tenants:\n  ec-t: {}\n", body: ecBody("mariadb@edge-asia-99"),
			refused: []string{"mariadb@edge-asia-99"}},
		"on the list, and a bare kind": {root: ecRoot, body: ecBody("mariadb@edge-asia-1, redis")},
		"held, another key edited": {root: ecRoot, base: ecBody("mariadb@gone"),
			body: ecBody("mariadb@gone") + "    _severity_dedup: disable\n", told: []string{"mariadb@gone"}},
		"held, another exporter added": {root: ecRoot, base: ecBody("mariadb@gone"),
			body: ecBody("mariadb@gone, redis@edge-asia-1"), told: []string{"mariadb@gone"}},
		"held, another off the list added": {root: ecRoot, base: ecBody("mariadb@gone"),
			body: ecBody("mariadb@gone, redis@gone"), refused: []string{"redis@gone"}, told: []string{"mariadb@gone"}},
		"held, moved to another off the list": {root: ecRoot, base: ecBody("mariadb@gone"),
			body: ecBody("mariadb@gone2"), refused: []string{"mariadb@gone2"}},
		"no `clusters:`":               {root: "defaults: {}\n", body: ecBody("mariadb@edge-asia-99")},
		"an empty `clusters:`":         {root: "clusters: []\n", body: ecBody("mariadb@edge-asia-99")},
		"`clusters:` not at a carrier": {root: "defaults: {}\n", platform: ecRoot, body: ecBody("mariadb@edge-asia-99")},
		"from the elected profile": {root: ecRoot + "profiles:\n  std:\n    _expected_exporters: [mariadb@gone]\n",
			body: "tenants:\n  ec-t:\n    _profile: std\n", told: []string{"mariadb@gone"}},
		"from a platform file": {root: ecRoot, platform: ecBody("mariadb@gone"),
			body: "tenants:\n  ec-t:\n    _severity_dedup: disable\n", told: []string{"mariadb@gone"}},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			dir := t.TempDir()
			for f, doc := range map[string]string{"_defaults.yaml": c.root, "_platform.yaml": c.platform, "ec-t.yaml": c.base} {
				if doc == "" {
					continue
				}
				if err := os.WriteFile(filepath.Join(dir, f), []byte(doc), 0o644); err != nil {
					t.Fatal(err)
				}
			}
			errs, notices := validate(dir, "ec-t", filepath.Join(dir, "ec-t.yaml"), c.body)
			if len(errs) != len(c.refused) {
				t.Errorf("errs = %q, want one per %q", errs, c.refused)
			}
			for _, e := range c.refused {
				if countSub(errs, "`"+e+"` "+ecOff+" (listed: edge-asia-1, edge-europe-1)") != 1 ||
					countSub(errs, "ask the platform to add it to `clusters:`") != len(c.refused) {
					t.Errorf("errs = %q, want one naming %s, the listed clusters and the fix", errs, e)
				}
			}
			if countSub(notices, ecOff) != len(c.told) {
				t.Errorf("notices = %q, want one per %q", notices, c.told)
			}
			for _, e := range c.told {
				if countSub(notices, "`"+e+"` "+ecOff) != 1 {
					t.Errorf("notices = %q, want one naming %s", notices, e)
				}
			}
		})
	}
}

// GET judges no write: an entry on disk is a notice, not what blocks one.
func TestSelfRatchet_ExpectedExporterClusters(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "_defaults.yaml"), []byte(ecRoot), 0o644); err != nil {
		t.Fatal(err)
	}
	body, err := cfg.DecodeTenantBody([]byte(ecBody("mariadb@gone, redis@gone")))
	if err != nil {
		t.Fatal(err)
	}
	merged := cfg.LoadRootPlatform(dir).Merge(body, time.Now())
	kv := SelfRatchetValues(merged.ValidateTenantKeysByTenant()).Tenants["ec-t"]
	if len(kv.Errors) != 0 || countSub(kv.Notices, ecOff) != 2 {
		t.Errorf("errors %q notices %q", kv.Errors, kv.Notices)
	}
}

// Both write modes, end to end. PR mode judges by the base branch's list.
func TestWrite_ExpectedExporterClusters(t *testing.T) {
	ctx := context.Background()
	held := ecBody("mariadb@gone")
	for name, put := range map[string]func(w *Writer, body string) ([]string, error){
		"direct": func(w *Writer, body string) ([]string, error) {
			return w.Put(ctx, onDisk(w.configDir, PutRequest{TenantID: "ec-t", Author: "a@example.com", Body: body}))
		},
		"pr": func(w *Writer, body string) ([]string, error) {
			res, err := w.PutPR(ctx, onRemote(w.configDir, PutRequest{TenantID: "ec-t", Author: "a@example.com", Body: body}))
			if err != nil {
				return nil, err
			}
			return res.Notices, nil
		},
	} {
		t.Run(name, func(t *testing.T) {
			dir := seedTreeRepo(t, map[string]string{"_defaults.yaml": ecRoot, "ec-t.yaml": held})
			w := newTestWriter(dir, dir)
			if _, err := put(w, ecBody("mariadb@gone, redis@edge-europ-1")); !errors.Is(err, ErrValidation) ||
				!strings.Contains(err.Error(), "`redis@edge-europ-1` "+ecOff) || strings.Contains(err.Error(), "mariadb@gone") {
				t.Errorf("a new entry off the list: err = %v, want ErrValidation naming it alone", err)
			}
			notices, err := put(w, ecBody("mariadb@gone, redis@edge-europe-1"))
			if err != nil || countSub(notices, "`mariadb@gone` "+ecOff) != 1 {
				t.Errorf("a held entry kept: notices = %q err = %v", notices, err)
			}
		})
	}
}
