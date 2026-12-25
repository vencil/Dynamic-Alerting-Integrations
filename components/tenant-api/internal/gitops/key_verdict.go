package gitops

// The shared key verdict on a write the generator passed (ADR-205 §5):
// which of the keys of the tenants the write touches no reader reads.
// An error finding about a tenant the write is for refuses the write
// (keyVerdictRefusal, 400 as the key check that came before it); one the
// file already held counts too. Everything else is turned into lines of the
// write's warnings, under the same disclosure rules as every other message
// a write returns (#1530, #3039):
//
//   - a finding in a file this write changes is about the tenants it names:
//     about a tenant the write is for, it is shown (the caller's write for
//     it was admitted), in a direct batch on that tenant's op; about another
//     tenant the file declares, only when the caller may name it
//     (TenantNames);
//   - every other finding (a profile, a platform file, a file the write
//     does not change) is the platform's: shown only to a caller who sees
//     the whole tree (WithTreeVisible), and once per write — to anyone else
//     one line says only that there is something (a series_collision of the
//     written tenant is the exception: it refuses the write, its file not
//     named — keyVerdictRefusal); the log counts them by
//     kind, never their key, file, tenants or reason (#1560 ⑤-b);
//   - a verdict that did not complete says so, with its reason only: the
//     generator's message can carry a platform path or a program's stderr.
//
// The verdict judges the tree after the write; it is not compared with the
// tree before it, so a finding can be one the write did not cause. A write
// that changes nothing carries no verdict (most paths do not ask the
// generator at all; a PR-mode PUT asks before it finds nothing to commit,
// and drops the answer).

import (
	"context"
	"fmt"
	"log/slog"
	"sort"
	"strconv"
	"strings"

	"github.com/go-chi/chi/v5/middleware"
	"github.com/vencil/tenant-api/internal/errkind"
)

// KeyVerdict is the generator container's key verdict on a passed write
// (its `key_verdict`).
type KeyVerdict struct {
	// Status is KeyVerdictComplete or KeyVerdictNotCompleted.
	Status string
	// Reason is why a verdict did not complete: the generator's reasons
	// (no_time, deadline, memory, error, platform_file; an
	// older generator's preempted) or
	// KeyVerdictNotReported.
	Reason string
	// Findings are the keys no reader reads (complete only); Truncated
	// counts those the generator did not send.
	Findings  []KeyFinding
	Truncated int
}

// KeyFinding is one finding of a KeyVerdict: a key (Key, as the file
// spells it) written in File (relative to conf.d; "" when no single file
// applies) that reaches Tenants. Kind is unread, disable_noop,
// disable_cascade, value_unread, dead_entry, schedule_unread, series_collision or
// profile_not_judged; Severity the one ADR-205
// §4 gives the gates once they block; Reason the verdict's reason
// for an unread key — judged over the whole UTC day, never about a
// threshold's value (#3835: no value_non_finite / value_unparsed; the value
// is the main gate's) — the reader's problem for a value_unread one, the
// first entry's reason for a dead_entry one.
type KeyFinding struct {
	Severity string
	Kind     string
	Key      string
	File     string
	Tenants  []string
	Reason   string
	// Hint (#3829): a retired key's hint, naming what replaces it or
	// saying to delete it; "" for any other finding.
	Hint string
	// SameSeriesAs: a series_collision's other keys; nil for any other
	// finding.
	SameSeriesAs []string
	// Blocks: the shared verdict says this finding refuses a write
	// (keyverdict.Blocking, #3016) — the one answer keyVerdictRefusal reads.
	Blocks bool
}

// KeyVerdict statuses and the reason of a verdict the generator did not
// report.
const (
	KeyVerdictComplete     = "complete"
	KeyVerdictNotCompleted = "not_completed"
	// KeyVerdictNotReported: the generator passed the write without a key
	// verdict (an image older than ADR-205 §5).
	KeyVerdictNotReported = "not_reported"
)

// maxVerdictLines is the most lines one rendering returns (one tenant's op,
// or a whole write's flat list); the rest is counted in one more line.
const maxVerdictLines = 100

// treeVisibleKey is the context key WithTreeVisible sets.
type treeVisibleKey struct{}

