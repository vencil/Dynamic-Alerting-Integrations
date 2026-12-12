package main

// #2374: served-values used to call the _metadata, _severity_dedup and
// _silent_mode resolvers itself and then gather the collector, which calls
// them again, so each of their WARN lines reached stderr twice. The resolvers
// log through the process-global `log`, which served-values leaves on the
// process's stderr; the child process below is how this test reads that
// stderr without swapping the global logger.
//
// The _state_maintenance expires WARN was not covered by the #2374 fix: when
// the tree declares `state_filters.maintenance`, ONE collector scrape printed
// it twice — ResolveStateFiltersAt and ResolveMaintenanceExpiriesAt each
// logged maintenanceExpiresIgnoredWarn — the collector's own double log, not
// served-values resolving twice. #2426 fixed it in the collector, so it is
// counted below with both trees.

import (
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"
	"testing"

	"github.com/vencil/threshold-exporter/internal/testutil"
)

// servedValuesChildEnv carries the child's served-values arguments, one per line.
const servedValuesChildEnv = "DA_GUARD_SERVED_VALUES_CHILD_ARGS"

// TestServedValuesChildProcess is not a test: it is the child process of
// TestServedValues_EachResolverWarnOnce, and skips when run any other way.
func TestServedValuesChildProcess(t *testing.T) {
	args := os.Getenv(servedValuesChildEnv)
	if args == "" {
		t.Skip("child process of TestServedValues_EachResolverWarnOnce")
	}
	argv := strings.Split(args, "\n")
	configureGlobalLog() // as main does
	os.Exit(run(argv, os.Stdout, os.Stderr))
}

// servedValuesWarnCounts runs served-values over files in a child process and
// counts each distinct WARN line of its stderr.
func servedValuesWarnCounts(t *testing.T, files map[string]string) (map[string]int, string) {
	t.Helper()
	tmp := t.TempDir()
	tree := make(map[string]string, len(files))
	for k, v := range files {
		tree["conf.d/"+k] = v
	}
	testutil.WriteTree(t, tmp, tree)
	cmd := exec.Command(os.Args[0], "-test.run=^TestServedValuesChildProcess$")
	cmd.Env = append(os.Environ(), servedValuesChildEnv+"="+strings.Join([]string{
		servedValuesCmd, "--config-dir", filepath.Join(tmp, "conf.d"), "--at", "2026-09-28T00:00:00Z",
	}, "\n"))
	var stdout, stderr strings.Builder
	cmd.Stdout, cmd.Stderr = &stdout, &stderr
	if err := cmd.Run(); err != nil {
		t.Fatalf("child: %v\nstderr:\n%s", err, stderr.String())
	}
	if !strings.HasPrefix(stdout.String(), "{") {
		t.Fatalf("child stdout is not the JSON document:\n%s", stdout.String())
	}
	// The binary's WARNs carry no log timestamp, served-values' as every
	// other subcommand's.
	stamp := regexp.MustCompile(`^\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2} `)
	count := map[string]int{}
	for _, line := range strings.Split(stderr.String(), "\n") {
		if stamp.MatchString(line) {
			t.Errorf("stderr line carries a log timestamp: %q", line)
		}
		if strings.HasPrefix(line, "WARN") {
			count[line]++
		}
	}
	return count, stderr.String()
}

func TestServedValues_EachResolverWarnOnce(t *testing.T) {
	t.Parallel()
	const maintenanceWarn = `invalid expires "nope" in _state_maintenance for tenant=a8`
	// a9's value is a scalar whose text is not YAML: the state-value WARN,
	// once per scrape (#2426). #3638: a scalar is never parsed as YAML, so it
	// is named as the scalar it is.
	const maintenanceParseWarn = `_state_maintenance for tenant=a9: value "expires: [" is not read: it is neither "enable"`
	tenants := map[string]string{
		"a9.yaml": "tenants:\n  a9:\n    _state_maintenance: \"expires: [\"\n",
		"a1.yaml": "tenants:\n  a1:\n    _silent_mode: \"bogus\"\n",
		"a3.yaml": "tenants:\n  a3:\n    _severity_dedup: \"bogus\"\n",
		"b2.yaml": "tenants:\n  b2:\n    _metadata: [1, 2]\n",
		"a6.yaml": "tenants:\n  a6:\n    _silent_mode:\n      target: all\n      expires: \"not-a-date\"\n",
		// #3620: `target: enable` — `all` is not a state-filter switch.
		"a8.yaml": "tenants:\n  a8:\n    _state_maintenance:\n      target: enable\n      expires: \"nope\"\n",
		"a7.yaml": "tenants:\n  a7:\n    container_cpu_critical: \"xyz\"\n",
	}
	for _, tc := range []struct {
		name     string
		defaults string
		// maintenanceWant is how many times the a8 WARN is printed, parseWant
		// the a9 one.
		maintenanceWant, parseWant int
	}{
		// No maintenance filter: ResolveStateFiltersAt never reaches a8, so
		// only ResolveMaintenanceExpiriesAt warns — once, before #2374 too.
		// This row therefore checks nothing about the fix for a8; it is here
		// so the other six lines are counted over a tree that has it.
		// a9 is a scalar (#3638): only the state-filter resolver reads one,
		// and it does not run here — no WARN, as for any scalar under an
		// undeclared filter (the shared key verdict names that key).
		{"no maintenance filter", "defaults:\n  container_cpu: 80\n", 1, 0},
		// With the filter declared (as the repo's own conf.d/_defaults.yaml
		// does), both collector resolvers parse the same value in one scrape;
		// only the first logs it (#2426: printed twice before, three times
		// before #2374).
		{"maintenance filter declared", "defaults:\n  container_cpu: 80\n" +
			"state_filters:\n  maintenance:\n    reasons: []\n    severity: \"info\"\n    default_state: \"disable\"\n", 1, 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			files := map[string]string{"_defaults.yaml": tc.defaults}
			for k, v := range tenants {
				files[k] = v
			}
			count, stderr := servedValuesWarnCounts(t, files)

			// Printed twice before #2374 (served-values resolved them itself).
			fixed := []string{
				`unknown silent mode "bogus" for tenant=a1`,
				`unknown severity_dedup value "bogus" for tenant=a3`,
				`tenant=b2: failed to parse _metadata`,
				`invalid expires "not-a-date" in _silent_mode for tenant=a6`,
			}
			// Once before and after: served-values never resolved these itself.
			control := []string{`invalid critical threshold "xyz" for tenant=a7`}
			for _, want := range append(fixed, control...) {
				if n := countContaining(count, want); n != 1 {
					t.Errorf("WARN containing %q printed %d times, want 1; stderr:\n%s", want, n, stderr)
				}
			}
			for want, wantN := range map[string]int{maintenanceWarn: tc.maintenanceWant, maintenanceParseWarn: tc.parseWant} {
				if n := countContaining(count, want); n != wantN {
					t.Errorf("WARN containing %q printed %d times, want %d; stderr:\n%s", want, n, wantN, stderr)
				}
			}
			// Nothing else printed more than once.
			for line, n := range count {
				if n != 1 {
					t.Errorf("printed %d times, want 1: %s", n, line)
				}
			}
		})
	}
}

// countContaining sums the counts of the WARN lines that contain sub.
func countContaining(count map[string]int, sub string) int {
	n := 0
	for line, c := range count {
		if strings.Contains(line, sub) {
			n += c
		}
	}
	return n
}
