package main

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/vencil/threshold-exporter/pkg/confdmount"
)

func runCmd(t *testing.T, stdin string, args ...string) (int, string, string) {
	t.Helper()
	var out, errOut bytes.Buffer
	rc := dispatch(args, strings.NewReader(stdin), &out, &errOut, nil)
	return rc, out.String(), errOut.String()
}

func TestConfdEncode(t *testing.T) {
	t.Parallel()
	rc, out, _ := runCmd(t, `["_defaults.yaml","fin/us/_defaults.yaml","fin/us/t.yaml"]`, confdEncodeCmd)
	var got confdEncodeOut
	if err := json.Unmarshal([]byte(out), &got); err != nil || rc != exitOK {
		t.Fatalf("rc=%d out=%s err=%v", rc, out, err)
	}
	if got.Keys["fin/us/_defaults.yaml"] != "fin..us.._defaults.yaml" || got.Marker != confdmount.MarkerKey {
		t.Fatalf("keys = %v", got.Keys)
	}
	rc, out, _ = runCmd(t, `["a./b.yaml","x.yaml","X.yaml"]`, confdEncodeCmd)
	var bad confdEncodeOut
	if err := json.Unmarshal([]byte(out), &bad); err != nil || rc != exitFindings ||
		len(bad.Problems) != 2 || len(bad.Keys) != 0 {
		t.Fatalf("rc=%d out=%s", rc, out)
	}
	if rc, _, _ := runCmd(t, `{}`, confdEncodeCmd); rc != exitCallerErr {
		t.Fatalf("non-array stdin: rc=%d", rc)
	}
}

// Both key lists are read by decodeStringList (strictjson): exactly one JSON
// value, no trailing data, and null is refused both as the list and as an
// element, never read as an empty list or as "".
func TestConfdKeyLists_OneReading(t *testing.T) {
	t.Parallel()
	for _, args := range [][]string{{confdEncodeCmd}, {confdDecodeCmd, "--keys"}} {
		for _, stdin := range []string{
			`null`, `["a.yaml", null]`, `["a.yaml"] []`, `["a.yaml"] x`, "[\"a\xff.yaml\"]", `["a\udc00.yaml"]`, ``,
		} {
			if rc, out, _ := runCmd(t, stdin, args...); rc != exitCallerErr || out != "" {
				t.Errorf("%v, stdin %q: rc=%d out=%q, want %d and nothing", args, stdin, rc, out, exitCallerErr)
			}
		}
		if rc, _, errOut := runCmd(t, `[]`, args...); rc != exitOK {
			t.Errorf("%v, an empty list: rc=%d stderr=%s", args, rc, errOut)
		}
	}
}

func TestConfdDecode_IntoAndParseTreeRefusal(t *testing.T) {
	t.Parallel()
	mount, into := t.TempDir(), filepath.Join(t.TempDir(), "tree")
	for k, v := range map[string]string{
		confdmount.MarkerKey:  confdmount.MarkerValue,
		"_defaults.yaml":      "defaults:\n  cpu_pct: 70\n",
		"fin.._defaults.yaml": "defaults:\n  cpu_pct: 60\n",
		"fin..t-fin.yaml":     "tenants:\n  t-fin: {}\n",
	} {
		if err := os.WriteFile(filepath.Join(mount, k), []byte(v), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	// The mount itself is refused by every Python reader's entry.
	rc, _, errOut := runCmd(t, "", parseTreeCmd, "--config-dir", mount, "--list-only")
	if rc != exitCallerErr || !strings.Contains(errOut, confdmount.MarkerKey) {
		t.Fatalf("parse-tree of an encoded mount: rc=%d stderr=%s", rc, errOut)
	}
	rc, out, errOut := runCmd(t, "", confdDecodeCmd, "--from", mount, "--into", into)
	if rc != exitOK {
		t.Fatalf("rc=%d stderr=%s", rc, errOut)
	}
	var got confdDecodeOut
	if err := json.Unmarshal([]byte(out), &got); err != nil || !got.Encoded ||
		strings.Join(got.Files, ",") != "_defaults.yaml,fin/_defaults.yaml,fin/t-fin.yaml" {
		t.Fatalf("out=%s", out)
	}
	// The decoded tree is an ordinary conf.d.
	if rc, _, errOut := runCmd(t, "", parseTreeCmd, "--config-dir", into, "--list-only"); rc != exitOK {
		t.Fatalf("parse-tree of the decoded tree: rc=%d stderr=%s", rc, errOut)
	}
	// A key that breaks the encoding: exit 1, nothing written.
	if err := os.WriteFile(filepath.Join(mount, "a...b.yaml"), []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}
	if rc, _, _ := runCmd(t, "", confdDecodeCmd, "--from", mount, "--list"); rc != exitFindings {
		t.Fatalf("undecodable key: rc=%d, want %d", rc, exitFindings)
	}
	if rc, _, _ := runCmd(t, "", confdDecodeCmd, "--from", mount); rc != exitCallerErr {
		t.Fatalf("neither --into nor --list: rc=%d", rc)
	}
}
