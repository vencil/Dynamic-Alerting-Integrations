package main

// confd-encode / confd-decode (#4266, ADR-016): the path-encoded ConfigMap
// that carries a conf.d tree, for the Python side. The assemblies ask
// confd-encode for the keys of the files they ship; a tool that reads a
// mounted ConfigMap (validate-config in the chart's CronJob) asks
// confd-decode to write it out as a tree first.
//
// ⛔ NO SEMANTICS OF ITS OWN. Every rule is pkg/confdmount's — the same code
// the exporter decodes its mount with (-config-decode-dir) — so the encoder,
// the exporter and the Python tools cannot disagree on a key.

import (
	"bytes"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"

	"github.com/vencil/threshold-exporter/pkg/confdmount"
)

const (
	confdEncodeCmd = "confd-encode"
	confdDecodeCmd = "confd-decode"
)

type confdKeyProblem struct {
	Path   string `json:"path,omitempty"`
	Key    string `json:"key,omitempty"`
	Reason string `json:"reason"`
}

type confdEncodeOut struct {
	Marker      string            `json:"marker"`       // the marker key
	MarkerValue string            `json:"marker_value"` // its content
	Keys        map[string]string `json:"keys"`         // path → key (only when no problem)
	Problems    []confdKeyProblem `json:"problems"`
}

func writeJSON(stdout io.Writer, v any) error {
	var b bytes.Buffer
	enc := json.NewEncoder(&b)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(v); err != nil {
		return err
	}
	_, err := stdout.Write(b.Bytes())
	return err
}

// runConfdEncode reads a JSON array of conf.d-relative slash paths (the
// files of ONE ConfigMap) on stdin and prints their keys, or every reason
// the set cannot be encoded. Exit 0: keys; 1: problems (keys empty);
// 2: caller error.
func runConfdEncode(args []string, stdin io.Reader, stdout, errOut io.Writer) int {
	fs := flag.NewFlagSet(programName+" "+confdEncodeCmd, flag.ContinueOnError)
	fs.SetOutput(errOut)
	fs.Usage = func() {
		fmt.Fprintf(errOut, "Usage: %s %s < paths.json\n", programName, confdEncodeCmd)
		fmt.Fprintf(errOut, "Read a JSON array of conf.d-relative paths (one ConfigMap's files) on stdin and print\n"+
			"{marker, marker_value, keys: {path: key}, problems: [{path, key, reason}]}: each path's `/`\n"+
			"becomes `..`; a set that cannot round-trip (a segment holding `..`, starting or ending with\n"+
			"`.`, a character a key may not hold, a key over 253 bytes, a case-insensitive collision, a\n"+
			"file that is also a directory) is refused with every reason.\n\n"+
			"Exit codes:\n  0  keys\n  1  problems\n  2  caller error\n")
	}
	if err := fs.Parse(args); err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return exitOK
		}
		return exitCallerErr
	}
	fail := func(format string, a ...any) int {
		fmt.Fprintf(errOut, "%s %s: "+format+"\n", append([]any{programName, confdEncodeCmd}, a...)...)
		return exitCallerErr
	}
	if fs.NArg() > 0 {
		return fail("unexpected argument %q", fs.Arg(0))
	}
	var rels []string
	dec := json.NewDecoder(stdin)
	if err := dec.Decode(&rels); err != nil {
		return fail("stdin must be a JSON array of strings: %v", err)
	}
	out := confdEncodeOut{Marker: confdmount.MarkerKey, MarkerValue: confdmount.MarkerValue,
		Keys: map[string]string{}, Problems: []confdKeyProblem{}}
	for _, ke := range confdmount.CheckSet(rels) {
		out.Problems = append(out.Problems, confdKeyProblem{Path: ke.Path, Key: ke.Key, Reason: ke.Reason})
	}
	rc := exitFindings
	if len(out.Problems) == 0 {
		rc = exitOK
		for _, rel := range rels {
			k, err := confdmount.EncodeKey(rel)
			if err != nil { // CheckSet accepted it: cannot happen
				return fail("%v", err)
			}
			out.Keys[rel] = k
		}
	}
	if err := writeJSON(stdout, out); err != nil {
		return fail("stdout: %v", err)
	}
	return rc
}

type confdDecodeKeysOut struct {
	Paths    map[string]string `json:"paths"` // key → path (only when no problem)
	Problems []confdKeyProblem `json:"problems"`
}

