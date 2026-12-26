package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	corev1 "k8s.io/api/core/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/client-go/kubernetes"
	"k8s.io/client-go/kubernetes/fake"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/federation/account"
	"github.com/vencil/tenant-api/internal/federation/token"
	"github.com/vencil/tenant-api/internal/statestore"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// initRig is a platform with tenants t-a and t-b, federation on, and nothing
// in the state store or the federation token store.
type initRig struct {
	stateDir, confDir string
	fedStore          *corev1.ConfigMap
	client            kubernetes.Interface
}

func newInitRig(t *testing.T) *initRig {
	t.Helper()
	root := t.TempDir()
	r := &initRig{
		stateDir: filepath.Join(root, "state"),
		confDir:  filepath.Join(root, "conf.d"),
		fedStore: &corev1.ConfigMap{ObjectMeta: metav1.ObjectMeta{Name: "fed-store", Namespace: "ns"}},
	}
	writeFiles(t, r.stateDir, map[string]string{})
	writeFiles(t, r.confDir, map[string]string{
		"t-a.yaml": "tenants:\n  t-a: {}\n",
		"t-b.yaml": "tenants:\n  t-b: {}\n",
	})
	return r
}

func (r *initRig) run(args ...string) (int, string, string) {
	if r.client == nil {
		r.client = fake.NewClientset(r.fedStore)
	}
	var out, errb bytes.Buffer
	code := runStateInitRegistry(append([]string{"--state-store", "dir", "--state-dir", r.stateDir, "--config-dir", r.confDir,
		"--federation-key", "/unused/key.pem", "--federation-store", "fed-store", "--federation-namespace", "ns"}, args...),
		&out, &errb, func() (kubernetes.Interface, error) { return r.client, nil })
	return code, out.String(), errb.String()
}

func (r *initRig) registryPath() string { return filepath.Join(r.stateDir, account.RegistryFileName) }

// wantRefused runs init-registry with and without --dry-run: both must exit 1,
// say why, and leave the registry record as it was.
func (r *initRig) wantRefused(t *testing.T, why ...string) {
	t.Helper()
	before, beforeErr := os.ReadFile(r.registryPath())
	for _, args := range [][]string{{"--dry-run"}, nil} {
		code, out, errOut := r.run(args...)
		if code != 1 || out != "" {
			t.Errorf("args %v: code %d, stdout %q; want 1 and no stdout", args, code, out)
		}
		for _, w := range why {
			if !strings.Contains(errOut, w) {
				t.Errorf("args %v: stderr does not say %q:\n%s", args, w, errOut)
			}
		}
		after, afterErr := os.ReadFile(r.registryPath())
		if !bytes.Equal(before, after) || errors.Is(beforeErr, os.ErrNotExist) != errors.Is(afterErr, os.ErrNotExist) {
			t.Errorf("args %v: the refusal changed the registry from %q to %q", args, before, after)
		}
	}
}

// #5236: a platform that already has tenants turns federation on for the first
// time. The server refuses to start, init-registry creates the registry, and
// after it every startup check passes and the first id is past the margin.
func TestStateInitRegistry_FirstEnablement(t *testing.T) {
	r := newInitRig(t)
	ctx := context.Background()
	s, err := statestore.NewDir(r.stateDir)
	if err != nil {
		t.Fatal(err)
	}
	fleet := account.FleetSizeOf(func() (cfg.TenantSet, error) { return confd.ScanTenants(r.confDir) })
	if err := account.VerifyRegistryNotResetWithFleet(ctx, fleet, s); err == nil || !strings.Contains(err.Error(), "tenant-api state init-registry") {
		t.Fatalf("startup check before: %v; want a refusal naming init-registry", err)
	}

	code, out, errOut := r.run("--dry-run")
	if code != 0 || !strings.Contains(out, "dry run") || !strings.Contains(out, "next_account_id 11000") {
		t.Fatalf("dry run: code %d\n%s%s", code, out, errOut)
	}
	if _, err := os.Stat(r.registryPath()); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("dry run wrote the registry (stat: %v)", err)
	}

	code, out, errOut = r.run()
	if code != 0 || !strings.Contains(out, "next_account_id 11000") || !strings.Contains(out, "tenant-api state restore") {
		t.Fatalf("init: code %d\n%s%s", code, out, errOut)
	}
	hw := token.NewHighWater(r.client, "ns", "fed-store")
	if err := account.VerifyRegistryNotResetWithFleet(ctx, fleet, s); err != nil {
		t.Errorf("startup check after: %v", err)
	}
	if err := account.VerifyRegistryAgainstHighWater(ctx, s, hw); err != nil {
		t.Errorf("startup high-water check after: %v", err)
	}
	id, err := account.NewAllocator(s, fleet).WithHighWater(hw).EnsureAccountID(ctx, "t-a", "ops@example.com")
	if err != nil || id != 11000 {
		t.Errorf("first allocation = %d, %v; want 11000", id, err)
	}
}

