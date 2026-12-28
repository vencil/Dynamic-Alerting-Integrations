package guard

import (
	"strings"
	"testing"
)

// A Field built from a key the file writes must not add a cell or a row.
func TestFindingsTableEscapesField(t *testing.T) {
	t.Parallel()
	var out strings.Builder
	writeFindingsTable(&out, []Finding{{Field: "namespace_tenants.bad|na\nme", Message: "m"}})
	if want := `| — | namespace_tenants.bad\|na\nme |`; !strings.Contains(out.String(), want) {
		t.Errorf("got %q, want it to contain %q", out.String(), want)
	}
}
