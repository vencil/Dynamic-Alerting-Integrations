//config:layer view

package config

import (
	"errors"
	"fmt"
	"reflect"
	"strings"
	"time"
)

// An API caller starts or ends a tenant's maintenance / silent mode without
// knowing how the tenant's file spells it (POST /tenants/batch `maintenance`
// / `silent`). What to do to the line depends on what the readers make of it
// — and of what the tenant inherits once the line is gone — so the decision
// is taken here, with their own readings, and the caller only edits the line.

// OperationalMode is one of the two modes PlanModeEdit plans.
type OperationalMode string

const (
	ModeMaintenance OperationalMode = "maintenance"
	ModeSilent      OperationalMode = "silent"
)

// Key is the tenant key the mode is written under.
func (m OperationalMode) Key() string {
	if m == ModeMaintenance {
		return "_state_" + maintenanceFilterName
	}
	return "_silent_mode"
}

// ModeAction is what a caller asks for.
type ModeAction string

const (
	// ModeStart turns the mode on until an expiry.
	ModeStart ModeAction = "start"
	// ModeEnd turns it off now. A maintenance setting's weekly recurring
	// windows stay.
	ModeEnd ModeAction = "end"
	// ModeClearExpired removes a setting whose expires has passed and
	// leaves any other setting as it is.
	ModeClearExpired ModeAction = "clear_expired"
)

// MaxModeDuration is the longest a ModeStart may last. A longer one is most
// likely a mistyped date; a deliberate one is written in the tenant's file.
const MaxModeDuration = 30 * 24 * time.Hour

// ModeSwitchFields are the fields of the structured form that a mode's one-off
// setting is made of: what ModeStart replaces and ModeStripSwitch removes.
// `recurring` is not one.
var ModeSwitchFields = []string{"enabled", "expires", "reason", "target"}

// SilentModeTargets are the targets that silence something.
func SilentModeTargets() []string { return append([]string(nil), silentModeTargets...) }

// ModeChange is the edit PlanModeEdit asks for on the tenant's line.
type ModeChange int

const (
	// ModeUnchanged: the line stays as it is.
	ModeUnchanged ModeChange = iota
	// ModeSetOn: the ModeSwitchFields are replaced by the start's own; any
	// other field (`recurring`) stays.
	ModeSetOn
	// ModeStripSwitch: the ModeSwitchFields are removed; `recurring` stays.
	ModeStripSwitch
	// ModeDelete: the line is removed.
	ModeDelete
	// ModeSetDisable: the line becomes DisabledSpelling, because without it
	// the tenant would inherit a setting that turns the mode on.
	ModeSetDisable
)

// DisabledSpelling is the word ModeSetDisable writes.
const DisabledSpelling = disabledSpelling

// ModePlan is PlanModeEdit's answer.
type ModePlan struct {
	Change ModeChange
	// Notice says what the caller would not expect of the result; "" when
	// there is nothing to say. It names no tenant and quotes no value.
	Notice string
}

// modeReading is a setting of either mode, reduced to what a plan needs.
type modeReading struct {
	// on: switched on, whatever expires says; hasExpires / expires its end.
	on         bool
	hasExpires bool
	expires    time.Time
	// recurring: the value writes `recurring`, whether or not it is in
	// effect; windows: those windows are in effect.
	recurring bool
	windows   []maintenanceWindow
	// unread: a value the reader ignores.
	unread bool
}

func (r modeReading) expired(now time.Time) bool { return r.on && r.hasExpires && now.After(r.expires) }

// onNow reports whether the one-off setting is on at now, windows aside.
func (r modeReading) onNow(now time.Time) bool { return r.on && !r.expired(now) }

func (r modeReading) windowOpen(now time.Time) bool {
	for _, w := range r.windows {
		if w.contains(now) {
			return true
		}
	}
	return false
}

// readMode reads the tenant's value of mode in keys. A tenant that has none
// (a null is none) follows the maintenance filter's default_state.
func readMode(mode OperationalMode, keys map[string]ScheduledValue, defaultOn bool) modeReading {
	sv, ok := tenantReserved(keys, mode.Key())
	if !ok {
		return modeReading{on: mode == ModeMaintenance && defaultOn}
	}
	if mode == ModeSilent {
		r := silentModeOf(sv)
		return modeReading{on: r.kind == silentModeActive, hasExpires: r.hasExpires, expires: r.expires, unread: r.problem() != ""}
	}
	r := stateValueOf(maintenanceFilterName, sv)
	node, _, _ := structureOf(sv)
	return modeReading{on: r.kind == stateValueOn, hasExpires: r.hasExpires, expires: r.expires,
		recurring: mappingHasKey(node, "recurring"), windows: r.windows, unread: r.writeProblem() != ""}
}

