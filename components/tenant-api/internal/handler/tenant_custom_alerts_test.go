package handler

import (
	"bytes"
	"encoding/json"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/testutil"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

const caDefaults = "defaults:\n  mysql_connections: 80\n"

const caTenantYAML = `# owner: payments-team
tenants:
  db-a:
    mysql_connections: "70"  # baseline
`

const caWriteRBAC = `groups:
  - name: dba
    tenants: ["db-a"]
    permissions: [read, write]
`

// caWriteRBACWithZ is caWriteRBAC plus read on db-z, the tenant the
// shared-file fixtures put next to db-a: GET shows such a file only to a
// caller who may read every tenant it declares (#3050).
const caWriteRBACWithZ = caWriteRBAC + `  - name: dba
    tenants: ["db-z"]
    permissions: [read]
`

// putCustomAlerts sends bodyJSON to PUT .../custom-alerts with baseHash in
// the X-DA-Base-Hash header (#4800); baseHash "" sends no header at all.
func putCustomAlerts(t *testing.T, deps *Deps, tenantID, baseHash, bodyJSON, email string, groups []string) *http.Response {
	t.Helper()
	req := testutil.ChiRequest("PUT", "/api/v1/tenants/"+tenantID+"/custom-alerts", "id", tenantID,
		bytes.NewBufferString(bodyJSON))

	req.Header.Set("Content-Type", "application/json")
	if baseHash != "" {
		req.Header.Set(BaseHashHeader, baseHash)
	}
	w := servePopulatingRBAC(t, PutTenantCustomAlerts(deps).ServeHTTP, req, email, groups)
	return w.Result()
}

func readBody(resp *http.Response) (string, error) {
	b, err := io.ReadAll(resp.Body)
	return string(b), err
}

// snapshotFile reads path before the request, so a refusal test compares the
// file against what was really on disk, not against a fixture constant.
func snapshotFile(t *testing.T, path string) []byte {
	t.Helper()
	b, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read %s before the request: %v", path, err)
	}
	return b
}

// assertFileUnchanged fails unless path still holds exactly before. A refused
// write must leave the tenant file byte-identical: checking only that a key is
// absent passes a handler that answers 400 but empties or rewrites the file
// anyway (#4371).
func assertFileUnchanged(t *testing.T, path string, before []byte) {
	t.Helper()
	after, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read %s after the refused write: %v", path, err)
	}
	if !bytes.Equal(after, before) {
		t.Errorf("refused write changed %s:\n--- before (%d bytes)\n%s\n--- after (%d bytes)\n%s",
			filepath.Base(path), len(before), before, len(after), after)
	}
}

func TestPutCustomAlerts_AddPreservesComments(t *testing.T) {
	t.Parallel()
	dir := testutil.ConfigDir(t, map[string]string{"db-a.yaml": caTenantYAML, "_defaults.yaml": caDefaults})
	testutil.InitGitRepo(t, dir)
	deps := &Deps{ConfigDir: dir, Writer: newTestWriter(dir), RBAC: newRBACManager(t, caWriteRBAC)}

	h := cfg.ComputeSourceHash([]byte(caTenantYAML))
	body := `{"custom_alerts":[{"recipe":"threshold","name":"queue_high","metric":"queue_depth","threshold":"1000","window":"5m"}]}`
	resp := putCustomAlerts(t, deps, "db-a", h, body, "alice@example.com", []string{"dba"})
	if resp.StatusCode != http.StatusOK {
		b, _ := readBody(resp)
		t.Fatalf("status = %d, want 200; body: %s", resp.StatusCode, b)
	}
	out, _ := os.ReadFile(filepath.Join(dir, "db-a.yaml"))
	s := string(out)
	if !strings.Contains(s, "# owner: payments-team") || !strings.Contains(s, "# baseline") {
		t.Errorf("comments must survive the AST merge:\n%s", s)
	}
	if !strings.Contains(s, "_custom_alerts") || !strings.Contains(s, "queue_high") {
		t.Errorf("recipe not written:\n%s", s)
	}
	if !strings.Contains(s, `mysql_connections: "70"`) {
		t.Errorf("sibling key dropped:\n%s", s)
	}
}

