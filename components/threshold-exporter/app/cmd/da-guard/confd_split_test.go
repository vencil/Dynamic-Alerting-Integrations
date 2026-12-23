package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	"sigs.k8s.io/yaml"

	"github.com/vencil/threshold-exporter/pkg/confdmount"
)

// wantShardAnnotations is spelled out, not built from the constants, so a
// change to them shows here (ADR-207, GitOps tools).
var wantShardAnnotations = map[string]string{
	"argocd.argoproj.io/sync-options":    "ServerSideApply=true,Prune=false",
	"argocd.argoproj.io/compare-options": "IgnoreExtraneous",
	"argocd.argoproj.io/sync-wave":       "-1",
	"kustomize.toolkit.fluxcd.io/prune":  "disabled",
}

// splitRun runs confd-split on root into a fresh out-dir and returns the rc,
// the decoded summary (exit 0 only), stderr and the out-dir.
func splitRun(t *testing.T, root string, extra ...string) (int, confdSplitOut, string, string) {
	t.Helper()
	out := filepath.Join(t.TempDir(), "split")
	args := append([]string{confdSplitCmd, "--config-dir", root, "--out-dir", out}, extra...)
	rc, stdout, errOut := runCmd(t, "", args...)
	var got confdSplitOut
	if rc == exitOK {
		if err := json.Unmarshal([]byte(stdout), &got); err != nil {
			t.Fatalf("stdout %q: %v", stdout, err)
		}
	} else if stdout != "" {
		t.Fatalf("rc=%d with stdout %q", rc, stdout)
	}
	return rc, got, errOut, out
}

// splitDocs reads back the manifest the run wrote.
func splitDocs(t *testing.T, outDir string) []splitConfigMap {
	t.Helper()
	b, err := os.ReadFile(filepath.Join(outDir, splitManifestFile))
	if err != nil {
		t.Fatal(err)
	}
	var docs []splitConfigMap
	for _, part := range strings.Split(string(b), "---\n") {
		var cm splitConfigMap
		if err := yaml.UnmarshalStrict([]byte(part), &cm); err != nil {
			t.Fatalf("manifest document %q: %v", part, err)
		}
		docs = append(docs, cm)
	}
	return docs
}

func tenantFile(id string) string {
	return fmt.Sprintf("tenants:\n  %s:\n    cpu_pct: \"80\"\n", id)
}

// boundaryKeys returns n file names ending with suffix that end a group
// (want true) or do not (want false), in sorted order.
func boundaryKeys(t *testing.T, n int, want bool, prefix string) []string {
	t.Helper()
	var out []string
	for i := 0; len(out) < n && i < 100000; i++ {
		k := fmt.Sprintf("%s%05d.yaml", prefix, i)
		if isShardBoundary(k) == want {
			out = append(out, k)
		}
	}
	if len(out) < n {
		t.Fatalf("found %d of %d keys", len(out), n)
	}
	return out
}

func TestConfdSplit_FlatTreeShipsEveryFileAsIs(t *testing.T) {
	t.Parallel()
	files := map[string]string{"_defaults.yaml": "defaults:\n  cpu_pct: 70\n"}
	for _, id := range []string{"t-a", "t-b", "t-c"} {
		files[id+".yaml"] = tenantFile(id)
	}
	root := writeTree(t, files)
	rc, got, errOut, out := splitRun(t, root)
	if rc != exitOK {
		t.Fatalf("rc=%d stderr=%s", rc, errOut)
	}
	if got.Files != 4 || got.Manifest != filepath.Join(out, splitManifestFile) ||
		got.Values != filepath.Join(out, splitValuesFile) {
		t.Fatalf("summary = %+v", got)
	}
	docs := splitDocs(t, out)
	if len(docs) != len(got.ConfigMaps) {
		t.Fatalf("%d documents, %d names", len(docs), len(got.ConfigMaps))
	}
	shipped := map[string]string{}
	for i, cm := range docs {
		if cm.Metadata.Name != got.ConfigMaps[i] || cm.Metadata.Namespace != defaultSplitNamespace ||
			!cm.Immutable || cm.APIVersion != "v1" || cm.Kind != "ConfigMap" ||
			!reflect.DeepEqual(cm.Metadata.Labels, map[string]string{shardLabel: defaultSplitName}) ||
			!reflect.DeepEqual(cm.Metadata.Annotations, wantShardAnnotations) ||
			len(cm.BinaryData) != 0 {
			t.Fatalf("document %d = %+v", i, cm)
		}
		// The name is the hash of exactly what the document carries.
		values := map[string][]byte{}
		for k, v := range cm.Data {
			values[k] = []byte(v)
			shipped[k] = v
		}
		if want := defaultSplitName + "-" + shardDigest(values); cm.Metadata.Name != want {
			t.Fatalf("name %s, content hashes to %s", cm.Metadata.Name, want)
		}
	}
	// A flat tree carries no path-encoding marker.
	if !reflect.DeepEqual(shipped, files) {
		t.Fatalf("shipped %v, want %v", shipped, files)
	}
	values, err := os.ReadFile(got.Values)
	if err != nil {
		t.Fatal(err)
	}
	if string(values) != valuesFragment(got.ConfigMaps) {
		t.Fatalf("values = %s", values)
	}
	for _, n := range got.ConfigMaps {
		if !strings.Contains(string(values), fmt.Sprintf("    - %q\n", n)) {
			t.Fatalf("values lack %s: %s", n, values)
		}
	}
}

