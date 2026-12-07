package federation

import (
	"context"
	"crypto/rand"
	"crypto/rsa"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/federation/account"
	"github.com/vencil/tenant-api/internal/federation/token"
	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/tenant-api/internal/statestore"
)

// fakeRegistryWriter is an account.RegistryStore whose every write fails with
// err, so the handler's allocator error mapping can be exercised.
type fakeRegistryWriter struct{ err error }

func (f fakeRegistryWriter) Mutate(_ context.Context, _ string, _ statestore.Meta, _ statestore.Transform) (bool, error) {
	return false, f.err
}

// newLogsFederationDeps builds a Deps wired for logs-plane issuance: a real
// git-backed configDir, a directory state store over the same directory (so
// readRegistry finds the registry where it always looked), a real
// token.Manager, and the account.Allocator over that store.
func newLogsFederationDeps(t *testing.T, rbacYAML string, tenantFiles map[string]string) (*handler.Deps, string) {
	t.Helper()
	configDir := setupConfigDir(t, tenantFiles)
	initGitRepo(t, configDir)
	writer := newTestWriter(configDir)

	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatalf("generate key: %v", err)
	}
	fed, err := token.NewManagerForTest(key, filepath.Join(t.TempDir(), "fed-store.json"), time.Hour)
	if err != nil {
		t.Fatalf("NewManagerForTest: %v", err)
	}

	st := newDirState(t, configDir)
	d := &handler.Deps{
		ConfigDir:  configDir,
		Writer:     writer,
		State:      st,
		RBAC:       newRBACManager(t, rbacYAML),
		Federation: fed,
		Accounts:   account.NewAllocator(st, nil),
	}
	return d, configDir
}

// TestCreateFederationToken_LogsCapabilityEmbedsAccountID: capability=logs
// returns a token whose record carries an account_id (the first allocated
// id, 1000) and the logs capability.
func TestCreateFederationToken_LogsCapabilityEmbedsAccountID(t *testing.T) {
	t.Parallel()
	d, configDir := newLogsFederationDeps(t, platformAdminRBAC, tenantFiles("tenant-alpha"))

	body := `{"tenant_id":"tenant-alpha","capability":"logs"}`
	w := executeWithRBAC(t, CreateFederationToken(d), fedReq(t, "POST", "/api/v1/federation/tokens", "", "", body))
	if w.Code != http.StatusCreated {
		t.Fatalf("status = %d, want 201, body: %s", w.Code, w.Body.String())
	}
	var resp CreateFederationTokenResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if resp.Record.Capability != "logs" {
		t.Errorf("record capability = %q, want logs", resp.Record.Capability)
	}
	if resp.Record.AccountID != account.FirstTenantAccountID {
		t.Errorf("record account_id = %d, want %d", resp.Record.AccountID, account.FirstTenantAccountID)
	}
	// The registry file was committed with the allocation.
	if _, ok := readRegistry(t, configDir).Lookup("tenant-alpha"); !ok {
		t.Error("registry has no allocation for tenant-alpha after logs token issuance")
	}
}

// TestCreateFederationToken_LogsAllocationIsIdempotent: two logs tokens for
// the same tenant share one account_id (the id is allocate-once).
func TestCreateFederationToken_LogsAllocationIsIdempotent(t *testing.T) {
	t.Parallel()
	d, _ := newLogsFederationDeps(t, platformAdminRBAC, tenantFiles("tenant-x"))

	issue := func() uint32 {
		body := `{"tenant_id":"tenant-x","capability":"logs"}`
		w := executeWithRBAC(t, CreateFederationToken(d), fedReq(t, "POST", "/api/v1/federation/tokens", "", "", body))
		if w.Code != http.StatusCreated {
			t.Fatalf("status = %d, body: %s", w.Code, w.Body.String())
		}
		var resp CreateFederationTokenResponse
		if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		return resp.Record.AccountID
	}
	first := issue()
	second := issue()
	if first != second {
		t.Errorf("account_id differed across two logs tokens: %d then %d", first, second)
	}
}