// WithTreeVisible marks ctx as a request whose caller may see the whole
// tree (the handler's treePathsVisible): the key verdict's findings about
// platform files and profiles are shown to it.
func WithTreeVisible(ctx context.Context, visible bool) context.Context {
	return context.WithValue(ctx, treeVisibleKey{}, visible)
}

// TreeVisibleOf is what WithTreeVisible set on ctx; false when unset.
func TreeVisibleOf(ctx context.Context) bool {
	v, _ := ctx.Value(treeVisibleKey{}).(bool)
	return v
}

// The texts of a key verdict's lines.
const (
	msgVerdictPrefix         = "key verdict"
	msgVerdictOtherWithheld  = "key verdict: there are findings about platform files, profiles or tenants you cannot view (a caller with write permission on all tenants is shown them)"
	msgVerdictMoreLinesFmt   = "key verdict: %d more line(s) not shown"
	msgVerdictTruncatedFmt   = "key verdict: %d more finding(s) the generator did not send"
	msgVerdictNotCompleteFmt = "key verdict: not completed (%s); the keys of this write were not judged"
)

// verdictReasons are the texts of a verdict that did not complete. A
// reason not listed (a newer generator) is shown as its name.
var verdictReasons = map[string]string{
	"no_time":             "too little of the judgement's time was left for it",
	"deadline":            "the judgement's time ran out",
	"preempted":           "it yielded to another write waiting for the generator", // a generator before ADR-205's 2026-10-30 revision
	"memory":              "it ran out of memory",
	"error":               "it failed",
	"platform_file":       "the write changes a platform file, which only a whole-tree verdict judges",
	KeyVerdictNotReported: "the generator container did not report one; it predates ADR-205 §5",
}

// KindValueUnread is the verdict's kind for a reserved value the exporter
// does not read (keyverdict.KindValueUnread, #3591).
const KindValueUnread = "value_unread"

// KindDeadEntry is the verdict's kind for a schedule entry /metrics serves
// at no minute of the day (keyverdict.KindDeadEntry, #3502).
const KindDeadEntry = "dead_entry"

// KindScheduleUnread is the verdict's kind for a reserved key written with
// a schedule its readers ignore (keyverdict.KindScheduleUnread, #3834) —
// what KeyValidation refuses as its schedule finding (#3269).
const KindScheduleUnread = "schedule_unread"

// KindSeriesCollision is the verdict's kind for keys of one tenant that give
// one /metrics series (keyverdict.KindSeriesCollision): the exporter's scrape
// then fails for every tenant. KeyValidation judges one key at a time and
// never sees it, so it is not one of keyValidationKinds.
const KindSeriesCollision = "series_collision"

// keyValidationKinds are the verdict's kinds a tenant's own write already
// judges through KeyValidation, with its ratchet (ADR-205 §12; an
// entry already on disk that the write leaves as it is is a notice): the
// verdict judges the tree after the write alone, so refusing them again —
// or repeating them as the written tenant's advice — would refuse every
// write to a tenant whose untouched value has one.
var keyValidationKinds = map[string]bool{KindValueUnread: true, KindDeadEntry: true, KindScheduleUnread: true}

// verdictKinds say what a finding's Kind means.
var verdictKinds = map[string]string{
	"unread":          "is read by no reader",
	"disable_noop":    "is a disable that switches nothing off",
	"disable_cascade": "is switched off with its base's disable (ADR-205 §8)",
	KindValueUnread:   "has a value its reader does not read (ADR-205 §10)",
	KindDeadEntry:     "has a schedule entry /metrics serves at no minute of the day",
	// #3834: its readers read the `default` alone.
	KindScheduleUnread:  "is written with a time window or expires its readers ignore",
	KindSeriesCollision: "gives the same /metrics series as another key of the tenant",
	// A profile's threshold key no tenant binds: not judged (#3395).
	KindProfileNotJudged: "is a key of a profile no tenant binds, so it was not judged",
}

// KindProfileNotJudged is the verdict's kind for a profile key no tenant
// binds (keyverdict.KindProfileNotJudged, #3395).
const KindProfileNotJudged = "profile_not_judged"

// verdictAdvice is a key verdict rendered for one caller: the lines for
// each tenant of the write (byTenant), those about the whole write (whole),
// and the line saying it was not judged (notJudged), which concerns every
// tenant of the write.
type verdictAdvice struct {
	byTenant  map[string][]string
	whole     []string
	notJudged string
}

