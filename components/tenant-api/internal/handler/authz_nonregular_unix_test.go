//go:build unix

package handler

// #2477: a tenant whose conf.d file is not a regular file — a FIFO, a unix
// socket, or a symlink to a socket.
//
//   - The write gate (WriteScopeMeta / requireOrgWriteAt) resolves it to the
//     unlabeled pair at once, the same fail-soft as any unreadable file.
//   - GET /tenants/{id}, PUT /tenants/{id} and PUT …/custom-alerts answer at
//     once (under `immediate`) with 409 TENANT_CONFIG_NOT_LOADABLE,
//     config_error not_regular_file, a message naming the reason and no
//     server path; the refused writes leave git HEAD and the entry as they
//     were.
//
// Every call is bounded, so a regression fails the test instead of hanging
// it, and cleanup releases anything still waiting on a FIFO.

import (
	"bytes"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/gitops/gitopstest"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/testutil"
)

const (
	nonRegularTenantID = "tenant-nonregular"
	regularTenantID    = "tenant-regular"
	// immediate is the bound for "answered at once": far below the Writer's
	// 5s conf.d walk bound, far above a handler's normal latency.
	immediate = time.Second
)

// nonRegularKinds are the entries each endpoint test runs against. Each
// builder puts a non-regular entry at <dir>/<id>.yaml and registers its own
// cleanup.
var nonRegularKinds = []struct {
	name string
	make func(t *testing.T, dir, tenantID string)
}{
	{"fifo", mkfifoTenantFile},
	{"socket", func(t *testing.T, dir, tenantID string) {
		mksocket(t, filepath.Join(dir, tenantID+".yaml"))
	}},
	{"symlink to socket", func(t *testing.T, dir, tenantID string) {
		target := filepath.Join(dir, tenantID+".sock")
		mksocket(t, target)
		if err := os.Symlink(target, filepath.Join(dir, tenantID+".yaml")); err != nil {
			t.Skipf("symlink: %v", err)
		}
	}},
}

// mkfifoTenantFile puts a FIFO at <dir>/<id>.yaml and releases any reader
// still waiting on it at cleanup (open for write, then close → EOF).
func mkfifoTenantFile(t *testing.T, dir, tenantID string) {
	t.Helper()
	fifo := filepath.Join(dir, tenantID+".yaml")
	if err := syscall.Mkfifo(fifo, 0o644); err != nil {
		t.Skipf("mkfifo: %v", err)
	}
	t.Cleanup(func() {
		if f, err := os.OpenFile(fifo, os.O_WRONLY|syscall.O_NONBLOCK, 0); err == nil {
			_ = f.Close()
		}
	})
}

// mksocket binds a unix socket at path, closed at cleanup.
func mksocket(t *testing.T, path string) {
	t.Helper()
	l, err := net.Listen("unix", path)
	if err != nil {
		// Fatal, not Skip: a skip here would let the socket cases pass
		// silently. shortTempDir keeps the path well under the limit.
		t.Fatalf("unix socket at %s: %v", path, err)
	}
	t.Cleanup(func() { _ = l.Close() })
}

// shortTempDir is a conf.d directory with a short absolute path: a unix
// socket path is capped near 108 bytes, which t.TempDir() — under a long
// $TMPDIR or subtest name — can exceed. Fixed under /tmp, not $TMPDIR.
func shortTempDir(t *testing.T) string {
	t.Helper()
	dir, err := os.MkdirTemp("/tmp", "ta2477")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = os.RemoveAll(dir) })
	return dir
}

// withinBound runs fn and fails the test if it has not returned in time.
// It returns how long fn took.
func withinBound(t *testing.T, what string, fn func()) time.Duration {
	t.Helper()
	start := time.Now()
	done := make(chan struct{})
	go func() { fn(); close(done) }()
	select {
	case <-done:
		return time.Since(start)
	case <-time.After(5 * time.Second):
		t.Fatalf("%s did not return within 5s on a non-regular tenant file", what)
		return 0
	}
}

func TestWriteScopeMeta_NonRegularTenantFileResolvesUnlabeled(t *testing.T) {
	t.Parallel()
	dir := testutil.ConfigDir(t, nil)
	mkfifoTenantFile(t, dir, nonRegularTenantID)

	var env, domain string
	withinBound(t, "WriteScopeMeta", func() {
		env, domain = WriteScopeMeta(newTestDeps(dir))(nonRegularTenantID)
	})
	if env != "" || domain != "" {
		t.Errorf("WriteScopeMeta = (%q, %q), want the unlabeled pair", env, domain)
	}
}