func TestConfdSplit_NamesDependOnContentOnly(t *testing.T) {
	t.Parallel()
	root := writeTree(t, map[string]string{"t-a.yaml": tenantFile("t-a")})
	_, a, _, _ := splitRun(t, root)
	_, b, _, outB := splitRun(t, root, "--namespace", "elsewhere")
	if !reflect.DeepEqual(a.ConfigMaps, b.ConfigMaps) {
		t.Fatalf("namespace changed the names: %v vs %v", a.ConfigMaps, b.ConfigMaps)
	}
	if ns := splitDocs(t, outB)[0].Metadata.Namespace; ns != "elsewhere" {
		t.Fatalf("namespace = %s", ns)
	}
	if err := os.WriteFile(filepath.Join(root, "t-a.yaml"), []byte(tenantFile("t-a")+"# edit\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	_, c, _, _ := splitRun(t, root)
	if reflect.DeepEqual(a.ConfigMaps, c.ConfigMaps) {
		t.Fatalf("an edit kept the name %v", c.ConfigMaps)
	}
}

// splitBytes runs confd-split on a tree of files and returns the summary's
// shard names, the two files it wrote (byte for byte) and the out-dir.
func splitBytes(t *testing.T, files map[string]string) ([]string, []byte, []byte, string) {
	t.Helper()
	rc, got, errOut, out := splitRun(t, writeTree(t, files), "--name", "cfg")
	if rc != exitOK {
		t.Fatalf("rc=%d stderr=%s", rc, errOut)
	}
	manifest, err := os.ReadFile(filepath.Join(out, splitManifestFile))
	if err != nil {
		t.Fatal(err)
	}
	values, err := os.ReadFile(filepath.Join(out, splitValuesFile))
	if err != nil {
		t.Fatal(err)
	}
	return got.ConfigMaps, manifest, values, out
}

// The same tree with CRLF line endings (a Windows clone's checkout under
// core.autocrlf=true) splits to the very bytes its LF copy does: names,
// manifest and values, and what ships is the LF text. A CR not followed by
// LF is content and stays.
func TestConfdSplit_CRLFSplitsAsLF(t *testing.T) {
	t.Parallel()
	// A lone CR is a YAML line break: "# one\r# two" is two comments.
	withCR := tenantFile("t-ops") + "# one\r# two\n"
	lf := map[string]string{
		"_defaults.yaml":     "defaults:\n  cpu_pct: 70\n",
		"fin/_defaults.yaml": "defaults:\n  cpu_pct: 60\n",
		"fin/us/t-fin.yaml":  tenantFile("t-fin"),
		"ops/t-ops.yaml":     withCR,
	}
	crlf := map[string]string{}
	for rel, body := range lf {
		crlf[rel] = strings.ReplaceAll(body, "\n", "\r\n")
	}
	lfNames, lfManifest, lfValues, _ := splitBytes(t, lf)
	crlfNames, crlfManifest, crlfValues, crlfOut := splitBytes(t, crlf)
	if !reflect.DeepEqual(lfNames, crlfNames) || string(lfManifest) != string(crlfManifest) ||
		string(lfValues) != string(crlfValues) {
		t.Fatalf("the CRLF tree splits differently:\nLF   %v\n%s\nCRLF %v\n%s",
			lfNames, lfManifest, crlfNames, crlfManifest)
	}
	// No CR byte is ever written: the lone CR ships escaped ("\\r") in the
	// YAML. The generated CI relies on it to compare a CRLF checkout of the
	// committed split with its CRs dropped (_init_ci_common.py).
	if strings.ContainsRune(string(crlfManifest), '\r') || strings.ContainsRune(string(crlfValues), '\r') {
		t.Fatalf("a CR byte in the split:\n%q\n%q", crlfManifest, crlfValues)
	}
	shipped := map[string]string{}
	for _, cm := range splitDocs(t, crlfOut) {
		for k, v := range cm.Data {
			shipped[k] = v
		}
	}
	for rel, body := range lf {
		k, err := confdmount.EncodeKey(rel)
		if err != nil {
			t.Fatal(err)
		}
		if shipped[k] != body {
			t.Fatalf("%s shipped %q, want %q", rel, shipped[k], body)
		}
	}
}

// lfLineEndings reads a run of CRs that ends a line as one LF and keeps a
// CR that ends no line. It must be idempotent and agree with what git and a
// clone do to a text file: one CRLF->LF pass on commit (clean) and LF->CRLF
// on checkout under core.autocrlf=true (smudge), so the hook's split of the
// working tree, the CI's split of a checkout and the service's split of the
// git objects agree.
func TestLfLineEndings(t *testing.T) {
	t.Parallel()
	cases := map[string]string{
		"":                  "",
		"a\n":               "a\n",
		"a\r\n":             "a\n",
		"a\r\r\n":           "a\n",
		"a\r\r\r\n":         "a\n",
		"a\rb\n":            "a\rb\n",
		"a\r\rb":            "a\r\rb",
		"a\r":               "a\r",
		"a\r\r":             "a\r\r",
		"\r\n\r\r\n\r":      "\n\n\r",
		"x\r\ny\r\r\nz\r\n": "x\ny\nz\n",
	}
	for in, want := range cases {
		if got := string(lfLineEndings([]byte(in))); got != want {
			t.Errorf("lfLineEndings(%q) = %q, want %q", in, got, want)
		}
	}
	clean := func(s string) string { return strings.ReplaceAll(s, "\r\n", "\n") }
	smudge := func(s string) string { return strings.ReplaceAll(s, "\n", "\r\n") }
	n := func(s string) string { return string(lfLineEndings([]byte(s))) }
	inputs := []string{"", "a\r", "a\r\n", "a\r\r\n", "a\r\r\r\n", "a\rb\r\r", "\r\r\n\r\n\n\r",
		"x\ry\r\r\nz\r\r\r\r\n\r"}
	for _, x := range inputs {
		if n(n(x)) != n(x) {
			t.Errorf("not idempotent on %q: N=%q N(N)=%q", x, n(x), n(n(x)))
		}
		if n(clean(x)) != n(x) {
			t.Errorf("N(clean(%q)) = %q, N = %q", x, n(clean(x)), n(x))
		}
		if n(smudge(x)) != n(x) {
			t.Errorf("N(smudge(%q)) = %q, N = %q", x, n(smudge(x)), n(x))
		}
	}
}

// A line ending of more than one CR before LF is refused, nothing written:
// YAML reads each CR as a line break, so normalizing it changes what the
// file says — two distinct tenant IDs (explicit block-scalar keys "a\n\nb"
// and "a\nb") would ship as one, a tree the exporter rejects in full. A
// CRLF file still ships.
func TestConfdSplit_ACRRunBeforeLFIsRefused(t *testing.T) {
	t.Parallel()
	key := func(eol string) string { return "tenants:\n  ? |-\n    a" + eol + "    b\n  : {}\n" }
	for name, files := range map[string]map[string]string{
		"collision": {"t1.yaml": key("\r\r\n"), "t2.yaml": key("\n")},
		"alone":     {"t1.yaml": key("\r\r\r\n")},
	} {
		rc, _, errOut, out := splitRun(t, writeTree(t, files))
		if rc != exitFindings || !strings.Contains(errOut, "more than one CR before its LF") ||
			!strings.Contains(errOut, "  t1.yaml\n") || strings.Contains(errOut, "t2.yaml") {
			t.Fatalf("%s: rc=%d, want %d naming t1.yaml alone:\n%s", name, rc, exitFindings, errOut)
		}
		if _, err := os.Stat(out); !os.IsNotExist(err) {
			t.Fatalf("%s: %s was written (%v)", name, out, err)
		}
	}
	if rc, _, errOut, _ := splitRun(t, writeTree(t, map[string]string{
		"t1.yaml": strings.ReplaceAll(key("\n"), "\n", "\r\n")})); rc != exitOK {
		t.Fatalf("a CRLF file is refused: rc=%d %s", rc, errOut)
	}
}

// The shard limit is on the bytes that ship, after line endings are
// normalized: a CRLF file over the limit only as read ships, and a refusal
// says which size it measured (and the size as read when that differs).
func TestConfdSplit_ShardLimitIsOnNormalizedBytes(t *testing.T) {
	t.Parallel()
	pad := func(lines int) string {
		return tenantFile("t-a") + strings.Repeat("# "+strings.Repeat("x", 97)+"\n", lines)
	}
	// Just under the limit as LF, over it as CRLF.
	fits := pad((shardDataLimitBytes - len(tenantFile("t-a"))) / 100)
	if len(fits) > shardDataLimitBytes || len(strings.ReplaceAll(fits, "\n", "\r\n")) <= shardDataLimitBytes {
		t.Fatalf("fixture %d bytes does not straddle the limit", len(fits))
	}
	if rc, _, errOut, _ := splitRun(t, writeTree(t, map[string]string{
		"t-a.yaml": strings.ReplaceAll(fits, "\n", "\r\n")})); rc != exitOK {
		t.Fatalf("a CRLF file under the limit once normalized is refused: rc=%d %s", rc, errOut)
	}
	over := pad(shardDataLimitBytes/100 + 1)
	lfLine := fmt.Sprintf("t-a.yaml: %d bytes after line endings are normalized\n", len(over))
	rc, _, errOut, _ := splitRun(t, writeTree(t, map[string]string{"t-a.yaml": over}))
	if rc != exitFindings || !strings.Contains(errOut, lfLine) {
		t.Fatalf("LF file over the limit: rc=%d, want a line %q in:\n%s", rc, lfLine, errOut)
	}
	crlf := strings.ReplaceAll(over, "\n", "\r\n")
	crlfLine := fmt.Sprintf("t-a.yaml: %d bytes after line endings are normalized (%d bytes as read)\n",
		len(over), len(crlf))
	rc, _, errOut, _ = splitRun(t, writeTree(t, map[string]string{"t-a.yaml": crlf}))
	if rc != exitFindings || !strings.Contains(errOut, crlfLine) {
		t.Fatalf("CRLF file over the limit: rc=%d, want a line %q in:\n%s", rc, crlfLine, errOut)
	}
}

func TestConfdSplit_NestedTreeEncodesPathsAndHeadsTheMarker(t *testing.T) {
	t.Parallel()
	files := map[string]string{
		"_defaults.yaml":     "defaults:\n  cpu_pct: 70\n",
		"fin/_defaults.yaml": "defaults:\n  cpu_pct: 60\n",
		"fin/us/t-fin.yaml":  tenantFile("t-fin"),
		"ops/t-ops.yaml":     tenantFile("t-ops"),
	}
	rc, got, errOut, out := splitRun(t, writeTree(t, files), "--name", "cfg")
	if rc != exitOK {
		t.Fatalf("rc=%d stderr=%s", rc, errOut)
	}
	docs := splitDocs(t, out)
	shipped := map[string]string{}
	for i, cm := range docs {
		if !strings.HasPrefix(cm.Metadata.Name, "cfg-") || cm.Metadata.Labels[shardLabel] != "cfg" {
			t.Fatalf("document %d metadata = %+v", i, cm.Metadata)
		}
		_, hasMarker := cm.Data[confdmount.MarkerKey]
		if hasMarker != (i == 0) {
			t.Fatalf("marker in document %d: %v", i, hasMarker)
		}
		for k, v := range cm.Data {
			shipped[k] = v
		}
	}
	want := map[string]string{confdmount.MarkerKey: confdmount.MarkerValue}
	for rel, body := range files {
		k, err := confdmount.EncodeKey(rel)
		if err != nil {
			t.Fatal(err)
		}
		want[k] = body
	}
	if !reflect.DeepEqual(shipped, want) {
		t.Fatalf("shipped %v, want %v", shipped, want)
	}
	if got.Files != len(files) {
		t.Fatalf("files = %d", got.Files)
	}
}

func TestIsShardBoundary_PinnedKeys(t *testing.T) {
	t.Parallel()
	// Worked out apart from this code: SHA-256 of the key, first two bytes
	// big-endian, mod 64 (ADR-207). b00000..b00052 hold no boundary.
	for _, k := range []string{"b00053.yaml", "b00063.yaml", "b00080.yaml"} {
		if !isShardBoundary(k) {
			t.Errorf("%s ends a group", k)
		}
	}
	for i := 0; i < 53; i++ {
		if k := fmt.Sprintf("b%05d.yaml", i); isShardBoundary(k) {
			t.Errorf("%s does not end a group", k)
		}
	}
}

func TestPlanShards_CutsAfterBoundaryKeysAndHalvesOversizeGroups(t *testing.T) {
	t.Parallel()
	ends := boundaryKeys(t, 2, true, "b")
	plain := boundaryKeys(t, 4, false, "a")
	sizes := map[string]int{}
	for _, k := range append(append([]string{}, ends...), plain...) {
		sizes[k] = 10
	}
	// a* sort before b*: the four plain keys and the first boundary key are
	// one group, the second boundary key the next.
	want := [][]string{append(append([]string{}, plain...), ends[0]), {ends[1]}}
	if got := planShards(sizes, ""); !reflect.DeepEqual(got, want) {
		t.Fatalf("plan = %v, want %v", got, want)
	}
	// The marker heads the first shard, and only it.
	withMarker := map[string]int{"~marker": 7}
	for k, v := range sizes {
		withMarker[k] = v
	}
	got := planShards(withMarker, "~marker")
	if got[0][0] != "~marker" || len(got) != 2 || len(got[0]) != 6 {
		t.Fatalf("plan with marker = %v", got)
	}
	// Four plain keys of 200 KiB: 800 KiB is over the limit, so the group
	// is halved; each half (400 KiB) fits.
	big := map[string]int{}
	for _, k := range plain {
		big[k] = 200 << 10
	}
	want = [][]string{plain[:2], plain[2:]}
	if got := planShards(big, ""); !reflect.DeepEqual(got, want) {
		t.Fatalf("halved plan = %v, want %v", got, want)
	}
	// A key that fills a shard alone stays alone.
	big[plain[0]] = shardDataLimitBytes
	want = [][]string{plain[:1], plain[1:2], plain[2:]}
	if got := planShards(big, ""); !reflect.DeepEqual(got, want) {
		t.Fatalf("plan = %v, want %v", got, want)
	}
	// An odd group halves with the smaller half first: 3 keys → 1 + 2.
	odd := map[string]int{}
	for _, k := range plain[:3] {
		odd[k] = 300 << 10
	}
	want = [][]string{plain[:1], plain[1:2], plain[2:3]}
	if got := planShards(odd, ""); !reflect.DeepEqual(got, want) {
		t.Fatalf("odd plan = %v, want %v", got, want)
	}
	for _, k := range plain[:3] {
		odd[k] = 200 << 10
	}
	want = [][]string{plain[:1], plain[1:3]}
	if got := planShards(odd, ""); !reflect.DeepEqual(got, want) {
		t.Fatalf("odd plan = %v, want %v", got, want)
	}
	if got := planShards(map[string]int{}, ""); len(got) != 0 {
		t.Fatalf("empty plan = %v", got)
	}
}

func TestConfdSplit_ShardsStayUnderTheLimit(t *testing.T) {
	t.Parallel()
	pad := "# " + strings.Repeat("x", 150<<10) + "\n"
	files := map[string]string{}
	for i := 0; i < 8; i++ {
		id := fmt.Sprintf("t-%d", i)
		files[id+".yaml"] = tenantFile(id) + pad
	}
	rc, got, errOut, out := splitRun(t, writeTree(t, files))
	if rc != exitOK {
		t.Fatalf("rc=%d stderr=%s", rc, errOut)
	}
	if len(got.ConfigMaps) < 3 {
		t.Fatalf("1.2 MiB in %d shards", len(got.ConfigMaps))
	}
	n := 0
	for _, cm := range splitDocs(t, out) {
		total := 0
		for _, v := range cm.Data {
			total += len(v)
		}
		n += len(cm.Data)
		if total > shardDataLimitBytes {
			t.Fatalf("%s carries %d bytes", cm.Metadata.Name, total)
		}
	}
	if n != len(files) {
		t.Fatalf("shipped %d of %d files", n, len(files))
	}
}

func TestShardManifest_NonUTF8GoesToBinaryData(t *testing.T) {
	t.Parallel()
	values := map[string][]byte{"a.yaml": []byte("ok\n"), "b.bin": {0xff, 0xfe}}
	doc, err := shardManifest("p-0123456789", "ns", "p", []string{"a.yaml", "b.bin"}, values)
	if err != nil {
		t.Fatal(err)
	}
	var cm splitConfigMap
	if err := yaml.UnmarshalStrict(doc, &cm); err != nil {
		t.Fatal(err)
	}
	if cm.Data["a.yaml"] != "ok\n" || string(cm.BinaryData["b.bin"]) != "\xff\xfe" || len(cm.Data) != 1 {
		t.Fatalf("shard = %+v", cm)
	}
}

func TestShardDigest_LengthPrefixesKeepSplitsApart(t *testing.T) {
	t.Parallel()
	a := shardDigest(map[string][]byte{"ab": []byte("c")})
	b := shardDigest(map[string][]byte{"a": []byte("bc")})
	if a == b || len(a) != shardHashHex {
		t.Fatalf("%s vs %s", a, b)
	}
	if a != shardDigest(map[string][]byte{"ab": []byte("c")}) {
		t.Fatal("not stable")
	}
}

func TestConfdSplit_Refusals(t *testing.T) {
	t.Parallel()
	big := tenantFile("t-big") + "# " + strings.Repeat("x", shardDataLimitBytes) + "\n"
	cases := []struct {
		name  string
		files map[string]string
		args  []string
		rc    int
		why   string
	}{
		{"duplicate tenant", map[string]string{"a.yaml": tenantFile("t-x"), "b.yaml": tenantFile("t-x")},
			nil, exitFindings, "exporter would reject"},
		{"file over the shard limit", map[string]string{"t-big.yaml": big}, nil, exitFindings, "t-big.yaml"},
		{"no config file", map[string]string{"README.md": "hi\n"}, nil, exitFindings, "holds no config file"},
		{"name not a key", map[string]string{"t a.yaml": tenantFile("t-a")}, nil, exitFindings, "cannot be a ConfigMap key"},
		{"nested key set refused", map[string]string{"a./t.yaml": tenantFile("t-a")}, nil, exitFindings, "cannot be a ConfigMap key"},
		{"does not parse", map[string]string{"t.yaml": "tenants: [\n"}, nil, exitCallerErr, "t.yaml"},
		// `_`-prefixed files are hashed, not parsed, by the walk: the build
		// drops them all the same, and every tenant loses those defaults.
		{"defaults do not parse", map[string]string{"_defaults.yaml": "defaults:\n  x: [1\n",
			"t-a.yaml": tenantFile("t-a")}, nil, exitCallerErr, "_defaults.yaml"},
		{"nested defaults do not parse", map[string]string{"sub/_defaults.yaml": "defaults:\n  x: [1\n",
			"sub/t-a.yaml": tenantFile("t-a")}, nil, exitCallerErr, "sub/_defaults.yaml"},
		{"bad prefix", map[string]string{"t.yaml": tenantFile("t-a")}, []string{"--name", "Bad_Name"}, exitCallerErr, "DNS-1123"},
		{"long prefix", map[string]string{"t.yaml": tenantFile("t-a")}, []string{"--name", strings.Repeat("a", 64)}, exitCallerErr, "label"},
		{"bad namespace", map[string]string{"t.yaml": tenantFile("t-a")}, []string{"--namespace", "a.b"}, exitCallerErr, "--namespace"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			rc, _, errOut, out := splitRun(t, writeTree(t, c.files), c.args...)
			if rc != c.rc || !strings.Contains(errOut, c.why) {
				t.Fatalf("rc=%d (want %d) stderr=%s", rc, c.rc, errOut)
			}
			// Nothing written: not even the out-dir.
			if _, err := os.Stat(out); !os.IsNotExist(err) {
				t.Fatalf("out-dir exists after a refusal: %v", err)
			}
		})
	}
}

// Entries named like a config file that are no file (the walk's NotFiles):
// a directory, a dangling link. Shipped without them, a green run would
// deploy a tree missing those tenants; they are refused, each named.
func TestConfdSplit_ConfigNamedEntriesThatAreNoFileAreRefused(t *testing.T) {
	t.Parallel()
	root := writeTree(t, map[string]string{"t-a.yaml": tenantFile("t-a")})
	if err := os.Mkdir(filepath.Join(root, "t-dir.yaml"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(filepath.Join(root, "missing"), filepath.Join(root, "t-link.yaml")); err != nil {
		t.Skipf("cannot create a symlink here: %v", err)
	}
	rc, _, errOut, out := splitRun(t, root)
	if rc != exitCallerErr || !strings.Contains(errOut, "t-dir.yaml:") || !strings.Contains(errOut, "t-link.yaml:") {
		t.Fatalf("rc=%d (want %d) stderr=%s", rc, exitCallerErr, errOut)
	}
	if _, err := os.Stat(out); !os.IsNotExist(err) {
		t.Fatalf("out-dir exists after a refusal: %v", err)
	}
}

// A tree with only _defaults.yaml is not the empty tree the "no config
// file" refusal is for: it ships (platform defaults before any tenant).
func TestConfdSplit_ADefaultsOnlyTreeShips(t *testing.T) {
	t.Parallel()
	rc, got, errOut, _ := splitRun(t, writeTree(t, map[string]string{"_defaults.yaml": "defaults:\n  x: 1\n"}))
	if rc != exitOK || got.Files != 1 || len(got.ConfigMaps) != 1 {
		t.Fatalf("rc=%d got=%+v stderr=%s", rc, got, errOut)
	}
}

// A link to the tree is the tree: an out-dir that does not exist yet,
// reached through either side's link, is still refused.
func TestConfdSplit_OutDirThroughALinkIsStillInside(t *testing.T) {
	t.Parallel()
	root := writeTree(t, map[string]string{"t-a.yaml": tenantFile("t-a")})
	link := filepath.Join(t.TempDir(), "link")
	if err := os.Symlink(root, link); err != nil {
		t.Skip("no symlinks:", err)
	}
	for _, c := range [][2]string{{link, filepath.Join(link, "out")}, {link, filepath.Join(root, "out")},
		{root, filepath.Join(link, "out", "deeper")}} {
		rc, _, errOut := runCmd(t, "", confdSplitCmd, "--config-dir", c[0], "--out-dir", c[1])
		if rc != exitCallerErr || !strings.Contains(errOut, "inside --config-dir") {
			t.Fatalf("config-dir %s out-dir %s: rc=%d %s", c[0], c[1], rc, errOut)
		}
	}
	if _, err := os.Stat(filepath.Join(root, "out")); !os.IsNotExist(err) {
		t.Fatalf("written into the tree: %v", err)
	}
}

// Both targets are judged before either is written.
func TestConfdSplit_ATargetThatIsNoFileWritesNeither(t *testing.T) {
	t.Parallel()
	root := writeTree(t, map[string]string{"t-a.yaml": tenantFile("t-a")})
	for _, blocked := range []string{splitValuesFile, splitManifestFile} {
		out := t.TempDir()
		if err := os.Mkdir(filepath.Join(out, blocked), 0o755); err != nil {
			t.Fatal(err)
		}
		rc, _, errOut := runCmd(t, "", confdSplitCmd, "--config-dir", root, "--out-dir", out)
		if rc != exitCallerErr || !strings.Contains(errOut, "not a regular file") {
			t.Fatalf("%s blocked: rc=%d %s", blocked, rc, errOut)
		}
		entries, err := os.ReadDir(out)
		if err != nil || len(entries) != 1 {
			t.Fatalf("%s blocked: out-dir holds %v (%v)", blocked, entries, err)
		}
	}
}

func TestConfdSplit_CallerErrors(t *testing.T) {
	t.Parallel()
	root := writeTree(t, map[string]string{"t-a.yaml": tenantFile("t-a")})
	for _, out := range []string{root, filepath.Join(root, "out"), filepath.Join(root, "team", "out")} {
		rc, _, errOut := runCmd(t, "", confdSplitCmd, "--config-dir", root, "--out-dir", out)
		if rc != exitCallerErr || !strings.Contains(errOut, "inside --config-dir") {
			t.Fatalf("out-dir %s: rc=%d %s", out, rc, errOut)
		}
	}
	if _, err := os.Stat(filepath.Join(root, splitManifestFile)); !os.IsNotExist(err) {
		t.Fatalf("written into the tree: %v", err)
	}
	// Below a hidden directory, or beside the tree, the walk does not reach it.
	for _, out := range []string{filepath.Join(root, ".split"), filepath.Join(root, "team", ".x", "y"), root + "-out"} {
		if rc, _, errOut := runCmd(t, "", confdSplitCmd, "--config-dir", root, "--out-dir", out); rc != exitOK {
			t.Fatalf("out-dir %s: rc=%d %s", out, rc, errOut)
		}
	}
	if rc, _, errOut := runCmd(t, "", confdSplitCmd, "--config-dir", t.TempDir()); rc != exitCallerErr ||
		!strings.Contains(errOut, "required") {
		t.Fatalf("missing --out-dir: rc=%d %s", rc, errOut)
	}
	missing := filepath.Join(t.TempDir(), "nope")
	if rc, _, errOut := runCmd(t, "", confdSplitCmd, "--config-dir", missing, "--out-dir", t.TempDir()); rc != exitCallerErr ||
		!strings.Contains(errOut, "not a directory") {
		t.Fatalf("missing tree: rc=%d %s", rc, errOut)
	}
}

// writeRenderConfig writes body as da-render.yaml in a fresh directory
// holding conf.d (one tenant) beside it, and returns that directory.
func writeRenderConfig(t *testing.T, body string) string {
	t.Helper()
	dir := writeTree(t, map[string]string{"conf.d/t-a.yaml": tenantFile("t-a")})
	if err := os.WriteFile(filepath.Join(dir, "da-render.yaml"), []byte(body), 0o600); err != nil {
		t.Fatal(err)
	}
	return dir
}

const goodRenderConfig = "# what the split writes\nnamespace: zz-render-ns\nname: zz-shards\n"

// --render-config takes the namespace and the name from one file and
// writes, into kustomize/base/rendered beside it, what the flags would have.
func TestConfdSplit_RenderConfigSetsAllThree(t *testing.T) {
	t.Parallel()
	dir := writeRenderConfig(t, goodRenderConfig)
	rc, stdout, errOut := runCmd(t, "", confdSplitCmd, "--config-dir", filepath.Join(dir, "conf.d"),
		"--render-config", filepath.Join(dir, "da-render.yaml"))
	if rc != exitOK {
		t.Fatalf("rc=%d stderr=%s", rc, errOut)
	}
	var got confdSplitOut
	if err := json.Unmarshal([]byte(stdout), &got); err != nil {
		t.Fatal(err)
	}
	out := filepath.Join(dir, "kustomize", "base", "rendered")
	if got.Manifest != filepath.Join(out, splitManifestFile) {
		t.Fatalf("manifest at %s, want under %s", got.Manifest, out)
	}
	for _, cm := range splitDocs(t, out) {
		if cm.Metadata.Namespace != "zz-render-ns" || !strings.HasPrefix(cm.Metadata.Name, "zz-shards-") ||
			cm.Metadata.Labels[shardLabel] != "zz-shards" {
			t.Fatalf("shard = %+v", cm.Metadata)
		}
	}
	// The same bytes the flags give.
	rc2, _, errOut2, flagOut := splitRun(t, filepath.Join(dir, "conf.d"), "--namespace", "zz-render-ns", "--name", "zz-shards")
	if rc2 != exitOK {
		t.Fatalf("flags: rc=%d %s", rc2, errOut2)
	}
	for _, f := range []string{splitManifestFile, splitValuesFile} {
		a, errA := os.ReadFile(filepath.Join(out, f))
		b, errB := os.ReadFile(filepath.Join(flagOut, f))
		if errA != nil || errB != nil || string(a) != string(b) {
			t.Fatalf("%s differs from the flags' (%v %v)", f, errA, errB)
		}
	}
}

// Given with any flag it replaces, neither is chosen: the run is refused.
func TestConfdSplit_RenderConfigRefusesTheFlagsItReplaces(t *testing.T) {
	t.Parallel()
	dir := writeRenderConfig(t, goodRenderConfig)
	for _, extra := range [][]string{{"--out-dir", t.TempDir()}, {"--namespace", "monitoring"}, {"--name", "threshold-config"}} {
		args := append([]string{confdSplitCmd, "--config-dir", filepath.Join(dir, "conf.d"),
			"--render-config", filepath.Join(dir, "da-render.yaml")}, extra...)
		rc, stdout, errOut := runCmd(t, "", args...)
		if rc != exitCallerErr || stdout != "" || !strings.Contains(errOut, "do not also pass "+extra[0]) {
			t.Fatalf("%v: rc=%d stdout=%q stderr=%s", extra, rc, stdout, errOut)
		}
	}
	if _, err := os.Stat(filepath.Join(dir, "kustomize")); !os.IsNotExist(err) {
		t.Fatalf("written after a refusal: %v", err)
	}
}

// Every way the file can be wrong is a caller error naming the file and,
// where one is at fault, the key; nothing is written.
func TestConfdSplit_RenderConfigRefusals(t *testing.T) {
	t.Parallel()
	cases := []struct{ name, body, why string }{
		{"unknown key", goodRenderConfig + "labels: x\n", `unknown key "labels"`},
		// out_dir is not a setting: refused as unknown, saying where the split goes.
		{"out_dir is no key", goodRenderConfig + "out_dir: deploy/rendered\n",
			`unknown key "out_dir": the split always goes to kustomize/base/rendered`},
		{"out_dir even at the convention", "out_dir: kustomize/base/rendered\n" + goodRenderConfig, `unknown key "out_dir"`},
		{"missing key", "namespace: zz-render-ns\n", "missing key(s) name"},
		{"missing keys", "# nothing\n{}\n", "missing key(s) namespace, name"},
		{"duplicate key", goodRenderConfig + "namespace: other\n", "namespace"},
		{"not a string", "namespace: 123\nname: zz-shards\n", "namespace must be a string"},
		{"null", "namespace:\nname: zz-shards\n", "namespace must be a string"},
		{"bad namespace", "namespace: a.b\nname: zz-shards\n", `namespace "a.b"`},
		{"bad name", "namespace: zz-render-ns\nname: Bad_Name\n", `name "Bad_Name" is not a DNS-1123`},
		{"not a mapping", "- namespace\n", "is not a mapping"},
		{"empty file", "", "is empty"},
		{"only empty documents", "---\n---\n", "is empty"},
		{"content after leading empty documents", "---\n" + goodRenderConfig + "---\nx: 1\n", "more than one YAML document"},
		{"two documents", goodRenderConfig + "---\n" + goodRenderConfig, "more than one YAML document"},
		// Only a document holding nothing is let through; an explicit null is content.
		{"a null document after", goodRenderConfig + "---\nnull\n", "more than one YAML document"},
		{"a document after an empty one", goodRenderConfig + "---\n---\nx: 1\n", "more than one YAML document"},
		{"does not parse", "namespace: [\n", "does not parse"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			dir := writeRenderConfig(t, c.body)
			cfg := filepath.Join(dir, "da-render.yaml")
			rc, stdout, errOut := runCmd(t, "", confdSplitCmd, "--config-dir", filepath.Join(dir, "conf.d"), "--render-config", cfg)
			if rc != exitCallerErr || stdout != "" || !strings.Contains(errOut, cfg) || !strings.Contains(errOut, c.why) {
				t.Fatalf("rc=%d (want %d) stdout=%q stderr=%s", rc, exitCallerErr, stdout, errOut)
			}
			// --print reads the same file the same way.
			if rc, _, errOut := runCmd(t, "", confdSplitCmd, "--render-config", cfg, "--print", "namespace"); rc != exitCallerErr ||
				!strings.Contains(errOut, c.why) {
				t.Fatalf("--print: rc=%d stderr=%s", rc, errOut)
			}
			entries, err := os.ReadDir(dir)
			if err != nil || len(entries) != 2 {
				t.Fatalf("directory holds %v after a refusal (%v)", entries, err)
			}
		})
	}
	missing := filepath.Join(t.TempDir(), "nope.yaml")
	if rc, _, errOut := runCmd(t, "", confdSplitCmd, "--config-dir", t.TempDir(), "--render-config", missing); rc != exitCallerErr ||
		!strings.Contains(errOut, "nope.yaml") {
		t.Fatalf("missing file: rc=%d %s", rc, errOut)
	}
}

// A bare `---` (some tools start or end every file with one) is an empty
// document, not a second one: the file reads as without it, at either end.
func TestConfdSplit_RenderConfigTrailingSeparator(t *testing.T) {
	t.Parallel()
	for _, body := range []string{
		goodRenderConfig + "---\n", goodRenderConfig + "---\n# end\n", goodRenderConfig + "---\n---\n",
		goodRenderConfig + "...\n", "---\n" + goodRenderConfig, "---\n---\n" + goodRenderConfig,
		"---\n" + goodRenderConfig + "---\n",
	} {
		dir := writeRenderConfig(t, body)
		cfg := filepath.Join(dir, "da-render.yaml")
		rc, stdout, errOut := runCmd(t, "", confdSplitCmd, "--render-config", cfg, "--print", "namespace")
		if rc != 0 || strings.TrimSpace(stdout) != "zz-render-ns" {
			t.Fatalf("body %q: rc=%d stdout=%q stderr=%s", body, rc, stdout, errOut)
		}
	}
}

// --print prints one value and writes nothing; out_dir is the fixed out-dir
// beside the file, as a path from the working directory.
func TestConfdSplit_PrintReadsOneKey(t *testing.T) {
	t.Parallel()
	dir := writeRenderConfig(t, goodRenderConfig)
	cfg := filepath.Join(dir, "da-render.yaml")
	for key, want := range map[string]string{
		"namespace": "zz-render-ns",
		"name":      "zz-shards",
		"out_dir":   filepath.Join(dir, "kustomize", "base", "rendered"),
	} {
		rc, stdout, errOut := runCmd(t, "", confdSplitCmd, "--render-config", cfg, "--print", key)
		if rc != exitOK || stdout != want+"\n" || errOut != "" {
			t.Fatalf("--print %s: rc=%d stdout=%q stderr=%s", key, rc, stdout, errOut)
		}
	}
	if _, err := os.Stat(filepath.Join(dir, "kustomize")); !os.IsNotExist(err) {
		t.Fatalf("--print wrote: %v", err)
	}
	for _, c := range []struct {
		args []string
		why  string
	}{
		{[]string{"--print", "namespace"}, "--print needs --render-config"},
		{[]string{"--print", "namespace", "--namespace", "x"}, "--print needs --render-config"},
		{[]string{"--render-config", cfg, "--print", "labels"}, `--print "labels"`},
		{[]string{"--render-config", cfg, "--print", "namespace", "--config-dir", dir}, "--config-dir has no use"},
		{[]string{"--render-config", cfg, "--print", "namespace", "--out-dir", dir}, "--out-dir has no use"},
	} {
		rc, stdout, errOut := runCmd(t, "", append([]string{confdSplitCmd}, c.args...)...)
		if rc != exitCallerErr || stdout != "" || !strings.Contains(errOut, c.why) {
			t.Fatalf("%v: rc=%d stdout=%q stderr=%s", c.args, rc, stdout, errOut)
		}
	}
}

// The out-dir is the convention joined to the file's directory with nothing
// else added, so a relative --render-config under an offset (a pipeline at
// the repository root reading alerting/da-render.yaml) prints a repository
// path under that offset.
func TestConfdSplit_PrintOutDirIsRelativeToTheFilesDirectory(t *testing.T) {
	t.Parallel()
	root := t.TempDir()
	if err := os.MkdirAll(filepath.Join(root, "alerting"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(root, "alerting", "da-render.yaml"), []byte(goodRenderConfig), 0o600); err != nil {
		t.Fatal(err)
	}
	// A relative path, as a pipeline at the repository root passes it (the
	// dispatcher runs in-process: the path is made relative to the test's
	// working directory instead of changing it).
	wd, err := os.Getwd()
	if err != nil {
		t.Fatal(err)
	}
	rel, err := filepath.Rel(wd, filepath.Join(root, "alerting"))
	if err != nil {
		t.Fatal(err)
	}
	rc, stdout, errOut := runCmd(t, "", confdSplitCmd, "--render-config", filepath.Join(rel, "da-render.yaml"),
		"--print", "out_dir")
	if rc != exitOK || stdout != filepath.Join(rel, "kustomize", "base", "rendered")+"\n" {
		t.Fatalf("rc=%d stdout=%q stderr=%s", rc, stdout, errOut)
	}
	got, err := readRenderConfig(filepath.Join(root, "alerting", "da-render.yaml"))
	if err != nil || got.OutDir != filepath.Join(root, "alerting", renderOutDirRel) {
		t.Fatalf("OutDir %s (%v)", got.OutDir, err)
	}
}

// An out-dir inside --config-dir is refused naming where it came from: the
// render config, not a --out-dir flag the caller never passed.
func TestConfdSplit_RenderConfigOutDirInsideConfigDirNamesTheFile(t *testing.T) {
	t.Parallel()
	dir := writeRenderConfig(t, goodRenderConfig)
	cfg := filepath.Join(dir, "da-render.yaml")
	// --config-dir the file's own directory: the fixed out-dir is inside it.
	rc, stdout, errOut := runCmd(t, "", confdSplitCmd, "--config-dir", dir, "--render-config", cfg)
	want := fmt.Sprintf("--render-config %s's out-dir", cfg)
	if rc != exitCallerErr || stdout != "" || !strings.Contains(errOut, want) ||
		!strings.Contains(errOut, "inside --config-dir") || strings.Contains(errOut, "--out-dir") {
		t.Fatalf("rc=%d stdout=%q stderr=%s (want it to name %s)", rc, stdout, errOut, want)
	}
	if _, err := os.Stat(filepath.Join(dir, "kustomize")); !os.IsNotExist(err) {
		t.Fatalf("written into the tree: %v", err)
	}
}

// A write that fails takes back the directories the run created for it:
// the manifest not written, the run leaves nothing — no empty out-dir, no
// empty parent it made. A directory that was there before stays, and once
// the manifest is written a failed values write keeps it (named on
// stderr). Not parallel: it sets writeSplitFile.
func TestConfdSplit_AFailedWriteLeavesNoDirectoryItMade(t *testing.T) {
	root := writeTree(t, map[string]string{"t-a.yaml": tenantFile("t-a")})
	failing := func(name string) {
		writeSplitFile = func(p string, b []byte) error {
			if filepath.Base(p) == name {
				return errors.New("injected write failure")
			}
			return writeFileAtomic(p, b)
		}
		t.Cleanup(func() { writeSplitFile = writeFileAtomic })
	}

	failing(splitManifestFile)
	base := t.TempDir()
	out := filepath.Join(base, "made", "split")
	rc, _, errOut := runCmd(t, "", confdSplitCmd, "--config-dir", root, "--out-dir", out)
	if rc != exitCallerErr || !strings.Contains(errOut, "injected write failure") {
		t.Fatalf("manifest write failed: rc=%d %s", rc, errOut)
	}
	if entries, err := os.ReadDir(base); err != nil || len(entries) != 0 {
		t.Fatalf("manifest write failed: %s holds %v (%v), want nothing the run made", base, entries, err)
	}
	existing := t.TempDir()
	if rc, _, errOut := runCmd(t, "", confdSplitCmd, "--config-dir", root, "--out-dir", existing); rc != exitCallerErr {
		t.Fatalf("manifest write failed into an existing out-dir: rc=%d %s", rc, errOut)
	}
	if _, err := os.Stat(existing); err != nil {
		t.Fatalf("an out-dir that was there before is removed: %v", err)
	}

	failing(splitValuesFile)
	out = filepath.Join(t.TempDir(), "made", "split")
	rc, _, errOut = runCmd(t, "", confdSplitCmd, "--config-dir", root, "--out-dir", out)
	if rc != exitCallerErr || !strings.Contains(errOut, "already written: "+filepath.Join(out, splitManifestFile)) {
		t.Fatalf("values write failed: rc=%d %s", rc, errOut)
	}
	if _, err := os.Stat(filepath.Join(out, splitManifestFile)); err != nil {
		t.Fatalf("values write failed: the manifest it names as written is gone: %v", err)
	}
}
