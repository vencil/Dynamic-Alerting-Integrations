package gitops

import (
	"bytes"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"reflect"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/customalerts"
	"github.com/vencil/tenant-api/internal/platform"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
	"github.com/vencil/threshold-exporter/pkg/tenantid"
	"gopkg.in/yaml.v3"
)

// MsgPlatformWriteRepair is how a caller is told who may replace a current
// tenant file the end-of-life guard cannot read, and what everyone else does
// (#2405, #3206). Shared by MsgUnparseableBaseNeedsPlatformWrite and the
// handler's 409 TENANT_CONFIG_NOT_LOADABLE text, so the two never disagree.
const MsgPlatformWriteRepair = "replacing it through the API (a whole-file PUT /api/v1/tenants/{id}) " +
	"requires write permission on all tenants (an RBAC rule with tenants: [\"*\"] and no org-scope, " +
	"environments or domains) — and, when its environment/domain labels cannot be read either, a platform " +
	"administrator (such a rule granting admin; ADR-027 §7); without that, ask a caller who has it to " +
	"replace it, or repair the file in git"

// MsgUnparseableBaseNeedsPlatformWrite is the validation text for a
// whole-file write over a current tenant file the end-of-life guard cannot
// read, by a caller without platform-wide write permission (#2405; see
// eolGuardErrs). err is why it cannot: parse-tree's refusal — named with its
// kind, since such a file is often valid YAML (a trailing `---`, a `!!binary`
// value) and "cannot be parsed" would send the reader looking for a syntax
// error — or the custom-alerts decode of a file parse-tree reads.
func MsgUnparseableBaseNeedsPlatformWrite(err error) string {
	if kind, ok := cfg.UnreadableKindOf(err); ok {
		return "the current tenant file is refused by parse-tree (kind " + string(kind) +
			"), so threshold-exporter and the route generator read none of it and its " +
			"end-of-life usage is unknown; " + MsgPlatformWriteRepair
	}
	return "the current tenant file's tenants: block cannot be decoded for the end-of-life check; " +
		MsgPlatformWriteRepair
}

// msgBodyNotAPIShaped (with the tenant id) refuses a write body that is not
// API-shaped (#3064, confd.TenantFileManagement).
const msgBodyNotAPIShaped = "the body must declare tenants.%s and no other tenant, in one YAML document, " +
	"without anchors, aliases, merge keys (<<) or tagged keys at the top level or directly under " +
	"tenants: — tenant-api writes only files that hold one tenant (#3064)"

// yamlDecodeMessage is what a caller is told about a YAML decode error: what
// failed and on which line, never the parser's own text (#2903). That text
// quotes the value it choked on, and the file may be one several tenants
// share — a batch merges into it — so it could hand one tenant another's
// value. The full text goes to the server log.
func yamlDecodeMessage(what string, err error) string {
	slog.Warn("tenant config does not decode", "what", what, "error", err)
	if m := yamlErrorLine.FindStringSubmatch(err.Error()); m != nil {
		return fmt.Sprintf("%s (line %s; the details are in the server log)", what, m[1])
	}
	return what + " (the details are in the server log)"
}

var yamlErrorLine = regexp.MustCompile(`\bline (\d+)\b`)

// guardTenantID rejects an id whose {id}.yaml would not be a tenant config
// file. It is the writer-side second enforcement of the same confd predicate
// the handler's confd.ValidateTenantID uses — so no tenant write method can overwrite
// a reserved control file even if a future caller forgets to validate first
// (single-choke-point fragility is the exact bug class this change closes).
//
// It is also the one place every tenant write enforces the tenant-id rule
// (ADR-035, ErrInvalidTenantID). The rule is NOT in confd.IsAddressableTenantID:
// the read paths call that one too, and they keep accepting such ids.
func guardTenantID(tenantID string) error {
	if !confd.IsAddressableTenantID(tenantID) {
		return fmt.Errorf("%w: %q", ErrReservedTenantID, tenantID)
	}
	if !tenantid.Valid(tenantID) {
		return fmt.Errorf("%w %q: %s", ErrInvalidTenantID, tenantID, tenantid.Description)
	}
	// #3123: reserved by the PR branch namespace (platform.ReservedTenantID);
	// the handler's confd.ValidateWritableTenantID refuses it first.
	if platform.ReservedTenantID(tenantID) {
		return fmt.Errorf("%w %q: reserved for batch PR branches", ErrInvalidTenantID, tenantID)
	}
	return nil
}

// MergeFunc computes a tenant file's full new content from its CURRENT on-disk
// bytes (nil when the file does not exist yet — a brand-new tenant). It is
// invoked while the writer holds w.mu, so the merge base can never go stale
// between the read and the write.
type MergeFunc func(existing []byte) (string, error)

