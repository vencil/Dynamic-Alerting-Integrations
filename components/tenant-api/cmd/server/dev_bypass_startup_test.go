package main

import (
	"context"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

const devBypassStartupChild = "DEV_BYPASS_STARTUP_CHILD"

// runMainWithDevBypass runs main() in a child process (re-exec, as
// runMainWithProxyConfig does) with extra added to its environment, and
// returns its output. Its _rbac.yaml does not parse, so a start nothing else
// refuses stops at the RBAC load instead of going on to serve.
func runMainWithDevBypass(t *testing.T, extra ...string) string {
	t.Helper()
	dir := t.TempDir()
	cfg, err := filepath.Abs(filepath.Join("..", "..", "internal", "proxyconfig", "testdata", "valid.yaml"))
	if err != nil {
		t.Fatal(err)
	}
	rbacFile := filepath.Join(dir, "_rbac.yaml")
	if err := os.WriteFile(rbacFile, []byte("groups: [unclosed\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, os.Args[0], "-test.run=^TestMain_DevBypassAtStartup$")
	for _, kv := range os.Environ() {
		if !strings.HasPrefix(kv, "TA_") && !strings.HasPrefix(kv, "KUBERNETES_SERVICE_HOST=") {
			cmd.Env = append(cmd.Env, kv)
		}
	}
	cmd.Env = append(append(cmd.Env,
		devBypassStartupChild+"=1",
		"TA_HUMAN_SOCKET="+filepath.Join(dir, "human.sock"),
		"TA_GENERATOR_SOCKET="+filepath.Join(dir, "generator.sock"),
		"TA_OAUTH2_PROXY_CONFIG="+cfg,
		"TA_CONFIG_DIR="+dir,
		"TA_ADDR=127.0.0.1:0",
		"TA_RBAC_PATH="+rbacFile), extra...)
	b, err := cmd.CombinedOutput()
	if ctx.Err() != nil || err == nil {
		t.Fatalf("main did not stop by itself with a failure (err %v). Output:\n%s", err, b)
	}
	return string(b)
}

// ADR-303 layers 2 and 3, as main wires them: the bypass is announced in a
// WARN line, and inside Kubernetes the process aborts before it goes any
// further. DevBypassK8sGuard's own tests pin what counts as Kubernetes; these
// pin that main asks it.
func TestMain_DevBypassAtStartup(t *testing.T) {
	if os.Getenv(devBypassStartupChild) == "1" {
		os.Args = []string{"tenant-api"}
		main()
		return
	}
	t.Parallel()
	const (
		warn  = "DEV AUTH BYPASS ACTIVE"
		abort = "--dev-bypass-auth is strictly forbidden inside Kubernetes"
		past  = "identity headers from" // main's next step
	)
	for name, tc := range map[string]struct {
		env          []string
		want, refuse []string
	}{
		"off":               {nil, []string{past}, []string{warn, abort}},
		"off in Kubernetes": {[]string{"KUBERNETES_SERVICE_HOST=10.0.0.1"}, []string{past}, []string{warn, abort}},
		"on":                {[]string{"TA_DEV_BYPASS_AUTH=true"}, []string{warn, `"level":"WARN"`, past}, []string{abort}},
		"on in Kubernetes":  {[]string{"TA_DEV_BYPASS_AUTH=true", "KUBERNETES_SERVICE_HOST=10.0.0.1"}, []string{abort}, []string{warn, past}},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			if name == "on" && pathExists("/var/run/secrets/kubernetes.io") {
				t.Skip("this machine is a Kubernetes pod: the bypass cannot start here")
			}
			out := runMainWithDevBypass(t, tc.env...)
			for _, s := range tc.want {
				if !strings.Contains(out, s) {
					t.Errorf("output lacks %q:\n%s", s, out)
				}
			}
			for _, s := range tc.refuse {
				if strings.Contains(out, s) {
					t.Errorf("output has %q:\n%s", s, out)
				}
			}
		})
	}
}
