package main

// ============================================================
// Simulate primitive tests (v2.8.0 Phase .c C-7a + C-7b)
// ============================================================
//
// Three layers:
//   1. config.SimulateEffective unit tests — basic merge / chain ordering /
//      error paths (no HTTP).
//   2. simulateHandler HTTP tests — request shape, error codes,
//      content-type contract.
//   3. **Parity gate** — TestSimulate_VsCommitted_ParityHash writes the
//      same bytes to disk under a tmp dir, lets ConfigManager.Load commit
//      their merged_hash, then calls config.SimulateEffective with the
//      identical bytes and asserts the committed MergedHash and
//      DefaultsChain length, and config.ResolveEffective's SourceHash,
//      MergedHash and effective Config map, are byte-identical. This is
//      the contract Phase .c relies on: a /simulate response is the same
//      thing /effective will produce after the caller commits.

import (
	"bytes"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path"
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	"github.com/vencil/threshold-exporter/internal/testutil"
	"github.com/vencil/threshold-exporter/pkg/config"
)

// --- Layer 1: config.SimulateEffective unit tests ---------------------------

func TestSimulate_BasicHierarchy(t *testing.T) {
	t.Parallel()
	defaults := []byte("defaults:\n  mysql_connections: 80\n  cpu_threshold: 75\n")
	tenantBytes := []byte("tenants:\n  tenant-a:\n    mysql_connections: \"90\"\n")

	resp, err := config.SimulateEffective(config.SimulateRequest{
		TenantID:          "tenant-a",
		TenantYAML:        tenantBytes,
		DefaultsChainYAML: [][]byte{defaults},
	})
	if err != nil {
		t.Fatalf("config.SimulateEffective: %v", err)
	}
	if resp.TenantID != "tenant-a" {
		t.Errorf("TenantID = %q, want tenant-a", resp.TenantID)
	}
	if len(resp.SourceHash) != 16 {
		t.Errorf("SourceHash len = %d, want 16", len(resp.SourceHash))
	}
	if len(resp.MergedHash) != 16 {
		t.Errorf("MergedHash len = %d, want 16", len(resp.MergedHash))
	}
	if len(resp.DefaultsChain) != 1 {
		t.Errorf("DefaultsChain len = %d, want 1", len(resp.DefaultsChain))
	}
	if got := resp.Config["mysql_connections"]; got != "90" {
		t.Errorf("mysql_connections = %v (%T), want \"90\" (tenant override)", got, got)
	}
	if got := resp.Config["cpu_threshold"]; got != 75 {
		// cpu_threshold inherited from defaults; integer literal stays int.
		t.Errorf("cpu_threshold = %v (%T), want 75 (inherited)", got, got)
	}
}

func TestSimulate_NoDefaults(t *testing.T) {
	t.Parallel()
	tenantBytes := []byte("tenants:\n  tenant-flat:\n    cpu_threshold: 80\n")
	resp, err := config.SimulateEffective(config.SimulateRequest{
		TenantID:   "tenant-flat",
		TenantYAML: tenantBytes,
	})
	if err != nil {
		t.Fatalf("config.SimulateEffective: %v", err)
	}
	if len(resp.DefaultsChain) != 0 {
		t.Errorf("DefaultsChain should be empty, got %v", resp.DefaultsChain)
	}
	if got := resp.Config["cpu_threshold"]; got != 80 {
		t.Errorf("cpu_threshold = %v, want 80", got)
	}
}

func TestSimulate_DeepChainOrdering(t *testing.T) {
	t.Parallel()
	// L0 sets X=1, L1 sets X=2, tenant overrides X=3 → expect X=3.
	// Also: L0 sets Y=10, L1 inherits but overrides Z=20 → tenant
	// inherits Y=10 from L0 and Z=20 from L1.
	l0 := []byte("defaults:\n  X: 1\n  Y: 10\n")
	l1 := []byte("defaults:\n  X: 2\n  Z: 20\n")
	tenantBytes := []byte("tenants:\n  t1:\n    X: 3\n")

	resp, err := config.SimulateEffective(config.SimulateRequest{
		TenantID:          "t1",
		TenantYAML:        tenantBytes,
		DefaultsChainYAML: [][]byte{l0, l1},
	})
	if err != nil {
		t.Fatalf("config.SimulateEffective: %v", err)
	}
	if got := resp.Config["X"]; got != 3 {
		t.Errorf("X = %v, want 3 (tenant)", got)
	}
	if got := resp.Config["Y"]; got != 10 {
		t.Errorf("Y = %v, want 10 (L0)", got)
	}
	if got := resp.Config["Z"]; got != 20 {
		t.Errorf("Z = %v, want 20 (L1)", got)
	}
	if len(resp.DefaultsChain) != 2 {
		t.Errorf("DefaultsChain len = %d, want 2", len(resp.DefaultsChain))
	}
}