// readMerge is the half of readMergeValidateIn that produces the content: read
// the current file, hand it to the caller's merge.
//
// The read is readTenantFile: confd.ReadRegularFile — cfg.ReadConfFile with the refusal
// mapped to confd.ErrNotRegularFile: a tenant file that is a FIFO (or a
// socket, a device) fails at once instead of blocking under the writer lock
// (#2939); the handlers refuse such a file before calling, but the Writer
// does not rely on that. A missing file — and an unresolvable symlink (a
// dangling, looping or ENOTDIR link: no content, replaced by the write) —
// is os.IsNotExist.
func (w *Writer) readMerge(tenantID, filePath string, merge MergeFunc) (content string, existing []byte, err error) {
	existing, rerr := readTenantFile(filePath)
	if rerr != nil && !os.IsNotExist(rerr) {
		return "", nil, fmt.Errorf("%w for %s: %w", errReadTenantFile, tenantID, rerr)
	}
	// #3064: a git-managed tenant is not written through the API — the
	// batches and every other partial write included. Judged on the bytes
	// the merge would read, so under the lock on the tree the write lands on.
	if err := CheckAPIManaged(tenantID, existing); err != nil {
		return "", existing, err
	}
	content, merr := merge(existing)
	if merr != nil {
		return "", existing, fmt.Errorf("%w for %s: %w", ErrMergeFailed, tenantID, merr)
	}
	return content, existing, nil
}

// readMergeValidateIn is the shared read-merge-validate core of the partial
// writes, direct (WriteBatch) and PR-mode (WritePRBatch) (#1097), judged
// against the conf.d tree at configDir — the batch's staging tree (#2900).
// It reads the current tenant file, runs merge against it, and runs the same
// schema/custom-alert/eol validator every write boundary uses; it does NOT
// persist. existing is nil on ENOENT; MergeFunc is responsible for the
// new-tenant case. A merge error means the on-disk file is
// unparseable/structurally wrong — the caller must NOT fall back to an
// overwrite (the silent key-loss this path exists to prevent). notices is
// validate()'s advisory deprecation channel (#1231 1b), meaningful only when
// err is nil. names is the
// caller's TenantNames, walk its bounded walk of that tree (validateReplacing).
// at is the instant the write's entry point took once (#4458): both
// validations below use it, and every op of a batch gets the same one.
func (w *Writer) readMergeValidateIn(configDir, tenantID, filePath string, merge MergeFunc, names TenantNames,
	walk func() (*cfg.TreeScan, error), at time.Time) (content string, existing []byte, notices []string, err error) {
	if w.hooks.onMergeInstant != nil {
		w.hooks.onMergeInstant(tenantID, at)
	}
	content, existing, err = w.readMerge(tenantID, filePath, merge)
	if errors.Is(err, ErrMergeNoOp) && len(bytes.TrimSpace(existing)) > 0 {
		// The file stays as it is: nothing is written, so nothing is refused
		// for what the file already holds (B2 round 3 — a file with no
		// section for this tenant, or a key validate rejects, used to turn
		// a successful no-op into a 400). Only the file's notices are taken
		// from validate (#1231 F5); its errors are deliberately dropped. The
		// caller sees ErrMergeNoOp with the notices.
		_, notices := validateReplacing(configDir, tenantID, filePath, string(existing), false, names, at, nil)
		return "", existing, notices, err
	}
	if err != nil {
		return "", existing, nil, err
	}
	errs, notices := validateReplacingOver(configDir, tenantID, filePath, content, false, names, existing, at, walk)
	if len(errs) > 0 {
		return "", existing, nil, fmt.Errorf("%w for %s: %s", ErrValidation, tenantID, strings.Join(errs, "; "))
	}
	return content, existing, notices, nil
}

// PR-mode write-back (PRWriteResult / PutPR / WritePRBatch / PRBatchOp) lives
// in writer_pr.go.

// defaultMaxTenantDocBytes is the pre-parse ceiling on ONE tenant document
// (#1722). Both sides of the choice are derived by tests rather than restated
// here as numbers: TestRealTenantFilesAreNowhereNearTheCap walks the repo for the
// largest real tenant config and asserts a two-sided band around this constant,
// and TestCapClearsTheRecipeCeiling projects a full cfg.MaxCustomRecipesDefault
// body from the densest real file. For parse cost in seconds, run
// BenchmarkValidateAtCap on the hardware you care about.
//
// Override with TA_MAX_TENANT_DOC_BYTES. Deliberately SEPARATE from the handler's
// TA_MAX_BODY_BYTES: that bounds what a request may transfer, this bounds what
// the write path parses while holding the lock — and on the merged paths those
// are not the same document.
const defaultMaxTenantDocBytes int64 = 64 << 10

// maxTenantDocBytes is resolved once at package init. CheckTenantDocSize is on
// the hot path of every write and takes no receiver, so the env read cannot hang
// off a Writer; a package var keeps the check to one comparison.
//
// ⛔ IT DOES NOT WARN FROM HERE. Package-var initialisation runs before main's
// configureLogger, so a slog.Warn at this point is emitted by the DEFAULT text
// handler and ignores TA_LOG_LEVEL — i.e. a fat-fingered value would be
// invisible to the platform's JSON log pipeline, which is the one place an
// operator would look. The malformed flag rides out through
// TenantDocBytesFromEnv instead, and main logs it alongside the sibling knobs.
var maxTenantDocBytes, _ = TenantDocBytesFromEnv(os.Getenv("TA_MAX_TENANT_DOC_BYTES"))

