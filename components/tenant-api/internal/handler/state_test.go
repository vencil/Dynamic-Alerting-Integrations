package handler

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/statestore"
)

// writeConfigFileError is the error mapping the group and view writes use; a
// state-store failure must reach the caller as its own class (#2856), with a
// machine-readable code and without the ConfigMap's namespace/name.
func TestWriteConfigFileError_StateStoreErrors(t *testing.T) {
	t.Parallel()
	const backing = "configmap tenant-api/tenant-api-state"
	for _, tc := range []struct {
		err        error
		status     int
		code       string
		retryAfter bool
	}{
		{fmt.Errorf("%w (%s)", statestore.ErrConflict, backing), http.StatusConflict, string(errcode.Conflict), false},
		{fmt.Errorf("%w: get %s: timeout", statestore.ErrUnavailable, backing), http.StatusServiceUnavailable, string(errcode.Upstream), true},
		{fmt.Errorf("%w: update %s: response lost", statestore.ErrOutcomeUnknown, backing), http.StatusServiceUnavailable, string(errcode.WriteOutcomeUnknown), false},
		{fmt.Errorf("%w: %s would hold 950000 bytes (budget 921600)", statestore.ErrTooLarge, backing), http.StatusInsufficientStorage, string(errcode.StateFull), false},
	} {
		t.Run(tc.code, func(t *testing.T) {
			t.Parallel()
			w := httptest.NewRecorder()
			writeConfigFileError(w, httptest.NewRequest(http.MethodPut, "/api/v1/groups/g", nil), tc.err)
			if w.Code != tc.status {
				t.Fatalf("status = %d, want %d; body=%s", w.Code, tc.status, w.Body.String())
			}
			var body ErrorResponse
			if err := json.Unmarshal(w.Body.Bytes(), &body); err != nil {
				t.Fatal(err)
			}
			if string(body.Code) != tc.code {
				t.Errorf("code = %q, want %q", body.Code, tc.code)
			}
			if got := w.Header().Get("Retry-After") != ""; got != tc.retryAfter {
				t.Errorf("Retry-After present = %v, want %v", got, tc.retryAfter)
			}
			if strings.Contains(w.Body.String(), "tenant-api-state") {
				t.Errorf("body names the backing ConfigMap: %s", w.Body.String())
			}
		})
	}
}

// TestConfigTransform: the record is written back only when change reports
// a change; change's error, and parse's, abort with nothing to write.
func TestConfigTransform(t *testing.T) {
	parse := func(b []byte) (map[string]string, error) {
		if string(b) == "bad" {
			return nil, errors.New("parse")
		}
		return map[string]string{"v": string(b)}, nil
	}
	marshal := func(m map[string]string) ([]byte, error) { return []byte(m["v"]), nil }
	set := func(v string, changed bool, err error) func(map[string]string) (bool, error) {
		return func(m map[string]string) (bool, error) { m["v"] = v; return changed, err }
	}
	refused := errors.New("refused")
	cases := []struct {
		name    string
		current string
		change  func(map[string]string) (bool, error)
		next    string
		err     error
	}{
		{"changed", "a", set("b", true, nil), "b", nil},
		{"unchanged", "a", set("b", false, nil), "", nil},
		{"refused", "a", set("b", true, refused), "", refused},
	}
	for _, c := range cases {
		next, err := configTransform(parse, marshal, c.change)([]byte(c.current))
		if string(next) != c.next || !errors.Is(err, c.err) || (c.err == nil) != (err == nil) {
			t.Errorf("%s: (%q, %v), want (%q, %v)", c.name, next, err, c.next, c.err)
		}
	}
	if next, err := configTransform(parse, marshal, set("b", true, nil))([]byte("bad")); next != nil || err == nil {
		t.Errorf("parse failure: (%q, %v), want (nil, error)", next, err)
	}
}
