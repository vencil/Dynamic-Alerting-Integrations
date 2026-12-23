package main

// rulepack_contract_test.go — exporter↔rule-pack metric-label contract.
//
// The failure this guards: a rule-pack threshold-normalization recording rule
// that queries `user_threshold{metric="<full conf.d key>"}` while the exporter
// actually emits `user_threshold{component=<prefix>, metric=<stripped>}`
// (collector.go + config.ParseMetricKey split on the first "_"). The two never
// match → the `tenant:alert_threshold:<key>` recording rule is an empty set →
// alerts never fire (fail-silent): the empty-set failure class. promtool
// fixtures cannot catch it when they hand-write the `user_threshold` shape to
// match the (broken) query rather than the real exporter output — an echo
// chamber.
//
// This test is the anti-echo-chamber backstop. It walks EVERY `user_threshold`
// vector selector in EVERY rule pack via the real Prometheus PromQL AST parser
// (not regex — immune to multi-line / or / unless / group_left layout) and
// asserts each selects on BOTH `component` and `metric` with EXACT (=) matchers.
// For selectors inside a `tenant[_version]:alert_threshold:<K>` recording rule it
// additionally asserts (component, metric) == config.ParseMetricKey(<K>) — using
// the SAME Go function the exporter uses, so there is zero cross-language
// reimplementation that could drift (a Python re-impl of the split would just be
// a new echo chamber — exactly the bug we are killing).
//
// Companion: TestRulePackFixturesCarryComponent guards the promtool fixtures
// from regressing to the component-less shape that hid the original bug.

import (
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"testing"

	"github.com/prometheus/prometheus/model/labels"
	promqlparser "github.com/prometheus/prometheus/promql/parser"
	"github.com/vencil/threshold-exporter/pkg/config"
	"gopkg.in/yaml.v3"
)

// promParser is a shared PromQL parser (the parser is stateless;
// safe to reuse across sequential ParseExpr calls in this test).
var promParser = promqlparser.NewParser(promqlparser.Options{})

// thresholdRecordRe matches a threshold-normalization recording rule name and
// captures the conf.d key suffix <K>. Both the tenant-scoped (`tenant:`) and the
// ADR-102 version-aware (`tenant_version:`) forms are in scope.
var thresholdRecordRe = regexp.MustCompile(`^tenant(?:_version)?:alert_threshold:(.+)$`)

// alertThresholdRefRe matches a reference to a threshold-normalization record
// ANYWHERE inside an expr (unanchored, no severity/label suffix) — used by the
// orphan check to find which records are consumed by an alert or a
// downstream recording rule. The base name only (label selectors like
// `{severity="warning"}` are stripped by stopping at a non-identifier char).
var alertThresholdRefRe = regexp.MustCompile(`tenant(?:_version)?:alert_threshold:[A-Za-z0-9_]+`)

// versionAwareAllowlist is the ADR-102 set of (component/metric) identities
// that carry a dimensional version (the threshold registry's `dimensions`,
// rule-packs/threshold-registry.yaml). Only these may legitimately have a
// digit-leading or otherwise version-shaped metric in the future; everything
// else must keep version in a `version=` label, never baked into the conf.d key.
var versionAwareAllowlist = map[string]bool{
	"container/cpu":    true,
	"container/memory": true,
}

// permittedThresholdLabels is the closed set of label matchers a user_threshold
// selector may carry. The exporter only emits {tenant, component, metric,
// severity} (+ ADR-102 version, + dimensional custom labels which the
// threshold-normalization rules do not query). ANY other narrowing matcher
// (e.g. a stray `instance="x"`) selects an empty set in prod — the exact
// silent-alert empty-set failure class — yet would otherwise pass the
// component/metric check. So reject unknown matchers outright (review-gate:
// adding a genuinely-needed dimensional label here is a deliberate edit).
var permittedThresholdLabels = map[string]bool{
	"__name__":  true, // implicit metric-name matcher the PromQL parser always adds
	"component": true,
	"metric":    true,
	"severity":  true,
	"version":   true,
	"tenant":    true, // a selector may legitimately pin tenant (none do today)
}