// MaxTenantDocBytes reports the resolved per-document ceiling, for callers that
// need to describe it (the dry-run endpoint's error text, startup logging).
func MaxTenantDocBytes() int64 { return maxTenantDocBytes }

// TenantDocBytesFromEnv parses TA_MAX_TENANT_DOC_BYTES as a positive byte count,
// falling back to defaultMaxTenantDocBytes when unset, unparseable, or
// non-positive, and reporting malformed so the CALLER can warn once the logger
// exists. Mirrors handler.MaxBodyBytesFromEnv, including its reasons: a
// full-string parse (a numeric PREFIX like "65536x" silently meant a wrong cap
// in #795 F4) and treating "0" as malformed rather than honouring it, since a
// zero cap would reject every write and is always a fat-finger.
func TenantDocBytesFromEnv(envValue string) (n int64, malformed bool) {
	v := strings.TrimSpace(envValue)
	if v == "" {
		return defaultMaxTenantDocBytes, false
	}
	parsed, err := strconv.ParseInt(v, 10, 64)
	if err != nil || parsed <= 0 {
		return defaultMaxTenantDocBytes, true
	}
	return parsed, false
}

// CheckTenantDocSize is the pre-parse size gate on one tenant document (#1722).
//
// It was exported (#1722) because POST /tenants/{id}/validate then re-assembled
// validate()'s checks by hand and had to call this gate itself. Since #2124 the
// dry-run gets its verdict from the write path's own validate() (#3062:
// PreviewPut), and so from this gate; the handler no longer calls it. It stays exported for the
// handler-side symmetry test that measures a fixture against the cap.
//
// ⚠️ WHAT IT MEASURES DEPENDS ON THE CALLER, so the message must not assert one.
// The merged document reaches it from exactly one place — readMergeValidateIn,
// i.e. the PATCH paths. Every other arrival carries the
// caller's own bytes: Put, BOTH of PutPR's validations
// (it takes a yamlContent string, never a MergeFunc), and the dry-run endpoint.
func CheckTenantDocSize(yamlContent string) []string {
	n := int64(len(yamlContent))
	if n <= maxTenantDocBytes {
		return nil
	}
	return []string{fmt.Sprintf(
		"tenant document is %d bytes, over the %d-byte limit — this measures the "+
			"document being validated. On a PATCH (the batch endpoints) that is "+
			"the WHOLE merged file rather than the keys you sent, so a small patch "+
			"onto a large shared conf.d file lands here too; on a full-body write "+
			"or a dry-run it is exactly what you sent. Parsing cost grows faster "+
			"than size and this runs while the single write lock is held, so an "+
			"oversize one delays every other tenant's write. Split the file or "+
			"raise TA_MAX_TENANT_DOC_BYTES",
		n, maxTenantDocBytes)}
}

