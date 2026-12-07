package handler

// #4623 review: the file named for a tenant need not be the file that
// declares it. When the root `<id>.yaml` declares nothing for the id (a
// shell, or a file declaring another id) and the exporter serves the id from
// another file, the list row and GET read the tenant from that other file —
// its labels, its fields, /metrics' rows — and keep the root file's
// management marker (it is what the write plane addresses).

import (
	"encoding/json"
	"net/http"
	"reflect"
	"sort"
	"testing"

	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

func TestServedElsewhere_ListAndGetReadTheDeclaringFile(t *testing.T) {
	t.Parallel()
	const (
		shell = "se-shell" // root shell; sub/owner.yaml declares it
		stem  = "se-stem"  // root file declaring se-other; se-other.yaml declares se-stem
		other = "se-other"
	)
	dir := setupConfigDir(t, map[string]string{
		shell + ".yaml":  "",
		"sub/owner.yaml": "tenants:\n  " + shell + ":\n    _metadata:\n      environment: production\n      domain: db\n    pg_connections: \"70\"\n",
		stem + ".yaml":   "tenants:\n  " + other + ":\n    _metadata:\n      environment: staging\n    redis_memory: \"60\"\n",
		other + ".yaml":  "tenants:\n  " + stem + ":\n    _metadata:\n      environment: production\n      domain: web\n    redis_memory: \"61\"\n",
		"_defaults.yaml": "defaults:\n  pg_connections: 80\n  redis_memory: 50\n",
	})
	oracle, _, err := cfg.LoadDirAt(dir, nil, fixedLoadAt)
	if err != nil {
		t.Fatal(err)
	}
	rows, err := loadAllTenants(dir)
	if err != nil {
		t.Fatal(err)
	}
	for _, c := range []struct {
		id, env, domain, managedBy, reason string
	}{
		{shell, "production", "db", "api", ""},
		{stem, "production", "web", "git", "id_mismatch"},
		{other, "staging", "", "git", "id_mismatch"},
	} {
		r := rowByID(t, rows, c.id)
		if r.Environment != c.env || r.Domain != c.domain || r.MetadataIncomplete ||
			r.ManagedBy != c.managedBy || r.GitManagedReason != c.reason {
			t.Errorf("row %s = %+v; want env %q domain %q, metadata known, managed_by %q %q",
				c.id, r, c.env, c.domain, c.managedBy, c.reason)
		}
		w := getRecorded(t, &Deps{ConfigDir: dir, Writer: newTestWriter(dir)}, c.id)
		if w.Code != http.StatusOK {
			t.Fatalf("GET %s = %d %s", c.id, w.Code, w.Body.String())
		}
		var body struct {
			Resolved []cfg.ResolvedThreshold `json:"resolved_thresholds"`
		}
		if err := json.Unmarshal(w.Body.Bytes(), &body); err != nil {
			t.Fatal(err)
		}
		var got, want []string
		for _, rt := range body.Resolved {
			got = append(got, resolvedRowKey(rt))
		}
		for _, rt := range oracle.ResolveAt(fixedLoadAt) {
			if rt.Tenant == c.id {
				want = append(want, resolvedRowKey(rt))
			}
		}
		if len(want) == 0 {
			t.Fatalf("precondition: /metrics serves rows for %s", c.id)
		}
		sort.Strings(got)
		sort.Strings(want)
		if !reflect.DeepEqual(got, want) {
			t.Errorf("GET %s resolved_thresholds = %v, /metrics serves %v", c.id, got, want)
		}
	}
}

// A no_own_file GET does not fail because the listing the snapshot builds
// fails for another tenant's sake (two spellings of an unrelated tenant's
// file): the answer is still 200, without resolved_thresholds.
func TestGetTenant_NoOwnFileSurvivesABrokenListing(t *testing.T) {
	t.Parallel()
	dir := setupConfigDir(t, map[string]string{
		"sub/owner.yaml": "tenants:\n  se-sub:\n    pg_connections: \"70\"\n",
		"twice.yaml":     "tenants:\n  twice: {}\n",
		"twice.yml":      "tenants:\n  twice: {}\n",
	})
	if _, err := loadAllTenants(dir); err == nil {
		t.Fatal("precondition: the listing refuses two files for one tenant")
	}
	w := getRecorded(t, &Deps{ConfigDir: dir}, "se-sub")
	if w.Code != http.StatusOK {
		t.Fatalf("GET = %d %s; want 200", w.Code, w.Body.String())
	}
	var body map[string]any
	if err := json.Unmarshal(w.Body.Bytes(), &body); err != nil {
		t.Fatal(err)
	}
	if _, ok := body["resolved_thresholds"]; ok || body["git_managed_reason"] != "no_own_file" {
		t.Errorf("body = %s; want no_own_file without resolved_thresholds", w.Body.String())
	}
}

// One file declaring many tenants is decoded once per listing, not once per
// tenant (a 2500-tenant file decoded 2500 times cost minutes).
func TestDeclaringBlocks_DecodesEachFileOnce(t *testing.T) {
	t.Parallel()
	body := "tenants:\n"
	files := map[string]string{}
	for _, id := range []string{"da", "db", "dc", "dd"} {
		body += "  " + id + ":\n    pg_connections: \"70\"\n"
		files[id] = "shared/fleet.yaml"
	}
	dir := setupConfigDir(t, map[string]string{"shared/fleet.yaml": body})
	b := declaringBlocks{configDir: dir, files: files}
	var first *cfg.ThresholdConfig
	for id := range files {
		blk, ok := b.block(id)
		if !ok {
			t.Fatalf("block(%s): not found", id)
		}
		if _, declared := blk.Tenants[id]; !declared {
			t.Errorf("block(%s) does not declare it", id)
		}
		if first == nil {
			first = b.decoded["shared/fleet.yaml"]
		} else if b.decoded["shared/fleet.yaml"] != first {
			t.Errorf("block(%s) decoded the file again", id)
		}
	}
	if len(b.decoded) != 1 {
		t.Errorf("decoded %d files, want 1", len(b.decoded))
	}
}