// PlanModeEdit decides what action does to tenant's line for mode in body, the
// tenant's own file, over the root platform layer root, at now. expires is read
// for ModeStart only. An error is a refusal, worded for the caller: it names
// no tenant and quotes no value.
func PlanModeEdit(root RootPlatform, body ThresholdConfig, tenant string, mode OperationalMode, action ModeAction, expires, now time.Time) (ModePlan, error) {
	key := mode.Key()
	own := body.Tenants[tenant]
	_, hasLine := own[key]

	without := ThresholdConfig{Tenants: map[string]map[string]ScheduledValue{tenant: {}}}
	for k, v := range own {
		if k != key {
			without.Tenants[tenant][k] = v
		}
	}
	platform := root.Merge(without, now).display
	filter, declared := platform.StateFilters[maintenanceFilterName]
	defaultOn := declared && !isDisabled(strings.TrimSpace(strings.ToLower(filter.DefaultState)))
	inherited := readMode(mode, platform.Tenants[tenant], defaultOn)
	cur := inherited
	if hasLine {
		cur = readMode(mode, own, defaultOn)
	}

	if hasLine && cur.unread && cur.recurring {
		return ModePlan{}, fmt.Errorf("the tenant's %s has recurring windows but cannot be read as written, so it is ignored; correct it in the tenant's file first", key)
	}
	switch action {
	case ModeStart:
		return planModeStart(mode, hasLine, declared, cur, expires, now)
	case ModeEnd:
		return planModeEnd(mode, hasLine, cur, inherited, now)
	case ModeClearExpired:
		if !cur.expired(now) {
			return ModePlan{}, nil
		}
		if !hasLine {
			return ModePlan{Notice: fmt.Sprintf("the expired %s is not in the tenant's file: it comes from a platform file or a profile, remove it there", key)}, nil
		}
		return planModeEnd(mode, hasLine, cur, inherited, now)
	}
	return ModePlan{}, fmt.Errorf("unknown action")
}

// CheckModeEdit reads the tenant's line for mode back from after, the file with
// change made to it, and refuses an edit that did not have the effect asked
// for: the mode on until expires, or off, with the windows of before. The
// caller edits the line as it is written; a part of it that comes in through
// a YAML merge key is not there to edit.
func CheckModeEdit(before, after ThresholdConfig, tenant string, mode OperationalMode, change ModeChange, expires time.Time) error {
	was := readMode(mode, before.Tenants[tenant], false)
	is := readMode(mode, after.Tenants[tenant], false)
	_, hasLine := after.Tenants[tenant][mode.Key()]
	sameWindows := reflect.DeepEqual(was.windows, is.windows)
	ok := false
	switch change {
	case ModeUnchanged:
		ok = true
	case ModeSetOn:
		ok = is.on && is.hasExpires && is.expires.Equal(expires.Truncate(time.Second)) && sameWindows
	case ModeStripSwitch:
		ok = !is.on && !is.hasExpires && sameWindows
	case ModeSetDisable:
		ok = !is.on && len(is.windows) == 0
	case ModeDelete:
		ok = !hasLine
	}
	if !ok {
		return fmt.Errorf("the tenant's %s cannot be changed here without losing or keeping a part it does not write itself (a YAML merge key, `<<`); change it in the tenant's file", mode.Key())
	}
	return nil
}

func planModeStart(mode OperationalMode, hasLine, declared bool, cur modeReading, expires, now time.Time) (ModePlan, error) {
	key := mode.Key()
	switch {
	case mode == ModeMaintenance && !declared:
		return ModePlan{}, errors.New("the platform's _defaults.yaml declares no `maintenance` entry under state_filters, so a maintenance setting has no effect")
	case !expires.After(now):
		return ModePlan{}, errors.New("expires is not in the future")
	case expires.Sub(now) > MaxModeDuration:
		return ModePlan{}, fmt.Errorf("expires is more than %d days away; write a longer one in the tenant's file", int(MaxModeDuration.Hours()/24))
	case cur.on && !cur.hasExpires:
		return ModePlan{}, fmt.Errorf("it is already on with no end (%s); a start would give it one. End it first if that is what you want", key)
	case !hasLine && (cur.onNow(now) || len(cur.windows) > 0):
		return ModePlan{}, fmt.Errorf("the tenant inherits a %s that is in effect from a platform file or a profile, and a setting of its own would replace it", key)
	case hasLine && !cur.on && cur.recurring && len(cur.windows) == 0:
		return ModePlan{}, fmt.Errorf("the tenant's %s is switched off together with its recurring windows, and a start would switch them on again; change it in the tenant's file", key)
	}
	return ModePlan{Change: ModeSetOn}, nil
}

func planModeEnd(mode OperationalMode, hasLine bool, cur, inherited modeReading, now time.Time) (ModePlan, error) {
	key := mode.Key()
	stillOn := ""
	if cur.windowOpen(now) {
		stillOn = "maintenance is still on: a weekly recurring window is open now"
	}
	if !hasLine {
		switch {
		case !cur.onNow(now):
			return ModePlan{Notice: stillOn}, nil
		case len(cur.windows) > 0:
			return ModePlan{}, fmt.Errorf("the tenant inherits its %s, recurring windows included, from a platform file or a profile; change it there", key)
		}
	} else {
		switch {
		case cur.unread:
			// Ignored as written, no windows (PlanModeEdit): it goes.
		case len(cur.windows) > 0 && cur.on:
			return ModePlan{Change: ModeStripSwitch, Notice: stillOn}, nil
		case !cur.on:
			return ModePlan{Notice: stillOn}, nil
		}
	}
	// Without the line the tenant is on what it inherits: that must not turn
	// the mode on, now or in a window.
	if inherited.onNow(now) || len(inherited.windows) > 0 {
		return ModePlan{Change: ModeSetDisable, Notice: fmt.Sprintf(
			"the platform turns %s on for this tenant, so its file now says %q and keeps it off until that line is removed", mode, disabledSpelling)}, nil
	}
	return ModePlan{Change: ModeDelete}, nil
}
