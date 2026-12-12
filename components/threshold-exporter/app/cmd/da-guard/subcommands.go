package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"reflect"
	"time"
)

// cmdCtx is what one subcommand run reads and writes, and the prefix of
// every line it says on errOut.
type cmdCtx struct {
	// name is the subcommand; defaultMode for the default check.
	name   string
	stdin  io.Reader
	stdout io.Writer
	errOut io.Writer
}

// who is the prefix of the run's lines on errOut: programName, then the
// subcommand when there is one.
func (c *cmdCtx) who() string {
	if c.name == defaultMode {
		return programName
	}
	return programName + " " + c.name
}

// fail says format on errOut, prefixed with who, and returns exitCallerErr.
func (c *cmdCtx) fail(format string, a ...any) int {
	return c.failWith(exitCallerErr, format, a...)
}

// failWith is fail with the exit code rc.
func (c *cmdCtx) failWith(rc int, format string, a ...any) int {
	c.say(format, a...)
	return rc
}

// say writes format as one line on errOut, prefixed with who.
func (c *cmdCtx) say(format string, a ...any) {
	fmt.Fprintf(c.errOut, "%s: "+format+"\n", append([]any{c.who()}, a...)...)
}

// flagParseExit is the exit for a non-nil error of flag.FlagSet.Parse under
// flag.ContinueOnError, which has already printed the usage or the error:
// 0 for -h / -help / --help (asking for help is no error), else 2.
func flagParseExit(err error) int {
	if errors.Is(err, flag.ErrHelp) {
		return exitOK
	}
	return exitCallerErr
}

// refusesTree is refuseNonUTF8Tree for this run: true when configDir holds a
// path that is not valid UTF-8, the refusal already said.
func (c *cmdCtx) refusesTree(configDir string) bool {
	return refuseNonUTF8Tree(configDir, c.who(), c.errOut)
}

// parseAt reads an --at value: now (UTC) when empty, else RFC3339 and not the
// zero instant, which pkg/config refuses to load at. ok=false: refused, said
// on errOut (exit 2).
func (c *cmdCtx) parseAt(text string, now time.Time) (at time.Time, ok bool) {
	if text == "" {
		return now, true
	}
	at, err := time.Parse(time.RFC3339, text)
	if err != nil {
		c.say("--at must be RFC3339: %v", err)
		return at, false
	}
	if at.IsZero() {
		c.say("--at must not be the zero instant")
		return at, false
	}
	return at, true
}

// writeJSONDoc writes doc on stdout as one indented JSON document and a
// newline, after checkOutputUTF8 has found every string it carries valid
// UTF-8. escapeHTML false keeps `<`, `>` and `&` as they are (a reader
// decodes both forms alike; a human reads only one). false: refused or not
// written, said on errOut (exit 2).
func (c *cmdCtx) writeJSONDoc(doc any, escapeHTML bool) bool {
	if err := checkOutputUTF8("", reflect.ValueOf(doc)); err != nil {
		c.say("%v", err)
		return false
	}
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(escapeHTML)
	enc.SetIndent("", "  ")
	if err := enc.Encode(doc); err != nil {
		c.say("encode JSON: %v", err)
		return false
	}
	if _, err := c.stdout.Write(buf.Bytes()); err != nil {
		c.say("%v", err)
		return false
	}
	return true
}

// loadExit is the exit of a run whose document is written: 3, each list
// said on errOut, when the load dropped files or could not read paths, else 0.
func (c *cmdCtx) loadExit(parseFailed []string, unreadable []skippedFile) int {
	if len(parseFailed) > 0 {
		reportParseFailed(c.errOut, c.who(), parseFailed)
	}
	if len(unreadable) > 0 {
		reportUnreadable(c.errOut, c.who(), unreadable)
	}
	if len(parseFailed) > 0 || len(unreadable) > 0 {
		return exitParseFailed
	}
	return exitOK
}

// emitJSONDoc is the end of a JSON subcommand that reads a tree:
// writeJSONDoc (HTML-escaped), then loadExit.
func (c *cmdCtx) emitJSONDoc(doc any, parseFailed []string, unreadable []skippedFile) int {
	if !c.writeJSONDoc(doc, true) {
		return exitCallerErr
	}
	return c.loadExit(parseFailed, unreadable)
}

// subcommandSpec is one da-guard subcommand.
type subcommandSpec struct {
	name string
	// synopsis: the arguments after the name on the root usage's synopsis line.
	synopsis string
	// summary: the root usage's sentence on it, after its quoted name,
	// without the closing period.
	summary string
	// noHelpFlag: it takes no -h (the root usage points at none).
	noHelpFlag bool
	run        func(c *cmdCtx, args []string) int
}

