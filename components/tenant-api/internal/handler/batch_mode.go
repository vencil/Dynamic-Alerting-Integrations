package handler

// batch_mode.go is the `maintenance` / `silent` half of a batch op: starting
// a tenant's maintenance or silent mode with an end, ending it early, or
// removing one that has expired. A patch cannot do it — both settings are
// mappings when they have an end, and what ending one takes depends on what
// the tenant inherits. cfg.PlanModeEdit takes that decision with the
// exporter's own readings; this file applies it to the tenant's file, inside
// the write lock, on the tree the write lands on.

import (
	"errors"
	"fmt"
	"slices"
	"strings"
	"time"

	"github.com/vencil/tenant-api/internal/gitops"
	"github.com/vencil/threshold-exporter/pkg/confedit"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
	"gopkg.in/yaml.v3"
)

// BatchModes are the operational modes a batch op starts or ends.
type BatchModes struct {
	// Start, end or clean up maintenance (`_state_maintenance`: most of the
	// tenant's alerts do not fire; those marked `maintenance: page` still do).
	// Not together with `_state_maintenance` in patch.
	Maintenance *ModeOp `json:"maintenance,omitempty"`
	// Start, end or clean up silent mode (`_silent_mode`: alerts fire, no
	// notification is sent). Not together with `_silent_mode` in patch.
	Silent *ModeOp `json:"silent,omitempty"`
}

// ModeOp is one change of an operational mode.
type ModeOp struct {
	// start: on until expires. end: off now; the weekly recurring windows of
	// a maintenance setting stay. clear_expired: remove a setting whose
	// expires has passed, leave any other as it is. A tenant with nothing to
	// end or remove is left unchanged and does not fail the operation.
	Action string `json:"action" enums:"start,end,clear_expired"`
	// start of silent only, required there: the severities not notified.
	Target string `json:"target,omitempty" enums:"warning,critical,all"`
	// start only, required there: when the mode ends by itself (RFC3339), at
	// most 30 days from the write.
	Expires string `json:"expires,omitempty"`
	// start only: why, as shown in the expiry event.
	Reason string `json:"reason,omitempty" validate:"max=256"`
}

// modeOp is a ModeOp with the mode it is for.
type modeOp struct {
	mode cfg.OperationalMode
	op   *ModeOp
}

// ops are the modes m changes, in the order they are applied.
func (m BatchModes) ops() []modeOp {
	var out []modeOp
	if m.Maintenance != nil {
		out = append(out, modeOp{cfg.ModeMaintenance, m.Maintenance})
	}
	if m.Silent != nil {
		out = append(out, modeOp{cfg.ModeSilent, m.Silent})
	}
	return out
}

func (m BatchModes) noModes() bool { return m.Maintenance == nil && m.Silent == nil }

// violations judges the shape of m beside patch. Whether expires is in the
// future is judged when the op is written (cfg.PlanModeEdit): an async op may
// wait. field prefixes a field name with the op's path.
func (m BatchModes) violations(patch map[string]string, field func(string) string) []Violation {
	var out []Violation
	for _, mo := range m.ops() {
		at := field(string(mo.mode))
		add := func(name, reason string) {
			out = append(out, Violation{Field: at + "." + name, Reason: reason})
		}
		if _, set := patch[mo.mode.Key()]; set {
			out = append(out, Violation{Field: at, Reason: fmt.Sprintf("%q is also in patch: change it in one of the two", mo.mode.Key())})
		}
		op := mo.op
		switch cfg.ModeAction(op.Action) {
		case cfg.ModeStart:
			if _, err := time.Parse(time.RFC3339, op.Expires); err != nil {
				add("expires", "a start needs an end: an RFC3339 timestamp, e.g. 2026-07-01T00:00:00Z")
			}
			switch targets := cfg.SilentModeTargets(); {
			case mo.mode == cfg.ModeSilent && !slices.Contains(targets, op.Target):
				add("target", "must be one of "+strings.Join(targets, ", "))
			case mo.mode != cfg.ModeSilent && op.Target != "":
				add("target", "is for silent only")
			}
		case cfg.ModeEnd, cfg.ModeClearExpired:
			if op.Target != "" || op.Expires != "" || op.Reason != "" {
				add("action", fmt.Sprintf("%q takes no target, expires or reason", op.Action))
			}
		default:
			add("action", fmt.Sprintf("must be one of %s, %s, %s", cfg.ModeStart, cfg.ModeEnd, cfg.ModeClearExpired))
		}
	}
	return out
}

