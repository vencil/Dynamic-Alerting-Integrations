package main

// compile_custom_alerts.go — `da-guard compile-custom-alerts`:
// the custom-alert rule pack (ADR-105 §3) as JSON, for
// scripts/tools/dx/compile_custom_alerts.py to serialise and recipe-preview to
// evaluate. The entries are the exporter's (config.CustomAlertEntries, the
// same function served-values lists them with); the rule text is
// config.CompileCustomAlertPack's. Nothing here judges an entry.

import (
	"errors"
	"flag"
	"fmt"
	"io"
	"sort"
	"time"

	promparser "github.com/prometheus/prometheus/promql/parser"

	"github.com/vencil/threshold-exporter/pkg/config"
)

const (
	compileCustomAlertsCmd    = "compile-custom-alerts"
	compileCustomAlertsSchema = "da-guard.compile-custom-alerts/v3"
)

// recipeStatus is config.RecipeStatus; a test swaps it to see a contract
// with a non-active recipe (every shipped recipe is active).
var recipeStatus = config.RecipeStatus

type notCompiledEntry struct {
	Tenant string `json:"tenant"`
	Index  int    `json:"index"`
	Name   string `json:"name"`
	// Status: rejected or duplicate (config.CustomAlertRejected /
	// config.CustomAlertDuplicated).
	Status string `json:"status"`
	Reason string `json:"reason"`
	// Unsupported: this build's recipe contract does not have the entry's
	// recipe, one of its fields or an enum value it writes (config.CustomAlertEntry.Unsupported).
	// Recipe and Metric are then what the caller finds the entry's rules by
	// in a pack a newer build compiled; both empty otherwise.
	Unsupported bool   `json:"unsupported"`
	Recipe      string `json:"recipe"`
	Metric      string `json:"metric"`
}

// lifecycleUse: a recipe whose contract status is not active, and the
// tenants a compiled entry declares it for (ADR-105 §8): such recipes keep
// compiling (no silent alert loss); the caller says so.
type lifecycleUse struct {
	Recipe  string   `json:"recipe"`
	Status  string   `json:"status"`
	Tenants []string `json:"tenants"`
}

type compileCustomAlertsDoc struct {
	Schema string `json:"schema"`
	// ConfigHash: the identity of the walk this document read (configHashField).
	ConfigHash *string `json:"config_hash"`
	// CompilerVersion: this da-guard's Version (v<da-tools VERSION> in a
	// da-tools build, "dev" otherwise); Semantics:
	// config.CustomAlertSemantics. The serialiser writes both into the
	// pack's header, so a pack says which compiler meaning it carries.
	CompilerVersion string `json:"compiler_version"`
	Semantics       int    `json:"semantics"`
	// Groups: the pack's `groups:` list, in pack order.
	Groups any `json:"groups"`
	// RulesYAML: the same groups as the rule file Prometheus loads
	// (config.CustomAlertPack.RulesYAML), the one serialisation: the caller
	// writes it below its own header and never dumps Groups itself.
	RulesYAML string `json:"rules_yaml"`
	Shapes    int    `json:"shapes"`
	// NotCompiled: entries the exporter does not serve (rejected,
	// duplicate) — no rule, and the caller names each.
	NotCompiled []notCompiledEntry `json:"not_compiled"`
	// BlockErrors: tenant → why its `_custom_alerts` is no list (the
	// exporter serves none of it).
	BlockErrors map[string]string `json:"block_errors"`
	Lifecycle   []lifecycleUse    `json:"lifecycle"`
	// As served-values: files the load serves no tenant from, does not
	// decode, or cannot read — their tenants' custom alerts are not compiled.
	ParseFailed []string      `json:"parse_failed"`
	Skipped     []skippedFile `json:"skipped"`
	Unreadable  []skippedFile `json:"unreadable"`
}

// compiledCustomAlerts is a tree's rule pack and what the caller must say
// beside it: the entries that got no rule, and the lifecycle notices.
type compiledCustomAlerts struct {
	pack        config.CustomAlertPack
	notCompiled []notCompiledEntry
	blockErrors map[string]string
	lifecycle   []lifecycleUse
}