// TestCreateFederationToken_DefaultCapabilityIsMetrics: a body WITHOUT a
// capability field issues the unchanged metrics token — no account_id, and the
// serialised record carries NEITHER a `capability` nor an `account_id` key, so
// it is byte-identical to the pre-ADR-021 shape (struct docstring L34-36;
// CodeRabbit follow-up — toFederationTokenRecord must not echo
// Capability:"metrics").
func TestCreateFederationToken_DefaultCapabilityIsMetrics(t *testing.T) {
	t.Parallel()
	d, _ := newLogsFederationDeps(t, platformAdminRBAC, tenantFiles("tenant-alpha"))

	body := `{"tenant_id":"tenant-alpha"}`
	w := executeWithRBAC(t, CreateFederationToken(d), fedReq(t, "POST", "/api/v1/federation/tokens", "", "", body))
	if w.Code != http.StatusCreated {
		t.Fatalf("status = %d, want 201, body: %s", w.Code, w.Body.String())
	}
	var resp CreateFederationTokenResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if resp.Record.AccountID != 0 {
		t.Errorf("default-capability record account_id = %d, want 0", resp.Record.AccountID)
	}
	if resp.Record.Capability != "" {
		t.Errorf("default-capability record capability = %q, want empty (pre-ADR shape)", resp.Record.Capability)
	}

	// Byte-level back-compat: re-decode the `record` object into a raw map and
	// assert the metrics-plane keys are ABSENT (omitempty dropped them), not
	// merely zero-valued. This is the contract toFederationTokenRecord must hold
	// — a metrics record renders exactly as a pre-ADR-021 client expects.
	var rawResp struct {
		Record map[string]json.RawMessage `json:"record"`
	}
	if err := json.Unmarshal(w.Body.Bytes(), &rawResp); err != nil {
		t.Fatalf("unmarshal raw: %v", err)
	}
	if _, present := rawResp.Record["capability"]; present {
		t.Errorf("metrics record JSON unexpectedly contains a 'capability' key (breaks pre-ADR-021 shape): %s", w.Body.String())
	}
	if _, present := rawResp.Record["account_id"]; present {
		t.Errorf("metrics record JSON unexpectedly contains an 'account_id' key (breaks pre-ADR-021 shape): %s", w.Body.String())
	}
}

// TestCreateFederationToken_RejectsUnknownCapability: capability must be one
// of metrics|logs (struct-tag oneof).
func TestCreateFederationToken_RejectsUnknownCapability(t *testing.T) {
	t.Parallel()
	d, _ := newLogsFederationDeps(t, platformAdminRBAC, nil)

	body := `{"tenant_id":"tenant-alpha","capability":"traces"}`
	w := executeWithRBAC(t, CreateFederationToken(d), fedReq(t, "POST", "/api/v1/federation/tokens", "", "", body))
	if w.Code != http.StatusBadRequest {
		t.Errorf("status = %d, want 400 for an unknown capability", w.Code)
	}
}

