package main

import (
	"bytes"
	"strings"
	"testing"
)

// #4458: pkg/config panics on the zero instant (a caller's mistake), and
// 0001-01-01T00:00:00Z parses as RFC3339 to exactly that instant. Both
// subcommands that take --at refuse it as a caller error instead of
// crashing, and write nothing on stdout.
func TestAtFlag_ZeroInstantIsACallerError(t *testing.T) {
	t.Parallel()
	for _, cmd := range []string{servedValuesCmd, keyVerdictCmd} {
		t.Run(cmd, func(t *testing.T) {
			t.Parallel()
			root := writeTree(t, map[string]string{"_defaults.yaml": "defaults: {}\n",
				"a.yaml": "tenants:\n  t1: {}\n"})
			var out, errOut bytes.Buffer
			code := run([]string{cmd, "--config-dir", root, "--at", "0001-01-01T00:00:00Z"}, &out, &errOut)
			if code != exitCallerErr || out.Len() != 0 {
				t.Fatalf("exit %d stdout %q stderr %q", code, out.String(), errOut.String())
			}
			if !strings.Contains(errOut.String(), "--at must not be the zero instant") {
				t.Fatalf("stderr %q", errOut.String())
			}
		})
	}
}
