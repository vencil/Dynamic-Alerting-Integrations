package handler

// #4358: `_log_projection`'s value is judged by the write gate with the log
// projection's own reading (cfg.LogProjectionOf), like `_silent_mode`'s with
// the exporter's: a value it does not read fails as the op; a value the file
// already holds does not block a write that leaves it alone.

import (
	"net/http"
	"strings"
	"testing"
)

const lpEnable = `_log_projection "Enable" is not a value the log projection reads`

func TestBatchTenants_LogProjectionValue_RefusedAsTheOp(t *testing.T) {
	t.Parallel()
	f := newSilentModeFixture(t, "tenants:\n  t-a:\n    mysql_connections: \"70\"\n")
	code, results, _ := f.run(t, "", `{"operations":[{"tenant_id":"t-a","patch":{"_log_projection":"Enable"}}]}`, false)
	if code != http.StatusUnprocessableEntity {
		t.Fatalf("status = %d, want 422: %s", code, f.lastBody)
	}
	if statuses(results) != "error" || results[0].Code != "BAD_REQUEST" ||
		!strings.Contains(results[0].Message, lpEnable) {
		t.Errorf("results = %+v", results)
	}
}

// A value with surrounding space is not the word: refused, and the reason
// says so (the finding shows the value trimmed).
func TestBatchTenants_LogProjectionValue_SpaceIsRefused(t *testing.T) {
	t.Parallel()
	f := newSilentModeFixture(t, "tenants:\n  t-a:\n    mysql_connections: \"70\"\n")
	code, results, _ := f.run(t, "", `{"operations":[{"tenant_id":"t-a","patch":{"_log_projection":"enable "}}]}`, false)
	if code != http.StatusUnprocessableEntity || !strings.Contains(results[0].Message, "no surrounding space") {
		t.Errorf("status %d results %+v: %s", code, results, f.lastBody)
	}
}

func TestBatchTenants_LogProjectionValue_ReadableValuesPass(t *testing.T) {
	t.Parallel()
	for _, v := range []string{"enable", "disable"} {
		t.Run(v, func(t *testing.T) {
			t.Parallel()
			f := newSilentModeFixture(t, "tenants:\n  t-a:\n    mysql_connections: \"70\"\n")
			code, results, _ := f.run(t, "", `{"operations":[{"tenant_id":"t-a","patch":{"_log_projection":"`+v+`"}}]}`, false)
			if code != http.StatusOK || statuses(results) != "ok" {
				t.Errorf("status %d results %+v: %s", code, results, f.lastBody)
			}
		})
	}
}

func TestBatchTenants_LogProjectionValue_ExistingDoesNotBlock(t *testing.T) {
	t.Parallel()
	f := newSilentModeFixture(t, "tenants:\n  t-a:\n    _log_projection: Enable\n    mysql_connections: \"70\"\n")
	code, results, _ := f.run(t, "", `{"operations":[{"tenant_id":"t-a","patch":{"mysql_connections":"71"}}]}`, false)
	if code != http.StatusOK || statuses(results) != "ok" ||
		!strings.Contains(strings.Join(results[0].Warnings, "\n"), "NOTICE: tenant=t-a: "+lpEnable) {
		t.Errorf("status %d results %+v: %s", code, results, f.lastBody)
	}
}
