package main

// effective: what tenant-api's /effective answers per tenant, as JSON, for
// every tenant of a tree (#2564) — the walker-plane half beside
// served-values (the /metrics half). The Python readers
// (`scripts/tools/_lib_tenant_values.py`, load_effective) call this instead
// of re-deriving the merge, the platform overlay and profile binding with
// their own walker.
//
// ⛔ NO SEMANTICS OF ITS OWN. Every tenant entry is config.EffectiveTree's —
// the resolver ResolveEffective (tenant-api /effective) runs, over one walk
// of the tree — serialized field for field as the /effective body, plus two
// fields the body leaves out: the profile the tenant is bound to
// (EffectiveConfig.BoundProfile) and per-key attribution
// (EffectiveConfig.KeySources). TestEffective_MatchesResolveEffective keeps
// every entry equal to ResolveEffective's own answer. (maintenance_recurring
// left in #3639: the exporter evaluates recurring maintenance itself; the
// scheduler that read it is gone.)

import (
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"time"

	"github.com/vencil/threshold-exporter/pkg/config"
)

// effectiveCmd is the subcommand name: `da-guard effective ...`.
const effectiveCmd = "effective"

// effectiveSchema names this document's shape. A reader refuses any other
// value, so a change to the shape a reader relies on is a new value here.
const effectiveSchema = "da-guard.effective/v1"

// effectiveDoc is the JSON document on stdout. The --config-dir argument is
// not echoed back (see servedValuesDoc).
type effectiveDoc struct {
	Schema string `json:"schema"`
	// ConfigHash: the identity of the walk this document read (configHashField).
	ConfigHash *string `json:"config_hash"`
	// ParseFailed: the files the exporter's load of the tree skips because
	// they do not decode (ScopedTenants.ParseFailed over the whole tree).
	// Always present ([] when none).
	ParseFailed []string `json:"parse_failed"`
	// Unreadable: the config-named files the walk could not stat or read and
	// the directories below the root it could not list
	// (ScopedTenants.Unreadable over the whole tree), each {file, reason} as
	// served-values names them (#2588). A tenant in such a file is absent
	// from Tenants, and a value an unreadable `_defaults.yaml` would have
	// given is absent from every effective_config — so the exit code is 3,
	// as for ParseFailed. Added without a schema bump: a reader that does not
	// know the field still fails on the exit code. A symlink to a directory
	// is not listed. Always present ([] when none).
	Unreadable []skippedFile `json:"unreadable"`
	// Skipped: the files the walk read but takes no tenant from
	// (ScopedTenants.NoTenant), each with the load's reason, so a reader
	// that needs only this document can name them (#2115 R3). On a run that
	// exits 0 it matches served-values' `skipped` (tested); when a file does
	// not decode (exit 3) it can be empty where served-values still lists
	// files, so it is not a complete list there. Not a failure: the exit
	// code is unchanged. Added without a schema bump, as Unreadable was.
	// Always present ([] when none).
	Skipped []skippedFile              `json:"skipped"`
	Tenants map[string]effectiveTenant `json:"tenants"`
	// RootDefaultsRefused: served-values' `root_defaults_refused`, from the
	// same build (#3250): the root `defaults:` thresholds whose value the
	// exporter refuses, each {key, text, refused}. A tenant that does not
	// write such a key also names it in not_served (root_default_refused).
	// Always present: [] when none, null when there is no verdict — the
	// resolve stopped on a file it cannot decode, or the exporter dropped the
	// root carrier itself.
	RootDefaultsRefused []rootDefaultRefused `json:"root_defaults_refused"`
	// RootDefaultsReserved: the registered `_` keys of the root `defaults:`
	// (config.RootDefaultsReservedKey), sorted (#3250): the root hands no
	// tenant one of them — da-guard's root_defaults_reserved_key, and a
	// tenant that does not write the key names it in not_served
	// (root_defaults_reserved). Always present: [] when none, null as for
	// RootDefaultsRefused.
	RootDefaultsReserved []string `json:"root_defaults_reserved"`
	// BuiltinDefaults: the built-in table this binary was compiled with
	// (#3832) and what the exporter's build of this tree does with each key
	// of it (config.ScopedTenants.BuiltinDefaultStates) — the tree-level
	// answer beneath each tenant's key_sources, which says per tenant whether
	// the value it gets is the built-in one (`layer: builtin`). Present on
	// exit 3 too: a root carrier that cannot be read withholds the layer
	// (every key `withheld`), and the reader says so rather than "not
	// checked". null when no build ran (the resolve stopped on a file it
	// cannot decode, or the root cannot be listed). Added without a schema
	// bump, as root_defaults_refused was: a reader that needs it names a
	// document without it as a da-guard older than itself.
	BuiltinDefaults *builtinDefaultsDoc `json:"builtin_defaults"`
	// tenants_requested / tenants_absent, with --tenant only
	// (tenant_subset.go): Tenants then holds those of the requested
	// tenants the tree has.
	tenantSubset
}

