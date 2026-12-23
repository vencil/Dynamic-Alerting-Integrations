package main

// confd-split (ADR-207): the conf.d tree as immutable, content-named
// ConfigMaps of at most shardDataLimitBytes each, written to
// <out-dir>/configmaps.yaml, and the helm values fragment listing them
// (`thresholdConfig.configMaps`) to <out-dir>/values.yaml.
//
// ⛔ ONE PRODUCER. The tree is read with the exporter's own walk
// (config.ScanDirTree), so the files that ship are the files the exporter
// reads and a duplicate tenant is refused by the exporter's own verdict
// (TreeScan.Conflict); keys are pkg/confdmount's, the code the exporter
// decodes its mount with; object names, label values and keys are checked
// with k8s.io/apimachinery's own rules; and the manifest is serialized with
// sigs.k8s.io/yaml, the library kubectl writes `-o yaml` with. Nothing here
// shells out, and nothing re-reads a file: every shard is built from the
// bytes the walk read with their line endings normalized (lfLineEndings),
// so a name always describes the content it ships.
//
// Why normalized: the same commit is split in three places that can see
// different line endings — a customer's CI splits its checkout, the
// pre-commit hook splits the working tree, and the generator service splits
// the git objects — and a checkout's line endings are its clone's own
// choice (a Windows clone with core.autocrlf=true writes CRLF). With CRLF
// read as LF, the split is the same whatever line endings a copy has, and
// no git attribute has to pin them.

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"flag"
	"fmt"
	"io"
	"io/fs"
	"log"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"time"
	"unicode/utf8"

	yamlv3 "gopkg.in/yaml.v3"
	"k8s.io/apimachinery/pkg/util/validation"
	"sigs.k8s.io/yaml"

	"github.com/vencil/threshold-exporter/internal/atomicfile"
	"github.com/vencil/threshold-exporter/pkg/confdmount"
	"github.com/vencil/threshold-exporter/pkg/confdname"
	"github.com/vencil/threshold-exporter/pkg/config"
)

const confdSplitCmd = "confd-split"

const (
	// configMapDataLimitBytes is the API server's limit on one ConfigMap's
	// values (apimachinery `ValidateConfigMap`, 1 MiB).
	configMapDataLimitBytes = 1 << 20
	// shardDataLimitBytes is the most one shard's values may total: half the
	// API server's limit (ADR-207, first decision item), so a shard never
	// sits at its edge. A file over it is refused: no split makes it fit.
	shardDataLimitBytes = configMapDataLimitBytes / 2
	// shardBoundaryEvery: a key whose SHA-256, first 16 bits big-endian, is
	// a multiple of this ends a group (ADR-207, second decision item).
	// Where a group ends depends on the keys alone; size only decides
	// whether a group is halved.
	shardBoundaryEvery = 64
	// shardHashHex is how many hex digits of the content hash name a shard.
	shardHashHex = 10
	// shardLabel carries the --name prefix on every shard: what the deploy
	// step selects one deployment's shards by (ADR-207, seventh item).
	shardLabel = "dynamic-alerting.io/config-shard"
	// GitOps annotations on every shard (ADR-207, GitOps tools):
	//   - ServerSideApply=true: a client-side apply stores the whole object
	//     in an annotation capped at 256 KiB, a quarter of the data limit.
	//   - Prune=false: an old shard that leaves git stays until the garbage
	//     collector removes it with its last ReplicaSet (seventh item);
	//     IgnoreExtraneous keeps it from holding the app out of sync.
	//   - sync-wave -1: shards sync, and are healthy, before the wave the
	//     Deployment is in.
	//   - Flux prune disabled: the same as Prune=false, for Flux.
	argoCDSyncOptionsKey    = "argocd.argoproj.io/sync-options"
	argoCDSyncOptionsValue  = "ServerSideApply=true,Prune=false"
	argoCDCompareOptionsKey = "argocd.argoproj.io/compare-options"
	argoCDCompareOptionsVal = "IgnoreExtraneous"
	argoCDSyncWaveKey       = "argocd.argoproj.io/sync-wave"
	argoCDSyncWaveValue     = "-1"
	fluxPruneKey            = "kustomize.toolkit.fluxcd.io/prune"
	fluxPruneValue          = "disabled"

	splitManifestFile = "configmaps.yaml"
	splitValuesFile   = "values.yaml"

	defaultSplitName      = "threshold-config"
	defaultSplitNamespace = "monitoring"
)

// splitObjectMeta is the part of a ConfigMap's metadata a shard sets.
type splitObjectMeta struct {
	Name        string            `json:"name"`
	Namespace   string            `json:"namespace"`
	Labels      map[string]string `json:"labels"`
	Annotations map[string]string `json:"annotations"`
}