// adviseKeyVerdict renders kv on files for the caller of ctx (see the file
// comment). nil kv renders nothing.
func adviseKeyVerdict(ctx context.Context, files []ProposedFile, kv *KeyVerdict) verdictAdvice {
	adv := verdictAdvice{byTenant: map[string][]string{}}
	if kv == nil {
		return adv
	}
	if kv.Status != KeyVerdictComplete {
		reason := verdictReasons[kv.Reason]
		switch {
		case reason == "" && kv.Reason == "":
			reason = "no reason given"
		case reason == "":
			reason = kv.Reason
		}
		adv.notJudged = fmt.Sprintf(msgVerdictNotCompleteFmt, reason)
		return adv
	}
	names, treeVisible := TenantNamesOf(ctx), TreeVisibleOf(ctx)
	written := make(map[string]map[string]bool, len(files))
	for _, f := range files {
		ts := written[f.Path]
		if ts == nil {
			ts = map[string]bool{}
			written[f.Path] = ts
		}
		for _, t := range f.Tenants {
			ts[t] = true
		}
	}
	// One RBAC answer per tenant, as DiscloseKeyValidation asks each
	// tenant once: every Shown is an org-read check that counts a scope
	// denial, and this runs under the writer lock.
	shown := map[string]bool{}
	mayName := func(t string) bool {
		v, ok := shown[t]
		if !ok {
			v = names.Shown(t)
			shown[t] = v
		}
		return v
	}
	withheld := 0
	for _, f := range kv.Findings {
		ts := written[f.File]
		if f.File == "" || ts == nil || len(f.Tenants) == 0 {
			// Not in a file this write changes: the platform's.
			if treeVisible {
				adv.whole = append(adv.whole, verdictLine(f, f.Tenants))
			} else {
				withheld++
			}
			continue
		}
		// In a file this write changes: each tenant's. A tenant the write
		// is for is the caller's own (its write was admitted), as
		// DiscloseKeyValidation shows the written tenant's messages; another
		// tenant the file declares is judged too, and shown as names says.
		for _, t := range f.Tenants {
			switch {
			case ts[t] && keyValidationKinds[f.Kind]:
				// The write's own KeyValidation already says it, with the
				// decision 12 ratchet (an untouched value is a NOTICE): the
				// verdict's copy would contradict that as an error line.
			case ts[t]:
				adv.byTenant[t] = append(adv.byTenant[t], verdictLine(f, []string{t}))
			case mayName(t):
				adv.whole = append(adv.whole, verdictLine(f, []string{t}))
			default:
				withheld++
			}
		}
	}
	// The count of findings not sent counts ones about other tenants and
	// platform files too: a number only for a caller who may see them all
	// (like msgOtherPlace*, the others are told only that there is
	// something).
	switch {
	case kv.Truncated > 0 && treeVisible:
		adv.whole = append(adv.whole, fmt.Sprintf(msgVerdictTruncatedFmt, kv.Truncated))
	case kv.Truncated > 0:
		withheld++
	}
	if withheld > 0 {
		adv.whole = append(adv.whole, msgVerdictOtherWithheld)
		// #1560 ⑤-b: the verdict's structured fields only (KeyVerdict.LogValue)
		// — never a finding's key, reason, file or tenants, which quote what
		// the tenants wrote.
		slog.Info("key verdict: findings withheld from the caller", "request_id", middleware.GetReqID(ctx),
			"withheld", withheld, "key_verdict", kv)
	}
	return adv
}

// KeyVerdictError refuses a write whose key verdict has error findings about
// a tenant the write is for (ADR-205 §5): ByTenant is, per such
// tenant, its findings' lines. Those are the caller's own (its write for the
// tenant was admitted), so they are shown in full. It unwraps to
// ErrValidation: the answer is the key check's, 400 BAD_REQUEST.
type KeyVerdictError struct {
	ByTenant map[string][]string
}

func (e *KeyVerdictError) Error() string {
	return fmt.Sprintf("%v: %s", ErrValidation, strings.Join(e.lines(), "; "))
}

// Unwrap makes errors.Is(err, ErrValidation) hold.
func (e *KeyVerdictError) Unwrap() error { return ErrValidation }

// ErrorKind is errkind.Validation.
func (e *KeyVerdictError) ErrorKind() errkind.Kind { return errkind.Validation }

