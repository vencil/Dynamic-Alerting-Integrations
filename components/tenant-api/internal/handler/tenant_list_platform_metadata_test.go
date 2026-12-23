package handler

// #2370: a tenant's metadata on GET /api/v1/tenants is the root platform
// files' `tenants.<id>._metadata` merged per key under the tenant file's own
// `_metadata` — the value /metrics resolves for the same tree
// (threshold-exporter's config_metadata_layers_test.go runs the same shapes).

import (
	"bytes"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/testutil"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// listedMetadata is the metadata part of one LIST row.
type listedMetadata struct {
	Environment, Domain, Region, Owner, Tier string
	Tags                                     []string
}

func metadataOf(s TenantSummary) listedMetadata {
	return listedMetadata{Environment: s.Environment, Domain: s.Domain, Region: s.Region,
		Owner: s.Owner, Tier: s.Tier, Tags: s.Tags}
}

// listTenantRows calls the LIST handler over configDir and returns the
// response code and the rows by id.
func listTenantRows(t *testing.T, configDir string) (int, map[string]TenantSummary) {
	t.Helper()
	h := asUnrestrictedOn(t, ListTenants, newTestDeps(configDir))
	w := httptest.NewRecorder()
	h(w, httptest.NewRequest("GET", "/api/v1/tenants", nil))
	if w.Code != http.StatusOK {
		return w.Code, nil
	}
	var rows []TenantSummary
	if err := json.Unmarshal(w.Body.Bytes(), &rows); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	out := make(map[string]TenantSummary, len(rows))
	for _, r := range rows {
		out[r.ID] = r
	}
	return w.Code, out
}

// listControlTenantFile is a second tenant whose metadata is written only in
// its own file; no tree gives it a platform entry, so its row must stay
// exactly listControlMetadata whatever the tree does to tx.
const listControlTenantFile = "tenants:\n  ty:\n    _metadata:\n      owner: ty-team\n      region: r-control\n"

var listControlMetadata = listedMetadata{Owner: "ty-team", Region: "r-control"}

func platformMetadataTrees() []struct {
	name  string
	files map[string]string
	want  listedMetadata
} {
	return []struct {
		name  string
		files map[string]string
		want  listedMetadata
	}{
		{
			name: "platform layer only",
			files: map[string]string{
				"_platform.yaml": "tenants:\n  tx:\n    _metadata:\n      owner: plat-team\n      environment: production\n",
				"tx.yaml":        "tenants:\n  tx: {}\n",
			},
			want: listedMetadata{Owner: "plat-team", Environment: "production"},
		},
		{
			name: "tenant file only",
			files: map[string]string{
				"tx.yaml": "tenants:\n  tx:\n    _metadata:\n      owner: tx-team\n      tier: gold\n",
			},
			want: listedMetadata{Owner: "tx-team", Tier: "gold"},
		},
		{
			name: "different keys in both layers are merged",
			files: map[string]string{
				"_platform.yaml": "tenants:\n  tx:\n    _metadata:\n      owner: plat-team\n",
				"tx.yaml":        "tenants:\n  tx:\n    _metadata:\n      tier: gold\n",
			},
			want: listedMetadata{Owner: "plat-team", Tier: "gold"},
		},
		{
			name: "same key in both layers: the tenant file wins",
			files: map[string]string{
				"_platform.yaml": "tenants:\n  tx:\n    _metadata:\n      owner: plat-team\n      tier: silver\n",
				"tx.yaml":        "tenants:\n  tx:\n    _metadata:\n      owner: tx-team\n",
			},
			want: listedMetadata{Owner: "tx-team", Tier: "silver"},
		},
		{
			name: "tenant file writes only region, platform writes environment domain owner",
			files: map[string]string{
				"_platform.yaml": "tenants:\n  tx:\n    _metadata:\n      environment: production\n      domain: finance\n      owner: plat-team\n",
				"tx.yaml":        "tenants:\n  tx:\n    _metadata:\n      region: r-1\n",
			},
			want: listedMetadata{Owner: "plat-team", Region: "r-1", Environment: "production", Domain: "finance"},
		},
		{
			name: "two platform files: the later file wins a key both write",
			files: map[string]string{
				"_a.yaml": "tenants:\n  tx:\n    _metadata:\n      owner: a-team\n      tier: silver\n",
				"_b.yaml": "tenants:\n  tx:\n    _metadata:\n      owner: b-team\n      domain: finance\n",
				"tx.yaml": "tenants:\n  tx:\n    _metadata:\n      region: r-1\n",
			},
			want: listedMetadata{Owner: "b-team", Tier: "silver", Domain: "finance", Region: "r-1"},
		},
		{
			name: "a list value is replaced whole, not merged",
			files: map[string]string{
				"_platform.yaml": "tenants:\n  tx:\n    _metadata:\n      tags: [a, b]\n      owner: plat-team\n",
				"tx.yaml":        "tenants:\n  tx:\n    _metadata:\n      tags: [c]\n",
			},
			want: listedMetadata{Owner: "plat-team", Tags: []string{"c"}},
		},
		{
			name: "tenant file writes a null _metadata: nothing below survives",
			files: map[string]string{
				"_platform.yaml": "tenants:\n  tx:\n    _metadata:\n      owner: plat-team\n",
				"tx.yaml":        "tenants:\n  tx:\n    _metadata: null\n",
			},
			want: listedMetadata{},
		},
		{
			name: "a platform file the exporter cannot decode adds nothing",
			files: map[string]string{
				"_broken.yaml":   "tenants: [\n",
				"_platform.yaml": "tenants:\n  tx:\n    _metadata:\n      owner: plat-team\n",
				"tx.yaml":        "tenants:\n  tx:\n    _metadata:\n      region: r-1\n",
			},
			want: listedMetadata{Owner: "plat-team", Region: "r-1"},
		},
	}
}

func TestListTenants_MetadataMergesPlatformLayerPerKey(t *testing.T) {
	t.Parallel()
	for _, tc := range platformMetadataTrees() {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			files := map[string]string{"ty.yaml": listControlTenantFile}
			for k, v := range tc.files {
				files[k] = v
			}
			code, rows := listTenantRows(t, testutil.ConfigDir(t, files))
			if code != http.StatusOK {
				t.Fatalf("LIST status = %d, want 200", code)
			}
			if got := metadataOf(rows["tx"]); !reflect.DeepEqual(got, tc.want) {
				t.Errorf("tx metadata on LIST = %+v, want %+v", got, tc.want)
			}
			if got := metadataOf(rows["ty"]); !reflect.DeepEqual(got, listControlMetadata) {
				t.Errorf("ty (own file only) metadata on LIST = %+v, want %+v", got, listControlMetadata)
			}
			if len(rows) != 2 {
				t.Errorf("LIST rows = %v, want exactly tx and ty", rows)
			}
		})
	}
}