func TestSimulate_TenantNotFound(t *testing.T) {
	t.Parallel()
	tenantBytes := []byte("tenants:\n  someone-else:\n    foo: 1\n")
	_, err := config.SimulateEffective(config.SimulateRequest{
		TenantID:   "missing",
		TenantYAML: tenantBytes,
	})
	if err != config.ErrSimulateTenantNotFound {
		t.Fatalf("err = %v, want config.ErrSimulateTenantNotFound", err)
	}
}

func TestSimulate_EmptyTenantID(t *testing.T) {
	t.Parallel()
	_, err := config.SimulateEffective(config.SimulateRequest{
		TenantYAML: []byte("tenants:\n  t1:\n    x: 1\n"),
	})
	if err == nil || !strings.Contains(err.Error(), "tenant_id is required") {
		t.Fatalf("err = %v, want tenant_id required", err)
	}
}

func TestSimulate_EmptyTenantYAML(t *testing.T) {
	t.Parallel()
	_, err := config.SimulateEffective(config.SimulateRequest{
		TenantID: "t1",
	})
	if err == nil || !strings.Contains(err.Error(), "tenant_yaml is required") {
		t.Fatalf("err = %v, want tenant_yaml required", err)
	}
}

func TestSimulate_MalformedTenantYAML(t *testing.T) {
	t.Parallel()
	_, err := config.SimulateEffective(config.SimulateRequest{
		TenantID:   "t1",
		TenantYAML: []byte("tenants:\n  t1:\n    [unclosed-bracket\n"),
	})
	if err == nil {
		t.Fatalf("err = nil, want parse failure")
	}
}

// --- Layer 2: simulateHandler HTTP tests -----------------------------

func TestSimulateHandler_Happy(t *testing.T) {
	t.Parallel()
	body := config.SimulateRequest{
		TenantID:          "tenant-a",
		TenantYAML:        []byte("tenants:\n  tenant-a:\n    cpu_threshold: 70\n"),
		DefaultsChainYAML: [][]byte{[]byte("defaults:\n  cpu_threshold: 50\n  mem: 80\n")},
	}
	bodyBytes, _ := json.Marshal(body)
	req := httptest.NewRequest(http.MethodPost, "/api/v1/tenants/simulate",
		bytes.NewReader(bodyBytes))
	rec := httptest.NewRecorder()
	simulateHandler()(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d body = %s", rec.Code, rec.Body.String())
	}
	if ct := rec.Header().Get("Content-Type"); ct != "application/json" {
		t.Errorf("Content-Type = %q", ct)
	}

	var resp config.SimulateResponse
	if err := json.NewDecoder(rec.Body).Decode(&resp); err != nil {
		t.Fatalf("decode resp: %v", err)
	}
	if resp.TenantID != "tenant-a" {
		t.Errorf("TenantID = %q", resp.TenantID)
	}
	if got := resp.Config["cpu_threshold"]; got != float64(70) && got != 70 {
		// JSON unmarshal turns numbers into float64; tolerate both.
		t.Errorf("cpu_threshold = %v, want 70 (tenant override)", got)
	}
}

func TestSimulateHandler_MethodNotAllowed(t *testing.T) {
	t.Parallel()
	req := httptest.NewRequest(http.MethodGet, "/api/v1/tenants/simulate", nil)
	rec := httptest.NewRecorder()
	simulateHandler()(rec, req)
	if rec.Code != http.StatusMethodNotAllowed {
		t.Errorf("GET status = %d, want 405", rec.Code)
	}
}

func TestSimulateHandler_BadJSON(t *testing.T) {
	t.Parallel()
	req := httptest.NewRequest(http.MethodPost, "/api/v1/tenants/simulate",
		strings.NewReader("not-json"))
	rec := httptest.NewRecorder()
	simulateHandler()(rec, req)
	if rec.Code != http.StatusBadRequest {
		t.Errorf("status = %d, want 400", rec.Code)
	}
}