// builtinDefaultsDoc is effectiveDoc.BuiltinDefaults.
type builtinDefaultsDoc struct {
	// Digest names the table (config.BuiltinDefaultsDigest): two components
	// hold the same table when their digests are equal.
	Digest string `json:"digest"`
	// Keys: every key of the table, always all of them.
	Keys map[string]builtinDefaultKey `json:"keys"`
	// Off: every key of the layer's off table (#4163: a key the platform
	// ships no value for, valued off so a tenant may set it), always all of
	// them. Added without a schema bump, as this document was: a reader
	// that needs it names a document without it as an older da-guard.
	Off map[string]builtinOffKey `json:"off"`
}

// builtinOffKey is one key of builtinDefaultsDoc.Off.
type builtinOffKey struct {
	// Pack is the rule pack whose rules read the key.
	Pack string `json:"pack"`
	// State: `off` (the tree's `defaults:` gives the key no value: no
	// default row, a tenant's value or `_critical` is read), `overridden`
	// (it gives the number in RootValue), `opted_out` (`disable`, which every
	// tenant inherits) or `withheld` (the root carrier cannot be read).
	State string `json:"state"`
	// RootValue is the number the tree's `defaults:` gives the key; present
	// for `overridden` only.
	RootValue *float64 `json:"root_value,omitempty"`
	// Configured: how many tenants serve the key a threshold (its base,
	// `_critical` or a dimensional key) or switch it off themselves at some
	// part of the run's UTC day — the unset notice's reading, every tenant
	// asked.
	Configured int `json:"configured"`
}

// builtinDefaultKey is one key of builtinDefaultsDoc.Keys.
type builtinDefaultKey struct {
	// Value is the platform's value.
	Value float64 `json:"value"`
	// State: `builtin` (the tree's `defaults:` gives the key no value, so
	// the built-in layer gives Value), `overridden` (it gives the number in
	// RootValue), `opted_out` (it writes the key as `disable`, which every
	// tenant inherits: no value, the key's family off) or `withheld` (the
	// root carrier cannot be read: no value).
	State string `json:"state"`
	// RootValue is the number the tree's `defaults:` gives the key; present
	// for `overridden` only.
	RootValue *float64 `json:"root_value,omitempty"`
	// Tenants: for `builtin`, how many tenants of the tree /metrics serves
	// the platform's value for the key — those that write no value of their
	// own and those whose value falls back (read at the tenant value's
	// default, not its time windows or `expires:`); present for `builtin`
	// only.
	Tenants *int `json:"tenants,omitempty"`
}

// builtinDefaultsOf is the document's builtin_defaults for tree, the off
// table's tenant counts read at at; nil when no build ran.
func builtinDefaultsOf(tree *config.ScopedTenants, at time.Time) *builtinDefaultsDoc {
	states := tree.BuiltinDefaultStates()
	if states == nil {
		return nil
	}
	doc := &builtinDefaultsDoc{Digest: config.BuiltinDefaultsDigest(),
		Keys: make(map[string]builtinDefaultKey, len(states))}
	for k, st := range states {
		e := builtinDefaultKey{Value: st.Value, State: st.State, RootValue: st.Root}
		if st.State == config.BuiltinStateBuiltin {
			n := st.Tenants
			e.Tenants = &n
		}
		doc.Keys[k] = e
	}
	off := tree.BuiltinOffStatesAt(at)
	doc.Off = make(map[string]builtinOffKey, len(off))
	for k, st := range off {
		doc.Off[k] = builtinOffKey{Pack: st.Pack, State: st.State, RootValue: st.Root, Configured: st.Configured}
	}
	return doc
}