// A platform entry for an id no tenant file declares adds no row.
func TestListTenants_PlatformMetadataForUndeclaredTenantAddsNoRow(t *testing.T) {
	t.Parallel()
	code, rows := listTenantRows(t, testutil.ConfigDir(t, map[string]string{
		"_platform.yaml": "tenants:\n  tz:\n    _metadata:\n      owner: plat-team\n",
		"ty.yaml":        listControlTenantFile,
	}))
	if code != http.StatusOK {
		t.Fatalf("LIST status = %d, want 200", code)
	}
	if _, listed := rows["tz"]; listed || len(rows) != 1 {
		t.Errorf("LIST rows = %v, want ty alone", rows)
	}
}

// writeDanglingPlatformFile puts a root `_`-prefixed config file that cannot
// be read (a symlink to nothing) into dir.
func writeDanglingPlatformFile(t *testing.T, dir string) {
	t.Helper()
	if err := os.Symlink(filepath.Join(dir, "missing-target.yaml"), filepath.Join(dir, "_dangling.yaml")); err != nil {
		t.Skipf("symlink: %v", err)
	}
}

// platform file unreadable: list falls back to tenant-file metadata.
func TestListTenants_UnreadablePlatformFileFallsBackToTenantFileMetadata(t *testing.T) {
	t.Parallel()
	dir := testutil.ConfigDir(t, map[string]string{
		"_platform.yaml": "tenants:\n  tx:\n    _metadata:\n      owner: plat-team\n",
		"tx.yaml":        "tenants:\n  tx:\n    _metadata:\n      region: r-1\n",
		"ty.yaml":        listControlTenantFile,
	})

	writeDanglingPlatformFile(t, dir)
	code, rows := listTenantRows(t, dir)
	if code != http.StatusOK {
		t.Fatalf("LIST status = %d, want 200", code)
	}
	if got, want := metadataOf(rows["tx"]), (listedMetadata{Region: "r-1"}); !reflect.DeepEqual(got, want) {
		t.Errorf("tx metadata on LIST = %+v, want %+v (tenant file only)", got, want)
	}
	if got := metadataOf(rows["ty"]); !reflect.DeepEqual(got, listControlMetadata) {
		t.Errorf("ty metadata on LIST = %+v, want %+v", got, listControlMetadata)
	}
}