// customAlertPermittedLabels are the extra labels the exporter emits ONLY for
// custom-alert user_threshold series (ADR-105 §3). They are
// permitted as selector matchers ONLY when the selector also pins
// component="custom" (see assertComponentMetric) — the global closed set above
// stays intact for platform packs. recipe_id disambiguates shapes sharing a
// metric; name/mode ride for display/routing (S3b fixtures pin them as labels).
var customAlertPermittedLabels = map[string]bool{
	"recipe_id": true,
	"name":      true,
	"mode":      true,
}

// minimum coverage floors — a green run over an EMPTY set is itself a new echo
// chamber, so the test fails loudly if it discovers far fewer rules than exist
// today (14 packs; ~63 threshold recording rules). These are conservative
// floors, not exact counts, so adding/removing a metric does not false-fail.
const (
	minRulePacks            = 14
	minThresholdSelectors   = 44
	minFixtureUserThreshold = 10
)

type rulePackDoc struct {
	Groups []struct {
		Name  string `yaml:"name"`
		Rules []struct {
			Record string            `yaml:"record"`
			Alert  string            `yaml:"alert"`
			Expr   string            `yaml:"expr"`
			Labels map[string]string `yaml:"labels"`
		} `yaml:"rules"`
	} `yaml:"groups"`
}

// findRepoRoot walks up from the test working directory until it finds the
// directory that contains both `rule-packs/` and `Makefile` (the repo root in
// both a normal checkout and a git worktree). Robust to the test CWD and never
// silently returns a wrong dir.
func findRepoRoot(t *testing.T) string {
	t.Helper()
	dir, err := os.Getwd()
	if err != nil {
		t.Fatalf("getwd: %v", err)
	}
	for {
		if isDir(filepath.Join(dir, "rule-packs")) && isFile(filepath.Join(dir, "Makefile")) {
			return dir
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			t.Fatalf("could not locate repo root (a dir with rule-packs/ + Makefile) walking up from %s", dir)
		}
		dir = parent
	}
}

func isDir(p string) bool  { fi, err := os.Stat(p); return err == nil && fi.IsDir() }
func isFile(p string) bool { fi, err := os.Stat(p); return err == nil && !fi.IsDir() }

// matcherValue returns the value of the named label matcher on a vector
// selector, or "" if absent.
func matcherValue(vs *promqlparser.VectorSelector, name string) string {
	for _, m := range vs.LabelMatchers {
		if m.Name == name {
			return m.Value
		}
	}
	return ""
}

// userThresholdSelectors parses a PromQL expr and returns every user_threshold
// vector selector it contains (via AST, so multi-line / or / unless / group_left
// joins are all handled structurally).
func userThresholdSelectors(t *testing.T, where, expr string) []*promqlparser.VectorSelector {
	t.Helper()
	parsed, err := promParser.ParseExpr(expr)
	if err != nil {
		t.Errorf("%s: rule expr is not valid PromQL: %v\nexpr: %s", where, err, expr)
		return nil
	}
	var out []*promqlparser.VectorSelector
	promqlparser.Inspect(parsed, func(node promqlparser.Node, _ []promqlparser.Node) error {
		if vs, ok := node.(*promqlparser.VectorSelector); ok && vs.Name == "user_threshold" {
			out = append(out, vs)
		}
		return nil
	})
	return out
}