// effectiveTenant is one tenant: the /effective body (the embedded
// EffectiveConfig serializes exactly as tenant-api writes it) plus the two
// fields that body leaves out.
type effectiveTenant struct {
	config.EffectiveConfig
	// Profile is the profile the tenant is bound to; null for none.
	Profile *string `json:"profile"`
	// KeySources: per top-level key of effective_config, its layer and file.
	KeySources map[string]config.KeySource `json:"key_sources"`
	// NotServed: each key of effective_config whose value /metrics does not
	// serve as shown, with the exporter's own reason and the file of the
	// value shown (EffectiveConfig.NotServed, #2296). Always present ({}
	// when none); the /effective body omits it when empty.
	NotServed map[string]config.NotServedKey `json:"not_served"`
	// DeadEntries: each threshold key of effective_config written as a
	// schedule with an entry /metrics serves at no minute of the UTC day,
	// and those entries (EffectiveConfig.DeadEntries, #3502). Always present
	// ({} when none); the /effective body omits it when empty.
	DeadEntries map[string][]config.DeadEntry `json:"dead_entries"`
	// ChainParseFailed: the tenant's chain files the exporter does not read
	// because they do not parse, read as empty here (#2296). Always present
	// ([] when none). Such a file is in parse_failed too (exit 3).
	ChainParseFailed []string `json:"chain_parse_failed"`
}

// effectiveFlags is the parsed command line.
type effectiveFlags struct {
	configDir string
	// overlay is --overlay as given (`<rel-path>=<file>`); "" for none.
	overlay string
	tenants tenantList
}

func parseEffectiveFlags(args []string, errOut io.Writer) (effectiveFlags, error) {
	fs := flag.NewFlagSet(programName+" "+effectiveCmd, flag.ContinueOnError)
	fs.SetOutput(errOut)
	var f effectiveFlags
	fs.StringVar(&f.configDir, "config-dir", "", "Path to the conf.d/ root. Required.")
	// A Func, not a StringVar: a second --overlay would silently replace the
	// first, and the run would answer a different question than asked.
	overlaySet := false
	fs.Func("overlay",
		"`<rel-path>=<file>`: resolve the tree as if <rel-path> (relative to --config-dir) held <file>'s bytes —\n"+
			"in place of the listed file there (substitute), or as a new regular file where nothing is (create;\n"+
			"its parent must be a directory the walk descends). Anything else at <rel-path>, a path leaving the\n"+
			"tree, or a name the walk does not read is refused (exit 2). One per run.",
		func(v string) error {
			if overlaySet {
				return errors.New("given more than once; one --overlay per run")
			}
			overlaySet = true
			f.overlay = v
			return nil
		})
	fs.Var(&f.tenants, "tenant",
		"Resolve only this tenant (repeatable): the whole tree is still walked and every platform file\n"+
			"read; the document then carries tenants_requested and tenants_absent (requested, not in the tree).")
	fs.Usage = func() {
		fmt.Fprintf(errOut, "Usage: %s %s --config-dir <dir> [--overlay <rel-path>=<file>] [--tenant <id> ...]\n", programName, effectiveCmd)
		fmt.Fprintf(errOut, "Print, as JSON, every tenant's effective config as tenant-api's /effective resolves it,\n"+
			"with the profile each tenant is bound to and, per key, the layer and file its value came from.\n\n")
		fs.PrintDefaults()
		fmt.Fprintf(errOut, "\nExit codes:\n  0  ok\n  2  caller error (a refused --overlay included), or a tree the resolver rejects (e.g. a tenant declared twice,\n"+
			"     no .yaml file at all), a conf.d path that is not valid UTF-8, or any output string\n"+
			"     that is not valid UTF-8\n"+
			"  3  config files the exporter cannot decode or cannot read; the JSON is still written and\n"+
			"     names them in parse_failed / unreadable\n")
	}
	if err := fs.Parse(args); err != nil {
		return f, err
	}
	if fs.NArg() > 0 {
		fmt.Fprintf(errOut, "%s %s: unexpected argument %q\n", programName, effectiveCmd, fs.Arg(0))
		return f, errors.New("unexpected argument")
	}
	return f, nil
}