// The on-disk and proposed-body metadata readers (WriteScopeMeta,
// proposedScopeMeta) return the same merged environment / domain LIST does.
func TestMetadataReadersMergePlatformLayerPerKey(t *testing.T) {
	t.Parallel()
	const platform = "tenants:\n  tx:\n    _metadata:\n      environment: production\n      domain: finance\n      owner: plat-team\n"
	dir := testutil.ConfigDir(t, map[string]string{
		"_platform.yaml": platform,
		"tx.yaml":        "tenants:\n  tx:\n    _metadata:\n      region: r-1\n",
		"ty.yaml":        listControlTenantFile,
	})

	if env, domain := WriteScopeMeta(newTestDeps(dir))("tx"); env != "production" || domain != "finance" {
		t.Errorf("on-disk read for tx = (%q, %q), want (production, finance)", env, domain)
	}
	if env, domain := WriteScopeMeta(newTestDeps(dir))("ty"); env != "" || domain != "" {
		t.Errorf("on-disk read for ty = (%q, %q), want (\"\", \"\")", env, domain)
	}
	body := "tenants:\n  tx:\n    _metadata:\n      domain: payments\n"
	if env, domain := proposedScopeMeta(dir, body)("tx"); env != "production" || domain != "payments" {
		t.Errorf("proposed-body read for tx = (%q, %q), want (production, payments)", env, domain)
	}
}

// #4648: platform file unreadable: both metadata readers read the tenant as
// unlabeled (the file on disk, the proposed body), as the list marks its
// metadata unknown — not the tenant layer's own values.
func TestMetadataReadersReadUnlabeledWhenPlatformFileUnreadable(t *testing.T) {
	t.Parallel()
	dir := testutil.ConfigDir(t, map[string]string{
		"_platform.yaml": "tenants:\n  tx:\n    _metadata:\n      environment: staging\n      domain: finance\n",
		"tx.yaml":        "tenants:\n  tx:\n    _metadata:\n      environment: production\n",
	})

	writeDanglingPlatformFile(t, dir)
	if env, domain := WriteScopeMeta(newTestDeps(dir))("tx"); env != "" || domain != "" {
		t.Errorf("on-disk read = (%q, %q), want (\"\", \"\")", env, domain)
	}
	body := "tenants:\n  tx:\n    _metadata:\n      domain: payments\n"
	if env, domain := proposedScopeMeta(dir, body)("tx"); env != "" || domain != "" {
		t.Errorf("proposed-body read = (%q, %q), want (\"\", \"\")", env, domain)
	}
}