func TestSimulateHandler_TenantNotFound(t *testing.T) {
	t.Parallel()
	body := config.SimulateRequest{
		TenantID:   "ghost",
		TenantYAML: []byte("tenants:\n  alive:\n    x: 1\n"),
	}
	bodyBytes, _ := json.Marshal(body)
	req := httptest.NewRequest(http.MethodPost, "/api/v1/tenants/simulate",
		bytes.NewReader(bodyBytes))
	rec := httptest.NewRecorder()
	simulateHandler()(rec, req)
	if rec.Code != http.StatusNotFound {
		t.Errorf("status = %d, want 404", rec.Code)
	}
}

func TestSimulateHandler_BodyTooLarge(t *testing.T) {
	t.Parallel()
	// Build an oversized payload: 2 MiB of tenant YAML padding.
	pad := strings.Repeat("a", 2<<20)
	body := config.SimulateRequest{
		TenantID:   "t1",
		TenantYAML: []byte("tenants:\n  t1:\n    note: \"" + pad + "\"\n"),
	}
	bodyBytes, _ := json.Marshal(body)
	req := httptest.NewRequest(http.MethodPost, "/api/v1/tenants/simulate",
		bytes.NewReader(bodyBytes))
	rec := httptest.NewRecorder()
	simulateHandler()(rec, req)
	if rec.Code != http.StatusRequestEntityTooLarge {
		t.Errorf("status = %d, want 413", rec.Code)
	}
}

func TestSimulateHandler_EmptyBody(t *testing.T) {
	t.Parallel()
	req := httptest.NewRequest(http.MethodPost, "/api/v1/tenants/simulate", nil)
	rec := httptest.NewRecorder()
	simulateHandler()(rec, req)
	if rec.Code != http.StatusBadRequest {
		t.Errorf("status = %d, want 400 for empty body (not 413)", rec.Code)
	}
	if !strings.Contains(rec.Body.String(), "empty request body") {
		t.Errorf("body = %q, want 'empty request body' marker", rec.Body.String())
	}
}

func TestSimulateHandler_MalformedDefaults(t *testing.T) {
	t.Parallel()
	// Defaults bytes that don't parse as YAML must surface as 400 from
	// the handler — the contract is "preview will fail the same way a
	// commit would fail".
	body := config.SimulateRequest{
		TenantID:          "t1",
		TenantYAML:        []byte("tenants:\n  t1:\n    x: 1\n"),
		DefaultsChainYAML: [][]byte{[]byte("defaults:\n  [unclosed\n")},
	}
	bodyBytes, _ := json.Marshal(body)
	req := httptest.NewRequest(http.MethodPost, "/api/v1/tenants/simulate",
		bytes.NewReader(bodyBytes))
	rec := httptest.NewRecorder()
	simulateHandler()(rec, req)
	if rec.Code != http.StatusBadRequest {
		t.Errorf("status = %d, want 400 for malformed defaults", rec.Code)
	}
}

