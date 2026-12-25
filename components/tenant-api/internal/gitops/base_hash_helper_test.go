package gitops

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"

	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// onDisk is req as a client sends it that read the tenant first: BaseHash is
// the hash of the tenant's file in confDir now ("" when there is none).
func onDisk(confDir string, req PutRequest) PutRequest {
	req.BaseHash = ""
	for _, ext := range []string{".yaml", ".yml"} {
		path := filepath.Join(confDir, req.TenantID+ext)
		if fi, err := os.Stat(path); err != nil || !fi.Mode().IsRegular() {
			continue
		}
		if b, err := os.ReadFile(path); err == nil {
			req.BaseHash = cfg.ComputeSourceHash(b)
		}
	}
	return req
}

// onRemote is onDisk for the file on the remote's base branch — the branch
// confDir's repository is on — for a test whose serving tree lags it.
// Without a remote that has the branch it is onDisk.
func onRemote(confDir string, req PutRequest) PutRequest {
	git := func(dir string, args ...string) (string, bool) {
		out, err := exec.Command("git", append([]string{"-C", dir}, args...)...).Output()
		return string(out), err == nil
	}
	line := func(args ...string) string {
		out, _ := git(confDir, args...)
		return strings.TrimSpace(out)
	}
	url, base, prefix := line("remote", "get-url", "origin"), line("symbolic-ref", "--short", "HEAD"), line("rev-parse", "--show-prefix")
	if url == "" {
		return onDisk(confDir, req)
	}
	if _, ok := git(url, "rev-parse", "--verify", "-q", base); !ok {
		return onDisk(confDir, req)
	}
	req.BaseHash = ""
	for _, ext := range []string{".yaml", ".yml"} {
		if b, ok := git(url, "show", base+":"+prefix+req.TenantID+ext); ok {
			req.BaseHash = cfg.ComputeSourceHash([]byte(b))
		}
	}
	return req
}