// #4648 (CodeRabbit on #4652): the in-lock label check reads the labels
// before and after a write through one read of the root platform layer. Were
// they two reads, the layer breaking between them would make the post-state
// unknown — the empty pair — equal to a known unlabeled before-state, and a
// write setting labels would pass for anyone. Here the layer is read, then
// broken: both readers over src still answer from that read, where a fresh
// read answers unknown.
func TestLabelReadersShareOnePlatformRead(t *testing.T) {
	t.Parallel()
	dir := testutil.ConfigDir(t, map[string]string{
		"_platform.yaml": "tenants:\n  tx:\n    _metadata:\n      owner: plat-team\n",
		"tx.yaml":        "tenants:\n  tx:\n    _metadata:\n      tier: gold\n",
	})

	src := &platformMetadataSource{configDir: dir}
	if src.platformUnread() {
		t.Fatal("platform layer unread before it was broken")
	}
	writeDanglingPlatformFile(t, dir)
	if fresh := scopeLabelsOnTree(dir, "tx"); fresh.known {
		t.Fatalf("fresh read after breaking the layer = %+v, want unknown", fresh)
	}
	if before := scopeLabelsOnTreeFrom(src, "tx"); !before.known || before.pair != (scopePair{}) {
		t.Errorf("labels before over src = %+v, want known unlabeled", before)
	}
	body := "tenants:\n  tx:\n    _metadata:\n      environment: production\n"
	if post := scopePairOf(src.scopeMetaOver([]byte(body)), "tx"); post != (scopePair{"production", ""}) {
		t.Errorf("post-state over src = %+v, want {production}", post)
	}
}

// #4648: the in-lock PUT check of a writer granted every tenant but not a
// platform administrator, over a root platform layer whose first read fails
// and whose later reads succeed. One read for the post-state and the labels
// before it: both unknown, the write setting a label is refused. Were they
// two reads, the post-state would be the empty pair, the labels before a
// known empty pair, and the write would pass.
func TestPutTreeCheck_PlatformReadsDisagreeingRefuseLabelChange(t *testing.T) {
	t.Parallel()
	dir := testutil.ConfigDir(t, map[string]string{
		"_platform.yaml": "tenants:\n  tx:\n    _metadata:\n      owner: plat-team\n",
		"tx.yaml":        "tenants:\n  tx:\n    _metadata:\n      tier: gold\n",
	})

	mgr := newRBACManager(t, "groups:\n  - name: all-writers\n    tenants: [\"*\"]\n    permissions: [read, write]\n")
	var calls atomic.Int32
	j := treeJudge{
		rbac: mgr,
		p:    principalWithGroups("all-writers"),
		orgs: func(string, string) ([]string, error) { return nil, nil },
		platform: func(configDir string) (cfg.RootPlatform, bool) {
			if calls.Add(1) == 1 {
				return cfg.RootPlatform{}, false
			}
			return platformMetadataOrNone(configDir, "test")
		},
	}
	body := "tenants:\n  tx:\n    _metadata:\n      tier: gold\n      environment: production\n"
	err := j.putTreeCheck("tx", body, writeGate{}, writeGate{})(dir)
	var refusal *freshBaseScopeError
	if !errors.As(err, &refusal) || !refusal.Labels || !refusal.LabelsUnknown {
		t.Fatalf("putTreeCheck = %v, want a label refusal over unknown labels", err)
	}
	if n := calls.Load(); n != 1 {
		t.Errorf("platform layer read %d times by the verdict, want 1", n)
	}
}