// TestSimulateHandler_RejectsWhatTheExporterSkips: a payload the exporter
// would drop on load (#1981) is a 400 whose {error} names the rejected
// input — not a 200 previewing a commit that never takes effect.
func TestSimulateHandler_RejectsWhatTheExporterSkips(t *testing.T) {
	t.Parallel()
	const (
		l0     = "defaults:\n  mysql_connections: 80\n"
		tenant = "tenants:\n  t1:\n    mysql_connections: \"90\"\n"
	)
	cases := []struct {
		name     string
		tenant   string
		chain    []string
		wantName string
		tenantID string // "" = t1
	}{
		{"tenant body is a scalar", "tenants:\n  t1: 5\n", []string{l0}, "tenant_yaml", ""},
		{"tenant file defaults value is a mapping", "defaults:\n  mysql_connections:\n    nested: map\n" + tenant, []string{l0}, "tenant_yaml", ""},
		{"tenant file max_metrics_per_tenant is not an int", "max_metrics_per_tenant: abc\n" + tenant, []string{l0}, "tenant_yaml", ""},
		{"tenant file declares a non-UTF-8 tenant id", "tenants:\n  !!binary /w==: {}\n  t1: {}\n", []string{l0}, "tenant_yaml", ""},
		{"L0 defaults value is a mapping", tenant, []string{"defaults:\n  mysql_connections:\n    nested: map\n"}, "defaults_chain_yaml[0]", ""},
		// Precedence (#1981 SF3): a file the exporter would drop is a 400
		// even when tenant_id is also absent — before #1981 these were 404.
		{"broken tenant file AND tenant_id absent", "defaults:\n  mysql_connections: [1]\n" + tenant, []string{l0}, "tenant_yaml", "missing"},
		{"broken L0 AND tenant_id absent", tenant, []string{"defaults:\n  mysql_connections: [1]\n"}, "defaults_chain_yaml[0]", "missing"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			id := tc.tenantID
			if id == "" {
				id = "t1"
			}
			body := config.SimulateRequest{TenantID: id, TenantYAML: []byte(tc.tenant)}
			for _, c := range tc.chain {
				body.DefaultsChainYAML = append(body.DefaultsChainYAML, []byte(c))
			}
			bodyBytes, _ := json.Marshal(body)
			req := httptest.NewRequest(http.MethodPost, "/api/v1/tenants/simulate", bytes.NewReader(bodyBytes))
			rec := httptest.NewRecorder()
			simulateHandler()(rec, req)
			if rec.Code != http.StatusBadRequest {
				t.Fatalf("status = %d, want 400 (body %s)", rec.Code, rec.Body.String())
			}
			var got map[string]string
			if err := json.Unmarshal(rec.Body.Bytes(), &got); err != nil {
				t.Fatalf("body %q is not {error}: %v", rec.Body.String(), err)
			}
			if !strings.Contains(got["error"], tc.wantName) {
				t.Errorf("error = %q, want it to name %q", got["error"], tc.wantName)
			}
		})
	}
}

func TestSimulateHandler_UnknownField(t *testing.T) {
	t.Parallel()
	// DisallowUnknownFields surfaces typos in the request shape.
	req := httptest.NewRequest(http.MethodPost, "/api/v1/tenants/simulate",
		strings.NewReader(`{"tenant_id":"t1","tenant_yaml":"YQ==","oops":1}`))
	rec := httptest.NewRecorder()
	simulateHandler()(rec, req)
	if rec.Code != http.StatusBadRequest {
		t.Errorf("status = %d, want 400 for unknown field", rec.Code)
	}
}

// TestSimulateHandler_OneReading: each body is a valid request under plain
// encoding/json (a 200 before #4714 — the duplicate kept its LAST value, the
// upper-case name matched case-insensitively, the trailing value went
// unread); strictjson makes each a 400 that names where the body is wrong.
func TestSimulateHandler_OneReading(t *testing.T) {
	t.Parallel()
	yaml := `"dGVuYW50czoKICB0MToKICAgIHg6IDEK"` // tenants:\n  t1:\n    x: 1\n
	for _, tc := range []struct{ name, body, want string }{
		{"duplicate name", `{"tenant_id":"ghost","tenant_id":"t1","tenant_yaml":` + yaml + `}`,
			"$.tenant_id: name given twice"},
		{"case-only name", `{"TENANT_ID":"t1","tenant_yaml":` + yaml + `}`,
			"$.TENANT_ID: not a field of this request (names match case"},
		{"trailing value", `{"tenant_id":"t1","tenant_yaml":` + yaml + `} {}`,
			"$: data after the JSON value"},
		// #4722: encoding/json would read either as "t1\uFFFD".
		{"lone surrogate", `{"tenant_id":"t1\udc00","tenant_yaml":` + yaml + `}`,
			"$: an unpaired surrogate escape"},
		{"bytes that are not UTF-8", "{\"tenant_id\":\"t1\xff\",\"tenant_yaml\":" + yaml + "}",
			"$: not valid UTF-8 (byte 16)"},
	} {
		req := httptest.NewRequest(http.MethodPost, "/api/v1/tenants/simulate", strings.NewReader(tc.body))
		rec := httptest.NewRecorder()
		simulateHandler()(rec, req)
		if rec.Code != http.StatusBadRequest || !strings.Contains(rec.Body.String(), tc.want) {
			t.Errorf("%s: status %d body %s, want 400 containing %q", tc.name, rec.Code, rec.Body.String(), tc.want)
		}
	}
	// The same body without the defect is accepted — the rows above fail
	// for the defect, not for the YAML.
	req := httptest.NewRequest(http.MethodPost, "/api/v1/tenants/simulate",
		strings.NewReader(`{"tenant_id":"t1","tenant_yaml":`+yaml+`}`))
	rec := httptest.NewRecorder()
	simulateHandler()(rec, req)
	if rec.Code != http.StatusOK {
		t.Fatalf("control: status %d body %s, want 200", rec.Code, rec.Body.String())
	}
}

