package handler

import (
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strings"

	"github.com/go-chi/chi/v5"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// afterGET is build(d) — PutTenant, DiffTenant or ValidateTenant — for a
// client that read the tenant first: a request without X-DA-Base-Hash gets
// the hash of the tenant's file now, if there is one — in PR mode on the
// remote's base branch, which the serving tree may lag in a test.
func afterGET(build func(*Deps) *BodyRoute, d *Deps) http.Handler {
	h := build(d)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if len(r.Header.Values(BaseHashHeader)) == 0 {
			if hash := currentHash(d, chi.URLParam(r, "id")); hash != "" {
				r = r.Clone(r.Context())
				r.Header.Set(BaseHashHeader, hash)
			}
		}
		h.ServeHTTP(w, r)
	})
}

func currentHash(d *Deps, tenantID string) string {
	remote := ""
	if d.prWritePath() && d.ConfigDir != "" {
		out, _ := exec.Command("git", "-C", d.ConfigDir, "remote", "get-url", "origin").Output()
		remote = strings.TrimSpace(string(out))
		if remote != "" && exec.Command("git", "-C", remote, "rev-parse", "--verify", "-q", "main").Run() != nil {
			remote = "" // nothing pushed there yet: the write goes by the local base
		}
	}
	for _, ext := range []string{".yaml", ".yml"} {
		if remote != "" {
			if b, err := exec.Command("git", "-C", remote, "show", "main:"+tenantID+ext).Output(); err == nil {
				return cfg.ComputeSourceHash(b)
			}
			continue
		}
		if d.ConfigDir == "" {
			break // the Writer is asked below
		}
		path := filepath.Join(d.ConfigDir, tenantID+ext)
		if fi, err := os.Stat(path); err != nil || !fi.Mode().IsRegular() {
			continue // a FIFO blocks its reader
		}
		if b, err := os.ReadFile(path); err == nil {
			return cfg.ComputeSourceHash(b)
		}
	}
	if d.ConfigDir == "" {
		if b, exists, err := d.Writer.PreviewCurrent(tenantID); err == nil && exists {
			return cfg.ComputeSourceHash(b)
		}
	}
	return ""
}