func TestRequireOrgWrite_NonRegularTenantFileCompletes(t *testing.T) {
	t.Parallel()
	dir := testutil.ConfigDir(t, nil)
	mkfifoTenantFile(t, dir, nonRegularTenantID)

	mgr := newRBACManager(t, `groups:
  - name: writers
    tenants: ["*"]
    permissions: [read, write]
`)
	d := &Deps{ConfigDir: dir, Writer: newTestWriter(dir), RBAC: mgr}
	allowed := false
	h := wrapWithRBACMiddleware(func(w http.ResponseWriter, r *http.Request) {
		_, allowed = requireOrgWriteAt(w, r, d, nonRegularTenantID, rbac.PermWrite)
	}, mgr, rbac.PermWrite, PathID)

	req := testutil.ChiRequest("PUT", "/api/v1/tenants/"+nonRegularTenantID, "id", nonRegularTenantID, nil)
	req.Header.Set("X-Forwarded-Email", "op@example.com")
	req.Header.Set("X-Forwarded-Groups", "writers")
	w := httptest.NewRecorder()
	withinBound(t, "requireOrgWriteAt", func() { h.ServeHTTP(w, req) })
	if !allowed {
		t.Errorf("requireOrgWriteAt denied an unrestricted writer: %d %s", w.Code, w.Body.String())
	}
}

// nonRegularFixture is a git-backed conf.d holding one regular tenant and one
// tenant whose file is a non-regular entry, served through the RBAC
// middleware (the writer needs the request's author email) in direct write
// mode.
type nonRegularFixture struct {
	dir string
	d   *Deps
	mgr *rbac.Manager
}