// compileServedCustomAlerts compiles the pack of a loaded tree: what
// compile-custom-alerts prints and confd-split writes beside the shards.
func compileServedCustomAlerts(cfg *config.ThresholdConfig, written map[string]map[string]string,
	at time.Time) (compiledCustomAlerts, error) {
	out := compiledCustomAlerts{
		notCompiled: []notCompiledEntry{},
		blockErrors: map[string]string{},
		lifecycle:   []lifecycleUse{},
	}
	// A tree /metrics cannot be gathered for serves no tenant anything —
	// the same verdict the guard's metrics_not_gatherable finding and
	// served-values give (over every schedule cut, so it does not depend
	// on when this runs). A pack compiled from it would describe rows the
	// exporter never serves.
	name := func(tenant, key string) string { return config.WrittenKey(written[tenant], key) }
	if v := gatherVerdict(cfg, at, name); v != "" {
		return out, fmt.Errorf("/metrics cannot be gathered for this tree, so the exporter serves "+
			"none of its custom alerts: %s", v)
	}
	names := make([]string, 0, len(cfg.Tenants))
	for t := range cfg.Tenants {
		names = append(names, t)
	}
	sort.Strings(names)
	var tenants []config.TenantCustomAlerts
	lifecycle := map[[2]string]map[string]bool{}
	for _, t := range names {
		entries, blockErr := config.CustomAlertEntries(t, cfg.Tenants[t])
		if blockErr != "" {
			out.blockErrors[t] = blockErr
		}
		for _, e := range entries {
			switch e.Status {
			case config.CustomAlertServed, config.CustomAlertDisabled:
				if st := recipeStatus(e.Spec.Recipe); st != "" && st != "active" {
					k := [2]string{st, e.Spec.Recipe}
					if lifecycle[k] == nil {
						lifecycle[k] = map[string]bool{}
					}
					lifecycle[k][t] = true
				}
			default:
				nc := notCompiledEntry{
					Tenant: t, Index: e.Index, Name: e.Spec.Name, Status: e.Status, Reason: e.Reason}
				if e.Unsupported {
					nc.Unsupported, nc.Recipe, nc.Metric = true, e.Spec.Recipe, e.Spec.Metric
				}
				out.notCompiled = append(out.notCompiled, nc)
			}
		}
		tenants = append(tenants, config.TenantCustomAlerts{Tenant: t, Entries: entries})
	}
	pack, err := config.CompileCustomAlertPack(tenants)
	if err != nil {
		return out, err
	}
	// Prometheus refuses a whole rule file for one expr it cannot parse, and
	// with it the platform's own rules on the next start. The entries are
	// judged before they compile; this is the answer to one that passed and
	// still compiles to no PromQL, and it names the rule.
	promql := promparser.NewParser(promparser.Options{})
	if err := pack.EachExpr(func(rule, expr string) error {
		if _, err := promql.ParseExpr(expr); err != nil {
			return fmt.Errorf("compiled rule %q is no PromQL Prometheus parses: %w", rule, err)
		}
		return nil
	}); err != nil {
		return out, err
	}
	out.pack = pack
	keys := make([][2]string, 0, len(lifecycle))
	for k := range lifecycle {
		keys = append(keys, k)
	}
	sort.Slice(keys, func(i, j int) bool {
		if keys[i][0] != keys[j][0] {
			return keys[i][0] < keys[j][0]
		}
		return keys[i][1] < keys[j][1]
	})
	for _, k := range keys {
		ts := make([]string, 0, len(lifecycle[k]))
		for t := range lifecycle[k] {
			ts = append(ts, t)
		}
		sort.Strings(ts)
		out.lifecycle = append(out.lifecycle, lifecycleUse{Recipe: k[1], Status: k[0], Tenants: ts})
	}
	return out, nil
}

