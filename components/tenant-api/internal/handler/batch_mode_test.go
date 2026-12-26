package handler

// The `maintenance` / `silent` fields of a batch op, end to end in both write
// modes: which edit a request leads to is cfg.PlanModeEdit's
// (pkg/config/mode_edit_test.go); here, that it lands on the right line and
// nothing else, and that a refusal names the op.

import (
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/platform"
)

const modeDefaults = "defaults:\n  mysql_connections: 80\n" +
	"state_filters:\n  maintenance:\n    default_state: disable\n"

func in(d time.Duration) string { return time.Now().Add(d).UTC().Format(time.RFC3339) }

// runModeBatch runs ops over tenant t1's block and returns the response and
// t1's file as written — on the serving tree, or on the PR's branch.
func runModeBatch(t *testing.T, mode WriteMode, defaults, block, ops string) (BatchResponse, string) {
	t.Helper()
	dir := seedGitTree(t, map[string]string{
		"_defaults.yaml": defaults,
		"t1.yaml":        "tenants:\n  t1:\n    mysql_connections: '70' # agreed with the owner\n" + block,
	})
	d := &Deps{Writer: newTestWriter(dir), ConfigDir: dir, RBAC: adminRBAC(t), WriteMode: mode}
	branch := ""
	if mode == WriteModePRGitHub {
		d.PRClient = &mockPlatformClient{providerName: "github",
			createPRFunc: func(_, _, h string, _ []string) (*platform.PRInfo, error) {
				branch = h
				return &platform.PRInfo{Number: 9, WebURL: "https://example/pr/9", State: "open"}, nil
			}}
		d.PRTracker = &mockPlatformTracker{}
	}
	resp := runTenantBatch(t, dir, d, ops)
	if branch != "" {
		out, err := exec.Command("git", "-C", dir, "show", prBranchRef(branch)+":t1.yaml").Output()
		if err != nil {
			t.Fatalf("read the PR branch: %v", err)
		}
		return resp, string(out)
	}
	file, err := os.ReadFile(filepath.Join(dir, "t1.yaml"))
	if err != nil {
		t.Fatal(err)
	}
	return resp, string(file)
}

func TestBatchTenants_Modes(t *testing.T) {
	expires := in(2 * time.Hour)
	const weekly = "      recurring:\n        # agreed with the DBA\n        - weekdays: [sun]\n          window: \"02:00-04:00\"\n"
	const base = "tenants:\n  t1:\n    mysql_connections: '70' # agreed with the owner\n"
	cases := []struct{ name, defaults, block, op, want string }{
		{"start maintenance", modeDefaults, "",
			`"maintenance":{"action":"start","expires":"` + expires + `","reason":"db: upgrade"}`,
			"    _state_maintenance:\n      expires: \"" + expires + "\"\n      reason: \"db: upgrade\"\n"},
		{"start keeps the weekly windows", modeDefaults, "    _state_maintenance:\n      reason: old\n" + weekly,
			`"maintenance":{"action":"start","expires":"` + expires + `"}`,
			"    _state_maintenance:\n" + weekly + "      expires: \"" + expires + "\"\n"},
		{"end keeps the weekly windows", modeDefaults, "    _state_maintenance:\n      target: enable\n      expires: \"" + expires + "\"\n" + weekly,
			`"maintenance":{"action":"end"}`, "    _state_maintenance:\n" + weekly},
		{"end a mapping", modeDefaults, "    _state_maintenance:\n      expires: \"" + expires + "\"\n",
			`"maintenance":{"action":"end"}`, ""},
		{"end under a default_state that is on", strings.Replace(modeDefaults, "disable", "enable", 1), "",
			`"maintenance":{"action":"end"}`, "    _state_maintenance: \"disable\"\n"},
		{"clear an expired silence", modeDefaults, "    _silent_mode:\n      target: all\n      expires: \"" + in(-time.Hour) + "\"\n",
			`"silent":{"action":"clear_expired"}`, ""},
		{"both modes and a patch", modeDefaults, "    _silent_mode: all\n",
			`"patch":{"mysql_connections":"75"},"maintenance":{"action":"start","expires":"` + expires + `"},"silent":{"action":"end"}`,
			"    _state_maintenance:\n      expires: \"" + expires + "\"\n"},
		{"start silent", modeDefaults, "",
			`"silent":{"action":"start","target":"warning","expires":"` + expires + `"}`,
			"    _silent_mode:\n      target: \"warning\"\n      expires: \"" + expires + "\"\n"},
	}
	for _, mode := range bothModes {
		for _, tc := range cases {
			t.Run(string(mode)+"/"+tc.name, func(t *testing.T) {
				resp, file := runModeBatch(t, mode, tc.defaults, tc.block, `[{"tenant_id":"t1",`+tc.op+`}]`)
				if got := statuses(resp.Results); got != okStatus(mode) {
					t.Fatalf("statuses = %s: %+v", got, resp.Results)
				}
				want := base + tc.want
				if strings.Contains(tc.op, `"75"`) {
					want = strings.Replace(want, "'70' # agreed with the owner", `"75"`, 1)
				}
				if file != want {
					t.Errorf("t1.yaml:\n%s\nwant:\n%s", file, want)
				}
			})
		}
	}
}