// #4668: batchOpMerge, the batch twin of the PUT check above, over the same
// layer. The first read fails and the verdict reads the layer once, so the
// post-state and the labels before the op are both unknown and the op
// setting a label is refused. Were the labels before read again, they would
// be a known empty pair equal to the unknown post-state, and the op would
// pass; were the pre-state given a read of its own through the judge, it
// would take the failing read and the labels would be known. That the
// pre-state reads through the judge at all is the next test's.
func TestBatchOpMerge_PlatformReadsDisagreeingRefuseLabelChange(t *testing.T) {
	t.Parallel()
	dir := testutil.ConfigDir(t, map[string]string{
		"_platform.yaml": "tenants:\n  tx:\n    _metadata:\n      owner: plat-team\n",
		"tx.yaml":        "tenants:\n  tx:\n    _metadata:\n      tier: gold\n",
	})

	mgr := newRBACManager(t, "groups:\n  - name: all-writers\n    tenants: [\"*\"]\n    permissions: [read, write]\n")
	var calls atomic.Int32
	j := treeJudge{
		rbac: mgr,
		p:    principalWithGroups("all-writers"),
		orgs: func(string, string) ([]string, error) { return nil, nil },
		platform: func(configDir string) (cfg.RootPlatform, bool) {
			if calls.Add(1) == 1 {
				return cfg.RootPlatform{}, false
			}
			return platformMetadataOrNone(configDir, "test")
		},
	}
	op := BatchOperation{TenantID: "tx", Patch: map[string]string{"_profile": "prod"}}
	if !touchesScopeMetadata(op) {
		t.Fatal("op does not touch a scope key; the label check would not run")
	}
	merged := "tenants:\n  tx:\n    _metadata:\n      tier: gold\n      environment: production\n"
	merge := j.batchOpMerge(batchOp{op: op, firstOp: true, absent: new(bool),
		merge: func([]byte) (string, error) { return merged, nil }})
	existing := []byte("tenants:\n  tx:\n    _metadata:\n      tier: gold\n")
	_, err := merge(dir, existing)
	var refusal *freshBaseScopeError
	if !errors.As(err, &refusal) || !refusal.Labels || !refusal.LabelsUnknown {
		t.Fatalf("batchOpMerge = %v, want a label refusal over unknown labels", err)
	}
	if n := calls.Load(); n != 1 {
		t.Errorf("platform layer read %d times by the verdict, want 1", n)
	}
}

// #4668: the pre-state of an in-lock verdict reads the root platform layer
// through the judge's one read (treeJudge.platform), not on its own. The
// tree on disk labels tx nothing; the layer the judge reads labels it
// production. A writer restricted to production writes tx without touching
// its labels: allowed, read once. Were the pre-state read from disk, tx
// would be unlabeled there and the writer refused on the pre-state.
func TestTreeJudge_PreStateReadsTheJudgesPlatformRead(t *testing.T) {
	t.Parallel()
	tenant := "tenants:\n  tx:\n    _metadata:\n      tier: gold\n"
	for _, tc := range []struct {
		name string
		run  func(j treeJudge, dir string) error
	}{
		{"put", func(j treeJudge, dir string) error {
			return j.putTreeCheck("tx", tenant, writeGate{}, writeGate{})(dir)
		}},
		{"batch", func(j treeJudge, dir string) error {
			op := BatchOperation{TenantID: "tx", Patch: map[string]string{"_silent_mode": "warning"}}
			_, err := j.batchOpMerge(batchOp{op: op, firstOp: true, absent: new(bool),
				merge: func([]byte) (string, error) { return tenant, nil }})(dir, []byte(tenant))
			return err
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			dir := testutil.ConfigDir(t, map[string]string{"tx.yaml": tenant})
			labelled := testutil.ConfigDir(t, map[string]string{
				"_platform.yaml": "tenants:\n  tx:\n    _metadata:\n      environment: production\n",
			})

			var calls atomic.Int32
			j := treeJudge{
				rbac: newRBACManager(t, putFixtureGroups),
				p:    principalWithGroups("prod-ops"),
				orgs: func(string, string) ([]string, error) { return nil, nil },
				platform: func(string) (cfg.RootPlatform, bool) {
					calls.Add(1)
					return platformMetadataOrNone(labelled, "test")
				},
			}
			if err := tc.run(j, dir); err != nil {
				t.Fatalf("verdict = %v, want allowed: tx is production in the layer the judge reads", err)
			}
			if n := calls.Load(); n != 1 {
				t.Errorf("platform layer read %d times by the verdict, want 1", n)
			}
		})
	}
}

// putFixtureGroups is the test server's groups file.
const putFixtureGroups = `groups:
  - name: prod-ops
    tenants: ["*"]
    permissions: [read, write]
    environments: [production]
`

