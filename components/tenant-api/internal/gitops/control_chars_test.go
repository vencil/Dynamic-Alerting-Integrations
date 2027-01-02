package gitops

// #4682: a control character or a line break is refused on every write path;
// a merge is judged on what it writes, not on what the file already holds.

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"

	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

func TestFullBodyWrite_RefusesControlChars(t *testing.T) {
	for name, tc := range map[string]struct{ line, want string }{
		"value":    {`    mysql_connections: "50\n"`, "tenants.db-a.mysql_connections: its value holds U+000A"},
		"key":      {`    "mysql_connections\u2028": "50"`, `tenants.db-a.mysql_connections\u2028: the key itself holds U+2028`},
		"metadata": {"    _metadata: {owner: \"ops\\nFAKE line\"}", "tenants.db-a._metadata.owner: its value holds U+000A"},
	} {
		body := "tenants:\n  db-a:\n" + tc.line + "\n"
		for path, errs := range map[string][]string{
			"preflight": validateBodyOnly("db-a", body, nil),
			"write":     first(validateReplacing("", "db-a", "", body, false, nil, fixedLoadAt, nil)),
		} {
			if got := strings.Join(errs, "; "); !strings.Contains(got, tc.want) || strings.Contains(got, "FAKE") {
				t.Errorf("%s / %s: errs = %q, want %q without the value", name, path, got, tc.want)
			}
		}
	}
	marked := "tenants:\n  db-a:\n    _routing:\n      receiver:\n        type: slack\n" +
		"        api_url: https://hooks.example.com/x\n        text: |\n          one\n          two\n"
	if errs := validateBodyOnly("db-a", marked, nil); len(errs) > 0 {
		t.Errorf("a field marked x-multiline is refused: %v", errs)
	}
}

func first(errs, _ []string) []string { return errs }

func TestMergePaths_ControlCharsOnlyOfWhatTheyWrite(t *testing.T) {
	dir := seedTenantRepo(t)
	file := filepath.Join(dir, "db-a.yaml")
	raw, err := os.ReadFile(file)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(file, []byte(strings.Replace(string(raw), `"team-x"`, `"a\nb"`, 1)), 0o600); err != nil {
		t.Fatal(err)
	}
	gitOut(t, dir, "commit", "-am", "a file from before the rule")
	w := newTestWriter(dir, dir)
	if _, err := writeOneMerge(context.Background(), w, "db-a", "op@example.com", addSilentMode); err != nil {
		t.Errorf("a write to another key: %v, want it taken", err)
	}
	_, err = writeOneMerge(context.Background(), w, "db-a", "op@example.com", setKey(`50\n`))
	if !errors.Is(err, ErrValidation) || !strings.Contains(err.Error(), "mysql_connections: its value holds U+000A") ||
		strings.Contains(err.Error(), "_metadata") {
		t.Errorf("err = %v, want ErrValidation naming mysql_connections alone", err)
	}
}

// A write of a part of the file (custom alerts, routing) names the file it
// was merged onto: what that file already holds does not refuse it, what the
// write adds does, and the same body as a full write is refused.
func TestPartialWrite_ControlCharsOnlyOfWhatItWrites(t *testing.T) {
	dir := seedTenantRepo(t)
	file := filepath.Join(dir, "db-a.yaml")
	raw, err := os.ReadFile(file)
	if err != nil {
		t.Fatal(err)
	}
	base := strings.Replace(string(raw), `"team-x"`, `"a\nb"`, 1)
	if err := os.WriteFile(file, []byte(base), 0o600); err != nil {
		t.Fatal(err)
	}
	gitOut(t, dir, "commit", "-am", "a file from before the rule")
	w := newTestWriter(dir, dir)
	put := func(add string, carried []byte) error {
		_, err := w.Put(context.Background(), PutRequest{TenantID: "db-a", Author: "op@example.com",
			Body:     strings.TrimRight(base, "\n") + "\n    " + add + "\n",
			BaseHash: cfg.ComputeSourceHash([]byte(base)), Carried: carried})
		return err
	}
	if err := put(`redis_memory: "60"`, nil); !errors.Is(err, ErrValidation) {
		t.Errorf("full write: err = %v, want ErrValidation", err)
	}
	if err := put(`redis_memory: "60\n"`, []byte(base)); !errors.Is(err, ErrValidation) ||
		!strings.Contains(err.Error(), "redis_memory") || strings.Contains(err.Error(), "_metadata") {
		t.Errorf("partial write adding one: err = %v, want ErrValidation naming redis_memory alone", err)
	}
	if err := put(`redis_memory: "60"`, []byte(base)); err != nil {
		t.Errorf("partial write of another key: %v, want it taken", err)
	}
}