// splitConfigMap is one shard, in the shape `kubectl create configmap`
// gives (minus its `creationTimestamp: null`), plus `immutable: true`.
// A value that is not UTF-8 goes to binaryData, as kubectl puts it.
type splitConfigMap struct {
	APIVersion string            `json:"apiVersion"`
	Kind       string            `json:"kind"`
	Metadata   splitObjectMeta   `json:"metadata"`
	Immutable  bool              `json:"immutable"`
	Data       map[string]string `json:"data,omitempty"`
	BinaryData map[string][]byte `json:"binaryData,omitempty"`
}

// confdSplitOut is what confd-split prints on stdout when it wrote both files.
type confdSplitOut struct {
	ConfigMaps []string `json:"configmaps"`      // shard names, in order
	Files      int      `json:"files"`           // config files shipped
	Manifest   string   `json:"manifest"`        // path written
	Values     string   `json:"values"`          // path written
	Rules      string   `json:"rules,omitempty"` // path written (--custom-alert-rules)
}

// isShardBoundary reports whether a group of keys ends after key.
func isShardBoundary(key string) bool {
	sum := sha256.Sum256([]byte(key))
	return binary.BigEndian.Uint16(sum[:2])%shardBoundaryEvery == 0
}

// crRunBeforeLF is in every file whose line ending is a run of more than
// one CR before LF: the files confd-split refuses (see its caller).
var crRunBeforeLF = []byte("\r\r\n")

// lfLineEndings returns a copy of b with every run of CRs that ends a line
// ("\r\n", "\r\r\n", ...) read as one LF ("\n"); a CR not followed (after
// any further CRs) by LF stays. The one place a shipped file's bytes are
// made (see the file comment for why): its size, its key's value, the shard
// hash and the manifest all see these bytes. Never nil, so an empty file
// ships as an empty value.
//
// Why a whole run and not one CRLF: the result must not depend on how many
// line-ending conversions a copy went through. git commits a text file with
// one CRLF->LF pass, so the hook (working tree W) and the CI (a checkout of
// clean(W)) only agree if N(W) == N(clean(W)); a single ReplaceAll turns
// "\r\r\n" into "\r\n" in W but into "\n" via clean, and is not idempotent
// either. Collapsing the run makes N idempotent and gives N∘clean == N and
// N∘(an autocrlf smudge, LF->CRLF) == N. confd-split itself refuses a
// file holding such a run (crRunBeforeLF) before it gets here: what it
// ships is only ever a CRLF->LF of the file, which keeps its meaning.
func lfLineEndings(b []byte) []byte {
	out := make([]byte, 0, len(b))
	for i := 0; i < len(b); i++ {
		if b[i] != '\r' {
			out = append(out, b[i])
			continue
		}
		j := i
		for j < len(b) && b[j] == '\r' {
			j++
		}
		if j < len(b) && b[j] == '\n' {
			out = append(out, '\n')
			i = j
			continue
		}
		out = append(out, b[i:j]...)
		i = j - 1
	}
	return out
}

// planShards returns the keys of each shard, in order, for values of
// sizes bytes by key. Keys are sorted and cut after every boundary key; a
// group whose values total more than shardDataLimitBytes is halved at its
// middle key until each half fits (a single key always ends it: the caller
// refuses a file over the limit first). marker, the path encoding's marker
// key, heads the first shard and is nowhere else: a projected volume whose
// sources hold one key twice keeps one of them without a word.
func planShards(sizes map[string]int, marker string) [][]string {
	keys := make([]string, 0, len(sizes))
	for k := range sizes {
		if k != marker || marker == "" {
			keys = append(keys, k)
		}
	}
	// Byte order: the same as code-point order for UTF-8, and keys are
	// ASCII (IsConfigMapKey) in any case.
	sort.Strings(keys)
	var groups [][]string
	var current []string
	for _, k := range keys {
		current = append(current, k)
		if isShardBoundary(k) {
			groups = append(groups, current)
			current = nil
		}
	}
	if len(current) > 0 {
		groups = append(groups, current)
	}
	if marker != "" {
		if len(groups) == 0 {
			groups = [][]string{{marker}}
		} else {
			groups[0] = append([]string{marker}, groups[0]...)
		}
	}
	var out [][]string
	var fit func(group []string)
	fit = func(group []string) {
		total := 0
		for _, k := range group {
			total += sizes[k]
		}
		if len(group) == 1 || total <= shardDataLimitBytes {
			out = append(out, group)
			return
		}
		middle := len(group) / 2
		fit(group[:middle])
		fit(group[middle:])
	}
	for _, g := range groups {
		fit(g)
	}
	return out
}