// #4648: a root platform file that cannot be read leaves every tenant's
// labels unreadable on the write plane, as on the list: a writer restricted
// to production is refused at the scope gate (403) — its own `_metadata`
// saying production does not grant it. A platform administrator passes the
// gates and reaches the Writer, which refuses the write on the whole tree
// (#2939, ADR-203 §4): the route generator refuses a tree holding a dangling
// `_dangling.yaml`, so that write is 409 TENANT_TREE_UNREADABLE. Nothing is
// written either way.
func TestPutTenant_RootPlatformFileUnreadable(t *testing.T) {
	t.Parallel()
	const groups = putFixtureGroups + `  - name: plat-admin
    tenants: ["*"]
    permissions: [read, write, admin]
`
	for _, tc := range []struct {
		group    string
		wantCode int
		wantErr  errcode.Code
	}{
		{"prod-ops", http.StatusForbidden, errcode.Forbidden},
		{"plat-admin", http.StatusConflict, errcode.TenantTreeUnreadable},
	} {
		t.Run(tc.group, func(t *testing.T) {
			t.Parallel()
			configDir := testutil.ConfigDir(t, map[string]string{
				"_platform.yaml": "tenants:\n  tx:\n    _metadata:\n      owner: plat-team\n",
				"tx.yaml":        "tenants:\n  tx:\n    _metadata:\n      environment: production\n",
			})

			writeDanglingPlatformFile(t, configDir)
			testutil.InitGitRepo(t, configDir)
			rbacMgr := newRBACManager(t, groups)
			h := PutTenant(&Deps{
				Writer:    newTestWriter(configDir),
				ConfigDir: configDir,
				RBAC:      rbacMgr,
				WriteMode: WriteModeDirect,
			})
			body := "tenants:\n  tx:\n    _metadata:\n      environment: production\n      tier: gold\n"
			req := testutil.ChiRequest("PUT", "/api/v1/tenants/tx", "id", "tx", bytes.NewBufferString(body))
			req.Header.Set("X-Forwarded-Email", "ops@example.com")
			req.Header.Set("X-Forwarded-Groups", tc.group)
			w := httptest.NewRecorder()
			wrapWithRBACMiddleware(h.ServeHTTP, rbacMgr, rbac.PermWrite, PathID).ServeHTTP(w, req)
			if w.Code != tc.wantCode || !strings.Contains(w.Body.String(), string(tc.wantErr)) {
				t.Fatalf("PUT status = %d, body %s; want %d %s", w.Code, w.Body.String(), tc.wantCode, tc.wantErr)
			}
			if got, err := os.ReadFile(filepath.Join(configDir, "tx.yaml")); err != nil || string(got) == body {
				t.Errorf("tx.yaml after the refused PUT = %q, %v; want it unchanged", got, err)
			}
		})
	}
}

// platformUnknownRBACYAML has one group restricted to production and one with
// no metadata restriction.
const platformUnknownRBACYAML = `groups:
  - name: all-tenants
    tenants: ["*"]
    permissions: [read]
  - name: prod-only
    tenants: ["*"]
    environments: ["production"]
    permissions: [read]
`

