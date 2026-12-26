package config

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// modePlanNow is a Wednesday, 12:00 UTC.
var modePlanNow = time.Date(2026, 7, 1, 12, 0, 0, 0, time.UTC)

const (
	platformOff = "state_filters:\n  maintenance:\n    default_state: disable\n"
	platformOn  = "state_filters:\n  maintenance:\n    default_state: enable\n"
	openWindow  = "recurring: [{weekdays: [wed], window: '11:00-13:00'}]"
	shutWindow  = "recurring: [{weekdays: [sun], window: '02:00-04:00'}]"
)

func planMode(t *testing.T, defaults, profiles, block string, mode OperationalMode, action ModeAction, expires time.Time) (ModePlan, error) {
	t.Helper()
	dir := t.TempDir()
	files := map[string]string{"_defaults.yaml": defaults}
	if profiles != "" {
		files["_profiles.yaml"] = profiles
	}
	for name, text := range files {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(text), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	body, err := DecodeTenantBody([]byte("tenants:\n  t1:\n    " + block + "\n"))
	if err != nil {
		t.Fatalf("decode %q: %v", block, err)
	}
	return PlanModeEdit(LoadRootPlatform(dir), body, "t1", mode, action, expires, modePlanNow)
}

func TestPlanModeEdit(t *testing.T) {
	t.Parallel()
	const (
		future = "'2026-07-01T18:00:00Z'"
		past   = "'2026-07-01T06:00:00Z'"
	)
	soon := modePlanNow.Add(time.Hour)
	profile := func(line string) string { return "profiles:\n  p:\n    " + line + "\n" }
	m, s := ModeMaintenance, ModeSilent
	cases := []struct {
		name, defaults, profiles, block string
		mode                            OperationalMode
		action                          ModeAction
		expires                         time.Time
		want                            ModeChange
		notice, refused                 string // a part of it; "" = none
	}{
		{"start on a tenant without the key", platformOff, "", "mysql_connections: '80'", m, ModeStart, soon, ModeSetOn, "", ""},
		{"start extends a timed one", platformOff, "", "_state_maintenance: {expires: " + future + "}", m, ModeStart, soon, ModeSetOn, "", ""},
		{"start replaces an expired one", platformOff, "", "_state_maintenance: {expires: " + past + "}", m, ModeStart, soon, ModeSetOn, "", ""},
		{"start beside weekly windows", platformOff, "", "_state_maintenance: {" + shutWindow + "}", m, ModeStart, soon, ModeSetOn, "", ""},
		{"start over disable", platformOff, "", "_state_maintenance: disable", m, ModeStart, soon, ModeSetOn, "", ""},
		{"start in the past", platformOff, "", "x: '1'", m, ModeStart, modePlanNow, 0, "", "not in the future"},
		{"start too long", platformOff, "", "x: '1'", m, ModeStart, modePlanNow.Add(MaxModeDuration + time.Second), 0, "", "more than 30 days"},
		{"start at the limit", platformOff, "", "x: '1'", m, ModeStart, modePlanNow.Add(MaxModeDuration), ModeSetOn, "", ""},
		{"start without the filter", "defaults: {}\n", "", "x: '1'", m, ModeStart, soon, 0, "", "state_filters"},
		{"start over an endless one", platformOff, "", "_state_maintenance: enable", m, ModeStart, soon, 0, "", "no end"},
		{"start under a default_state that is on", platformOn, "", "x: '1'", m, ModeStart, soon, 0, "", "no end"},
		{"start over switched-off windows", platformOff, "", "_state_maintenance: {target: disable, " + shutWindow + "}", m, ModeStart, soon, 0, "", "switch them on again"},
		{"start over inherited windows", platformOff, profile("_state_maintenance: {" + shutWindow + "}"), "_profile: p", m, ModeStart, soon, 0, "", "inherits"},
		{"start over unreadable windows", platformOff, "", "_state_maintenance: {expires: nope, " + shutWindow + "}", m, ModeStart, soon, 0, "", "cannot be read"},

		{"end a timed one", platformOff, "", "_state_maintenance: {expires: " + future + "}", m, ModeEnd, time.Time{}, ModeDelete, "", ""},
		{"end an endless one", platformOff, "", "_state_maintenance: enable", m, ModeEnd, time.Time{}, ModeDelete, "", ""},
		{"end an unreadable one", platformOff, "", "_state_maintenance: purple", m, ModeEnd, time.Time{}, ModeDelete, "", ""},
		{"end keeps the windows", platformOff, "", "_state_maintenance: {expires: " + future + ", " + shutWindow + "}", m, ModeEnd, time.Time{}, ModeStripSwitch, "", ""},
		{"end inside a window", platformOff, "", "_state_maintenance: {target: enable, expires: " + future + ", " + openWindow + "}", m, ModeEnd, time.Time{}, ModeStripSwitch, "window is open", ""},
		{"end with windows alone", platformOff, "", "_state_maintenance: {" + openWindow + "}", m, ModeEnd, time.Time{}, ModeUnchanged, "window is open", ""},
		{"end leaves switched-off windows off", platformOff, "", "_state_maintenance: {target: disable, " + openWindow + "}", m, ModeEnd, time.Time{}, ModeUnchanged, "", ""},
		{"end when off", platformOff, "", "x: '1'", m, ModeEnd, time.Time{}, ModeUnchanged, "", ""},
		{"end keeps a deliberate disable", platformOn, "", "_state_maintenance: disable", m, ModeEnd, time.Time{}, ModeUnchanged, "", ""},
		{"end under a default_state that is on", platformOn, "", "_state_maintenance: {expires: " + future + "}", m, ModeEnd, time.Time{}, ModeSetDisable, "platform turns", ""},
		{"end a default_state that is on", platformOn, "", "x: '1'", m, ModeEnd, time.Time{}, ModeSetDisable, "platform turns", ""},
		{"end a null under a default_state that is on", platformOn, "", "_state_maintenance: null", m, ModeEnd, time.Time{}, ModeSetDisable, "platform turns", ""},
		{"end over a profile's", platformOff, profile("_state_maintenance: enable"), "_profile: p", m, ModeEnd, time.Time{}, ModeSetDisable, "platform turns", ""},
		{"end over a profile's windows", platformOff, profile("_state_maintenance: {expires: " + future + ", " + shutWindow + "}"), "_profile: p", m, ModeEnd, time.Time{}, 0, "", "change it there"},
		{"end does not uncover a profile's windows", platformOff, profile("_state_maintenance: {" + shutWindow + "}"), "_profile: p\n    _state_maintenance: enable", m, ModeEnd, time.Time{}, ModeSetDisable, "platform turns", ""},

		{"clear an expired one", platformOff, "", "_state_maintenance: {expires: " + past + "}", m, ModeClearExpired, time.Time{}, ModeDelete, "", ""},
		{"clear keeps the windows", platformOff, "", "_state_maintenance: {expires: " + past + ", " + shutWindow + "}", m, ModeClearExpired, time.Time{}, ModeStripSwitch, "", ""},
		{"clear leaves a running one", platformOff, "", "_state_maintenance: {expires: " + future + "}", m, ModeClearExpired, time.Time{}, ModeUnchanged, "", ""},
		{"clear leaves an endless one", platformOff, "", "_state_maintenance: enable", m, ModeClearExpired, time.Time{}, ModeUnchanged, "", ""},
		{"clear does not turn a default_state on", platformOn, "", "_state_maintenance: {expires: " + past + "}", m, ModeClearExpired, time.Time{}, ModeSetDisable, "platform turns", ""},
		{"clear cannot reach a profile's", platformOff, profile("_state_maintenance: {expires: " + past + "}"), "_profile: p", m, ModeClearExpired, time.Time{}, ModeUnchanged, "remove it there", ""},

		{"silent start", platformOff, "", "x: '1'", s, ModeStart, soon, ModeSetOn, "", ""},
		{"silent start needs no filter", "defaults: {}\n", "", "x: '1'", s, ModeStart, soon, ModeSetOn, "", ""},
		{"silent start over an endless one", platformOff, "", "_silent_mode: warning", s, ModeStart, soon, 0, "", "no end"},
		{"silent end", platformOff, "", "_silent_mode: {target: all, expires: " + future + "}", s, ModeEnd, time.Time{}, ModeDelete, "", ""},
		{"silent end over a profile's", platformOff, profile("_silent_mode: warning"), "_profile: p\n    _silent_mode: all", s, ModeEnd, time.Time{}, ModeSetDisable, "platform turns", ""},
		{"silent clear", platformOff, "", "_silent_mode: {target: all, expires: " + past + "}", s, ModeClearExpired, time.Time{}, ModeDelete, "", ""},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got, err := planMode(t, tc.defaults, tc.profiles, tc.block, tc.mode, tc.action, tc.expires)
			if tc.refused != "" {
				if err == nil || !strings.Contains(err.Error(), tc.refused) {
					t.Fatalf("err = %v, want one holding %q (plan %+v)", err, tc.refused, got)
				}
				return
			}
			if err != nil {
				t.Fatalf("refused: %v", err)
			}
			if got.Change != tc.want {
				t.Errorf("change = %d, want %d (notice %q)", got.Change, tc.want, got.Notice)
			}
			if (tc.notice == "") != (got.Notice == "") || !strings.Contains(got.Notice, tc.notice) {
				t.Errorf("notice = %q, want one holding %q", got.Notice, tc.notice)
			}
		})
	}
}