// validateShape runs every check that reads ONLY the request body and the URL
// id, in the order validate has always run them, and hands back the parsed
// config so no caller decodes the same bytes twice.
//
// ⛔ THE SPLIT LINE IS "DOES IT READ THE WORKING TREE", NOT "DOES IT SOUND
// STATIC" (#1718). Three of validate's checks read the tree and are therefore
// only meaningful against the tree the write lands on:
//
//   - ValidateTenantKeys   ← mergeTenantConfig reads <configDir>'s root defaults
//     carrier (the one the exporter's chain selects, #1674) and the root
//     platform files' per-tenant `tenants:` entries (#2208)
//   - the eol-expansion guard ← readTenantFile(tenantFilePath)
//
// The first one is the trap: "key validation" reads like a pure body check and
// is not — it merges the platform defaults off disk. It and the #1681
// added-section baseline (removed by #3064: a body may declare only its own
// tenant, validateShape) were MEASURED to reject legitimate writes when the
// caller's tree is stale (#1718); classifying by name rather than by what the
// code reads would have left the key validation behind.
//
// Everything here short-circuits, exactly as before — the first failure is the
// only one reported.
func validateShape(tenantID, yamlContent string) (cfg.ThresholdConfig, []string) {
	var tcfg cfg.ThresholdConfig
	// PRE-PARSE SIZE GATE (#1722). Must be the FIRST thing here and must come
	// before yaml.Unmarshal, because the cost it bounds is the parse itself:
	// yaml.v3 is superlinear in the number of keys in ONE mapping, and every
	// caller below parses yamlContent several times (parse-tree's verdict,
	// Unmarshal here, CheckTenantRootKeys, TenantFileManagement,
	// TenantWritesStringMetadata).
	//
	// ⛔ WHY THIS IS NOT MERELY A NICE-TO-HAVE. Since #1718 the authoritative
	// validate() runs INSIDE the single-writer token, so this cost is no longer
	// paid by the sender alone — it is head-of-line blocking for every other
	// tenant's write. The gate is in bytes, checked before any parse, so
	// rejecting costs a length compare. For cost figures on your own hardware,
	// run BenchmarkValidateAtCap; none are quoted here, for the reason the
	// #1722 CHANGELOG entry gives.
	//
	if errs := CheckTenantDocSize(yamlContent); len(errs) > 0 {
		return tcfg, errs
	}
	// ⛔ PARSE-TREE'S VERDICT BEFORE ANY DECODE (ADR-036 §7 step 7, #3206;
	// confd.Judge). Write commits yamlContent VERBATIM, and every check below
	// reads less than that: the struct Unmarshal and CheckTenantRootKeys
	// decode ONE document, the struct decode skips root keys
	// ThresholdConfig lacks, both resolve a root merge key away, and
	// CheckTenantRootKeys reports nothing for a root key that is not a string
	// (#1681, #1721). parse-tree reads the whole text — every document, every
	// node, every tag — and refuses what the exporter and the route generator
	// refuse, so from here on each decode sees bytes all three read the same
	// way. It replaces tenant-api's own whole-body shape gate, whose rules
	// differed from parse-tree's (it let an empty trailing document, a local
	// tag `!foo`, `!!binary` and `!!set` through).
	if err := confd.Judge([]byte(yamlContent)); err != nil {
		slog.Warn("tenant config is refused by parse-tree", "tenant", tenantID, "error", err)
		return tcfg, []string{confd.UnreadableForCaller("the YAML document", err)}
	}
	if err := yaml.Unmarshal([]byte(yamlContent), &tcfg); err != nil {
		return tcfg, []string{yamlDecodeMessage("invalid YAML", err)}
	}
	// Reject any non-`tenants` top-level key before anything else (#705).
	if rootErrs := cfg.CheckTenantRootKeys([]byte(yamlContent)); len(rootErrs) > 0 {
		return tcfg, rootErrs
	}
	if _, ok := tcfg.Tenants[tenantID]; !ok {
		return tcfg, []string{fmt.Sprintf("YAML must contain tenants.%s section", tenantID)}
	}
	// The write plane addresses a file by tenant id, but the exporter takes
	// tenant ids from the file's `tenants:` KEYS — so without this the two
	// planes disagree about who the file declares. CheckTenantRootKeys above
	// only walks the ROOT map; a second `tenants.<other>` block passes it, and
	// the write gate (RequireOrgWrite) reads the URL id alone and never sees
	// it (#1681).
	// This function joins tenantID into a path below, and it is reachable from
	// callers that have not run the id past guardTenantID (a batch op's merge
	// step, and any future one). Re-asserting it here costs a string compare and
	// keeps the containment check in the same function as the path it protects.
	if err := guardTenantID(tenantID); err != nil {
		return tcfg, []string{err.Error()}
	}
	// #3064: what is written must stay API-shaped — the one tenant, in one
	// document, declared literally — or the write would turn the tenant's
	// file into one tenant-api no longer manages (and, through a merge key,
	// an alias or a tagged key, declare a tenant its text does not show).
	if confd.TenantFileManagement([]byte(yamlContent), tenantID) != "" {
		return tcfg, []string{fmt.Sprintf(msgBodyNotAPIShaped, tenantID)}
	}
	// #2859: `_metadata` is a mapping (tenant-config schema). Since #3638 the
	// exporter does not read the string form at all; it is refused here,
	// where it is written. Only this tenant's section: a flat
	// file's other sections are not this write's.
	if cfg.TenantWritesStringMetadata([]byte(yamlContent), tenantID) {
		return tcfg, []string{fmt.Sprintf(
			"tenants.%s._metadata must be a mapping (for example `environment: production` on its own line under it), "+
				"not a string — the string form is no longer accepted on writes (#2859)", tenantID)}
	}
	return tcfg, nil
}

// validateBodyOnly is the PRE-FLIGHT validator: every check that can be decided
// from the request body alone, and not one that reads the working tree.
//
// It exists so a pre-flight running against a possibly-stale tree cannot REFUSE
// a write on evidence it has no right to (#1718): a tenant sharing a flat file
// was locked out of its own section until the pod restarted, and a tenant using
// a metric key the platform had just added was told the key does not exist.
//
// ⛔ IT CANNOT SILENTLY GROW A TREE READ: it takes no configDir and no file
// path, so the compiler rejects one. That is the whole reason the parameters
// were dropped rather than passed and ignored.
//
// ⚠️ A reserved key's VALUE (`_silent_mode`, #3227) is not judged here,
// though the body alone shows it: whether a bad value blocks depends on the
// file the write replaces (ratchetValues), and judging it without that base
// would refuse a write that only leaves an existing value alone.
//
// ⚠️ It is NOT a weaker validate — it is a DIFFERENT question ("is this body
// well-formed?"). The authoritative answer still comes from validate, run
// against the tree the write lands on: every write path runs validate under
// the lock before it commits.
func validateBodyOnly(tenantID, yamlContent string) []string {
	tcfg, errs := validateShape(tenantID, yamlContent)
	if len(errs) > 0 {
		return errs
	}
	// ADR-024 §5 recipe validation is per-tenant and reads only the body, so it
	// belongs on this side of the line. So does a threshold written as a
	// non-finite number (#3140): the exporter's own predicate, which da-guard's
	// value_not_served refuses the tree over.
	errs = nonFiniteWrites(tenantID, tcfg, nil)
	return append(errs, cfg.ValidateTenantCustomAlerts(tenantID, tcfg.Tenants[tenantID], cfg.MaxCustomRecipesDefault)...)
}