// TestBackfillAccounts_AllocatesFleet: backfill assigns ids to every conf.d
// tenant, monotonic in sorted order; a re-run allocates nothing.
func TestBackfillAccounts_AllocatesFleet(t *testing.T) {
	t.Parallel()
	files := map[string]string{
		"db-a.yaml":              "tenants:\n  db-a: {}\n",
		"db-b.yaml":              "tenants:\n  db-b: {}\n",
		"_defaults.yaml":         "defaults:\n  mysql_threads_running: 80\n", // _-prefixed → skipped
		"_account_registry.yaml": "",                                         // present-but-empty → skipped, not a tenant
	}
	d, configDir := newLogsFederationDeps(t, platformAdminRBAC, files)

	w := executeWithRBAC(t, BackfillAccounts(d), fedReq(t, "POST", "/api/v1/federation/accounts/backfill", "", "", ""))
	if w.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200, body: %s", w.Code, w.Body.String())
	}
	var resp BackfillAccountsResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if resp.AllocatedCount != 2 {
		t.Fatalf("allocated_count = %d, want 2 (db-a, db-b), body: %s", resp.AllocatedCount, w.Body.String())
	}
	// Sorted allocation order → db-a=1000, db-b=1001.
	reg := readRegistry(t, configDir)
	if id, _ := reg.Lookup("db-a"); id != account.FirstTenantAccountID {
		t.Errorf("db-a id = %d, want %d", id, account.FirstTenantAccountID)
	}
	if id, _ := reg.Lookup("db-b"); id != account.FirstTenantAccountID+1 {
		t.Errorf("db-b id = %d, want %d", id, account.FirstTenantAccountID+1)
	}
	// No _-prefixed file leaked in as a tenant.
	if _, ok := reg.Lookup("_defaults"); ok {
		t.Error("backfill allocated an id to _defaults — it must skip _-prefixed files")
	}

	// Re-run is idempotent.
	w2 := executeWithRBAC(t, BackfillAccounts(d), fedReq(t, "POST", "/api/v1/federation/accounts/backfill", "", "", ""))
	var resp2 BackfillAccountsResponse
	_ = json.Unmarshal(w2.Body.Bytes(), &resp2)
	if resp2.AllocatedCount != 0 {
		t.Errorf("re-run allocated_count = %d, want 0", resp2.AllocatedCount)
	}
	if resp2.AlreadyPresent != 2 {
		t.Errorf("re-run already_present = %d, want 2", resp2.AlreadyPresent)
	}
}

// TestBackfillAccounts_TheExportersTenants pins #4609: the backfill
// allocates the tenants conf.d's files declare as the exporter reads them —
// two from a shared file, one from a subdirectory, one that is not its
// file's name — and nothing for a file NAME (`team-a-pair`, `mismatch`,
// `shell`). A file the walk cannot read is named in unread and allocates
// nothing; a declared id no token could be issued for is named in skipped.
func TestBackfillAccounts_TheExportersTenants(t *testing.T) {
	t.Parallel()
	files := map[string]string{
		"team-a-pair.yaml": "tenants:\n  pa: {}\n  pb: {}\n",
		"mismatch.yaml":    "tenants:\n  other: {}\n",
		"shell.yaml":       "",
		"broken.yaml":      "tenants: [\n",
		"odd.yaml":         "tenants:\n  _odd: {}\n",
		// The token request caps tenant_id at 128: the longest that may be
		// issued for gets an id, one byte more is skipped (#4625 review).
		"long.yaml": "tenants:\n  " + strings.Repeat("y", maxIssuableTenantIDLen) + ": {}\n  " + strings.Repeat("x", maxIssuableTenantIDLen+1) + ": {}\n",
	}
	d, configDir := newLogsFederationDeps(t, platformAdminRBAC, files)
	if err := os.MkdirAll(filepath.Join(configDir, "team"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(configDir, "team", "deep.yaml"), []byte("tenants:\n  deep: {}\n"), 0o644); err != nil {
		t.Fatal(err)
	}

	w := executeWithRBAC(t, BackfillAccounts(d), fedReq(t, "POST", "/api/v1/federation/accounts/backfill", "", "", ""))
	if w.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200, body: %s", w.Code, w.Body.String())
	}
	var resp BackfillAccountsResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if want := []string{"deep", "other", "pa", "pb", strings.Repeat("y", maxIssuableTenantIDLen)}; !reflect.DeepEqual(resp.Allocated, want) {
		t.Errorf("allocated = %v, want %v", resp.Allocated, want)
	}
	if want := []string{"broken.yaml"}; !reflect.DeepEqual(resp.Unread, want) {
		t.Errorf("unread = %v, want %v", resp.Unread, want)
	}
	if want := []string{"_odd", strings.Repeat("x", maxIssuableTenantIDLen+1)}; !reflect.DeepEqual(resp.Skipped, want) {
		t.Errorf("skipped = %v, want %v", resp.Skipped, want)
	}
	reg := readRegistry(t, configDir)
	for _, name := range []string{"team-a-pair", "mismatch", "shell", "broken", "_odd"} {
		if _, ok := reg.Lookup(name); ok {
			t.Errorf("backfill allocated an id to %q, which is no tenant a token can be issued for", name)
		}
	}
}