// assertComponentMetric enforces the core contract on one user_threshold
// selector: it must carry BOTH a `component` and a `metric` matcher, each an
// EXACT (=) match. Returns the matched values for the optional ParseMetricKey
// round-trip check. ok=false means a structural violation was already reported.
func assertComponentMetric(t *testing.T, where string, vs *promqlparser.VectorSelector, platformAlert bool) (component, metric string, ok bool) {
	t.Helper()
	var hasComp, hasMetric, hasSilentMode, hasMode bool
	ok = true
	for _, m := range vs.LabelMatchers {
		switch m.Name {
		case "component":
			hasComp = true
			component = m.Value
			if m.Type != labels.MatchEqual {
				t.Errorf("%s: component matcher must be exact (=), got %q in %s", where, m.Type, vs.String())
				ok = false
			}
		case "metric":
			hasMetric = true
			metric = m.Value
			if m.Type != labels.MatchEqual {
				t.Errorf("%s: metric matcher must be exact (=), got %q in %s", where, m.Type, vs.String())
				ok = false
			}
		case "mode":
			hasMode = true
			// only the EXACT mode="silent" matcher identifies the sentinel; a
			// mode="page" or regex-mode selector must NOT be exempted from metric.
			if m.Type == labels.MatchEqual && m.Value == "silent" {
				hasSilentMode = true
			}
		}
	}
	if !hasComp {
		t.Errorf("%s: user_threshold selector is missing a `component` matcher (the #731 bug shape): %s", where, vs.String())
		ok = false
	}
	// Custom Alerts: the SINGLE global `CustomRecipeSilent` sentinel
	// selects `user_threshold{component="custom", mode="silent"}` to drive an
	// inhibit — it INTENTIONALLY spans every silent recipe's metric, so a `metric`
	// matcher would be wrong. Exempt ONLY that exact shape (custom + EXACT
	// mode="silent", no metric) from the metric requirement. Every other selector —
	// all custom threshold-records (which carry metric), and any non-silent or
	// regex-mode custom selector — still requires it, so platform packs and the
	// empty-set guard are unaffected.
	sentinelShape := component == "custom" && hasSilentMode && !hasMetric
	// Replica-disagreement audit: CustomAlertReplicasDisagree counts the
	// distinct (name, mode) every replica serves for each (tenant, recipe_id,
	// severity), so it spans EVERY custom recipe's metric by design — a `metric`
	// matcher would defeat it. Exempt only that shape: component="custom", no
	// metric, no mode matcher, in an ALERT carrying `alert_source: platform`
	// (the platform's own marker, enforced by TestPlatformAlertSourceContract).
	// Records, tenant packs and the compiled custom-alerts pack still need it.
	auditShape := component == "custom" && !hasMetric && !hasMode && platformAlert
	if !hasMetric && !sentinelShape && !auditShape {
		t.Errorf("%s: user_threshold selector is missing a `metric` matcher: %s", where, vs.String())
		ok = false
	}
	// Closed-label guard: an UNEXPECTED narrowing matcher selects an
	// empty set in prod — the same silent-alert empty-set failure class — but
	// would otherwise sail past the component/metric check. Reject any matcher
	// outside the permitted set.
	//
	// Custom Alerts surgically widen this ONLY for component="custom":
	// the exporter DOES emit recipe_id/name/mode on those user_threshold series
	// (pkg/config/custom_alert.go), so they are not the empty-set class. The
	// global permittedThresholdLabels set is unchanged, so platform packs still
	// cannot introduce these labels.
	for _, m := range vs.LabelMatchers {
		if permittedThresholdLabels[m.Name] {
			continue
		}
		if component == "custom" && customAlertPermittedLabels[m.Name] {
			continue
		}
		t.Errorf("%s: user_threshold selector carries unexpected matcher %q — the exporter never "+
			"emits it, so this would match an empty set in prod (the #731 failure class); selector %s",
			where, m.Name, vs.String())
		ok = false
	}
	// Forward-looking naming guard (ADR-102): a version belongs in a `version=`
	// label, never baked into the metric key. A digit-leading stripped metric
	// (e.g. conf.d key `redis_6_connected_clients` → metric `6_connected_clients`)
	// is almost certainly such a leak. Allow only the piloted version-aware pair.
	if hasMetric && metric != "" && metric[0] >= '0' && metric[0] <= '9' &&
		!versionAwareAllowlist[component+"/"+metric] {
		t.Errorf("%s: metric %q is digit-leading — a version must live in a `version=` label, "+
			"not in the conf.d key/metric (ADR-102); selector %s", where, metric, vs.String())
		ok = false
	}
	return component, metric, ok
}