// nonFiniteWrites is cfg.NonFiniteThresholdWrites on tenantID's section of
// tcfg — the one predicate every write path runs (#3140) — less what
// carried, the file a merge replaces, already holds: the same key with the
// same value.
//
// ⛔ A MERGE IS JUDGED ON WHAT IT WRITES, NOT ON WHAT IT KEEPS. A batch
// patch carries every key it did not name over from the file. A non-finite
// value the file already holds is not this write's: refusing it would turn
// a write to another key into a refusal it cannot fix. The
// patch's own values are refused before this, with 400, by the handler's
// patch check (validatePatchMap), on the same predicate. carried nil (a
// full-body write, or no file yet) subtracts nothing; a carried file that
// does not decode subtracts nothing either — nothing of it is known.
func nonFiniteWrites(tenantID string, tcfg cfg.ThresholdConfig, carried []byte) []string {
	section := tcfg.Tenants[tenantID]
	errs := cfg.NonFiniteThresholdWrites(section)
	if len(errs) == 0 || carried == nil {
		return errs
	}
	var prior cfg.ThresholdConfig
	if yaml.Unmarshal(carried, &prior) != nil {
		return errs
	}
	before := prior.Tenants[tenantID]
	written := make(map[string]cfg.ScheduledValue, len(section))
	for k, v := range section {
		if old, ok := before[k]; ok && reflect.DeepEqual(old, v) {
			continue // carried over unchanged
		}
		written[k] = v
	}
	return cfg.NonFiniteThresholdWrites(written)
}

// twinSpellingWrites is the refusal of a threshold the tenant's section
// writes under both #1231 spellings (#4253): the exporter keeps one line and
// folds the other away (config.TwinSpelledThresholds), so the second is a
// value that is never served. Refused only where this write puts the pair
// there — one the file on disk (prior) already holds is the rename notice it
// always was, so an unrelated edit of that tenant is not blocked (#3227's
// ratchet). Both sides are read by the exporter's decode (DecodeTenantBody).
func twinSpellingWrites(tenantID, yamlContent string, prior []byte) []string {
	body, err := cfg.DecodeTenantBody([]byte(yamlContent))
	if err != nil {
		return nil
	}
	twins := cfg.TwinSpelledThresholds(body.Tenants[tenantID])
	if len(twins) == 0 {
		return nil
	}
	var had map[string][2]string
	if len(prior) > 0 {
		if base, err := cfg.DecodeTenantBody(prior); err == nil {
			had = cfg.TwinSpelledThresholds(base.Tenants[tenantID])
		}
	}
	keys := make([]string, 0, len(twins))
	for k := range twins {
		if _, carried := had[k]; !carried {
			keys = append(keys, k)
		}
	}
	sort.Strings(keys)
	out := make([]string, 0, len(keys))
	for _, k := range keys {
		p := twins[k]
		out = append(out, fmt.Sprintf("tenant=%s: %q and %q are one threshold (#1231 rename) — only %q is served; "+
			"keep one spelling (%q) and delete the other", tenantID, p[0], p[1], p[0], k))
	}
	return out
}