func TestSimulateHandler_WhitespaceBodyIsEmpty(t *testing.T) {
	t.Parallel()
	req := httptest.NewRequest(http.MethodPost, "/api/v1/tenants/simulate", strings.NewReader(" \n\t"))
	rec := httptest.NewRecorder()
	simulateHandler()(rec, req)
	if rec.Code != http.StatusBadRequest || !strings.Contains(rec.Body.String(), "empty request body") {
		t.Errorf("status %d body %s, want 400 empty request body", rec.Code, rec.Body.String())
	}
}

// --- Layer 3: Parity gate -------------------------------------------

// TestSimulate_VsCommitted_ParityHash is the contract Phase .c relies on:
// for a given (tenant.yaml, _defaults.yaml chain), the simulate path must
// produce the merged_hash and chain length the exporter commits for the
// same bytes on disk, and the SourceHash, MergedHash and effective Config
// that config.ResolveEffective (/effective) reads for them. If this drifts,
// /simulate stops being a useful preview of what would happen after
// commit, and the C-7a/C-7b design is broken.
//
// Intentionally exercises a non-trivial case: 2-level chain, tenant
// override at every level, plus a `_metadata` block in the tenant file
// (which must be stripped by both paths).
func TestSimulate_VsCommitted_ParityHash(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()

	// Layout:
	//   <dir>/_defaults.yaml             (L0 - flat block, no `defaults:` wrapper)
	//   <dir>/team-a/_defaults.yaml      (L1 - wrapped form)
	//   <dir>/team-a/tenant-a.yaml       (tenant)
	l0Bytes := []byte("mysql_connections: 80\ncpu_threshold: 75\nreceivers:\n  - email\n")
	l1Bytes := []byte("defaults:\n  mysql_connections: 90\n  custom_label: \"team-a\"\n")
	tenantBytes := []byte("tenants:\n  tenant-a:\n    cpu_threshold: 70\n    receivers:\n      - pagerduty\n    _metadata:\n      contact: \"alice\"\n")

	testutil.WriteYAMLBytes(t, dir, "_defaults.yaml", l0Bytes)
	teamDir := filepath.Join(dir, "team-a")
	if err := os.MkdirAll(teamDir, 0o755); err != nil {
		t.Fatalf("mkdir: %v", err)
	}
	testutil.WriteYAMLBytes(t, teamDir, "_defaults.yaml", l1Bytes)
	testutil.WriteYAMLBytes(t, teamDir, "tenant-a.yaml", tenantBytes)

	// Committed path: what the exporter commits for these bytes.
	m := NewConfigManager(dir)
	defer m.Close()
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}
	committed, ok := committedTenantState(m, "tenant-a")
	if !ok {
		t.Fatalf("tenant-a is not in the committed hierarchy")
	}
	// Disk path: the shared resolver over the same tree.
	disk, err := config.ResolveEffective(dir, "tenant-a", fixedNow)
	if err != nil {
		t.Fatalf("config.ResolveEffective: %v", err)
	}

	// Simulate path: same bytes, manually-ordered chain.
	sim, err := config.SimulateEffective(config.SimulateRequest{
		TenantID:          "tenant-a",
		TenantYAML:        tenantBytes,
		DefaultsChainYAML: [][]byte{l0Bytes, l1Bytes},
	})
	if err != nil {
		t.Fatalf("config.SimulateEffective: %v", err)
	}

	if disk.SourceHash != sim.SourceHash {
		t.Errorf("SourceHash drift: disk=%q sim=%q", disk.SourceHash, sim.SourceHash)
	}
	if disk.MergedHash != sim.MergedHash {
		t.Errorf("MergedHash drift: disk=%q sim=%q\ndisk Config=%v\nsim  Config=%v",
			disk.MergedHash, sim.MergedHash, disk.EffectiveConfig, sim.Config)
	}
	if committed.MergedHash != sim.MergedHash {
		t.Errorf("MergedHash drift: committed=%q sim=%q", committed.MergedHash, sim.MergedHash)
	}
	if len(committed.DefaultsChain) != len(sim.DefaultsChain) {
		t.Errorf("chain length drift: committed=%d sim=%d", len(committed.DefaultsChain), len(sim.DefaultsChain))
	}
	if !reflect.DeepEqual(disk.EffectiveConfig, sim.Config) {
		t.Errorf("Config drift:\ndisk=%v\nsim =%v", disk.EffectiveConfig, sim.Config)
	}
	// Spot-check merged values.
	if got := sim.Config["mysql_connections"]; got != 90 {
		// L1 overrides L0; tenant didn't touch this key.
		t.Errorf("mysql_connections = %v, want 90", got)
	}
	if got := sim.Config["cpu_threshold"]; got != 70 {
		t.Errorf("cpu_threshold = %v, want 70 (tenant override)", got)
	}
	if _, hasMeta := sim.Config["_metadata"]; hasMeta {
		t.Errorf("_metadata leaked into merged Config")
	}
}