// subcommands is da-guard's dispatch table: every subcommand, in the order
// the root usage lists them; with no subcommand named, the arguments are the
// default check's flags (defaultMode). ⛔ The one list of them: dispatch(),
// the root usage (rootUsage), the self-check's population (dispatchNames;
// a subcommand added without a fixture turns the self-check, and its test,
// red) and the package doc (TestPackageDocNamesEverySubcommand) all read it.
//
// Filled by init: the self-check's run reads this table, which a variable
// initializer cannot do.
var subcommands []subcommandSpec

func init() {
	subcommands = []subcommandSpec{
		{servedValuesCmd, "--config-dir <dir> [--at <RFC3339>]",
			"prints the values the exporter's /metrics serves per tenant, as JSON", false, runServedValues},
		{effectiveCmd, "--config-dir <dir>",
			"prints every tenant's effective config as tenant-api's /effective resolves it, " +
				"with profile binding and per-key sources, as JSON", false, runEffective},
		{keyVerdictCmd, "--config-dir <dir> [--at <RFC3339>]",
			"prints every tenant key the shared key verdict reads as unread at severity ERROR, as JSON", false, runKeyVerdict},
		{keyRefsCmd, "--config-dir <dir> --metric <key> [--metric <key> ...]",
			"prints every key that belongs to the given metric keys as the exporter judges it " +
				"(retired alias spellings, _critical, dimensional keys), as JSON", false, runKeyRefs},
		{parseTreeCmd, "--config-dir <dir> [--path <rel> --input <file|->]",
			"prints which conf.d files each reader reads and what each holds as yaml.v3 decodes it, " +
				"or why it cannot be read, as JSON", false, runParseTree},
		{writeCmd, "--config-dir <dir> --input <file|-> [--dry-run] [--json]",
			"edits, creates and moves conf.d files from the caller's ops, values or paths, " +
				"every file of the call judged with parse-tree before any is written", false, runWriteCmd},
		{thresholdValuesCmd, "< values.json",
			"prints how the exporter reads each threshold value text of a JSON array on stdin, as JSON", false, runThresholdValues},
		{keySpellingsCmd, "< keys.json",
			"prints every #1231 spelling of each tenant-config key of a JSON array on stdin, " +
				"canonical first, as JSON", false, runKeySpellings},
		{compileCustomAlertsCmd, "--config-dir <dir>",
			"prints the tree's custom-alert rule pack (ADR-024), as JSON", false, runCompileCustomAlerts},
		{metricLabelsCmd, "--reader client-golang|exposition --root DIR [--skip NAME,...]",
			"prints {labels, type} for every metric family a directory's Go files declare, as JSON", false, runMetricLabels},
		{confdEncodeCmd, "< paths.json",
			"encodes conf.d paths as ConfigMap keys", false, runConfdEncode},
		{confdDecodeCmd, "--from MOUNT (--into DIR | --list)",
			"decodes a mounted ConfigMap back into a conf.d tree", false, runConfdDecode},
		{confdSplitCmd, "--config-dir <conf.d> (--out-dir <dir> [--name P] [--namespace NS] | --render-config FILE) | --render-config FILE --print KEY",
			"writes the tree as size-bounded immutable ConfigMaps plus the helm values listing them", false, runConfdSplit},
		{selfCheckCmd, "", "runs every subcommand on built-in fixtures", true, runSelfCheck},
	}
}

// lookupSubcommand is the entry of subcommands named name.
func lookupSubcommand(name string) (subcommandSpec, bool) {
	for _, s := range subcommands {
		if s.name == name {
			return s, true
		}
	}
	return subcommandSpec{}, false
}

// rootUsage is the root usage's synopsis line of each subcommand (after the
// default check's) and its sentence on each, from subcommands.
func rootUsage() (synopses, summaries string) {
	var syn, sum bytes.Buffer
	for _, s := range subcommands {
		if s.synopsis == "" {
			fmt.Fprintf(&syn, "       %s %s\n", programName, s.name)
		} else {
			fmt.Fprintf(&syn, "       %s %s %s\n", programName, s.name, s.synopsis)
		}
		if s.noHelpFlag {
			fmt.Fprintf(&sum, "'%s' %s.\n", s.name, s.summary)
		} else {
			fmt.Fprintf(&sum, "'%s' %s (see '%s %s -h').\n", s.name, s.summary, programName, s.name)
		}
	}
	return syn.String(), sum.String()
}