// validate checks an incoming tenant YAML body before it is written.
//
// yamlContent is the tenant-only document the portal sends (the real
// conf.d/{id}.yaml shape — "Only 'tenants' block"):
//
//	tenants:
//	  <tenantID>:
//	    key: value
//
// Three stages:
//  1. Root-key contract — the body may carry ONLY a top-level `tenants` block
//     (cfg.CheckTenantRootKeys, mirroring tenant-config.schema.json's
//     additionalProperties:false). A stray `defaults:` / `state_filters:` /
//     `profiles:` (or a typo) is rejected, so the write never persists a file
//     that violates conf.d's "Only 'tenants' block" invariant (#705). The same
//     check runs in POST /{id}/validate so the dry-run and the write agree.
//  2. Structural — run on the RAW body: it must be valid YAML and declare the
//     target tenant. Kept separate from the merge so a body missing
//     tenants.{id} is rejected outright: the merge gives such a tenant
//     nothing (#3504), which would read as an empty config, not an error.
//  3. Key validation — the _defaults.yaml at configDir is merged in BEFORE
//     ValidateTenantKeys, so a tenant-only body's metric keys resolve against
//     the inherited platform defaults. Without this merge, ValidateTenantKeys
//     sees an empty Defaults map and flags EVERY metric key as "unknown key
//     not in defaults", blocking the write — even though GET /{id}, GET
//     /{id}/effective and POST /{id}/validate all merge defaults and accept
//     the same body (#704 write-vs-read asymmetry). It also
//     makes ADR-024 version declarations (e.g. container_cpu{version="v2"})
//     pass without the tenant having to inline `defaults:` into the body.
//     The merge also carries the root platform files' `tenants:` entries for
//     the tenant (#2208) and the profiles those files define, expanded for
//     the tenant as /metrics does (#1385) — but only the tenant's OWN keys
//     are judged for errs: a problem in a platform file's entry, or in the
//     part of the elected profile that reaches the tenant, never blocks
//     this write and comes back as a notice naming that file (and profile)
//     (cfg.TenantMerge). A `_profile` no root platform file defines is
//     still an err, as it always was.
//
// configDir == "" falls back to structural-only key validation (unit tests
// that exercise YAML shape without a defaults fixture).
//
// Returns two channels (#1231 1b, mirroring cfg.KeyValidation): errs is the
// blocking set every write gate turns into ErrValidation; notices is the
// advisory set (deprecated-key alias advisories, problems in a root
// platform file's entry for the tenant, #2208, and in the part of its
// elected profile that reaches it, #1385) that must NEVER block a
// write — callers thread it up to the handler responses so the config author
// sees the migration signal on the write path itself, not only via GET /
// POST /validate. Structural failures (bad YAML / root keys / missing tenant
// section) return nil notices: key validation never ran.
// validateReplacing is validate with the #2405 permission bit for replacing a
// current file that does not parse (see eolGuardErrs). The merge paths pass
// false: a merge needs a base it can read, so the bit only means something
// to the whole-file write paths, which pass replaceUnparseableAllowed(ctx).
//
// names is the caller's TenantNames (TenantNamesOf(ctx)): which other
// tenants the file declares a key-validation message may name (#3039,
// DiscloseKeyValidation). nil names none.
//
// walk is the caller's bounded conf.d walk (scanTree under w.mu,
// scanTreeForRead for a preview, the staging tree's stagingScan), read only
// when the body declares `_partition_owners` (#4391: the tenants an entry may
// name). ⛔ Never an unbounded walk: this runs under w.mu and the admission
// token, and a walk that does not return would hold every later write
// (CodeRabbit 4803365271). nil — a caller that drops the errs — judges the
// entries against the body's tenants alone.
//
// at is the instant the merge with the root platform files decides `expires:`
// at (#4458): the write operation's one instant, taken where it starts.
func validateReplacing(configDir, tenantID, tenantFilePath, yamlContent string, replaceUnparseable bool, names TenantNames,
	at time.Time, walk func() (*cfg.TreeScan, error)) (errs, notices []string) {
	return validateReplacingOver(configDir, tenantID, tenantFilePath, yamlContent, replaceUnparseable, names, nil, at, walk)
}