// A mode op that changes nothing writes nothing, and one that leaves the mode
// on says so — in the op's warnings (direct) or the batch's (PR).
func TestBatchTenants_ModeNotice(t *testing.T) {
	now := time.Now().UTC()
	window := now.Add(-time.Hour).Format("15:04") + "-" + now.Add(time.Hour).Format("15:04")
	block := "    _state_maintenance:\n      recurring:\n        - weekdays: [sun, mon, tue, wed, thu, fri, sat]\n          window: \"" + window + "\"\n"
	for _, mode := range bothModes {
		t.Run(string(mode), func(t *testing.T) {
			resp, file := runModeBatch(t, mode, modeDefaults, block, `[{"tenant_id":"t1","maintenance":{"action":"end"}}]`)
			got := resp.Warnings
			if mode == WriteModeDirect {
				got = resp.Results[0].Warnings
			}
			if !strings.Contains(strings.Join(got, "\n"), "tenant=t1: maintenance is still on") {
				t.Errorf("warnings = %q, want the open window named; response %+v", got, resp)
			}
			if !strings.HasSuffix(file, block) || resp.PRURL != "" {
				t.Errorf("wrote something: PR %q, file:\n%s", resp.PRURL, file)
			}
		})
	}
}

func TestBatchTenants_ModeRefused(t *testing.T) {
	soon := in(time.Hour)
	const sundays = `recurring: [{weekdays: [sun], window: "02:00-04:00"}]`
	cases := []struct{ name, defaults, block, op, want string }{
		{"already past", modeDefaults, "", `{"tenant_id":"t1","maintenance":{"action":"start","expires":"` + in(-time.Minute) + `"}}`, "not in the future"},
		{"no such filter", "defaults:\n  mysql_connections: 80\n", "", `{"tenant_id":"t1","maintenance":{"action":"start","expires":"` + soon + `"}}`, "state_filters"},
		{"already endless", modeDefaults, "    _silent_mode: all\n", `{"tenant_id":"t1","silent":{"action":"start","target":"all","expires":"` + soon + `"}}`, "no end"},
		{"no such tenant", modeDefaults, "", `{"tenant_id":"t-new","maintenance":{"action":"start","expires":"` + soon + `"}}`, msgTenantAbsent},
		// What a YAML merge key brings in is read but not written there.
		{"merged windows, start", modeDefaults, "    _state_maintenance: {<<: {" + sundays + "}}\n", `{"tenant_id":"t1","maintenance":{"action":"start","expires":"` + soon + `"}}`, "merge key"},
		{"merged line, start", modeDefaults, "    <<: {_state_maintenance: {" + sundays + "}}\n", `{"tenant_id":"t1","maintenance":{"action":"start","expires":"` + soon + `"}}`, "merge key"},
		{"merged switch, end", modeDefaults, "    _state_maintenance: {<<: {target: enable}, " + sundays + "}\n", `{"tenant_id":"t1","maintenance":{"action":"end"}}`, "merge key"},
		{"merged end, end", modeDefaults, "    _state_maintenance: {<<: {target: enable, expires: \"" + soon + "\"}, " + sundays + "}\n", `{"tenant_id":"t1","maintenance":{"action":"end"}}`, "merge key"},
		{"merged expired, clear", modeDefaults, "    _state_maintenance: {<<: {expires: \"" + in(-time.Hour) + "\"}, " + sundays + "}\n", `{"tenant_id":"t1","maintenance":{"action":"clear_expired"}}`, "merge key"},
	}
	for _, mode := range bothModes {
		for _, tc := range cases {
			t.Run(string(mode)+"/"+tc.name, func(t *testing.T) {
				resp, file := runModeBatch(t, mode, tc.defaults, tc.block, `[{"tenant_id":"t1","patch":{"mysql_connections":"75"}},`+tc.op+`]`)
				r := resp.Results[1]
				if statuses(resp.Results) != "not_applied,error" || r.Code != errcode.BadRequest || !strings.Contains(r.Message, tc.want) {
					t.Errorf("results = %+v, want the second refused with %q", resp.Results, tc.want)
				}
				if strings.Contains(file, "75") {
					t.Errorf("a refused batch wrote:\n%s", file)
				}
			})
		}
	}
}