// shardDigest is the content hash naming a shard: SHA-256 over its keys
// and values in key order, each length-prefixed (8 bytes, big-endian) so no
// two different shards feed it the same bytes. Only content: the same files
// give the same name whatever the namespace, labels or serializer.
func shardDigest(values map[string][]byte) string {
	keys := make([]string, 0, len(values))
	for k := range values {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	h := sha256.New()
	var n [8]byte
	for _, k := range keys {
		binary.BigEndian.PutUint64(n[:], uint64(len(k)))
		h.Write(n[:])
		h.Write([]byte(k))
		binary.BigEndian.PutUint64(n[:], uint64(len(values[k])))
		h.Write(n[:])
		h.Write(values[k])
	}
	return hex.EncodeToString(h.Sum(nil))[:shardHashHex]
}

// shardNameProblem is "" when `<prefix>-<hash>` is a legal ConfigMap name
// and prefix a legal label value, else why not, naming the value as what
// (`--name`, or the render config's key). The label caps prefix at 63
// characters, so `<prefix>-<hash>` never outgrows an object name's 253.
func shardNameProblem(what, prefix string) string {
	if errs := validation.IsDNS1123Subdomain(prefix); len(errs) > 0 {
		return fmt.Sprintf("%s %q is not a DNS-1123 subdomain: %s", what, prefix, strings.Join(errs, "; "))
	}
	if errs := validation.IsValidLabelValue(prefix); len(errs) > 0 {
		return fmt.Sprintf("%s %q is also the value of the label %s: %s", what, prefix, shardLabel, strings.Join(errs, "; "))
	}
	return ""
}

// The render config: one file beside conf.d naming the namespace
// the split's ConfigMaps carry and their name prefix — the one place a
// repository says them. The pre-commit hook, the CI check and the apply
// stage all read it (`--render-config`, `--print`), so none of them carries
// a second copy that could disagree.
const (
	renderNamespaceKey = "namespace"
	renderNameKey      = "name"
	// renderRulesKey is --custom-alert-rules, and optional: a file without
	// it asks for no rules.
	renderRulesKey = "custom_alert_rules"
	// renderOutDirPrint is not a key of the file: `--print out_dir` answers
	// where the split goes, which is fixed (renderOutDirRel).
	renderOutDirPrint = "out_dir"
)

// renderOutDirRel is where `--render-config` writes the split, relative to
// the render config's directory: a fixed convention, not a setting. The
// kustomize base `da-tools init` writes lists `rendered/configmaps.yaml`,
// and kustomize cannot read the render config, so a configurable out-dir
// would be a value said in two places; fixed, it is said here once and
// read by everyone else through `--print out_dir`.
const renderOutDirRel = "kustomize/base/rendered"

// renderConfigKeys is every key the file holds, in the order messages list
// them; all but renderRulesKey are required.
var renderConfigKeys = []string{renderNamespaceKey, renderNameKey, renderRulesKey}

// renderPrintKeys is what `--print` answers: the file's keys, and out_dir.
var renderPrintKeys = []string{renderOutDirPrint, renderNamespaceKey, renderNameKey, renderRulesKey}

// renderConfig is a read render config. OutDir is resolved: renderOutDirRel
// joined to the directory the file is in, as a path the caller can open.
type renderConfig struct {
	OutDir    string
	Namespace string
	Name      string
	Rules     string // --custom-alert-rules
}

// emptyYAMLDocument: a document holding nothing — what `---` with no
// content after it decodes to.
func emptyYAMLDocument(n *yamlv3.Node) bool {
	if len(n.Content) == 0 {
		return true
	}
	c := n.Content[0]
	return len(n.Content) == 1 && c.Kind == yamlv3.ScalarNode && c.Tag == "!!null" &&
		c.Value == "" && c.Style == 0
}

// readRenderConfig reads the render config at p. Strict: one YAML document
// holding one mapping of renderConfigKeys and no other, each once, each a
// string, judged by the rules the flags of the same meaning are; `out_dir` is refused as
// an unknown key, with a word on why. The error names p and, where one is
// at fault, the key.
func readRenderConfig(p string) (renderConfig, error) {
	raw, err := os.ReadFile(p)
	if err != nil {
		return renderConfig{}, fmt.Errorf("--render-config: %v", err)
	}
	bad := func(format string, a ...any) (renderConfig, error) {
		return renderConfig{}, fmt.Errorf("--render-config %s: "+format, append([]any{p}, a...)...)
	}
	dec := yamlv3.NewDecoder(bytes.NewReader(raw))
	// An empty document (a bare `---`, as some tools start or end every file
	// with) is no document: the config is the one document with content.
	var doc yamlv3.Node
	for {
		doc = yamlv3.Node{}
		if err := dec.Decode(&doc); err != nil {
			if errors.Is(err, io.EOF) {
				return bad("is empty; it must set %s and %s", renderNamespaceKey, renderNameKey)
			}
			return bad("does not parse as YAML: %v", err)
		}
		if !emptyYAMLDocument(&doc) {
			break
		}
	}
	for {
		var next yamlv3.Node
		err := dec.Decode(&next)
		if errors.Is(err, io.EOF) {
			break
		}
		if err != nil {
			return bad("does not parse as YAML: %v", err)
		}
		if !emptyYAMLDocument(&next) {
			return bad("holds more than one YAML document (line %d starts another)", next.Line)
		}
	}
	if doc.Kind != yamlv3.DocumentNode || len(doc.Content) != 1 || doc.Content[0].Kind != yamlv3.MappingNode {
		return bad("is not a mapping of %s", strings.Join(renderConfigKeys, ", "))
	}
	root := doc.Content[0]
	got := map[string]string{}
	for i := 0; i+1 < len(root.Content); i += 2 {
		k, v := root.Content[i], root.Content[i+1]
		if k.Kind != yamlv3.ScalarNode || k.ShortTag() != "!!str" {
			return bad("line %d: a key that is not a string", k.Line)
		}
		known := false
		for _, want := range renderConfigKeys {
			known = known || k.Value == want
		}
		if !known && k.Value == renderOutDirPrint {
			return bad("line %d: unknown key %q: the split always goes to %s beside this file, "+
				"a fixed convention (--print %s prints it); the keys are %s",
				k.Line, k.Value, renderOutDirRel, renderOutDirPrint, strings.Join(renderConfigKeys, ", "))
		}
		if !known {
			return bad("line %d: unknown key %q (the keys are %s)", k.Line, k.Value, strings.Join(renderConfigKeys, ", "))
		}
		if _, dup := got[k.Value]; dup {
			return bad("line %d: key %q is set twice", k.Line, k.Value)
		}
		if v.Kind != yamlv3.ScalarNode || v.ShortTag() != "!!str" {
			return bad("line %d: %s must be a string", v.Line, k.Value)
		}
		got[k.Value] = v.Value
	}
	var missing []string
	for _, want := range []string{renderNamespaceKey, renderNameKey} {
		if _, ok := got[want]; !ok {
			missing = append(missing, want)
		}
	}
	if len(missing) > 0 {
		return bad("missing key(s) %s; %s and %s are required", strings.Join(missing, ", "),
			renderNamespaceKey, renderNameKey)
	}
	if _, ok := got[renderRulesKey]; !ok {
		got[renderRulesKey] = customAlertRulesNone
	}
	if prob := rulesModeProblem(renderRulesKey, got[renderRulesKey]); prob != "" {
		return bad("%s", prob)
	}
	if prob := shardNameProblem(renderNameKey, got[renderNameKey]); prob != "" {
		return bad("%s", prob)
	}
	if errs := validation.IsDNS1123Label(got[renderNamespaceKey]); len(errs) > 0 {
		return bad("%s %q: %s", renderNamespaceKey, got[renderNamespaceKey], strings.Join(errs, "; "))
	}
	return renderConfig{
		OutDir:    filepath.Join(filepath.Dir(p), filepath.FromSlash(renderOutDirRel)),
		Namespace: got[renderNamespaceKey],
		Name:      got[renderNameKey],
		Rules:     got[renderRulesKey],
	}, nil
}

// valuesFragment is the helm values file listing the shards (ADR-207,
// fourth decision item). Each name is double-quoted, so every YAML reader
// reads the same string.
func valuesFragment(names []string) string {
	var b strings.Builder
	b.WriteString("# Generated by the threshold-config assembler (ADR-207): the ConfigMaps\n" +
		"# to mount. Apply the ConfigMaps first, then pass this file to\n" +
		"# `helm upgrade -f`. Do not edit.\n" +
		"thresholdConfig:\n" +
		"  configMaps:\n")
	for _, n := range names {
		fmt.Fprintf(&b, "    - %q\n", n)
	}
	return b.String()
}

// shardAnnotations is the GitOps annotation set every shard carries.
func shardAnnotations() map[string]string {
	return map[string]string{
		argoCDSyncOptionsKey:    argoCDSyncOptionsValue,
		argoCDCompareOptionsKey: argoCDCompareOptionsVal,
		argoCDSyncWaveKey:       argoCDSyncWaveValue,
		fluxPruneKey:            fluxPruneValue,
	}
}

// shardManifest is one shard serialized as kubectl serializes a ConfigMap.
func shardManifest(name, namespace, prefix string, group []string, values map[string][]byte) ([]byte, error) {
	cm := splitConfigMap{
		APIVersion: "v1",
		Kind:       "ConfigMap",
		Metadata: splitObjectMeta{
			Name:        name,
			Namespace:   namespace,
			Labels:      map[string]string{shardLabel: prefix},
			Annotations: shardAnnotations(),
		},
		Immutable: true,
	}
	for _, k := range group {
		v := values[k]
		if utf8.Valid(v) {
			if cm.Data == nil {
				cm.Data = map[string]string{}
			}
			cm.Data[k] = string(v)
		} else {
			if cm.BinaryData == nil {
				cm.BinaryData = map[string][]byte{}
			}
			cm.BinaryData[k] = v
		}
	}
	return yaml.Marshal(cm)
}

// splitKeys maps each shipped path to its ConfigMap key, and returns the
// literal keys to add: a flat tree ships each file under its own name; a
// tree with a file below the top level ships every path encoded by
// pkg/confdmount, plus its marker. problems names every path that cannot
// be a key.
func splitKeys(rels []string) (keys map[string]string, literals map[string][]byte, problems []string) {
	keys = map[string]string{}
	nested := false
	for _, r := range rels {
		if strings.Contains(r, "/") {
			nested = true
			break
		}
	}
	if !nested {
		for _, r := range rels {
			if errs := validation.IsConfigMapKey(r); len(errs) > 0 {
				problems = append(problems, fmt.Sprintf("%q: %s", r, strings.Join(errs, "; ")))
				continue
			}
			keys[r] = r
		}
		return keys, nil, problems
	}
	for _, ke := range confdmount.CheckSet(rels) {
		problems = append(problems, ke.Error())
	}
	if len(problems) > 0 {
		return nil, nil, problems
	}
	for _, r := range rels {
		k, err := confdmount.EncodeKey(r)
		if err != nil { // CheckSet accepted the set: cannot happen
			problems = append(problems, err.Error())
			continue
		}
		keys[r] = k
	}
	return keys, map[string][]byte{confdmount.MarkerKey: []byte(confdmount.MarkerValue)}, problems
}

// outDirIsWalked reports whether outDir lies where a walk of configDir
// reads: inside it, below no hidden directory (the walk skips those). Its
// configmaps.yaml would ship as a config file on the next run.
func outDirIsWalked(configDir, outDir string) bool {
	// Symlinks resolved on both sides; for a path that does not exist yet,
	// on its deepest existing ancestor (a link to the tree then still
	// counts as the tree).
	resolve := func(p string) string {
		abs, err := filepath.Abs(p)
		if err != nil {
			return filepath.Clean(p)
		}
		rest := ""
		for dir := abs; ; dir = filepath.Dir(dir) {
			if real, err := filepath.EvalSymlinks(dir); err == nil {
				return filepath.Join(real, rest)
			}
			if filepath.Dir(dir) == dir {
				return abs
			}
			rest = filepath.Join(filepath.Base(dir), rest)
		}
	}
	rel, err := filepath.Rel(resolve(configDir), resolve(outDir))
	if err != nil {
		return false
	}
	if rel == "." {
		return true
	}
	// Outside the tree, rel starts with `..`: a hidden-shaped segment too.
	for _, seg := range strings.Split(rel, string(filepath.Separator)) {
		if confdname.IsHidden(seg) {
			return false
		}
	}
	return true
}

// writeFileAtomic writes b to p, mode 0600, through atomicfile: a reader
// never sees half of either file.
func writeFileAtomic(p string, b []byte) error {
	return atomicfile.WriteFile(p, b, 0o600, "."+filepath.Base(p)+".tmp-")
}

// writeSplitFile is the write runConfdSplit puts each of its files
// with: writeFileAtomic outside tests. A test that makes a write fail sets
// it and resets it to writeFileAtomic in t.Cleanup; set only by
// non-parallel tests.
var writeSplitFile = writeFileAtomic

// runConfdSplit is `da-guard confd-split`. Exit 0: both files written, the
// summary on stdout (or, with --print, the one value); 1: the tree cannot
// ship (named on stderr, nothing written); 2: caller error or a tree that
// could not be read whole.
func runConfdSplit(c *cmdCtx, args []string) int {
	stdout, errOut := c.stdout, c.errOut
	flags := flag.NewFlagSet(programName+" "+confdSplitCmd, flag.ContinueOnError)
	flags.SetOutput(errOut)
	configDir := flags.String("config-dir", "", "conf.d directory to split (required)")
	outDirFlag := flags.String("out-dir", "", "directory to write "+splitManifestFile+" and "+splitValuesFile+" to (required without --render-config)")
	prefixFlag := flags.String("name", defaultSplitName, "shard name prefix, also the "+shardLabel+" label value")
	namespaceFlag := flags.String("namespace", defaultSplitNamespace, "namespace of the ConfigMaps")
	rulesFlag := flags.String("custom-alert-rules", customAlertRulesNone, "also write the tree's custom-alert rules: "+
		customAlertRulesCM+" writes the ConfigMap "+rulesConfigMapName+" to "+splitRulesFile+" (one name per namespace: a second tree split into the same namespace replaces it); "+customAlertRulesNone+" writes nothing")
	renderConfigPath := flags.String("render-config", "", "YAML file setting "+
		strings.Join(renderConfigKeys, ", ")+"; the out-dir is "+renderOutDirRel+" beside it. Replaces --out-dir, --namespace, --name and --"+customAlertRulesFlag)
	printKey := flags.String("print", "", "with --render-config only: print the value of one key ("+
		strings.Join(renderPrintKeys, ", ")+"; "+renderOutDirPrint+" is the out-dir, resolved against the working directory) and write nothing")
	flags.Usage = func() {
		fmt.Fprintf(errOut, "Usage: %s %s --config-dir <conf.d> (--out-dir <dir> [--name P] [--namespace NS] | --render-config <file>)\n"+
			"       %s %s --render-config <file> --print %s\n", programName, confdSplitCmd,
			programName, confdSplitCmd, strings.Join(renderPrintKeys, "|"))
		fmt.Fprintf(errOut, "Write the tree as immutable ConfigMaps of at most %d bytes each, named\n"+
			"<name>-<content hash>, to <dir>/%s, and the helm values listing them\n"+
			"(thresholdConfig.configMaps) to <dir>/%s (ADR-207). Prints\n"+
			"{configmaps, files, manifest, values, rules} on stdout (rules only when written).\n\n"+
			"--render-config takes them from one file instead (the keys %s,\n"+
			"each a string, the last optional), and <dir> is always %s\n"+
			"beside that file; it cannot be combined with --out-dir, --namespace, --name or\n"+
			"--custom-alert-rules.\n"+
			"--print KEY prints that one value (%s: <dir>), for a pipeline to read,\n"+
			"and writes nothing.\n\n",
			shardDataLimitBytes, splitManifestFile, splitValuesFile, strings.Join(renderConfigKeys, ", "),
			renderOutDirRel, renderOutDirPrint)
		flags.PrintDefaults()
		fmt.Fprintf(errOut, "\nExit codes:\n  0  written (or printed)\n  1  the tree cannot ship (nothing written)\n  2  caller error, or a tree not read whole\n")
	}
	if err := flags.Parse(args); err != nil {
		return flagParseExit(err)
	}
	fail := c.failWith
	if flags.NArg() > 0 {
		return fail(exitCallerErr, "unexpected argument %q", flags.Arg(0))
	}
	given := map[string]bool{}
	flags.Visit(func(f *flag.Flag) { given[f.Name] = true })
	outDir, prefix, namespace, rulesMode := *outDirFlag, *prefixFlag, *namespaceFlag, *rulesFlag
	// Where the out-dir came from, for the messages that name it.
	outDirLabel := func() string { return fmt.Sprintf("--out-dir %q", outDir) }
	if given["print"] {
		// Never a silent default: --print answers from the file or not at all.
		if !given["render-config"] {
			return fail(exitCallerErr, "--print needs --render-config: it prints a value of that file")
		}
		for _, f := range []string{"config-dir", "out-dir", "name", "namespace", customAlertRulesFlag} {
			if given[f] {
				return fail(exitCallerErr, "--print writes nothing, so --%s has no use with it", f)
			}
		}
	}
	if given["render-config"] {
		// Both would leave which one counts to a rule nobody reads: refused.
		for _, f := range []string{"out-dir", "name", "namespace", customAlertRulesFlag} {
			if given[f] {
				return fail(exitCallerErr, "--render-config sets the out-dir (%s beside it), %s, %s and %s; do not also pass --%s",
					renderOutDirRel, renderNamespaceKey, renderNameKey, renderRulesKey, f)
			}
		}
		rc, err := readRenderConfig(*renderConfigPath)
		if err != nil {
			return fail(exitCallerErr, "%v", err)
		}
		if given["print"] {
			var v string
			switch *printKey {
			case renderOutDirPrint:
				v = rc.OutDir
			case renderNamespaceKey:
				v = rc.Namespace
			case renderNameKey:
				v = rc.Name
			case renderRulesKey:
				v = rc.Rules
			default:
				return fail(exitCallerErr, "--print %q: the keys are %s", *printKey, strings.Join(renderPrintKeys, ", "))
			}
			if _, err := fmt.Fprintln(stdout, v); err != nil {
				return fail(exitCallerErr, "stdout: %v", err)
			}
			return exitOK
		}
		outDir, prefix, namespace, rulesMode = rc.OutDir, rc.Name, rc.Namespace, rc.Rules
		outDirLabel = func() string {
			return fmt.Sprintf("--render-config %s's out-dir %q (%s beside it)", *renderConfigPath, outDir, renderOutDirRel)
		}
	}
	if p := rulesModeProblem("--"+customAlertRulesFlag, rulesMode); p != "" {
		return fail(exitCallerErr, "%s", p)
	}
	if *configDir == "" || outDir == "" {
		return fail(exitCallerErr, "--config-dir and --out-dir (or --render-config) are required")
	}
	if p := shardNameProblem("--name", prefix); p != "" {
		return fail(exitCallerErr, "%s", p)
	}
	if errs := validation.IsDNS1123Label(namespace); len(errs) > 0 {
		return fail(exitCallerErr, "--namespace %q: %s", namespace, strings.Join(errs, "; "))
	}
	if st, err := os.Stat(*configDir); err != nil || !st.IsDir() {
		return fail(exitCallerErr, "--config-dir %q is not a directory", *configDir)
	}
	if outDirIsWalked(*configDir, outDir) {
		return fail(exitCallerErr, "%s is inside --config-dir, where the next run would read "+
			"its %s as a config file; write it elsewhere (or below a `.`-prefixed directory)", outDirLabel(), splitManifestFile)
	}

	scan, err := config.ScanDirTree(*configDir, nil, nil, log.New(io.Discard, "", 0))
	if err != nil {
		return fail(exitCallerErr, "cannot read %s: %v", *configDir, err)
	}
	if scan.RootWalkErr != nil {
		return fail(exitCallerErr, "cannot list %s: %v", *configDir, scan.RootWalkErr)
	}
	// Not read whole: the set parse-tree's verdict calls unservable (a file
	// the walk could not read, or one the exporter's build drops: a tenant
	// file that does not parse, a `_`-prefixed file that does not decode),
	// plus entries named like a config file that are no file. Shipped, any
	// of them is a ConfigMap missing tenants or defaults behind a green run.
	reasons := map[string]string{}
	for _, u := range scan.Unreadable {
		reasons[u.RelKey] = string(u.Reason)
	}
	for _, nf := range scan.NotFiles {
		reasons[nf.RelKey] = string(nf.Reason)
	}
	for p := range treeDropped(scan) {
		if _, ok := reasons[p]; !ok {
			reasons[p] = "the exporter cannot read or decode it (`" + programName + " " + parseTreeCmd + "` names why)"
		}
	}
	if len(reasons) > 0 {
		paths := make([]string, 0, len(reasons))
		for p := range reasons {
			paths = append(paths, p)
		}
		sort.Strings(paths)
		c.say("%s was not read whole, so nothing was written:", *configDir)
		for _, p := range paths {
			fmt.Fprintf(errOut, "  %s: %s\n", p, reasons[p])
		}
		return exitCallerErr
	}
	if scan.Conflict != nil {
		// The exporter's own verdict: it rejects the whole tree over this.
		return fail(exitFindings, "refusing a tree the exporter would reject in full: %v", scan.Conflict)
	}
	if len(scan.Files) == 0 {
		return fail(exitFindings, "%s holds no config file; a mis-pointed --config-dir far more often than "+
			"an intended deploy (a tree with only _defaults.yaml is allowed)", *configDir)
	}

	rels := append([]string(nil), scan.Keys...)
	keys, literals, problems := splitKeys(rels)
	if len(problems) > 0 {
		fmt.Fprintf(errOut, "%s %s: %d file(s) cannot be a ConfigMap key; rename them (leaving them out "+
			"would drop those tenants behind a green light):\n", programName, confdSplitCmd, len(problems))
		for _, l := range problems {
			fmt.Fprintf(errOut, "  %s\n", l)
		}
		return exitFindings
	}

	// A CR is a line break to YAML, so "\r\r\n" is two breaks, and git
	// itself does not keep them: committing a text file drops one CR before
	// each LF (a\r\r\n is committed as a\r\n, one break). The working
	// tree the hook splits and the commit the CI and the service split then
	// say different things, and lfLineEndings' one LF would differ from
	// both (two distinct tenant IDs can become one). CRLF -> LF keeps what
	// a file says; a file with a longer run is refused, so it is fixed at
	// the source rather than read three ways.
	var crRuns []string
	for _, rel := range rels {
		if bytes.Contains(scan.Files[rel].Data, crRunBeforeLF) {
			crRuns = append(crRuns, rel)
		}
	}
	if len(crRuns) > 0 {
		fmt.Fprintf(errOut, "%s %s: %d file(s) end a line with more than one CR before its LF; YAML reads "+
			"each CR as a line break, so normalizing the line ending would change what the file says (a "+
			"tenant ID, a value); save them with LF or CRLF line endings:\n", programName, confdSplitCmd, len(crRuns))
		for _, rel := range crRuns {
			fmt.Fprintf(errOut, "  %s\n", rel)
		}
		return exitFindings
	}

	values := map[string][]byte{}
	var big []string
	for _, rel := range rels {
		raw := scan.Files[rel].Data
		data := lfLineEndings(raw)
		if len(data) > shardDataLimitBytes {
			// The limit is on what ships: the bytes after line endings are
			// normalized. Say so, and give the size as read too when it
			// differs, so the number can be checked against the file.
			l := fmt.Sprintf("%s: %d bytes after line endings are normalized", rel, len(data))
			if len(raw) != len(data) {
				l += fmt.Sprintf(" (%d bytes as read)", len(raw))
			}
			big = append(big, l)
		}
		values[keys[rel]] = data
	}
	if len(big) > 0 {
		fmt.Fprintf(errOut, "%s %s: %d file(s) hold more than %d bytes, the most one shard carries "+
			"(ADR-207), so no split can ship them; split the file, or move what it repeats into a "+
			"_defaults.yaml:\n", programName, confdSplitCmd, len(big), shardDataLimitBytes)
		for _, l := range big {
			fmt.Fprintf(errOut, "  %s\n", l)
		}
		return exitFindings
	}
	marker := ""
	for k, v := range literals {
		values[k] = v
		marker = k
	}

	sizes := make(map[string]int, len(values))
	for k, v := range values {
		sizes[k] = len(v)
	}
	var manifest []byte
	var names []string
	for i, group := range planShards(sizes, marker) {
		shard := make(map[string][]byte, len(group))
		for _, k := range group {
			shard[k] = values[k]
		}
		name := prefix + "-" + shardDigest(shard)
		doc, err := shardManifest(name, namespace, prefix, group, values)
		if err != nil {
			return fail(exitCallerErr, "cannot serialize %s: %v", name, err)
		}
		if i > 0 {
			manifest = append(manifest, "---\n"...)
		}
		manifest = append(manifest, doc...)
		names = append(names, name)
	}

	var rules []byte
	if rulesMode == customAlertRulesCM {
		if rules, err = customAlertRulesManifest(scan, *configDir, namespace, time.Now().UTC(), errOut); err != nil {
			return fail(exitFindings, "cannot compile the custom-alert rules, so nothing was written: %v", err)
		}
	}

	manifestPath := filepath.Join(outDir, splitManifestFile)
	valuesPath := filepath.Join(outDir, splitValuesFile)
	rulesPath := filepath.Join(outDir, splitRulesFile)
	targets := []string{manifestPath, valuesPath}
	if rules != nil {
		targets = append(targets, rulesPath)
	}
	// Every target judged before any is written: a fresh manifest beside
	// stale values (or the reverse) deploys a list that does not match the
	// objects applied.
	for _, p := range targets {
		if st, err := os.Lstat(p); err == nil && !st.Mode().IsRegular() {
			return fail(exitCallerErr, "cannot write %s: not a regular file; check %s", p, outDirLabel())
		} else if err != nil && !errors.Is(err, fs.ErrNotExist) {
			return fail(exitCallerErr, "cannot write %s: %v", p, err)
		}
	}
	// The manifest first: values naming ConfigMaps the manifest lacks would
	// leave pods waiting for objects that never come.
	// The directories created here are taken back when the manifest is not
	// written (the run then wrote nothing, an empty out-dir included), and
	// their entries synced in their parents once both files are in place
	// (atomicfile syncs the out-dir itself after each rename).
	created, err := atomicfile.MkdirAll(outDir, 0o755)
	if err != nil {
		return fail(exitCallerErr, "%s: %v", outDirLabel(), err)
	}
	if err := writeSplitFile(manifestPath, manifest); err != nil {
		atomicfile.RemoveCreated(created)
		return fail(exitCallerErr, "cannot write %s: %v", manifestPath, err)
	}
	if rules != nil {
		if err := writeSplitFile(rulesPath, rules); err != nil {
			atomicfile.SyncCreated(created)
			return fail(exitCallerErr, "cannot write %s (%s was written): %v", rulesPath, manifestPath, err)
		}
	}
	if err := writeSplitFile(valuesPath, []byte(valuesFragment(names))); err != nil {
		atomicfile.SyncCreated(created)
		written := manifestPath
		if rules != nil {
			written += " and " + rulesPath
		}
		return fail(exitCallerErr, "cannot write %s (already written: %s): %v", valuesPath, written, err)
	}
	if rules == nil && given["render-config"] {
		// The render config's out-dir holds this split and nothing else, and
		// a repository compares it whole: rules of an earlier setting go.
		if err := os.Remove(rulesPath); err != nil && !errors.Is(err, fs.ErrNotExist) {
			atomicfile.SyncCreated(created)
			return fail(exitCallerErr, "cannot remove %s (%s asks for no rules; %s and %s were written): %v",
				rulesPath, renderRulesKey, manifestPath, valuesPath, err)
		}
	}
	atomicfile.SyncCreated(created)
	if rules == nil {
		// Not removed: the caller's directory. `kubectl apply -f <dir>` would
		// ship it, so it is said.
		if _, err := os.Lstat(rulesPath); err == nil {
			fmt.Fprintf(errOut, "%s %s: warning: %s is from an earlier run and was not rewritten (--%s %s); do not apply it\n",
				programName, confdSplitCmd, rulesPath, customAlertRulesFlag, customAlertRulesNone)
		}
	}
	out := confdSplitOut{ConfigMaps: names, Files: len(rels), Manifest: manifestPath, Values: valuesPath}
	if rules != nil {
		out.Rules = rulesPath
	}
	if err := writeJSON(stdout, out); err != nil {
		return fail(exitCallerErr, "stdout: %v", err)
	}
	return exitOK
}