func TestStateInitRegistry_Refusals(t *testing.T) {
	t.Run("run again", func(t *testing.T) {
		r := newInitRig(t)
		if code, _, errOut := r.run(); code != 0 {
			t.Fatalf("first run: code %d\n%s", code, errOut)
		}
		r.wantRefused(t, "already exists")
	})
	t.Run("a registry holds allocations", func(t *testing.T) {
		r := newInitRig(t)
		writeFiles(t, r.stateDir, map[string]string{account.RegistryFileName: "schema_version: v1\nnext_account_id: 1001\nallocations:\n  t-a: 1000\n"})
		r.wantRefused(t, "already exists")
	})
	t.Run("a registry that does not parse", func(t *testing.T) {
		r := newInitRig(t)
		writeFiles(t, r.stateDir, map[string]string{account.RegistryFileName: "allocations: [\n"})
		r.wantRefused(t, "already exists")
	})
	t.Run("a high-water mark", func(t *testing.T) {
		r := newInitRig(t)
		r.fedStore.Annotations = map[string]string{token.HighWaterAnnotation: "1004"}
		r.wantRefused(t, "up to 1004", "state restore")
	})
	t.Run("a live logs token", func(t *testing.T) {
		r := newInitRig(t)
		r.fedStore.Data = tokenStoreData(t, token.CapLogs, 1003, time.Now().Add(time.Hour))
		r.wantRefused(t, "ftk_x", "account_id 1003", "state restore")
	})
	t.Run("the token store cannot be read", func(t *testing.T) {
		r := newInitRig(t)
		r.client = fake.NewClientset()
		r.wantRefused(t, "fed-store")
	})
	t.Run("conf.d still holds the old registry file", func(t *testing.T) {
		r := newInitRig(t)
		writeFiles(t, r.confDir, map[string]string{account.RegistryFileName: "allocations: [\n"})
		r.wantRefused(t, filepath.Join(r.confDir, account.RegistryFileName))
	})
	t.Run("a tenant file that cannot be read", func(t *testing.T) {
		r := newInitRig(t)
		writeFiles(t, r.confDir, map[string]string{"bad.yaml": "tenants: [\n"})
		r.wantRefused(t, "bad.yaml")
	})
}

// Neither shows an earlier allocation: an expired logs token (its id is what
// the margin is for) and a metrics token, which carries no AccountID.
func TestStateInitRegistry_TokensThatDoNotRefuse(t *testing.T) {
	for name, data := range map[string]map[string]string{
		"expired logs token": tokenStoreData(t, token.CapLogs, 1003, time.Now().Add(-time.Hour)),
		"metrics token":      tokenStoreData(t, token.CapMetrics, 0, time.Now().Add(time.Hour)),
	} {
		r := newInitRig(t)
		r.fedStore.Data = data
		if code, out, errOut := r.run(); code != 0 || !strings.Contains(out, "next_account_id 11000") {
			t.Errorf("%s: code %d\n%s%s", name, code, out, errOut)
		}
	}
}

// A blank record is what a truncated or empty registry leaves; it is created
// like a missing one.
func TestStateInitRegistry_BlankRecord(t *testing.T) {
	r := newInitRig(t)
	writeFiles(t, r.stateDir, map[string]string{account.RegistryFileName: " \n"})
	if code, _, errOut := r.run(); code != 0 {
		t.Fatalf("code %d\n%s", code, errOut)
	}
	if b, _ := os.ReadFile(r.registryPath()); !strings.Contains(string(b), "next_account_id: 11000\n") {
		t.Errorf("registry:\n%s", b)
	}
}

func TestStateInitRegistry_Usage(t *testing.T) {
	for name, args := range map[string][]string{
		"federation off": {"--federation-key", ""},
		"an argument":    {"extra"},
		"unknown flag":   {"--from", "-"},
	} {
		r := newInitRig(t)
		if code, _, errOut := r.run(args...); code != 2 || errOut == "" {
			t.Errorf("%s: code %d, stderr %q; want 2 and a reason", name, code, errOut)
		}
		if _, err := os.Stat(r.registryPath()); !errors.Is(err, os.ErrNotExist) {
			t.Errorf("%s: wrote the registry (stat: %v)", name, err)
		}
	}
	// The verb is reachable through `tenant-api state`.
	var out, errb bytes.Buffer
	if code := runStateCmd([]string{"init-registry", "--federation-key", ""}, nil, &out, &errb); code != 2 || !strings.Contains(errb.String(), "needs federation on") {
		t.Errorf("through runStateCmd: code %d, stderr %q", code, errb.String())
	}
}

// tokenStoreData is the federation token store's data with one record.
func tokenStoreData(t *testing.T, c token.Capability, id uint32, expires time.Time) map[string]string {
	t.Helper()
	b, err := json.Marshal(token.Record{TokenID: "ftk_x", TenantID: "t-a", Capability: c, AccountID: id,
		IssuedAt: expires.Add(-time.Hour), ExpiresAt: expires})
	if err != nil {
		t.Fatal(err)
	}
	return map[string]string{"store.json": fmt.Sprintf(`{"schema_version":"v1","records":[%s],"revoked":[]}`, b)}
}