// TestCreateFederationToken_LogsAllocatorErrorMapping: when the account
// allocator fails, the logs path maps a degraded/overloaded write plane to
// 503 and a registry HEAD conflict to 409 (so the client retries) and any
// other error to 500 — it never mints a token without an allocated id.
func TestCreateFederationToken_LogsAllocatorErrorMapping(t *testing.T) {
	t.Parallel()
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatalf("generate key: %v", err)
	}
	fed, err := token.NewManagerForTest(key, filepath.Join(t.TempDir(), "fed-store.json"), time.Hour)
	if err != nil {
		t.Fatalf("NewManagerForTest: %v", err)
	}
	cases := []struct {
		name string
		err  error
		want int
	}{
		{"unavailable_503", statestore.ErrUnavailable, http.StatusServiceUnavailable},
		{"conflict_409", statestore.ErrConflict, http.StatusConflict},
		{"too_large_507", statestore.ErrTooLarge, http.StatusInsufficientStorage},
		{"generic_500", errors.New("boom"), http.StatusInternalServerError},
	}
	for _, tc := range cases {
		tc := tc
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			d := &handler.Deps{
				ConfigDir:  tenantConfigDir(t, "tenant-alpha"),
				RBAC:       newRBACManager(t, platformAdminRBAC),
				Federation: fed,
				Accounts:   account.NewAllocator(fakeRegistryWriter{err: tc.err}, nil),
			}
			body := `{"tenant_id":"tenant-alpha","capability":"logs"}`
			w := executeWithRBAC(t, CreateFederationToken(d), fedReq(t, "POST", "/api/v1/federation/tokens", "", "", body))
			if w.Code != tc.want {
				t.Errorf("status = %d, want %d (body: %s)", w.Code, tc.want, w.Body.String())
			}
		})
	}
}

// TestBackfillAccounts_SurvivesExpiredRequestDeadline: the backfill GitOps write
// must NOT be cancelled by the request's own deadline (the global chi
// middleware.Timeout caps requests at 30s, but a fleet-wide registry write can
// legitimately exceed it). The handler detaches via context.WithoutCancel +
// d.BackfillTimeout(). We prove the detachment by handing the handler a request
// whose context is ALREADY past its deadline: a handler that threaded r.Context()
// into Backfill would commit nothing (ctx.Err() != nil aborts the write); the
// detached handler still allocates the fleet and returns 200.
func TestBackfillAccounts_SurvivesExpiredRequestDeadline(t *testing.T) {
	t.Parallel()
	files := map[string]string{
		"db-a.yaml": "tenants:\n  db-a: {}\n",
		"db-b.yaml": "tenants:\n  db-b: {}\n",
	}
	d, configDir := newLogsFederationDeps(t, platformAdminRBAC, files)

	req := fedReq(t, "POST", "/api/v1/federation/accounts/backfill", "", "", "")
	// Simulate the chi request-Timeout having already fired: an expired-deadline
	// context on the incoming request.
	expired, cancel := context.WithDeadline(req.Context(), time.Now().Add(-time.Second))
	defer cancel()
	req = req.WithContext(expired)

	w := executeWithRBAC(t, BackfillAccounts(d), req)
	if w.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200 (backfill must survive an expired request deadline), body: %s",
			w.Code, w.Body.String())
	}
	var resp BackfillAccountsResponse
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if resp.AllocatedCount != 2 {
		t.Errorf("allocated_count = %d, want 2 (the write was not cancelled by the request deadline)", resp.AllocatedCount)
	}
	// The registry was actually committed despite the expired request context.
	if _, ok := readRegistry(t, configDir).Lookup("db-a"); !ok {
		t.Error("registry has no allocation for db-a — the detached backfill write did not commit")
	}
}