// Lines is every tenant's lines, in tenant order, capped (capVerdictLines):
// the text a write's 400 carries, for a preview to answer with (#3016).
func (e *KeyVerdictError) Lines() []string { return e.lines() }

// lines is every tenant's lines, in tenant order, capped (capVerdictLines).
func (e *KeyVerdictError) lines() []string {
	tenants := make([]string, 0, len(e.ByTenant))
	for t := range e.ByTenant {
		tenants = append(tenants, t)
	}
	sort.Strings(tenants)
	var out []string
	for _, t := range tenants {
		out = append(out, e.ByTenant[t]...)
	}
	return capVerdictLines(out)
}

// keyVerdictRefusal is the *KeyVerdictError of kv on files, nil when kv
// refuses nothing: an error finding in a file this write changes, about a
// tenant that file is written for. Another tenant the file declares, a
// platform file or a profile refuses nothing (ADR-205 §6), but for a
// series_collision (below) — their
// findings are reported as before (adviseKeyVerdict).
//
// A value_unread, dead_entry or schedule_unread finding refuses nothing here either
// (keyValidationKinds): a tenant's own value is already this write's to
// refuse through KeyValidation,
// which compares it with the value on disk first (ADR-205 §12: an
// unread value the write leaves as the exporter reads it is a notice, not a
// refusal). Refusing it again from the verdict, which judges the tree after
// the write alone, would refuse every write to a tenant whose untouched
// value is unread. Nor is it repeated as the written tenant's advice
// (adviseKeyVerdict): KeyValidation's message is the one given.
//
// A series_collision finding refuses the write wherever its keys are written:
// it fails the exporter's /metrics for every tenant, and a tenant's write can
// make one out of keys that are not its own — binding a profile that holds
// both. The file is named only when this write changes it: another one is the
// platform's (adviseKeyVerdict withholds those).
func keyVerdictRefusal(files []ProposedFile, kv *KeyVerdict) *KeyVerdictError {
	if kv == nil || kv.Status != KeyVerdictComplete {
		return nil
	}
	written := make(map[string]map[string]bool, len(files))
	for _, f := range files {
		if written[f.Path] == nil {
			written[f.Path] = map[string]bool{}
		}
		for _, t := range f.Tenants {
			written[f.Path][t] = true
		}
	}
	writtenFor := map[string]bool{}
	for _, ts := range written {
		for t := range ts {
			writtenFor[t] = true
		}
	}
	var out *KeyVerdictError
	for _, f := range kv.Findings {
		if !f.Blocks || keyValidationKinds[f.Kind] {
			continue
		}
		for _, t := range f.Tenants {
			if !written[f.File][t] {
				if f.Kind != KindSeriesCollision || !writtenFor[t] {
					continue
				}
				f.File = ""
			}
			if out == nil {
				out = &KeyVerdictError{ByTenant: map[string][]string{}}
			}
			out.ByTenant[t] = append(out.ByTenant[t], verdictLine(f, []string{t}))
		}
	}
	return out
}

// rejectBatchOnVerdict is err as a batch's answer: a *KeyVerdictError
// becomes a *BatchRejectedError whose first op that changed each refused
// tenant carries that tenant's lines, so the answer names the ops to fix;
// any other err is returned as it is.
func rejectBatchOnVerdict(err error, ops []BatchOp, outcomes []BatchOpOutcome) error {
	kve, ok := err.(*KeyVerdictError)
	if !ok {
		return err
	}
	out := append([]BatchOpOutcome(nil), outcomes...)
	placed := map[string]bool{}
	for i, op := range ops {
		lines, refused := kve.ByTenant[op.TenantID]
		if !refused || placed[op.TenantID] || outcomes[i].NoOp || outcomes[i].Err != nil {
			continue
		}
		out[i] = BatchOpOutcome{Err: &KeyVerdictError{ByTenant: map[string][]string{op.TenantID: lines}}}
		placed[op.TenantID] = true
	}
	if len(placed) != len(kve.ByTenant) {
		return kve // a refused tenant no op changed: not a batch's shape; refuse it whole
	}
	return &BatchRejectedError{Outcomes: out}
}