// decodeKeysFrom is `confd-decode --keys`: the keys of one ConfigMap (the
// marker left out) decoded with the mount's rules, set checks included.
func decodeKeysFrom(stdin io.Reader, stdout io.Writer, fail func(int, string, ...any) int) int {
	var ks []string
	if err := json.NewDecoder(stdin).Decode(&ks); err != nil {
		return fail(exitCallerErr, "stdin must be a JSON array of strings: %v", err)
	}
	out := confdDecodeKeysOut{Paths: map[string]string{}, Problems: []confdKeyProblem{}}
	var rels []string
	for _, k := range ks {
		rel, err := confdmount.DecodeKey(k)
		if err != nil {
			out.Problems = append(out.Problems, confdKeyProblem{Key: k, Reason: problemReason(err)})
			continue
		}
		out.Paths[k] = rel
		rels = append(rels, rel)
	}
	for _, ke := range confdmount.CheckSet(rels) {
		out.Problems = append(out.Problems, confdKeyProblem{Path: ke.Path, Key: ke.Key, Reason: ke.Reason})
	}
	rc := exitOK
	if len(out.Problems) > 0 {
		out.Paths, rc = map[string]string{}, exitFindings
	}
	if err := writeJSON(stdout, out); err != nil {
		return fail(exitCallerErr, "stdout: %v", err)
	}
	return rc
}

func problemReason(err error) string {
	var ke *confdmount.KeyError
	if errors.As(err, &ke) {
		return ke.Reason
	}
	return err.Error()
}

type confdDecodeOut struct {
	Encoded    bool     `json:"encoded"`
	Generation string   `json:"generation"`
	Files      []string `json:"files"`
	Written    *int     `json:"written,omitempty"`
	Removed    *int     `json:"removed,omitempty"`
}

// runConfdDecode decodes the ConfigMap mount --from into the directory
// --into (confdmount.Materialize), or with --list only prints the paths it
// decodes to. Exit 0: done; 1: a key breaks the encoding (nothing written);
// 2: caller error (a path, a mount that cannot be read, a target the decoder
// does not own).
func runConfdDecode(args []string, stdin io.Reader, stdout, errOut io.Writer) int {
	fs := flag.NewFlagSet(programName+" "+confdDecodeCmd, flag.ContinueOnError)
	fs.SetOutput(errOut)
	fs.Usage = func() {
		fmt.Fprintf(errOut, "Usage: %s %s --from MOUNT (--into DIR | --list)\n", programName, confdDecodeCmd)
		fmt.Fprintf(errOut, "Decode a path-encoded ConfigMap mount (the %s marker; without it the keys are\n"+
			"copied as they are) into DIR — empty, or made by this decoder — as a real conf.d tree, and print\n"+
			"{encoded, generation, files, written, removed}. --list prints the paths without writing.\n\n",
			confdmount.MarkerKey)
		fs.PrintDefaults()
		fmt.Fprintf(errOut, "\nExit codes:\n  0  ok\n  1  a key breaks the encoding (nothing written)\n  2  caller error\n")
	}
	from := fs.String("from", "", "the mounted ConfigMap directory")
	into := fs.String("into", "", "the directory to write the tree into")
	list := fs.Bool("list", false, "print the decoded paths only; write nothing")
	keys := fs.Bool("keys", false, "decode the JSON array of keys on stdin instead of a mount: "+
		"print {paths: {key: path}, problems}, exit 1 on a problem")
	if err := fs.Parse(args); err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return exitOK
		}
		return exitCallerErr
	}
	fail := func(rc int, format string, a ...any) int {
		fmt.Fprintf(errOut, "%s %s: "+format+"\n", append([]any{programName, confdDecodeCmd}, a...)...)
		return rc
	}
	switch {
	case fs.NArg() > 0:
		return fail(exitCallerErr, "unexpected argument %q", fs.Arg(0))
	case *keys && (*from != "" || *into != "" || *list):
		return fail(exitCallerErr, "--keys reads stdin; it takes no --from, --into or --list")
	case *keys:
		return decodeKeysFrom(stdin, stdout, fail)
	case *from == "":
		return fail(exitCallerErr, "--from is required")
	case (*into == "") == !*list:
		return fail(exitCallerErr, "give exactly one of --into and --list")
	}
	rcOf := func(err error) int {
		var ce *confdmount.ContractError
		if errors.As(err, &ce) {
			return exitFindings
		}
		return exitCallerErr
	}
	var out confdDecodeOut
	if *list {
		rels, encoded, err := confdmount.Decode(*from)
		if err != nil {
			return fail(rcOf(err), "%v", err)
		}
		out = confdDecodeOut{Encoded: encoded, Files: rels}
	} else {
		res, err := confdmount.Materialize(*from, *into)
		if err != nil {
			return fail(rcOf(err), "%v", err)
		}
		out = confdDecodeOut{Encoded: res.Encoded, Generation: res.Generation, Files: res.Paths,
			Written: &res.Written, Removed: &res.Removed}
	}
	if out.Files == nil {
		out.Files = []string{}
	}
	if err := writeJSON(stdout, out); err != nil {
		return fail(exitCallerErr, "stdout: %v", err)
	}
	return exitOK
}