func TestBatchTenants_ModeValidation(t *testing.T) {
	start := func(extra string) string { return `{"action":"start","expires":"` + in(time.Hour) + `"` + extra + `}` }
	cases := []struct{ name, op, field, reason string }{
		{"unknown action", `"maintenance":{"action":"stop"}`, "operations[0].maintenance.action", "must be one of start, end, clear_expired"},
		{"start with no end", `"maintenance":{"action":"start"}`, "operations[0].maintenance.expires", "RFC3339"},
		{"maintenance has no target", `"maintenance":` + start(`,"target":"all"`), "operations[0].maintenance.target", "silent only"},
		{"silent needs a target", `"silent":` + start(""), "operations[0].silent.target", "must be one of"},
		{"end takes nothing", `"silent":{"action":"end","reason":"x"}`, "operations[0].silent.action", "takes no"},
		{"both ways at once", `"patch":{"_silent_mode":"all"},"silent":{"action":"end"}`, "operations[0].silent", "also in patch"},
		{"long reason", `"maintenance":` + start(`,"reason":"`+strings.Repeat("x", 257)+`"`), "operations[0].maintenance.reason", "256"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			dir := t.TempDir()
			w := postTenantBatch(t, &Deps{Writer: newTestWriter(dir), ConfigDir: dir, RBAC: adminRBAC(t)}, `[{"tenant_id":"t1",`+tc.op+`}]`)
			if w.Code != http.StatusBadRequest {
				t.Fatalf("status = %d: %s", w.Code, w.Body.String())
			}
			assertInvalidBody(t, w, tc.field, tc.reason, true)
		})
	}
}

// One group-wide mode change, and a member that no longer exists is skipped.
func TestGroupBatch_Mode(t *testing.T) {
	for _, mode := range bothModes {
		t.Run(string(mode), func(t *testing.T) {
			files := unsetGroupTree()
			files["_groups.yaml"] = "groups:\n  g-fin:\n    label: Finance\n    members: [t-g-ok, t-gone]\n"
			f := newGroupBatchFixtureOver(t, mode, files)
			resp := decodeGroupBatch(t, f.post(t, `{"silent":{"action":"start","target":"all","expires":"`+in(time.Hour)+`"}}`))
			got := map[string]string{}
			for _, r := range resp.Results {
				got[r.TenantID] = r.Status
			}
			if got["t-g-ok"] != okStatus(mode) {
				t.Errorf("t-g-ok = %q, want %s: %+v", got["t-g-ok"], okStatus(mode), resp)
			}
			if s, listed := got["t-gone"]; listed && s != "skipped" {
				t.Errorf("t-gone = %q, want skipped", s)
			}
		})
	}
}

func TestMe_WritesNotDelivered(t *testing.T) {
	t.Parallel()
	for _, want := range []bool{false, true} {
		rec := httptest.NewRecorder()
		asUnrestrictedOn(t, Me, &Deps{WritesNotDelivered: want}).ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/v1/me", nil))
		if got := strings.Contains(rec.Body.String(), `"writes_not_delivered":true`); rec.Code != http.StatusOK || got != want {
			t.Errorf("WritesNotDelivered=%v: %d %s", want, rec.Code, rec.Body)
		}
	}
}