// verdictLine is one finding's line, naming tenants.
func verdictLine(f KeyFinding, tenants []string) string {
	what := verdictKinds[f.Kind]
	if what == "" {
		what = "is reported as " + f.Kind
	}
	if f.Hint != "" {
		// #3829: a retired threshold key — the exporter may still read it,
		// so not "read by no reader"; the hint names what replaces it. It
		// stays on disk until removed: a patch writing the replacement does
		// not remove it, so the way out is named. A batch `unset` removes
		// only a tenant block's key; a profile or a platform file that
		// writes it is edited by hand.
		what = "is retired — " + f.Hint + "; remove it from that file — a batch `unset` " +
			"removes a tenant's key, a profile or platform file is edited directly " +
			"(writing the replacement in a patch leaves the old key in the file)"
	}
	if f.Kind == KindSeriesCollision {
		others := make([]string, len(f.SameSeriesAs))
		for i, k := range f.SameSeriesAs {
			others[i] = strconv.Quote(k)
		}
		what = "gives the same /metrics series as " + strings.Join(others, ", ") +
			": the exporter's /metrics would fail for every tenant; keep one of the keys"
	}
	var b strings.Builder
	fmt.Fprintf(&b, "%s: %s: key %s", msgVerdictPrefix, f.Severity, f.Key)
	if f.File != "" {
		fmt.Fprintf(&b, " in %s", f.File)
	}
	fmt.Fprintf(&b, " %s", what)
	if f.Reason != "" && f.Hint == "" && f.Kind != KindSeriesCollision {
		fmt.Fprintf(&b, " (%s)", f.Reason)
	}
	if len(tenants) > 0 {
		fmt.Fprintf(&b, " — tenant(s) %s", strings.Join(tenants, ", "))
	}
	return b.String()
}

// lines is the advice as one list, for a write whose notices are one list
// (a single write, a PR batch): the written tenants' lines in tenant order
// first — those are the write's own, kept when the cap cuts — then the
// whole write's, capped (capVerdictLines).
func (a verdictAdvice) lines() []string {
	if a.notJudged != "" {
		return []string{a.notJudged}
	}
	var out []string
	tenants := make([]string, 0, len(a.byTenant))
	for t := range a.byTenant {
		tenants = append(tenants, t)
	}
	sort.Strings(tenants)
	for _, t := range tenants {
		out = append(out, a.byTenant[t]...)
	}
	return capVerdictLines(append(out, a.whole...))
}

// capVerdictLines keeps the first maxVerdictLines lines and counts the
// rest in one more.
func capVerdictLines(lines []string) []string {
	if len(lines) <= maxVerdictLines {
		return lines
	}
	return append(lines[:maxVerdictLines:maxVerdictLines], fmt.Sprintf(msgVerdictMoreLinesFmt, len(lines)-maxVerdictLines))
}

// adviseBatch adds the advice to a committed direct batch's outcomes (one
// per op of ops): each tenant's lines on the first op for that tenant that
// changed something, and the whole write's on the first op that changed
// something — once, not on every op. (Not a batch-level list: an async
// batch's task keeps per-op results only.) A verdict that was not judged is
// said on every op that changed something: each op's keys were not judged,
// and a reader shown only some ops' results must not read the others as
// "nothing found". Each op's lines are capped (capVerdictLines), its own
// tenant's first.
func (a verdictAdvice) adviseBatch(ops []BatchOp, outcomes []BatchOpOutcome) {
	first := map[string]int{}
	whole := -1
	for i := range ops {
		if outcomes[i].NoOp || outcomes[i].Err != nil {
			continue
		}
		if whole < 0 {
			whole = i
		}
		if _, ok := first[ops[i].TenantID]; !ok {
			first[ops[i].TenantID] = i
		}
	}
	if whole < 0 {
		return // nothing changed: nothing was judged
	}
	if a.notJudged != "" {
		for i := range ops {
			if !outcomes[i].NoOp && outcomes[i].Err == nil {
				outcomes[i].Notices = append(outcomes[i].Notices, a.notJudged)
			}
		}
		return
	}
	lines := make([][]string, len(ops))
	for t, ls := range a.byTenant {
		i, ok := first[t]
		if !ok {
			i = whole
		}
		lines[i] = append(lines[i], ls...)
	}
	lines[whole] = append(lines[whole], a.whole...)
	for i, ls := range lines {
		if len(ls) > 0 {
			outcomes[i].Notices = append(outcomes[i].Notices, capVerdictLines(ls)...)
		}
	}
}