func TestPutCustomAlerts_EmptyDeletesKey(t *testing.T) {
	t.Parallel()
	withAlert := `# keep me
tenants:
  db-a:
    mysql_connections: "70"
    _custom_alerts:
      - recipe: threshold
        name: x
        metric: m
        threshold: "1"
        window: 5m
`
	dir := testutil.ConfigDir(t, map[string]string{"db-a.yaml": withAlert, "_defaults.yaml": caDefaults})
	testutil.InitGitRepo(t, dir)
	deps := &Deps{ConfigDir: dir, Writer: newTestWriter(dir), RBAC: newRBACManager(t, caWriteRBAC)}

	h := cfg.ComputeSourceHash([]byte(withAlert))
	resp := putCustomAlerts(t, deps, "db-a", h, `{"custom_alerts":[]}`, "alice@example.com", []string{"dba"})
	if resp.StatusCode != http.StatusOK {
		b, _ := readBody(resp)
		t.Fatalf("status = %d, want 200; body: %s", resp.StatusCode, b)
	}
	out, _ := os.ReadFile(filepath.Join(dir, "db-a.yaml"))
	if strings.Contains(string(out), "_custom_alerts") {
		t.Errorf("empty array must delete the key:\n%s", out)
	}
	if !strings.Contains(string(out), "# keep me") {
		t.Errorf("deleting must not disturb comments:\n%s", out)
	}
}

func TestPutCustomAlerts_BaseHashMismatch409(t *testing.T) {
	t.Parallel()
	dir := testutil.ConfigDir(t, map[string]string{"db-a.yaml": caTenantYAML, "_defaults.yaml": caDefaults})
	testutil.InitGitRepo(t, dir)
	deps := &Deps{ConfigDir: dir, Writer: newTestWriter(dir), RBAC: newRBACManager(t, caWriteRBAC)}
	path := filepath.Join(dir, "db-a.yaml")
	before := snapshotFile(t, path)

	body := `{"custom_alerts":[{"recipe":"threshold","name":"q","metric":"m","threshold":"1","window":"5m"}]}`
	resp := putCustomAlerts(t, deps, "db-a", "deadbeefdeadbeef", body, "alice@example.com", []string{"dba"})
	if resp.StatusCode != http.StatusConflict {
		t.Fatalf("status = %d, want 409 on base hash mismatch", resp.StatusCode)
	}
	assertFileUnchanged(t, path, before)
}

func TestPutCustomAlerts_MatchingBaseHashSucceeds(t *testing.T) {
	t.Parallel()
	dir := testutil.ConfigDir(t, map[string]string{"db-a.yaml": caTenantYAML, "_defaults.yaml": caDefaults})
	testutil.InitGitRepo(t, dir)
	deps := &Deps{ConfigDir: dir, Writer: newTestWriter(dir), RBAC: newRBACManager(t, caWriteRBAC)}
	hash := cfg.ComputeSourceHash([]byte(caTenantYAML))

	body := `{"custom_alerts":[{"recipe":"threshold","name":"q","metric":"m","threshold":"1","window":"5m"}]}`
	resp := putCustomAlerts(t, deps, "db-a", hash, body, "alice@example.com", []string{"dba"})
	if resp.StatusCode != http.StatusOK {
		b, _ := readBody(resp)
		t.Fatalf("status = %d, want 200 with matching base hash; body: %s", resp.StatusCode, b)
	}
	// G3: the response returns a fresh source_hash (the client's next X-DA-Base-Hash).
	// Lock the exact contract: it must equal the hash of the post-write file
	// (and therefore differ from the consumed input hash).
	b, _ := readBody(resp)
	var pr PutCustomAlertsResponse
	if err := json.Unmarshal([]byte(b), &pr); err != nil {
		t.Fatalf("response not JSON: %v; body: %s", err, b)
	}
	out, _ := os.ReadFile(filepath.Join(dir, "db-a.yaml"))
	if want := cfg.ComputeSourceHash(out); pr.SourceHash != want {
		t.Errorf("response source_hash = %q, want %q (hash of post-write file)", pr.SourceHash, want)
	}
	if pr.SourceHash == hash {
		t.Errorf("response source_hash must differ from the consumed base hash %q", hash)
	}
}

