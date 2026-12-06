package gitops

// #4391: the write path refuses a `_partition_owners` entry that hands a
// partition to a tenant the conf.d tree does not declare, or to the owner
// itself, or that declares one partition twice — judged against the whole
// tree, not the body and the root platform files alone.

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

func TestValidate_PartitionOwners(t *testing.T) {
	t.Parallel()
	entry := func(tenant, value string) string {
		return "      - {instance: \"ora:9161\", label: tablespace, value: " + value + ", tenant: " + tenant + "}\n"
	}
	body := func(entries string) string { return "tenants:\n  po-owner:\n    _partition_owners:\n" + entries }
	cases := []struct {
		name    string
		body    string
		wantErr string // a substring; "" = accepted
	}{
		{"a tenant another file declares", body(entry("po-a", "A")), ""},
		{"a tenant no file declares", body(entry("po-gone", "A")), "a tenant no conf.d file declares"},
		{"the owner itself", body(entry("po-owner", "A")), "the tenant that declares it"},
		{"one partition to two tenants", body(entry("po-a", "A") + entry("po-b", "A")), "declare the same partition"},
		// ADR-040: not read in a profile. A tenant body cannot carry one —
		// the write takes a `tenants:` block alone — so a profile handing
		// partitions away never reaches the tree through tenant-api.
		{"a profile that hands partitions away", "profiles:\n  shared:\n    _partition_owners:\n" + entry("po-a", "A") +
			"tenants:\n  po-owner:\n    _profile: shared\n", "profiles"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			dir := t.TempDir()
			for name, doc := range map[string]string{
				"po-a.yaml": "tenants:\n  po-a: {}\n",
				"po-b.yaml": "tenants:\n  po-b: {}\n",
			} {
				if err := os.WriteFile(filepath.Join(dir, name), []byte(doc), 0o644); err != nil {
					t.Fatal(err)
				}
			}
			errs, _ := validate(dir, "po-owner", filepath.Join(dir, "po-owner.yaml"), c.body)
			if c.wantErr == "" {
				if len(errs) != 0 {
					t.Errorf("refused: %q", errs)
				}
				return
			}
			if countSub(errs, c.wantErr) != 1 {
				t.Errorf("errs = %q, want one containing %q", errs, c.wantErr)
			}
		})
	}
}

// CodeRabbit 4803365271: the tenants an entry may name come from the write
// path's own bounded walk (scanTree: treeScanTimeout and the stuck-walk
// breaker), not from an unbounded walk under w.mu. The placement walk passes;
// the ownership walk is held open through the onTreeScan seam: the write must
// fail closed within the bound, the next write fail at once on the breaker,
// and once the walk returns a valid assignment is written again.
func TestWriteMerged_PartitionOwnersWalkIsBounded(t *testing.T) {
	dir := seedTreeRepo(t, map[string]string{
		"po-owner.yaml": tenantBody("po-owner"),
		"po-a.yaml":     tenantBody("po-a"),
	})
	w := newTestWriter(dir, dir)
	w.treeScanTimeout = 200 * time.Millisecond
	var walks atomic.Int32
	gate := make(chan struct{})
	var once sync.Once
	release := func() { once.Do(func() { close(gate) }) }
	t.Cleanup(release)
	w.onTreeScan = func() {
		if walks.Add(1) == 2 {
			<-gate
		}
	}
	body := "tenants:\n  po-owner:\n    _partition_owners:\n" +
		"      - {instance: \"ora:9161\", label: tablespace, value: A, tenant: po-a}\n"
	merge := func([]byte) (string, error) { return body, nil }

	start := time.Now()
	_, err := w.WriteMerged(context.Background(), "po-owner", "op@example.com", merge)
	if err == nil || !strings.Contains(err.Error(), errTreeScanTimeout.Error()) {
		t.Fatalf("first write err = %v, want a refusal naming the walk's timeout (walks=%d)", err, walks.Load())
	}
	if took := time.Since(start); took > 5*time.Second {
		t.Fatalf("first write took %v with a %v walk bound", took, w.treeScanTimeout)
	}
	if n := w.stuckTreeScans.Load(); n != 1 {
		t.Fatalf("stuckTreeScans = %d, want the held ownership walk counted on the write path's breaker", n)
	}

	release()
	waitDrained(t, &w.stuckTreeScans)
	if _, err := w.WriteMerged(context.Background(), "po-owner", "op@example.com", merge); err != nil {
		t.Fatalf("write after the walk recovered: %v", err)
	}
}

// A walk that fails, or a tree that declares a tenant twice, leaves the
// entries judged against the body alone — refused, with the reason — and the
// duplicate's files and tenant are not named (#3039).
func TestValidate_PartitionOwnersWalkFailureFailsClosed(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	for name, doc := range map[string]string{
		"po-a.yaml": "tenants:\n  po-a: {}\n",
		"dup1.yaml": "tenants:\n  po-secret: {}\n",
		"dup2.yaml": "tenants:\n  po-secret: {}\n",
	} {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(doc), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	body := "tenants:\n  po-owner:\n    _partition_owners:\n" +
		"      - {instance: \"ora:9161\", label: tablespace, value: A, tenant: po-a}\n"
	for name, walk := range map[string]func() (*cfg.TreeScan, error){
		"walk error": func() (*cfg.TreeScan, error) { return nil, errTreeScanStuck },
		"duplicate":  testTreeWalk(dir),
		"no walk":    nil,
	} {
		errs, _ := validateReplacing(dir, "po-owner", filepath.Join(dir, "po-owner.yaml"), body, false, nil, fixedLoadAt, walk)
		if countSub(errs, "a tenant no conf.d file declares") != 1 || countSub(errs, "cannot list the conf.d tenants") != 1 {
			t.Errorf("%s: errs = %q, want the entry refused and the walk's failure named", name, errs)
		}
		for _, e := range errs {
			if strings.Contains(e, "po-secret") || strings.Contains(e, "dup1") {
				t.Errorf("%s: %q names the duplicate", name, e)
			}
		}
	}
}