// globDeclared is every file under root that one of patterns names, sorted.
// ⛔ The patterns are a family's declared rule-file globs
// (scripts/tools/_lib_consumer_read.RULE_SOURCES: `.yaml` AND `.yml`); Go
// cannot import that declaration, so
// tests/shared/test_rule_source_globs_declared_once.py requires every Go
// file that spells one of a family's globs to spell them all.
func globDeclared(t *testing.T, root string, patterns ...string) []string {
	t.Helper()
	var out []string
	for _, p := range patterns {
		got, err := filepath.Glob(filepath.Join(root, p))
		if err != nil {
			t.Fatalf("glob %s: %v", p, err)
		}
		out = append(out, got...)
	}
	sort.Strings(out)
	return out
}

func TestRulePackExporterContract(t *testing.T) {
	root := findRepoRoot(t)
	packs := globDeclared(t, root, "rule-packs/rule-pack-*.yaml", "rule-packs/rule-pack-*.yml",
		"rule-packs/recipes/examples/rule-pack-*.yaml", "rule-packs/recipes/examples/rule-pack-*.yml")

	packCount := 0
	thresholdSelectorCount := 0

	for _, packPath := range packs {
		raw, err := os.ReadFile(packPath)
		if err != nil {
			t.Errorf("read %s: %v", packPath, err)
			continue
		}
		var doc rulePackDoc
		if err := yaml.Unmarshal(raw, &doc); err != nil {
			t.Errorf("unmarshal %s: %v", packPath, err)
			continue
		}
		packCount++
		base := filepath.Base(packPath)

		for _, g := range doc.Groups {
			for _, r := range g.Rules {
				if r.Expr == "" {
					continue
				}
				where := base + " [" + g.Name + "] " + ruleID(r.Record, r.Alert)
				for _, vs := range userThresholdSelectors(t, where, r.Expr) {
					component, metric, ok := assertComponentMetric(t, where, vs, r.Alert != "" && r.Labels["alert_source"] == "platform")
					// If this selector lives in a threshold-normalization recording
					// rule, its (component, metric) must equal the exporter's real
					// split of the record's conf.d key — the load-bearing check.
					if m := thresholdRecordRe.FindStringSubmatch(r.Record); m != nil {
						thresholdSelectorCount++
						if !ok {
							continue
						}
						// The record-name suffix is the conf.d key, EXCEPT the
						// multi-tier `_critical` convention: the exporter treats a
						// `<base>_critical` override as severity=critical of <base>
						// (resolve.go TrimSuffix), emitting metric=ParseMetricKey(<base>)
						// — NOT a literal `..._critical` metric. So mirror that here:
						// a `_critical` record carries the severity in a label, and its
						// metric is the base key's stripped metric.
						baseKey := m[1]
						sev := matcherValue(vs, "severity")
						if strings.HasSuffix(baseKey, "_critical") {
							baseKey = strings.TrimSuffix(baseKey, "_critical")
							if sev != "critical" {
								t.Errorf("%s: record name ends in _critical but selector severity=%q "+
									"(expected \"critical\" — the _critical suffix is a severity marker, not part of the metric)",
									where, sev)
							}
						} else if sev != "" && sev != "warning" {
							// review M1: a warning-tier record that PINS a severity must pin
							// "warning" (else it reads the wrong tier's threshold). A missing
							// severity matcher is allowed — ADR-102 version-aware normalize
							// aggregates `by(..., severity)` and pins severity in the alert.
							t.Errorf("%s: warning-tier record selector pins severity=%q (expected \"warning\" or no severity matcher)",
								where, sev)
						}
						wantC, wantM := config.ParseMetricKey(baseKey)
						if component != wantC || metric != wantM {
							t.Errorf("%s: selector {component=%q, metric=%q} does not match "+
								"ParseMetricKey(%q)={component=%q, metric=%q} — exporter emits the latter, "+
								"so this recording rule would be an empty set (the #731 silent-alert bug)",
								where, component, metric, baseKey, wantC, wantM)
						}
					}
				}
			}
		}
	}

	// Anti-echo-chamber: a green run over an empty/under-discovered set is the
	// exact failure mode this test is about. Fail loudly if discovery
	// undershoots.
	if packCount < minRulePacks {
		t.Fatalf("discovered only %d rule packs (< %d expected) — contract scan undershot; "+
			"a green run over too few packs is itself a new echo chamber", packCount, minRulePacks)
	}
	if thresholdSelectorCount < minThresholdSelectors {
		t.Fatalf("matched only %d threshold-normalization user_threshold selectors (< %d expected) — "+
			"contract scan undershot", thresholdSelectorCount, minThresholdSelectors)
	}
	t.Logf("contract OK: %d packs, %d threshold-normalization selectors validated", packCount, thresholdSelectorCount)
}