func parseCompileCustomAlertsFlags(args []string, errOut io.Writer) (string, error) {
	fs := flag.NewFlagSet(programName+" "+compileCustomAlertsCmd, flag.ContinueOnError)
	fs.SetOutput(errOut)
	var configDir string
	fs.StringVar(&configDir, "config-dir", "", "Path to the conf.d/ root. Required.")
	fs.Usage = func() {
		fmt.Fprintf(errOut, "Usage: %s %s --config-dir <dir>\n", programName, compileCustomAlertsCmd)
		fmt.Fprintf(errOut, "Print, as JSON, the custom-alert rule pack (ADR-105) for the tree: one vectorised\n"+
			"rule set per shape (recipe_id) over every tenant's _custom_alerts entry the exporter serves\n"+
			"or has switched off, judged by the exporter (the entries served-values lists). Entries it\n"+
			"does not serve are named in not_compiled; a _custom_alerts that is no list in block_errors.\n\n")
		fs.PrintDefaults()
		fmt.Fprintf(errOut, "\nExit codes:\n  0  ok\n  2  caller error, a tree the exporter rejects (e.g. a tenant declared twice,\n"+
			"     no .yaml file at all), a tree whose /metrics cannot be gathered, a conf.d path or\n"+
			"     output string that is not valid UTF-8\n"+
			"  3  config files the exporter cannot decode or cannot read; the JSON is still written and\n"+
			"     names them in parse_failed / unreadable\n")
	}
	if err := fs.Parse(args); err != nil {
		return "", err
	}
	if fs.NArg() > 0 {
		fmt.Fprintf(errOut, "%s %s: unexpected argument %q\n", programName, compileCustomAlertsCmd, fs.Arg(0))
		return "", errors.New("unexpected argument")
	}
	return configDir, nil
}

// runCompileCustomAlerts is the subcommand's entry point: it takes the run's
// one instant.
func runCompileCustomAlerts(c *cmdCtx, args []string) int {
	return compileCustomAlertsAt(c, args, time.Now().UTC())
}

// compileCustomAlertsAt is the subcommand answering for at: the load decides
// `expires:` at it, and the /metrics gather verdict is handed the
// same one so the run reads no second clock. (The verdict's own instant
// changes nothing it answers: the loaded config reads `expires:` at its load
// instant and the verdict fixes every window — see
// TestCompileCustomAlerts_OneInstantDecidesExpires.)
func compileCustomAlertsAt(c *cmdCtx, args []string, at time.Time) int {
	configDir, err := parseCompileCustomAlertsFlags(args, c.errOut)
	if err != nil {
		return flagParseExit(err)
	}
	if configDir == "" {
		return c.fail("--config-dir is required")
	}
	fail := func(err error) int { return c.fail("%v", err) }
	cfg, rep, written, allUnreadable, ok := loadJSONTree(c, configDir, at, false)
	if !ok {
		return exitCallerErr
	}

	doc := compileCustomAlertsDoc{
		Schema:          compileCustomAlertsSchema,
		ConfigHash:      configHashField(rep.TreeIdentity),
		CompilerVersion: Version,
		Semantics:       config.CustomAlertSemantics,
		Groups:          []any{},
		RulesYAML:       config.EmptyRulesYAML,
		NotCompiled:     []notCompiledEntry{},
		BlockErrors:     map[string]string{},
		Lifecycle:       []lifecycleUse{},
		ParseFailed:     rep.ParseFailed,
		Skipped:         make([]skippedFile, 0, len(rep.NoTenant)),
		Unreadable:      unreadableEntries(rep.Unreadable),
	}
	if doc.ParseFailed == nil {
		doc.ParseFailed = []string{}
	}
	for _, name := range rep.NoTenant {
		doc.Skipped = append(doc.Skipped, skippedFile{File: name, Reason: config.NoTenantReason})
	}

	if !allUnreadable {
		got, err := compileServedCustomAlerts(cfg, written, at)
		if err != nil {
			return fail(err)
		}
		rules, err := got.pack.RulesYAML()
		if err != nil {
			return fail(err)
		}
		doc.RulesYAML, doc.Shapes = string(rules), got.pack.Shapes
		if len(got.pack.Groups) > 0 {
			doc.Groups = got.pack.Groups
		}
		doc.NotCompiled, doc.BlockErrors, doc.Lifecycle = got.notCompiled, got.blockErrors, got.lifecycle
	}

	// Not HTML-escaped: `<`, `>`, `&` in every expr would be escaped, which a
	// reader decodes the same but a human reading the JSON cannot.
	if !c.writeJSONDoc(doc, false) {
		return exitCallerErr
	}
	return c.loadExit(doc.ParseFailed, doc.Unreadable)
}