// TestBackfillAccounts_ForbiddenForNonPlatformAdmin: a tenant-scoped admin
// (not "*"-scoped) cannot backfill the whole fleet.
func TestBackfillAccounts_ForbiddenForNonPlatformAdmin(t *testing.T) {
	t.Parallel()
	d, _ := newLogsFederationDeps(t, scopedAdminRBAC, map[string]string{"db-a.yaml": "tenants:\n  db-a: {}\n"})

	w := executeWithRBAC(t, BackfillAccounts(d), fedReq(t, "POST", "/api/v1/federation/accounts/backfill", "", "", ""))
	if w.Code != http.StatusForbidden {
		t.Errorf("status = %d, want 403", w.Code)
	}
}

// readRegistry parses the committed _account_registry.yaml for assertions.
// A missing file parses as an empty registry.
func readRegistry(t *testing.T, configDir string) *account.Registry {
	t.Helper()
	data, err := os.ReadFile(filepath.Join(configDir, account.RegistryFileName))
	if errors.Is(err, os.ErrNotExist) {
		data = nil
	} else if err != nil {
		t.Fatalf("read registry: %v", err)
	}
	reg, perr := account.Parse(data)
	if perr != nil {
		t.Fatalf("parse committed registry: %v", perr)
	}
	return reg
}

// #3226: logs federation not configured on this server (no account
// registry) is a deployment setting, answered by its own error kind:
// 503 UPSTREAM_ERROR with no Retry-After — no retry finds it configured.
func TestLogsFederationNotConfigured_IsNotRetryable(t *testing.T) {
	t.Parallel()
	d, _ := newLogsFederationDeps(t, platformAdminRBAC, map[string]string{"db-a.yaml": "tenants:\n  db-a: {}\n"})
	d.Accounts = nil
	for name, w := range map[string]*httptest.ResponseRecorder{
		"backfill": executeWithRBAC(t, BackfillAccounts(d), fedReq(t, "POST", "/api/v1/federation/accounts/backfill", "", "", "")),
		"logs token": executeWithRBAC(t, CreateFederationToken(d),
			fedReq(t, "POST", "/api/v1/federation/tokens", "", "", `{"tenant_id":"db-a","capability":"logs"}`)),
	} {
		if w.Code != http.StatusServiceUnavailable {
			t.Errorf("%s: status %d, want 503; body %s", name, w.Code, w.Body.String())
			continue
		}
		var env handler.ErrorResponse
		if err := json.Unmarshal(w.Body.Bytes(), &env); err != nil {
			t.Fatalf("%s: %v", name, err)
		}
		if env.Code != errcode.FederationNotConfigured || env.RetryAfterS != 0 || w.Header().Get("Retry-After") != "" ||
			env.Error != "logs federation is not configured on this server" {
			t.Errorf("%s: envelope %+v Retry-After %q, want %s with no Retry-After",
				name, env, w.Header().Get("Retry-After"), errcode.FederationNotConfigured)
		}
	}
}

// TestMaxIssuableTenantIDLenIsTheRequestTag: the backfill's length cap and the
// token request's validate tag are one number; a tag changed alone would let
// the backfill allocate ids issuance refuses, or skip ids it accepts.
func TestMaxIssuableTenantIDLenIsTheRequestTag(t *testing.T) {
	t.Parallel()
	f, ok := reflect.TypeOf(CreateFederationTokenRequest{}).FieldByName("TenantID")
	if !ok {
		t.Fatal("CreateFederationTokenRequest has no TenantID field")
	}
	want := fmt.Sprintf("max=%d", maxIssuableTenantIDLen)
	if tag := f.Tag.Get("validate"); !strings.Contains(","+tag+",", ","+want+",") {
		t.Errorf("TenantID validate tag = %q, want it to hold %q", tag, want)
	}
}