// Reef 4 "pre-existing poison" — a hand-written bad recipe already in the file
// must surface (by name) when the tenant adds a perfectly valid new one, so the
// UI can point at the offending rule rather than reject opaquely.
func TestPutCustomAlerts_PreExistingPoisonLocatable(t *testing.T) {
	t.Parallel()
	poisoned := `tenants:
  db-a:
    mysql_connections: "70"
    _custom_alerts:
      - recipe: threshold
        name: legacy_bad
        metric: "a:b:c"
        threshold: "1"
        window: 5m
`
	dir := testutil.ConfigDir(t, map[string]string{"db-a.yaml": poisoned, "_defaults.yaml": caDefaults})
	testutil.InitGitRepo(t, dir)
	deps := &Deps{ConfigDir: dir, Writer: newTestWriter(dir), RBAC: newRBACManager(t, caWriteRBAC)}
	h := cfg.ComputeSourceHash([]byte(poisoned))
	path := filepath.Join(dir, "db-a.yaml")
	before := snapshotFile(t, path)

	// client adds a VALID recipe but resends the array incl the bad legacy one
	body := `{"custom_alerts":[` +
		`{"recipe":"threshold","name":"legacy_bad","metric":"a:b:c","threshold":"1","window":"5m"},` +
		`{"recipe":"threshold","name":"good_new","metric":"queue_depth","threshold":"100:warning","window":"5m"}]}`
	resp := putCustomAlerts(t, deps, "db-a", h, body, "alice@example.com", []string{"dba"})
	if resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("status = %d, want 400 (the pre-existing bad recipe blocks the write)", resp.StatusCode)
	}
	b, _ := readBody(resp)
	if !strings.Contains(b, "legacy_bad") && !strings.Contains(b, "a:b:c") {
		t.Errorf("400 violations must locate the offending pre-existing recipe; body: %s", b)
	}
	assertFileUnchanged(t, path, before)
}

func TestPutCustomAlerts_InvalidRecipe400WithViolations(t *testing.T) {
	t.Parallel()
	dir := testutil.ConfigDir(t, map[string]string{"db-a.yaml": caTenantYAML, "_defaults.yaml": caDefaults})
	testutil.InitGitRepo(t, dir)
	deps := &Deps{ConfigDir: dir, Writer: newTestWriter(dir), RBAC: newRBACManager(t, caWriteRBAC)}

	path := filepath.Join(dir, "db-a.yaml")
	before := snapshotFile(t, path)

	// bad metric (colon → recording-rule reference, rejected by the validator)
	h := cfg.ComputeSourceHash([]byte(caTenantYAML))
	body := `{"custom_alerts":[{"recipe":"threshold","name":"bad","metric":"a:b:c","threshold":"1","window":"5m"}]}`
	resp := putCustomAlerts(t, deps, "db-a", h, body, "alice@example.com", []string{"dba"})
	if resp.StatusCode != http.StatusBadRequest {
		b, _ := readBody(resp)
		t.Fatalf("status = %d, want 400 for invalid recipe; body: %s", resp.StatusCode, b)
	}
	b, _ := readBody(resp)
	if !strings.Contains(b, "violations") {
		t.Errorf("400 must carry structured violations (Reef 4); body: %s", b)
	}
	// the bad recipe must NOT have been written — nor anything else
	assertFileUnchanged(t, path, before)
}

func TestPutCustomAlerts_NotFound404(t *testing.T) {
	t.Parallel()
	// RBAC grants write on any tenant ("*"); the file simply doesn't exist.
	dir := testutil.ConfigDir(t, map[string]string{})
	deps := &Deps{ConfigDir: dir, Writer: newTestWriter(dir), RBAC: newRBACManager(t, `groups:
  - name: all
    tenants: ["*"]
    permissions: [read, write]
`)}
	body := `{"custom_alerts":[{"recipe":"threshold","name":"q","metric":"m","threshold":"1","window":"5m"}]}`
	// A well-formed hash: a malformed one is a 400 before the tenant is looked up (#4800).
	resp := putCustomAlerts(t, deps, "ghost", "0000000000000000", body, "alice@example.com", []string{"all"})
	if resp.StatusCode != http.StatusNotFound {
		t.Fatalf("status = %d, want 404 for nonexistent tenant", resp.StatusCode)
	}
}