// validateReplacingOver is validateReplacing for a document merged onto
// carried, the file it replaces (the merge paths: readMergeValidateIn); nil
// for a full body. carried decides only which non-finite thresholds are
// this write's (nonFiniteWrites).
func validateReplacingOver(configDir, tenantID, tenantFilePath, yamlContent string, replaceUnparseable bool, names TenantNames,
	carried []byte, at time.Time, walk func() (*cfg.TreeScan, error)) (errs, notices []string) {
	// #3064: validateShape refuses a body that declares any tenant but
	// tenantID (TenantFileManagement on the body), so the #1681 added-section
	// gate that used to run here against the base file had nothing left to
	// find and is gone; a smuggled section is reported by validateShape.
	tcfg, shapeErrs := validateShape(tenantID, yamlContent)
	if len(shapeErrs) > 0 {
		return shapeErrs, nil
	}
	// Read the file this write replaces for the eol-expansion guard at the
	// end.
	//
	// ⛔ The path comes from the caller (#1673), never from tenantID + ".yaml":
	// a tenant whose file is spelled `.yml` would otherwise read as absent
	// here.
	// ⛔ Guarded on configDir, NOT on tenantFilePath: with configDir="" the
	// resolver still yields a non-empty relative path, so an unconditional read
	// would take the current file from the CWD.
	var baseRaw []byte
	var baseErr error
	if configDir != "" {
		baseRaw, baseErr = readTenantFile(tenantFilePath) // never blocks on a FIFO (#2939)
	}
	// #1231 c2: the write gate consumes KeyValidation.Errors ONLY — Notices
	// (deprecated-key alias advisories) must never block a write; they ride
	// the second return value instead (1b author-facing wiring).
	kv, walkErr := keyChecks(configDir, yamlContent, tcfg, at, walk)
	// #3227: a reserved value the exporter ignores blocks the write only when
	// this write puts it there; one the file already holds, read alike, is a
	// notice — and so, #3267, a threshold value the row resolvers refuse.
	// configDir == "" has no base and stays strict.
	if configDir != "" {
		kv = ratchetValues(kv, baseRaw, baseErr)
	}
	// ADR-038 §11: whether any reader reads a key is the shared key verdict's
	// to judge (validateProposed refuses on it); kv holds the value checks only.
	// #3039: the body may declare other tenants (a flat file, or the whole
	// file a PATCH merges into); what is said about them depends on whether
	// the caller may read them.
	keyErrs, notices := DiscloseKeyValidation(tenantID, kv, names)
	if walkErr != nil {
		// Fail closed: the entries were judged against the body's tenants
		// alone (an entry naming another tenant is refused above); say why.
		keyErrs = append(keyErrs, walkErr.Error())
	}
	// S5 shift-left preflight (ADR-024 §5): validate the tenant's OWN `_custom_alerts`
	// recipes in-process (Go-native, no promtool/Python). Stateless per-tenant —
	// cross-inheritance collisions + compiler template bugs stay the CI compiler's
	// authority. Runs on the raw body (tcfg), not the merged config: the PUT body is
	// a full overlay, so it carries the tenant's complete own recipe set.
	caViol := cfg.ValidateTenantCustomAlerts(tenantID, tcfg.Tenants[tenantID], cfg.MaxCustomRecipesDefault)
	errs = append(keyErrs, caViol...)
	// #3140: a threshold written as a non-finite number, on every write path
	// — the batch merges (WriteBatch, WritePRBatch's in-lock merge) reach no
	// other check of it (validateBodyOnly is the full-body paths' pre-flight).
	errs = append(errs, nonFiniteWrites(tenantID, tcfg, carried)...)
	// #4253: one threshold under both #1231 spellings, where this write puts
	// the pair there; a pair the file already holds stays a notice.
	errs = append(errs, twinSpellingWrites(tenantID, yamlContent, baseRaw)...)

	// B2-wide eol-expansion guard (ADR-024 §8) at the SHARED write choke point, so
	// PutTenant + batch full-config writes are covered, not just the /custom-alerts
	// endpoint. Unlike the checks above this is STATEFUL: it reads the current
	// on-disk tenant file — still the OLD state, since validate runs before the
	// write commits — to compute the per-eol-recipe delta. Skipped when configDir
	// is unset (unit-test shape mode). FAIL CLOSED: only a MISSING tenant file
	// (ENOENT, a brand-new tenant with no existing eol usage) means "no current
	// alerts"; any other read error errors out rather than silently skipping the
	// guard. A file that reads but does not PARSE is replaceable only with
	// platform-wide write permission (#2405) — see eolGuardErrs.
	if configDir != "" {
		// #1673: the path is resolved ONCE by the caller and handed down, so
		// the guard reads the same file the write will land on — and so an
		// ambiguous tenant is refused by the caller with a typed error rather
		// than being flattened into a validation string here. That read now
		// happens once at the top of this function and both stateful checks
		// share it (#1681).
		if ferr := eolGuardErrs(baseRaw, baseErr, yamlContent, tenantID, replaceUnparseable, customalerts.EolExpansionViolations); len(ferr) > 0 {
			return append(errs, ferr...), notices
		}
	}
	return errs, notices
}

// eolGuardErrs is validate's eol-expansion guard (ADR-024 §8): the write may
// not grow any end-of-life recipe's instance count over what the file it
// replaces already has. violations is customalerts.EolExpansionViolations in
// production; it is a parameter only so a test can mark a recipe eol (the
// embedded status map has none) without swapping a process global.
//
// ⛔ #2405 — AN UNPARSEABLE CURRENT FILE IS REPLACEABLE ONLY WITH PLATFORM-WIDE
// WRITE PERMISSION. The guard used to refuse the whole write when the current
// file would not parse (a YAML syntax error, `tenants:` that is not a mapping,
// duplicate keys, a top-level list). That made the whole-file PUT — the one
// endpoint that REPLACES rather than merges, i.e. the repair path — unable to
// repair exactly the files that need it. Nothing in such a file can be read,
// including which tenants it declares, so replacing it is a decision for a
// caller whose write permission covers every tenant: replaceUnparseable is
// that bit (the handler sets it from rbac.PlatformUnrestricted via
// WithReplaceUnparseable). Without it the write is refused, as before #2405.
//
// With it, the baseline is UNKNOWN, and unknown counts as ZERO:
// EolExpansionViolations counts every eol instance the body has above the
// baseline, so with an empty baseline ANY eol recipe in the body is refused
// and a body without one passes. What must never happen is the opposite
// reading — "cannot tell, so do not check" — which would let a broken file
// launder new eol usage in. Pinned by
// TestEolGuard_UnparseableBaseForbidsEveryEolRecipe.
//
// "Would not parse" is parse-tree's verdict first (confd.Judge, #3206), then
// Extract's decode: a file parse-tree refuses takes this path even when its
// first document alone would decode.
//
// Only a PARSE failure takes that path. A file that exists but cannot be READ
// (permissions, I/O) still refuses the write: nothing about it is known, and
// the write would land on the same unreadable path.
func eolGuardErrs(baseRaw []byte, baseErr error, yamlContent, tenantID string, replaceUnparseable bool,
	violations func(current, next []map[string]any) []string) []string {
	var oldAlerts []map[string]any
	switch {
	case baseErr == nil:
		// #3206 (ADR-036 §7 step 7): a current file parse-tree refuses is one
		// that does not parse — the exporter serves none of it — even where
		// Extract's one-document decode would read its first document (a
		// second document, a `!!binary` value). Its baseline is unknown.
		err := confd.Judge(baseRaw)
		var cur []map[string]any
		if err == nil {
			cur, err = customalerts.Extract(string(baseRaw), tenantID)
		}
		switch {
		case err == nil:
			oldAlerts = cur
		case !replaceUnparseable:
			return []string{MsgUnparseableBaseNeedsPlatformWrite(err)}
		}
		// err != nil with the bit: baseline unknown ⇒ oldAlerts stays empty.
	case !os.IsNotExist(baseErr):
		// Reached only when the file became unreadable after the write's
		// walk (the walk refuses an unreadable tenant file first:
		// TargetUnreadableError), so it says what failed, not "internal".
		return []string{"cannot read the current tenant file to compare its custom alerts: " + pathlessErrText(baseErr)}
	}
	newAlerts, err := customalerts.Extract(yamlContent, tenantID)
	if err != nil {
		return []string{"internal error: cannot read requested custom alerts: " + err.Error()}
	}
	return violations(oldAlerts, newAlerts)
}

