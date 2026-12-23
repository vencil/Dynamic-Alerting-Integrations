package handler

// write_json_encode_failure_test.go — a value encoding/json refuses must not
// ship as `200` with an empty body.
//
// writeJSON used to commit the status line before encoding, so when Encode
// failed there was nothing left to report: the client got a success it could
// not parse and the log got nothing. The case that first reached it was
// /effective on a tenant whose YAML holds `.inf` / `-.inf` / `.nan`: the
// effective_config held a float64 ±Inf / NaN, which JSON cannot carry. That
// handler now sends such a value as text (below), so the writeJSON tests use
// the float directly.

import (
	"encoding/json"
	"math"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/testutil"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

func TestWriteJSON_UnencodableValue_Is500Envelope(t *testing.T) {
	t.Parallel()

	for _, v := range []float64{math.Inf(1), math.Inf(-1), math.NaN()} {
		w := httptest.NewRecorder()
		writeJSON(w, http.StatusOK, map[string]any{"v": v})

		if w.Code != http.StatusInternalServerError {
			t.Fatalf("%v: status = %d, want 500 (body %q)", v, w.Code, w.Body.String())
		}
		var env map[string]any
		if err := json.Unmarshal(w.Body.Bytes(), &env); err != nil {
			t.Fatalf("%v: body is not JSON: %v (%q)", v, err, w.Body.String())
		}
		if env["code"] != string(errcode.Internal) {
			t.Errorf("%v: code = %v, want %s", v, env["code"], errcode.Internal)
		}
		if msg, _ := env["error"].(string); !strings.Contains(msg, "unsupported value") {
			t.Errorf("%v: error = %q, want it to name the encode error", v, msg)
		}
	}
}

// The success path must be byte-identical to encoding straight into the
// response: same Encoder, same trailing newline.
func TestWriteJSON_EncodableValue_UnchangedBytes(t *testing.T) {
	t.Parallel()

	w := httptest.NewRecorder()
	writeJSON(w, http.StatusCreated, map[string]any{"a": "<&>", "n": 1.5})

	if w.Code != http.StatusCreated {
		t.Fatalf("status = %d, want 201", w.Code)
	}
	if got, want := w.Body.String(), "{\"a\":\"\\u003c\\u0026\\u003e\",\"n\":1.5}\n"; got != want {
		t.Errorf("body = %q, want %q", got, want)
	}
	if ct := w.Header().Get("Content-Type"); ct != "application/json" {
		t.Errorf("Content-Type = %q, want application/json", ct)
	}
}

// /effective sends a non-finite float as the text Python's json.dumps writes,
// and merged_hash — computed from the original tree — is Python's.
func TestGetTenantEffective_NonFiniteFloat_ReadableWithPythonHash(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "t-inf.yaml"), `tenants:
  t-inf:
    _routing:
      receiver:
        type: webhook
        url: "https://hooks.example.com/a"
      overrides:
        - alertname: HighCPU
          match:
            severity: .inf
          receiver:
            type: webhook
            url: "https://hooks.example.com/b"
`)

	h := GetTenantEffective(newTestDeps(dir))
	req := testutil.ChiRequest("GET", "/api/v1/tenants/t-inf/effective", "id", "t-inf", nil)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200 (body %q)", w.Code, w.Body.String())
	}
	var ec cfg.EffectiveConfig
	if err := json.Unmarshal(w.Body.Bytes(), &ec); err != nil {
		t.Fatalf("body is not JSON: %v (%q)", err, w.Body.String())
	}
	ov := ec.EffectiveConfig["_routing"].(map[string]any)["overrides"].([]any)[0].(map[string]any)
	if got := ov["match"].(map[string]any)["severity"]; got != "Infinity" {
		t.Errorf("severity = %#v, want \"Infinity\"", got)
	}
	// sha256 of Python's json.dumps(sort_keys, separators=(",", ":"),
	// ensure_ascii=False) of the merged body, first 16 hex — an independent
	// computation of the canonical JSON (same fixture as pkg/config's
	// RoutingOverrideInf test). #3832: the merged config also holds the
	// built-in layer, so the body is `_routing` beside the built-in keys; it
	// was b35b4f8f5c95253c for `_routing` alone.
	if ec.MergedHash != "2965f0b9df10082b" {
		t.Errorf("merged_hash = %q, want 2965f0b9df10082b", ec.MergedHash)
	}
}