// readOverlay is --overlay's FileOverlay: the path cleaned as parse-tree's
// --path is (cleanRelPath), the file read whole. nil for no --overlay.
func readOverlay(spec string) (*config.FileOverlay, error) {
	if spec == "" {
		return nil, nil
	}
	rel, file, ok := strings.Cut(spec, "=")
	if !ok || file == "" {
		return nil, fmt.Errorf("--overlay %q: want <rel-path>=<file>", spec)
	}
	clean, err := cleanRelPath(rel)
	if err != nil {
		return nil, fmt.Errorf("--overlay path %q: %v", rel, err)
	}
	// Refused, not normalised: `a/../b.yaml` naming b.yaml is a path that
	// holds `..`, which the flag documents as exit 2.
	if clean != filepath.ToSlash(rel) {
		return nil, fmt.Errorf("--overlay path %q: must be a clean path inside --config-dir (no '..' or '.' segment, no repeated '/')", rel)
	}
	data, err := os.ReadFile(file) // #nosec G304 -- the caller names the file to read
	if err != nil {
		return nil, fmt.Errorf("--overlay file: %v", err)
	}
	return &config.FileOverlay{Rel: clean, Data: data}, nil
}

// runEffective is the subcommand's entry point.
func runEffective(args []string, stdout, errOut io.Writer) int {
	flags, err := parseEffectiveFlags(args, errOut)
	if errors.Is(err, flag.ErrHelp) {
		return exitOK
	}
	if err != nil {
		return exitCallerErr
	}
	configDir := flags.configDir
	if configDir == "" {
		fmt.Fprintf(errOut, "%s %s: --config-dir is required\n", programName, effectiveCmd)
		return exitCallerErr
	}
	overlay, err := readOverlay(flags.overlay)
	if err != nil {
		fmt.Fprintf(errOut, "%s %s: %v\n", programName, effectiveCmd, err)
		return exitCallerErr
	}

	doc := effectiveDoc{Schema: effectiveSchema, ParseFailed: []string{}, Unreadable: []skippedFile{},
		Skipped: []skippedFile{}, Tenants: map[string]effectiveTenant{}, RootDefaultsRefused: []rootDefaultRefused{},
		RootDefaultsReserved: []string{}}
	// The load logs on errOut, as served-values' LoadDirAt does (#2115): a
	// file in parse_failed is named with the exporter's reason, not only
	// listed (`cannot unmarshal !!str ...`).
	if refuseNonUTF8Tree(configDir, programName+" "+effectiveCmd, errOut) {
		return exitCallerErr // utf8_names.go (#3206)
	}
	requested := flags.tenants.requested()
	opts := config.ScanOptions{Overlay: overlay}
	if requested != nil {
		opts.Tenants = map[string]bool{}
		for _, t := range requested {
			opts.Tenants[t] = true
		}
	}
	// The run's one instant (#3368): not_served reads `expires:` at it.
	now := time.Now().UTC()
	tree, err := config.EffectiveTreeWith(configDir, log.New(errOut, "", 0), opts, now)
	if tree != nil && tree.RootListErr != nil {
		// The reason; the root itself is named in unreadable (exit 3, #2627).
		fmt.Fprintf(errOut, "%s %s: %v\n", programName, effectiveCmd, tree.RootListErr)
	}
	if tree != nil {
		// Set on success and on a DecodeError stop alike (#2588): a run
		// stopped by one undecodable file still names the unreadable ones.
		doc.Unreadable = unreadableEntries(tree.Unreadable)
		doc.ConfigHash = configHashField(tree.TreeIdentity)
	}
	if err == nil {
		doc.BuiltinDefaults = builtinDefaultsOf(tree, now)
	}
	if err != nil {
		fmt.Fprintf(errOut, "%s %s: %v\n", programName, effectiveCmd, err)
		// A file the resolve's decode rejects (a chain `_defaults.yaml`, or a
		// tenant file the walker kept but the merge rejects) is the author's
		// to fix: exit 3 naming it, as the guard does (#2123). No tenant was
		// resolved, so the document carries none.
		var de *config.DecodeError
		if !errors.As(err, &de) {
			return exitCallerErr
		}
		doc.ParseFailed = []string{de.Path}
		// No build verdict to give: null, never [] (which reads as "the
		// root refuses nothing").
		doc.RootDefaultsRefused, doc.RootDefaultsReserved = nil, nil
	} else {
		if tree.ParseFailed != nil {
			doc.ParseFailed = tree.ParseFailed
		}
		// Unjudged (the root carrier itself is dropped): null, never [].
		if refused, judged := tree.RootDefaultsRefused(); judged {
			doc.RootDefaultsRefused = rootDefaultsRefused(refused)
		} else {
			doc.RootDefaultsRefused = nil
		}
		if reserved, judged := tree.RootDefaultsReserved(); !judged {
			doc.RootDefaultsReserved = nil
		} else if reserved != nil {
			doc.RootDefaultsReserved = reserved
		}
		for _, name := range tree.NoTenant {
			doc.Skipped = append(doc.Skipped, skippedFile{File: name, Reason: config.NoTenantReason})
		}
		for _, ec := range tree.Tenants {
			ec = ec.AsWritten() // #2031: every key as its layer wrote it
			t := effectiveTenant{EffectiveConfig: *ec, KeySources: ec.KeySources,
				NotServed: ec.NotServed, ChainParseFailed: ec.ChainParseFailed}
			// A YAML `.inf` / `.nan` is sent as text, as tenant-api sends it.
			t.EffectiveConfig.EffectiveConfig = config.NonFiniteAsText(ec.EffectiveConfig)
			if ec.BoundProfile != "" {
				p := ec.BoundProfile
				t.Profile = &p
			}
			if t.KeySources == nil {
				t.KeySources = map[string]config.KeySource{}
			}
			if t.NotServed == nil {
				t.NotServed = map[string]config.NotServedKey{}
			}
			if t.DeadEntries = ec.DeadEntries; t.DeadEntries == nil {
				t.DeadEntries = map[string][]config.DeadEntry{}
			}
			if t.ChainParseFailed == nil {
				t.ChainParseFailed = []string{}
			}
			doc.Tenants[ec.TenantID] = t
		}
	}

	doc.tenantSubset = subset(requested, func(t string) bool {
		_, ok := doc.Tenants[t]
		return ok
	})
	if err := checkOutputUTF8("", reflect.ValueOf(doc)); err != nil {
		fmt.Fprintf(errOut, "%s %s: %v\n", programName, effectiveCmd, err)
		return exitCallerErr
	}
	b, err := json.MarshalIndent(doc, "", "  ")
	if err != nil {
		fmt.Fprintf(errOut, "%s %s: encode JSON: %v\n", programName, effectiveCmd, err)
		return exitCallerErr
	}
	if _, err := stdout.Write(append(b, '\n')); err != nil {
		fmt.Fprintf(errOut, "%s %s: %v\n", programName, effectiveCmd, err)
		return exitCallerErr
	}
	if len(doc.ParseFailed) > 0 {
		reportParseFailed(errOut, programName+" "+effectiveCmd, doc.ParseFailed)
	}
	if len(doc.Unreadable) > 0 {
		reportUnreadable(errOut, programName+" "+effectiveCmd, doc.Unreadable)
	}
	if len(doc.ParseFailed) > 0 || len(doc.Unreadable) > 0 {
		return exitParseFailed
	}
	return exitOK
}
