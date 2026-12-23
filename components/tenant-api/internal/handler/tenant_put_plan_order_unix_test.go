//go:build unix

package handler

// #3062: planPut's order rows that need a tenant file which is not a regular
// file (a FIFO, syscall.Mkfifo) — see tenant_put_plan_parity_test.go.

import (
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/errcode"
)

// parityFIFO replaces {id}'s committed file with a FIFO.
func parityFIFO(t *testing.T, dir string) {
	t.Helper()
	if err := os.Remove(filepath.Join(dir, parityIn+".yaml")); err != nil {
		t.Fatal(err)
	}
	mkfifoTenantFile(t, dir, parityIn)
}

func TestPutPlan_OrderRowsOnANonRegularFile(t *testing.T) {
	t.Parallel()
	runParityCases(t, []parityCase{
		// The write scope on {id} as the file holds it (403) before the
		// file that is not regular (409 not_regular_file): a caller
		// scoped to an environment may
		// not write a tenant whose metadata cannot be read. /diff gives
		// that caller the masked preview's sequence (#1560), whose next
		// step is the 409.
		{name: "id_write_scope_and_not_regular", file: "tenants:\n" + paritySec(parityIn, "warning"), groups: "prod-ops",
			setup: parityFIFO, body: parityBodyIn, want: http.StatusForbidden, wantText: "ADR-305",
			maskedDiff: true, maskedRefusal: string(errcode.TenantConfigNotLoadable)},
	})
}

// TestPutPlan_BodyTooLargeBeforeANonRegularFile: the body's size (413) is
// judged before the file that is not regular (409) — on all three
// endpoints alike, /validate included — because the route reads the body,
// within its cap, before the handler runs (#4821). It is not a plan row:
// runParityCases holds /validate to a 200 verdict, and a body the route
// refuses never reaches a verdict.
func TestPutPlan_BodyTooLargeBeforeANonRegularFile(t *testing.T) {
	t.Parallel()
	c := parityCase{name: "body_too_large_before_not_regular", file: "tenants:\n" + paritySec(parityIn, "warning"),
		groups: "in-team", setup: parityFIFO, maxBody: 64,
		body: "tenants:\n" + paritySec(parityIn, strings.Repeat("x", 128))}
	for _, ep := range []putEndpoint{endpointPut, endpointDiff, endpointValidate} {
		w := parityServe(t, c, false, ep)
		if w.Code != http.StatusRequestEntityTooLarge {
			t.Errorf("%v: status = %d, want 413; body=%s", ep, w.Code, w.Body.String())
		}
	}
}
