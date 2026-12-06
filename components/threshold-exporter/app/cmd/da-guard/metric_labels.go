package main

// metric-labels: the metric families a component's Go source serves and the
// label names of each, as JSON (#4387), so a Python reader that asks "does
// this family carry label X" (_lib_metric_sources.tenant_presence, through
// the generated scripts/tools/metric_labels.json) reads the source instead of
// keeping a copy.
//
// ⛔ NO SEMANTICS OF ITS OWN. Every answer is pkg/metricdecl's, the reader
// the README parity tests of threshold-exporter and tenant-api run.

import (
	"bytes"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"strings"

	"github.com/vencil/threshold-exporter/pkg/metricdecl"
)

// metricLabelsCmd is the subcommand name: `da-guard metric-labels`.
const metricLabelsCmd = "metric-labels"

// metricLabelsOut is one family of the stdout object. Labels is null when
// the family is Dynamic: its label set cannot be read off the source, and a
// reader must take it as possibly carrying any label. Type is its kind
// (counter, gauge, histogram, summary, ...), "" when the source does not say.
type metricLabelsOut struct {
	Labels []string `json:"labels"`
	Type   string   `json:"type"`
}

// metricReaders are the --reader values, each a pkg/metricdecl reader.
var metricReaders = map[string]func(root string, skip ...string) (map[string]metricdecl.Metric, error){
	"client-golang": metricdecl.ClientGolang,
	"exposition":    metricdecl.Exposition,
}

func metricLabelsUsage(errOut io.Writer, fs *flag.FlagSet) func() {
	return func() {
		fmt.Fprintf(errOut, "Usage: %s %s --reader client-golang|exposition --root DIR [--skip NAME,...]\n", programName, metricLabelsCmd)
		fmt.Fprintf(errOut, "Print, as a JSON object keyed by family name, {labels, type} for every metric family DIR's\n"+
			"non-test Go files declare: client-golang reads prometheus.NewDesc / New<Kind>[Vec] calls, exposition\n"+
			"hand-written \"# TYPE\" and series lines. labels is null when the label set cannot be read off the\n"+
			"source. client-golang refuses (exit 2) a call whose name is not a string literal in it (a const, a\n"+
			"Sprintf, a helper's parameter, an Opts value, Namespace/Subsystem, a prefix wrapper, promauto);\n"+
			"exposition does not list a family whose name is not a literal.\n\n")
		fs.PrintDefaults()
		fmt.Fprintf(errOut, "\nExit codes:\n  0  ok\n  2  caller error: an argument, DIR unreadable or not Go, or a name client-golang cannot read\n")
	}
}

// runMetricLabels is the subcommand's entry point.
func runMetricLabels(args []string, _ io.Reader, stdout, errOut io.Writer) int {
	fs := flag.NewFlagSet(programName+" "+metricLabelsCmd, flag.ContinueOnError)
	fs.SetOutput(errOut)
	fs.Usage = metricLabelsUsage(errOut, fs)
	reader := fs.String("reader", "", "client-golang or exposition (required)")
	root := fs.String("root", "", "the source directory to read (required)")
	skip := fs.String("skip", "", "comma-separated directory names to skip below --root")
	if err := fs.Parse(args); err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return exitOK
		}
		return exitCallerErr
	}
	fail := func(format string, a ...any) int {
		fmt.Fprintf(errOut, "%s %s: "+format+"\n", append([]any{programName, metricLabelsCmd}, a...)...)
		return exitCallerErr
	}
	if fs.NArg() > 0 {
		return fail("unexpected argument %q", fs.Arg(0))
	}
	read, ok := metricReaders[*reader]
	if !ok {
		return fail("--reader must be client-golang or exposition, not %q", *reader)
	}
	if *root == "" {
		return fail("--root is required")
	}
	var skips []string
	if *skip != "" {
		skips = strings.Split(*skip, ",")
	}
	decls, err := read(*root, skips...)
	if err != nil {
		return fail("%v", err)
	}
	out := make(map[string]metricLabelsOut, len(decls))
	for name, d := range decls {
		out[name] = metricLabelsOut{Labels: d.Labels, Type: d.Type}
	}
	var b bytes.Buffer
	enc := json.NewEncoder(&b)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(out); err != nil {
		return fail("%v", err)
	}
	if _, err := stdout.Write(b.Bytes()); err != nil {
		return fail("stdout: %v", err)
	}
	return exitOK
}