// Root platform layer unreadable: every healthy row's metadata is unknown, so
// LIST and search decide its visibility as they do a degraded row's (#1680,
// rbac.Evaluator.ScopeAllowedUnknownMetadata) — a caller restricted to production does
// not get t1, whose environment only the platform layer sets, nor t2, whose
// own file sets it; an unrestricted caller gets both. With the platform layer
// readable (before the file breaks and after it is removed) the restricted
// caller gets both. The rows carry `metadata_incomplete: true` exactly while
// the platform layer is unreadable; otherwise the key is absent.
func TestListAndSearch_UnreadablePlatformLayerMakesMetadataUnknown(t *testing.T) {
	t.Parallel()
	dir := testutil.ConfigDir(t, map[string]string{
		"_platform.yaml": "tenants:\n  t1:\n    _metadata:\n      environment: production\n",
		"t1.yaml": "tenants:\n  t1:\n    _metadata:\n      owner: t1-team\n      tier: gold\n" +
			"      domain: finance\n      tags: [blue]\n    _expected_exporters: [mariadb]\n",
		"t2.yaml": "tenants:\n  t2:\n    _metadata:\n      environment: production\n",
	})

	both := []string{"t1", "t2"}
	type view struct {
		list, search []string
	}
	viewAs := func(t *testing.T, mgr *rbac.Manager, group, query string) view {
		t.Helper()
		resp, code, body := runSearch(t, dir, mgr, []string{group}, query)
		if code != http.StatusOK {
			t.Fatalf("search status %d: %s", code, body)
		}
		return view{list: idsOf(listTenantsAs(t, dir, mgr, group)), search: idsOf(resp.Items)}
	}
	check := func(t *testing.T, phase string, wantRestricted []string) {
		t.Helper()
		mgr := newRBACManager(t, platformUnknownRBACYAML)
		if got := viewAs(t, mgr, "prod-only", ""); !reflect.DeepEqual(got, view{wantRestricted, wantRestricted}) {
			t.Errorf("%s: prod-only sees %+v, want list and search %v", phase, got, wantRestricted)
		}
		if got := viewAs(t, mgr, "all-tenants", ""); !reflect.DeepEqual(got, view{both, both}) {
			t.Errorf("%s: all-tenants sees %+v, want list and search %v", phase, got, both)
		}
	}

	// rawIncomplete returns, per id, the raw `metadata_incomplete` value of
	// the LIST and search rows the unrestricted caller gets ("absent" when the
	// key is not in the JSON).
	rawIncomplete := func(t *testing.T) (list, search map[string]string) {
		t.Helper()
		mgr := newRBACManager(t, platformUnknownRBACYAML)
		collect := func(rows []map[string]json.RawMessage) map[string]string {
			out := map[string]string{}
			for _, r := range rows {
				var id string
				_ = json.Unmarshal(r["id"], &id)
				v, ok := r["metadata_incomplete"]
				out[id] = "absent"
				if ok {
					out[id] = string(v)
				}
			}
			return out
		}
		h := rbac.ResolveIdentity(rbac.HeaderResolver{})(mgr.Middleware(rbac.PermRead, nil)(ListTenants(&Deps{ConfigDir: dir, Writer: newTestWriter(dir), RBAC: mgr})))
		req := httptest.NewRequest(http.MethodGet, "/api/v1/tenants", nil)
		req.Header.Set("X-Forwarded-Email", "test@example.com")
		req.Header.Set("X-Forwarded-Groups", "all-tenants")
		w := httptest.NewRecorder()
		h.ServeHTTP(w, req)
		var listRows []map[string]json.RawMessage
		if err := json.Unmarshal(w.Body.Bytes(), &listRows); err != nil {
			t.Fatalf("LIST %d: %v: %s", w.Code, err, w.Body.String())
		}
		_, code, body := runSearch(t, dir, mgr, []string{"all-tenants"}, "")
		var resp struct {
			Items []map[string]json.RawMessage `json:"items"`
		}
		if err := json.Unmarshal(body, &resp); err != nil {
			t.Fatalf("search %d: %v: %s", code, err, body)
		}
		return collect(listRows), collect(resp.Items)
	}
	checkIncomplete := func(t *testing.T, phase, want string) {
		t.Helper()
		wantRows := map[string]string{"t1": want, "t2": want}
		list, search := rawIncomplete(t)
		if !reflect.DeepEqual(list, wantRows) || !reflect.DeepEqual(search, wantRows) {
			t.Errorf("%s: metadata_incomplete on LIST %v, on search %v; want %v", phase, list, search, wantRows)
		}
	}

	check(t, "platform readable", both)
	checkIncomplete(t, "platform readable", "absent")

	writeDanglingPlatformFile(t, dir)
	check(t, "platform unreadable", []string{})
	checkIncomplete(t, "platform unreadable", "true")
	// The rows still show the tenant files' own metadata.
	rows := listTenantsAs(t, dir, newRBACManager(t, platformUnknownRBACYAML), "all-tenants")
	if len(rows) != 2 || rows[0].Owner != "t1-team" || rows[0].Environment != "" || rows[1].Environment != "production" {
		t.Errorf("rows while unreadable = %+v, want t1 owner t1-team (no environment), t2 environment production", rows)
	}
	// Search handles the unknown rows as it does degraded rows: no metadata
	// filter matches them, free text matches the id. Each metadata filter is
	// queried with the value t1's own file writes (t1 is left out only
	// because its metadata is incomplete) and with a value it does not.
	mgr := newRBACManager(t, platformUnknownRBACYAML)
	for query, want := range map[string][]string{
		"environment=production":        {},
		"tier=gold":                     {},
		"tier=silver":                   {},
		"domain=finance":                {},
		"domain=payments":               {},
		"expected_exporters=mariadb":    {},
		"expected_exporters=postgresql": {},
		"tag=blue":                      {},
		"tag=red":                       {},
		"q=t1-team":                     {},
		"q=T1":                          {"t1"},
	} {
		if got := viewAs(t, mgr, "all-tenants", query).search; !reflect.DeepEqual(got, want) {
			t.Errorf("search %s while unreadable = %v, want %v", query, got, want)
		}
	}

	if err := os.Remove(filepath.Join(dir, "_dangling.yaml")); err != nil {
		t.Fatal(err)
	}
	check(t, "platform readable again", both)
	checkIncomplete(t, "platform readable again", "absent")
	if got := viewAs(t, mgr, "all-tenants", "environment=production").search; !reflect.DeepEqual(got, both) {
		t.Errorf("search environment=production after recovery = %v, want %v", got, both)
	}
	// With the platform layer readable again, t1's own values match.
	for _, query := range []string{"tier=gold", "domain=finance", "expected_exporters=mariadb", "tag=blue"} {
		if got := viewAs(t, mgr, "all-tenants", query).search; !reflect.DeepEqual(got, []string{"t1"}) {
			t.Errorf("search %s after recovery = %v, want [t1]", query, got)
		}
	}
}