// keyChecks is validate's key checks (ValidateTenantKeys) on the body
// yamlContent, whose plain decode is tcfg, merged over configDir's root
// platform surface ("" — none).
//
// #3267 (ADR-038 decision 12: values are judged as the reader parses them):
// the body is judged as the exporter decodes it (cfg.DecodeTenantBody, GET's
// tenant-layer decode too) — a threshold written as null is no write
// (#2518), a dimensional key takes the exporter's canonical spelling
// (#2031) — not as the plain yaml.Unmarshal tcfg is. The base the ratchet
// compares with is decoded the same way (ratchetValues), so "what this write
// puts there" and "what was there" are two readings by one decoder.
// parse-tree accepted the body before this, so the decode does not fail; if
// it did, tcfg is judged.
//
// walk is validateReplacing's; walkErr is why the tree's tenants could not be
// listed for a body that declares `_partition_owners` (nil otherwise). at is
// the write's one instant, taken where the write operation starts (#4458).
func keyChecks(configDir, yamlContent string, tcfg cfg.ThresholdConfig, at time.Time,
	walk func() (*cfg.TreeScan, error)) (kv cfg.KeyValidationByTenant, walkErr error) {
	kvCfg := tcfg
	if decoded, err := cfg.DecodeTenantBody([]byte(yamlContent)); err == nil {
		kvCfg = decoded
	}
	if configDir == "" {
		return kvCfg.ValidateTenantKeysByTenant(), nil
	}
	// The body is decoded above, once (#708); the caller proved
	// kvCfg.Tenants[tenantID] present.
	merged := cfg.LoadRootPlatform(configDir).Merge(kvCfg, at)
	if kvCfg.DeclaresPartitionOwners() {
		// #4391: a `_partition_owners` entry may hand a partition only to a
		// tenant the tree declares; the body and the root platform files
		// alone do not say which those are.
		var ids []string
		ids, walkErr = partitionTenants(walk, kvCfg)
		merged.SetKnownTenants(ids)
	}
	return merged.ValidateTenantKeysByTenant(), walkErr
}

// errNoTreeWalk: a caller passed no walk (it drops the errs).
var errNoTreeWalk = errors.New("no conf.d walk was given")

// partitionTenants is the tenants a `_partition_owners` entry of the body
// (kvCfg) may name: every tenant the conf.d tree declares, by the exporter's
// walker through walk — the caller's bounded walk — and the body's own. A
// tree that walk cannot list (its timeout, the stuck-walk breaker, a tenant
// declared twice) gives the body's tenants alone, so an entry naming another
// tenant is refused rather than let through unjudged, and err says why.
func partitionTenants(walk func() (*cfg.TreeScan, error), kvCfg cfg.ThresholdConfig) (ids []string, err error) {
	if walk == nil {
		err = errNoTreeWalk
	} else if scan, werr := walk(); werr != nil {
		err = werr
	} else {
		ids, err = cfg.ScanTenantIDs(scan)
	}
	if err != nil {
		ids = nil
		var dup *cfg.DuplicateTenantError
		if errors.As(err, &dup) {
			// Its text names files and another tenant (#3039): not this
			// caller's to read.
			err = errors.New("a tenant is declared in two conf.d files")
		}
		err = fmt.Errorf("cannot list the conf.d tenants a `_partition_owners` entry may name: %s", pathlessErrText(err))
	}
	for id := range kvCfg.Tenants {
		ids = append(ids, id)
	}
	return ids, err
}