func newNonRegularFixture(t *testing.T, makeEntry func(t *testing.T, dir, tenantID string)) *nonRegularFixture {
	t.Helper()
	dir := shortTempDir(t)
	if err := os.WriteFile(filepath.Join(dir, regularTenantID+".yaml"),
		[]byte("tenants:\n  "+regularTenantID+":\n    _silent_mode: \"warning\"\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	testutil.InitGitRepo(t, dir)
	makeEntry(t, dir, nonRegularTenantID)
	mgr := newRBACManager(t, `groups:
  - name: admins
    tenants: ["*"]
    permissions: [read, write, admin]
`)
	d := &Deps{
		Writer:    gitopstest.NewWriter(dir, dir),
		WriteMode: WriteModeDirect,
		ConfigDir: dir,
		RBAC:      mgr,
	}
	return &nonRegularFixture{dir: dir, d: d, mgr: mgr}
}

func (f *nonRegularFixture) serve(t *testing.T, h http.HandlerFunc, perm rbac.Permission,
	method, path, tenantID, body string) (*httptest.ResponseRecorder, time.Duration) {
	t.Helper()
	return f.serveWithBaseHash(t, h, perm, method, path, tenantID, "", body)
}

// serveWithBaseHash is serve with baseHash sent as the X-DA-Base-Hash header
// (#4800); baseHash "" sends no header.
func (f *nonRegularFixture) serveWithBaseHash(t *testing.T, h http.HandlerFunc, perm rbac.Permission,
	method, path, tenantID, baseHash, body string) (*httptest.ResponseRecorder, time.Duration) {
	t.Helper()
	req := testutil.ChiRequest(method, path, "id", tenantID, bytes.NewBufferString(body))
	req.Header.Set("X-Forwarded-Email", "op@example.com")
	req.Header.Set("X-Forwarded-Groups", "admins")
	if baseHash != "" {
		req.Header.Set(BaseHashHeader, baseHash)
	}
	w := httptest.NewRecorder()
	took := withinBound(t, method+" "+path, func() {
		wrapWithRBACMiddleware(h, f.mgr, perm, PathID).ServeHTTP(w, req)
	})
	return w, took
}

// state is what a refused write must leave untouched: git HEAD and every
// top-level conf.d entry's name, (lstat) type and size — so a commit, a
// replaced entry or a new file all show up.
func (f *nonRegularFixture) state(t *testing.T) string {
	t.Helper()
	out, err := exec.Command("git", "-C", f.dir, "rev-parse", "HEAD").Output()
	if err != nil {
		t.Fatalf("git rev-parse HEAD: %v", err)
	}
	var b strings.Builder
	b.WriteString("HEAD " + strings.TrimSpace(string(out)) + "\n")
	entries, err := os.ReadDir(f.dir)
	if err != nil {
		t.Fatalf("read conf.d: %v", err)
	}
	for _, e := range entries {
		if e.Name() == ".git" {
			continue
		}
		fi, err := e.Info()
		if err != nil {
			t.Fatalf("lstat %s: %v", e.Name(), err)
		}
		fmt.Fprintf(&b, "%s %v %d\n", e.Name(), fi.Mode().Type(), fi.Size())
	}
	return b.String()
}

func (f *nonRegularFixture) assertNothingWritten(t *testing.T, before string) {
	t.Helper()
	if after := f.state(t); after != before {
		t.Errorf("refused write changed state:\nbefore:\n%safter:\n%s", before, after)
	}
}

// assertNotRegularRefusal checks the immediate 409 that names the reason.
func (f *nonRegularFixture) assertNotRegularRefusal(t *testing.T, w *httptest.ResponseRecorder, took time.Duration) {
	t.Helper()
	if took >= immediate {
		t.Errorf("answered after %v, want under %v", took, immediate)
	}
	if w.Code != http.StatusConflict {
		t.Fatalf("status = %d, want 409: %s", w.Code, w.Body.String())
	}
	if strings.Contains(w.Body.String(), f.dir) {
		t.Errorf("error body carries the server path: %s", w.Body.String())
	}
	var body map[string]any
	if err := json.Unmarshal(w.Body.Bytes(), &body); err != nil {
		t.Fatalf("body is not JSON: %v: %s", err, w.Body.String())
	}
	if body["code"] != string(errcode.TenantConfigNotLoadable) {
		t.Errorf("code = %v, want %s", body["code"], errcode.TenantConfigNotLoadable)
	}
	if body["config_error"] != "not_regular_file" || body["tenant_id"] != nonRegularTenantID {
		t.Errorf("config_error/tenant_id = %v/%v, want not_regular_file/%s",
			body["config_error"], body["tenant_id"], nonRegularTenantID)
	}
	if msg, _ := body["error"].(string); !strings.Contains(msg, "not a regular file") {
		t.Errorf("error message does not name the reason: %q", msg)
	}
}

func putTenantBody(tenantID string) string {
	return "tenants:\n  " + tenantID + ":\n    _silent_mode: \"critical\"\n"
}

// assertOtherTenantRefusedWholeTree is a PUT to another tenant on the same
// Writer. #2939 (ADR-203 §4): the tree after that write still holds the
// special file, which the route generator refuses, so the write is refused —
// at once (no conf.d walk blocks on the entry, nor was one left blocked by
// the refused request), with 500 TENANT_STORE_FAULT (#2939 D3c: a special
// file is the server's storage, not content git holds), and nothing is
// written.
func (f *nonRegularFixture) assertOtherTenantRefusedWholeTree(t *testing.T) {
	t.Helper()
	before := f.state(t)
	w, took := f.serve(t, afterGET(PutTenant, f.d).ServeHTTP, rbac.PermWrite,
		"PUT", "/api/v1/tenants/"+regularTenantID, regularTenantID, putTenantBody(regularTenantID))
	if took >= immediate {
		t.Errorf("answered after %v, want under %v", took, immediate)
	}
	if w.Code != http.StatusInternalServerError || !strings.Contains(w.Body.String(), string(errcode.TenantStoreFault)) {
		t.Fatalf("PUT to another tenant after the refusal = %d, want 500 %s: %s",
			w.Code, errcode.TenantStoreFault, w.Body.String())
	}
	f.assertNothingWritten(t, before)
}

func TestPutTenant_NonRegularTenantFileRefusedAtOnce(t *testing.T) {
	t.Parallel()
	for _, kind := range nonRegularKinds {
		t.Run(kind.name, func(t *testing.T) {
			t.Parallel()
			f := newNonRegularFixture(t, kind.make)
			before := f.state(t)

			w, took := f.serve(t, PutTenant(f.d).ServeHTTP, rbac.PermWrite,
				"PUT", "/api/v1/tenants/"+nonRegularTenantID, nonRegularTenantID, putTenantBody(nonRegularTenantID))
			f.assertNotRegularRefusal(t, w, took)
			f.assertNothingWritten(t, before)
			f.assertOtherTenantRefusedWholeTree(t)
		})
	}
}

func TestPutTenantCustomAlerts_NonRegularTenantFileRefusedAtOnce(t *testing.T) {
	t.Parallel()
	for _, kind := range nonRegularKinds {
		t.Run(kind.name, func(t *testing.T) {
			t.Parallel()
			f := newNonRegularFixture(t, kind.make)
			before := f.state(t)

			w, took := f.serveWithBaseHash(t, PutTenantCustomAlerts(f.d).ServeHTTP, rbac.PermWrite,
				"PUT", "/api/v1/tenants/"+nonRegularTenantID+"/custom-alerts", nonRegularTenantID,
				"0000000000000000", `{"custom_alerts":[]}`)
			f.assertNotRegularRefusal(t, w, took)
			f.assertNothingWritten(t, before)
		})
	}
}

func TestGetTenant_NonRegularTenantFileRefusedAtOnce(t *testing.T) {
	t.Parallel()
	for _, kind := range nonRegularKinds {
		t.Run(kind.name, func(t *testing.T) {
			t.Parallel()
			f := newNonRegularFixture(t, kind.make)

			w, took := f.serve(t, GetTenant(f.d), rbac.PermRead,
				"GET", "/api/v1/tenants/"+nonRegularTenantID, nonRegularTenantID, "")
			f.assertNotRegularRefusal(t, w, took)
		})
	}
}