func TestPutCustomAlerts_AbsentFieldRejected(t *testing.T) {
	t.Parallel()
	// self-review F1: an absent custom_alerts must NOT be read as delete-all.
	dir := testutil.ConfigDir(t, map[string]string{"db-a.yaml": caTenantYAML, "_defaults.yaml": caDefaults})
	testutil.InitGitRepo(t, dir)
	deps := &Deps{ConfigDir: dir, Writer: newTestWriter(dir), RBAC: newRBACManager(t, caWriteRBAC)}

	path := filepath.Join(dir, "db-a.yaml")
	before := snapshotFile(t, path)

	h := cfg.ComputeSourceHash([]byte(caTenantYAML))
	resp := putCustomAlerts(t, deps, "db-a", h, `{}`, "alice@example.com", []string{"dba"})
	if resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("status = %d, want 400 when custom_alerts is absent (must not silently delete)", resp.StatusCode)
	}
	assertFileUnchanged(t, path, before)
}

func TestPutCustomAlerts_MissingBaseHashRejected(t *testing.T) {
	t.Parallel()
	// self-review F2: the X-DA-Base-Hash header is required (OCC is the safe default).
	dir := testutil.ConfigDir(t, map[string]string{"db-a.yaml": caTenantYAML, "_defaults.yaml": caDefaults})
	testutil.InitGitRepo(t, dir)
	deps := &Deps{ConfigDir: dir, Writer: newTestWriter(dir), RBAC: newRBACManager(t, caWriteRBAC)}

	path := filepath.Join(dir, "db-a.yaml")
	before := snapshotFile(t, path)

	resp := putCustomAlerts(t, deps, "db-a", "", `{"custom_alerts":[]}`, "alice@example.com", []string{"dba"})
	if resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("status = %d, want 400 when X-DA-Base-Hash is missing", resp.StatusCode)
	}
	assertFileUnchanged(t, path, before)
}

func TestPutCustomAlerts_PRMode501(t *testing.T) {
	t.Parallel()
	dir := testutil.ConfigDir(t, map[string]string{"db-a.yaml": caTenantYAML, "_defaults.yaml": caDefaults})
	deps := &Deps{ConfigDir: dir, Writer: newTestWriter(dir), RBAC: newRBACManager(t, caWriteRBAC), WriteMode: WriteModePRGitHub,
		PRClient: &mockPlatformClient{}, PRTracker: &mockPlatformTracker{}}
	path := filepath.Join(dir, "db-a.yaml")
	before := snapshotFile(t, path)

	body := `{"custom_alerts":[{"recipe":"threshold","name":"q","metric":"m","threshold":"1","window":"5m"}]}`
	// A well-formed request (#4821: the required X-DA-Base-Hash is judged by
	// the route first), so the 501 is the handler's.
	resp := putCustomAlerts(t, deps, "db-a", "0000000000000000", body, "alice@example.com", []string{"dba"})
	if resp.StatusCode != http.StatusNotImplemented {
		t.Fatalf("status = %d, want 501 in PR write-back mode", resp.StatusCode)
	}
	assertFileUnchanged(t, path, before)
}

// #1017: a JSON-number quantile must be rejected 400 BEFORE the merge — a bare
// YAML number in conf.d is read differently by the Go exporter and the Python
// compiler (recipe_id parity → silently muted alert), and the conf.d schema CI
// gate (quantile type: string) would reject the committed file anyway.
func TestPutCustomAlerts_NumberQuantileRejected400(t *testing.T) {
	t.Parallel()
	dir := testutil.ConfigDir(t, map[string]string{"db-a.yaml": caTenantYAML, "_defaults.yaml": caDefaults})
	testutil.InitGitRepo(t, dir)
	deps := &Deps{ConfigDir: dir, Writer: newTestWriter(dir), RBAC: newRBACManager(t, caWriteRBAC)}
	path := filepath.Join(dir, "db-a.yaml")
	before := snapshotFile(t, path)

	h := cfg.ComputeSourceHash([]byte(caTenantYAML))
	body := `{"custom_alerts":[{"recipe":"p99_latency","name":"p99_slow",` +
		`"metric":"http_request_duration_seconds","quantile":0.99,"threshold":"2:warning","window":"5m"}]}`
	resp := putCustomAlerts(t, deps, "db-a", h, body, "alice@example.com", []string{"dba"})
	if resp.StatusCode != http.StatusBadRequest {
		b, _ := readBody(resp)
		t.Fatalf("status = %d, want 400 for a JSON-number quantile; body: %s", resp.StatusCode, b)
	}
	b, _ := readBody(resp)
	if !strings.Contains(b, "quantile") || !strings.Contains(b, "_custom_alerts[0]") {
		t.Errorf("400 must carry a locatable quantile violation; body: %s", b)
	}
	// nothing must have been written
	assertFileUnchanged(t, path, before)
}