// --- Source layer tests ---------------------------------------------

func TestInMemoryConfigSource_FiltersByRoot(t *testing.T) {
	t.Parallel()
	files := map[string][]byte{
		"/sim/a.yaml":         []byte("tenants:\n  a:\n    x: 1\n"),
		"/sim/sub/b.yaml":     []byte("tenants:\n  b:\n    x: 2\n"),
		"/elsewhere/c.yaml":   []byte("tenants:\n  c:\n    x: 3\n"),
		"/sim/skip-me.txt":    []byte("not yaml"),
		"/sim/.hidden.yaml":   []byte("tenants:\n  hidden:\n    x: 4\n"),
		"/sim/_defaults.yaml": []byte("defaults:\n  x: 0\n"),
	}
	src := config.NewInMemoryConfigSource(files)
	out, err := src.YAMLFiles("/sim")
	if err != nil {
		t.Fatalf("YAMLFiles: %v", err)
	}
	// /elsewhere/c.yaml filtered out; non-yaml filtered; .hidden.yaml
	// is still returned by YAMLFiles (the scan layer is the one that
	// skips dot-prefixed names — same split as scanDirHierarchical
	// where filepath.WalkDir yields the file and the visitor filters).
	wantPaths := []string{"/sim/_defaults.yaml", "/sim/.hidden.yaml", "/sim/a.yaml", "/sim/sub/b.yaml"}
	if len(out) != len(wantPaths) {
		t.Errorf("got %d files, want %d: %v", len(out), len(wantPaths), keysOf(out))
	}
	for _, p := range wantPaths {
		// path.Clean (POSIX), NOT filepath.Clean — InMemoryConfigSource
		// is documented as POSIX-only (PR #358). filepath.Clean on Windows
		// would convert "/sim/a.yaml" to "\sim\a.yaml", which never matches
		// the POSIX-keyed output map.
		if _, ok := out[path.Clean(p)]; !ok {
			t.Errorf("missing %q in YAMLFiles output", p)
		}
	}
}

func TestScanFromConfigSource_DuplicateTenantError(t *testing.T) {
	t.Parallel()
	files := map[string][]byte{
		"/sim/team-a.yaml": []byte("tenants:\n  shared:\n    x: 1\n"),
		"/sim/team-b.yaml": []byte("tenants:\n  shared:\n    x: 2\n"),
	}
	src := config.NewInMemoryConfigSource(files)
	_, _, _, _, err := config.ScanFromConfigSource(src, "/sim")
	if err == nil || !strings.Contains(err.Error(), "duplicate tenant ID") {
		t.Fatalf("err = %v, want duplicate tenant error", err)
	}
	// C6-A (#127): ScanFromConfigSource now returns the typed
	// *config.DuplicateTenantError (lowered from package main), so the
	// simulate path can errors.As it rather than string-match. Pin that the
	// typed error unwraps and names the offending tenant.
	var dupErr *config.DuplicateTenantError
	if !errors.As(err, &dupErr) {
		t.Fatalf("error should unwrap to *config.DuplicateTenantError, got %T: %v", err, err)
	}
	if dupErr.TenantID != "shared" {
		t.Errorf("DuplicateTenantError.TenantID = %q, want shared", dupErr.TenantID)
	}
}

func keysOf(m map[string][]byte) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	return out
}