func ruleID(record, alert string) string {
	if record != "" {
		return "record=" + record
	}
	if alert != "" {
		return "alert=" + alert
	}
	return "<anonymous rule>"
}

// --- Fixture guard: promtool input_series must use the real exporter shape ---

type promtoolTestDoc struct {
	Tests []struct {
		InputSeries []struct {
			Series string `yaml:"series"`
		} `yaml:"input_series"`
	} `yaml:"tests"`
}

// fixtureScrapeTargetLabels are the target labels Prometheus attaches to every
// scraped user_threshold series, so a fixture modelling the stored
// series may carry them — a replica-dedup test needs two series that
// differ ONLY in pod/instance. Permitted on fixture input_series ONLY, and only
// as exact matchers: a rule selector narrowing on them is still the
// empty-set class, so permittedThresholdLabels / customAlertPermittedLabels
// (which also gate rule expressions) deliberately stay without them.
//
// `da_cluster` is of the same kind: the exporter never emits it, the Prometheus
// that hands the series on stamps it (its external label, ADR-401), so a
// fixture of what a central Prometheus sees carries it (a threshold
// series federated from two edges must still gate a sentinel once).
var fixtureScrapeTargetLabels = map[string]bool{
	"pod":        true,
	"instance":   true,
	"da_cluster": true,
}

// withoutScrapeTargetLabels returns vs minus its exact matchers on the labels
// of fixtureScrapeTargetLabels (pod / instance / da_cluster), for the fixture
// guard only. Any other matcher (and a non-exact one on those labels) is
// kept, so the closed-label check still rejects it.
func withoutScrapeTargetLabels(vs *promqlparser.VectorSelector) *promqlparser.VectorSelector {
	out := *vs
	out.LabelMatchers = nil
	for _, m := range vs.LabelMatchers {
		if fixtureScrapeTargetLabels[m.Name] && m.Type == labels.MatchEqual {
			continue
		}
		out.LabelMatchers = append(out.LabelMatchers, m)
	}
	return &out
}

// TestRulePackFixturesCarryComponent asserts every `user_threshold{...}` series
// in the promtool fixtures carries a `component` (and `metric`) exact matcher.
// This locks the fixtures to the real exporter output shape so they can never
// silently regress to the component-less form that masks the empty-set
// failure.
func TestRulePackFixturesCarryComponent(t *testing.T) {
	root := findRepoRoot(t)
	fixtures, err := filepath.Glob(filepath.Join(root, "tests", "rulepacks", "*_test.yaml"))
	if err != nil {
		t.Fatalf("glob fixtures: %v", err)
	}

	seriesChecked := 0
	for _, fx := range fixtures {
		raw, err := os.ReadFile(fx)
		if err != nil {
			t.Errorf("read %s: %v", fx, err)
			continue
		}
		var doc promtoolTestDoc
		if err := yaml.Unmarshal(raw, &doc); err != nil {
			t.Errorf("unmarshal %s: %v", fx, err)
			continue
		}
		base := filepath.Base(fx)
		for _, tc := range doc.Tests {
			for _, s := range tc.InputSeries {
				if s.Series == "" {
					continue
				}
				for _, vs := range userThresholdSelectors(t, base+" series", s.Series) {
					seriesChecked++
					assertComponentMetric(t, base+" series "+s.Series, withoutScrapeTargetLabels(vs), false)
				}
			}
		}
	}

	if seriesChecked < minFixtureUserThreshold {
		t.Fatalf("checked only %d user_threshold fixture series (< %d expected) — "+
			"fixture discovery undershot", seriesChecked, minFixtureUserThreshold)
	}
	t.Logf("fixture guard OK: %d user_threshold series carry component+metric", seriesChecked)
}