// #4097: a row's `expected_exporters` is the exporter's reading of
// `_expected_exporters` through the tenant's layers — a root platform file's
// entry, the tenant file replacing it whole, a profile filling it in — and a
// value the exporter does not read lists nothing.
func TestListTenants_ExpectedExportersThroughTheLayers(t *testing.T) {
	t.Parallel()
	dir := testutil.ConfigDir(t, map[string]string{
		"_profiles.yaml": "profiles:\n  web:\n    _expected_exporters: [nginx, jvm]\n",
		"_platform.yaml": "tenants:\n  tplat:\n    _expected_exporters: [kafka]\n  tover:\n    _expected_exporters: [kafka, redis]\n",
		"tplat.yaml":     "tenants:\n  tplat: {}\n",
		"tover.yaml":     "tenants:\n  tover:\n    _expected_exporters: [mariadb]\n",
		"tprof.yaml":     "tenants:\n  tprof:\n    _profile: web\n",
		"tnone.yaml":     "tenants:\n  tnone:\n    _metadata:\n      owner: o\n",
		"tbad.yaml":      "tenants:\n  tbad:\n    _expected_exporters: [mariadb, nope]\n",
		"told.yaml":      "tenants:\n  told:\n    _metadata:\n      db_type: mariadb\n",
	})

	code, rows := listTenantRows(t, dir)
	if code != http.StatusOK {
		t.Fatalf("list: %d", code)
	}
	want := map[string][]string{
		"tplat": {"kafka"}, "tover": {"mariadb"}, "tprof": {"nginx", "jvm"},
		"tnone": nil, "tbad": nil, "told": nil,
	}
	for id, kinds := range want {
		if got := rows[id].ExpectedExporters; !reflect.DeepEqual(got, kinds) {
			t.Errorf("%s expected_exporters = %v, want %v", id, got, kinds)
		}
	}
}