// mergeBatchOp is a batch op's merge: its patch and unset (mergePatchYAML),
// then its modes, on existing. src is the root platform layer of the tree the
// write lands on. notices are for the caller of an op that is not refused.
// gitops.ErrMergeNoOp when nothing changes.
func mergeBatchOp(existing []byte, op BatchOperation, src *platformMetadataSource, names gitops.TenantNames) (merged string, notices []string, err error) {
	if op.noModes() {
		merged, err = mergePatchYAML(existing, op.TenantID, op.Patch, op.Unset, names)
		return merged, nil, err
	}
	cur, changed := existing, false
	if len(op.Patch)+len(op.Unset) > 0 {
		merged, err = mergePatchYAML(existing, op.TenantID, op.Patch, op.Unset, names)
		switch {
		case err == nil:
			cur, changed = []byte(merged), true
		case !errors.Is(err, gitops.ErrMergeNoOp):
			return "", nil, err
		}
	}
	if tenantAbsentIn(cur, op.TenantID) {
		// A mode is of a tenant that has alerts; it does not create one.
		return "", nil, fmt.Errorf("%w: %s", gitops.ErrValidation, msgTenantAbsent)
	}
	if err := checkPartialWriteBase(op.TenantID, cur); err != nil {
		return "", nil, err
	}
	root, ok := src.rootPlatform()
	if !ok {
		return "", nil, fmt.Errorf("the platform files the tenant inherits from cannot be read")
	}
	now := time.Now()
	for _, mo := range op.ops() {
		body, err := cfg.DecodeTenantBody(cur)
		if err != nil {
			return "", nil, fmt.Errorf("decode current tenant yaml: %w", err)
		}
		expires, _ := time.Parse(time.RFC3339, mo.op.Expires) // checked in violations
		plan, err := cfg.PlanModeEdit(root, body, op.TenantID, mo.mode, cfg.ModeAction(mo.op.Action), expires, now)
		if err != nil {
			return "", nil, fmt.Errorf("%w: %s: %v", gitops.ErrValidation, mo.mode, err)
		}
		if plan.Notice != "" {
			notices = append(notices, fmt.Sprintf("NOTICE: tenant=%s: %s", op.TenantID, plan.Notice))
		}
		if plan.Change == cfg.ModeUnchanged {
			continue
		}
		next, err := applyModeChange(cur, op.TenantID, mo, plan.Change, expires, names)
		if err != nil {
			return "", nil, err
		}
		after, err := cfg.DecodeTenantBody(next)
		if err != nil {
			return "", nil, fmt.Errorf("decode the edited tenant yaml: %w", err)
		}
		if err := cfg.CheckModeEdit(body, after, op.TenantID, mo.mode, plan.Change, expires); err != nil {
			return "", nil, fmt.Errorf("%w: %s: %v", gitops.ErrValidation, mo.mode, err)
		}
		cur, changed = next, true
	}
	if !changed {
		return "", notices, gitops.ErrMergeNoOp
	}
	return string(cur), notices, nil
}

// applyModeChange edits the mode's line of tenants.<tenantID> in existing as
// change says and nothing else (verifyPartialWrite).
func applyModeChange(existing []byte, tenantID string, mo modeOp, change cfg.ModeChange, expires time.Time, names gitops.TenantNames) ([]byte, error) {
	doc, tenants, err := tenantsMapping(existing)
	if err != nil {
		return nil, err
	}
	block := confedit.MapValue(tenants, tenantID)
	if block == nil || block.Kind != yaml.MappingNode {
		return nil, fmt.Errorf("current tenant yaml `tenants.%s` is not a mapping", tenantID)
	}
	key := mo.mode.Key()
	edit := partialEdit{key: key, set: true}
	switch change {
	case cfg.ModeDelete:
		edit.set = false
		confedit.DeleteMapValue(block, key)
	case cfg.ModeSetDisable:
		edit.checkValue, edit.value = true, cfg.DisabledSpelling
		confedit.SetMapValue(block, key, confedit.StringNode(cfg.DisabledSpelling))
	case cfg.ModeSetOn, cfg.ModeStripSwitch:
		// The author's `recurring` stays, comments included.
		value := confedit.MapValue(block, key)
		if value == nil || value.Kind != yaml.MappingNode || confedit.MapValue(value, "recurring") == nil {
			value = &yaml.Node{Kind: yaml.MappingNode, Tag: "!!map"}
			confedit.SetMapValue(block, key, value)
		}
		for _, f := range cfg.ModeSwitchFields {
			confedit.DeleteMapValue(value, f)
		}
		if change == cfg.ModeSetOn {
			for _, f := range [][2]string{
				{"target", mo.op.Target},
				{"expires", expires.UTC().Format(time.RFC3339)},
				{"reason", mo.op.Reason},
			} {
				if f[1] != "" {
					confedit.SetMapValue(value, f[0], confedit.StringNode(f[1]))
				}
			}
		}
	default:
		return nil, fmt.Errorf("unknown mode change %d", change)
	}
	out, err := confedit.Encode(doc)
	if err != nil {
		return nil, fmt.Errorf("re-encode tenant yaml: %w", err)
	}
	if err := verifyPartialWrite(existing, out, tenantID, []partialEdit{edit}, names); err != nil {
		return nil, err
	}
	return out, nil
}