// minThresholdRecords is an anti-undershoot floor: if discovery finds fewer
// threshold-normalization records than this, the orphan check below is scanning
// an empty/under-discovered set (a green-over-nothing — the same empty-set
// failure shape). 63 across 13 packs today; floor a bit lower to allow churn.
const minThresholdRecords = 50

// TestThresholdRecordsAreConsumed: every threshold record is consumed.
//
// TestRulePackExporterContract proves a threshold record's selector is
// SELF-CONSISTENT with its own name — but a record whose name is a typo (e.g.
// `tenant:alert_threshold:rediss_memory_used_bytes`, "rediss") is self-consistent
// and passes, while no tenant ever writes `rediss_*`, so the recording rule is a
// silent empty set (the empty-set symptom from a different cause).
//
// The load-bearing invariant that catches a typo'd record name: every
// `tenant[_version]:alert_threshold:<K>` recording rule must be CONSUMED by at
// least one other expression in the same pack — an alert that compares it, or a
// downstream recording rule (ADR-102 version-aware `:core` rules consume the
// `tenant_version:alert_threshold:*` records this way). A typo'd record is an
// orphan: hand-written alerts/cores reference real keys, never the typo, so it
// appears ONLY on its own `record:` line. This is cheaper and zero-false-positive
// vs a fixture-coverage gate (fixtures exercise records indirectly via alert
// tests and rarely name them, so "must have a fixture line" would false-fail
// dozens of legit records).
func TestThresholdRecordsAreConsumed(t *testing.T) {
	root := findRepoRoot(t)
	packs := globDeclared(t, root, "rule-packs/rule-pack-*.yaml", "rule-packs/rule-pack-*.yml",
		"rule-packs/recipes/examples/rule-pack-*.yaml", "rule-packs/recipes/examples/rule-pack-*.yml")

	recordCount := 0
	for _, packPath := range packs {
		raw, err := os.ReadFile(packPath)
		if err != nil {
			t.Errorf("read %s: %v", packPath, err)
			continue
		}
		var doc rulePackDoc
		if err := yaml.Unmarshal(raw, &doc); err != nil {
			t.Errorf("unmarshal %s: %v", packPath, err)
			continue
		}
		base := filepath.Base(packPath)

		// Collect this pack's threshold record names and, separately, all
		// references to alert_threshold series inside any expr (a record is
		// "consumed" iff some expr OTHER than its own definition references it).
		type recPos struct{ group string }
		defined := map[string]recPos{}
		consumed := map[string]bool{}
		for _, g := range doc.Groups {
			for _, r := range g.Rules {
				if m := thresholdRecordRe.FindStringSubmatch(r.Record); m != nil {
					defined[r.Record] = recPos{group: g.Name}
				}
				if r.Expr == "" {
					continue
				}
				for _, ref := range alertThresholdRefRe.FindAllString(r.Expr, -1) {
					consumed[ref] = true
				}
			}
		}

		for rec, pos := range defined {
			recordCount++
			if !consumed[rec] {
				t.Errorf("%s [%s]: threshold record %q is defined but consumed by NO "+
					"alert or downstream recording rule — a typo'd / dead record name "+
					"produces a silent empty-set (the #734 / #731 failure shape). Either "+
					"fix the record name to a real conf.d key, or add the alert that uses it.",
					base, pos.group, rec)
			}
		}
	}

	if recordCount < minThresholdRecords {
		t.Fatalf("discovered only %d threshold records (< %d expected) — discovery "+
			"undershot; a green run over an empty set would be meaningless (#731)",
			recordCount, minThresholdRecords)
	}
	t.Logf("orphan guard OK: %d threshold records all consumed by an alert/downstream rule", recordCount)
}