// #1017 companion: the happy path — a STRING quantile is accepted and lands in
// conf.d QUOTED (yaml.v3 auto-quotes a number-looking !!str), so both language
// readers see the same text.
func TestPutCustomAlerts_StringQuantileWrittenQuoted(t *testing.T) {
	t.Parallel()
	dir := testutil.ConfigDir(t, map[string]string{"db-a.yaml": caTenantYAML, "_defaults.yaml": caDefaults})
	testutil.InitGitRepo(t, dir)
	deps := &Deps{ConfigDir: dir, Writer: newTestWriter(dir), RBAC: newRBACManager(t, caWriteRBAC)}

	h := cfg.ComputeSourceHash([]byte(caTenantYAML))
	body := `{"custom_alerts":[{"recipe":"p99_latency","name":"p99_slow",` +
		`"metric":"http_request_duration_seconds","quantile":"0.990","threshold":"2:warning","window":"5m"}]}`
	resp := putCustomAlerts(t, deps, "db-a", h, body, "alice@example.com", []string{"dba"})
	if resp.StatusCode != http.StatusOK {
		b, _ := readBody(resp)
		t.Fatalf("status = %d, want 200 for a string quantile; body: %s", resp.StatusCode, b)
	}
	out, _ := os.ReadFile(filepath.Join(dir, "db-a.yaml"))
	if !strings.Contains(string(out), `quantile: "0.990"`) {
		t.Errorf("string quantile must be written quoted (parity contract):\n%s", out)
	}
}

// #4289: a selector value Prometheus cannot load — a selectors_re value that
// does not compile, or U+FFFD — is refused 400 with a locatable violation.
// Merged, it would make the rule manager refuse every rule file and keep the
// previous set. (An invalid UTF-8 byte, which encoding/json used to turn into
// U+FFFD, is refused before decoding since #4722:
// TestPutCustomAlerts_OneReadingOfTheBody.)
func TestPutCustomAlerts_UnloadableSelectorValueRejected400(t *testing.T) {
	t.Parallel()
	cases := map[string]struct{ selectors, want string }{
		"regex does not compile": {`"selectors_re":{"job":"(unclosed"}`, "not a valid regular expression"},
		"U+FFFD, escaped":        {`"selectors":{"job":"a\ufffdb"}`, "U+FFFD"},
		"U+FFFD, as itself":      {`"selectors":{"job":"a�b"}`, "U+FFFD"},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			dir := testutil.ConfigDir(t, map[string]string{"db-a.yaml": caTenantYAML, "_defaults.yaml": caDefaults})
			testutil.InitGitRepo(t, dir)
			deps := &Deps{ConfigDir: dir, Writer: newTestWriter(dir), RBAC: newRBACManager(t, caWriteRBAC)}
			path := filepath.Join(dir, "db-a.yaml")
			before := snapshotFile(t, path)

			h := cfg.ComputeSourceHash([]byte(caTenantYAML))
			body := `{"custom_alerts":[{"recipe":"rate","name":"r",` +
				`"metric":"http_requests_total",` + c.selectors + `,"op":">","threshold":"1:warning","window":"5m"}]}`
			resp := putCustomAlerts(t, deps, "db-a", h, body, "alice@example.com", []string{"dba"})
			b, _ := readBody(resp)
			if resp.StatusCode != http.StatusBadRequest {
				t.Fatalf("status = %d, want 400; body: %s", resp.StatusCode, b)
			}
			if !strings.Contains(b, c.want) || !strings.Contains(b, "_custom_alerts[0]") {
				t.Errorf("400 must carry a locatable %q violation; body: %s", c.want, b)
			}
			assertFileUnchanged(t, path, before)
		})
	}
}
