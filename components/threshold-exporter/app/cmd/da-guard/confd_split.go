package main

// confd-split (ADR-042): the conf.d tree as immutable, content-named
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
// bytes the walk read, so a name always describes the content it ships.

import (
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
	"unicode/utf8"

	"k8s.io/apimachinery/pkg/util/validation"
	"sigs.k8s.io/yaml"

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
	// API server's limit (ADR-042, first decision item), so a shard never
	// sits at its edge. A file over it is refused: no split makes it fit.
	shardDataLimitBytes = configMapDataLimitBytes / 2
	// shardBoundaryEvery: a key whose SHA-256, first 16 bits big-endian, is
	// a multiple of this ends a group (ADR-042, second decision item).
	// Where a group ends depends on the keys alone; size only decides
	// whether a group is halved.
	shardBoundaryEvery = 64
	// shardHashHex is how many hex digits of the content hash name a shard.
	shardHashHex = 10
	// shardLabel carries the --name prefix on every shard: what the deploy
	// step selects one deployment's shards by (ADR-042, seventh item).
	shardLabel = "dynamic-alerting.io/config-shard"
	// GitOps annotations on every shard (ADR-042, GitOps tools):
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
	ConfigMaps []string `json:"configmaps"` // shard names, in order
	Files      int      `json:"files"`      // config files shipped
	Manifest   string   `json:"manifest"`   // path written
	Values     string   `json:"values"`     // path written
}

// isShardBoundary reports whether a group of keys ends after key.
func isShardBoundary(key string) bool {
	sum := sha256.Sum256([]byte(key))
	return binary.BigEndian.Uint16(sum[:2])%shardBoundaryEvery == 0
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
// and prefix a legal label value, else why not. The label caps prefix at 63
// characters, so `<prefix>-<hash>` never outgrows an object name's 253.
func shardNameProblem(prefix string) string {
	if errs := validation.IsDNS1123Subdomain(prefix); len(errs) > 0 {
		return fmt.Sprintf("--name %q is not a DNS-1123 subdomain: %s", prefix, strings.Join(errs, "; "))
	}
	if errs := validation.IsValidLabelValue(prefix); len(errs) > 0 {
		return fmt.Sprintf("--name %q is also the value of the label %s: %s", prefix, shardLabel, strings.Join(errs, "; "))
	}
	return ""
}

// valuesFragment is the helm values file listing the shards (ADR-042,
// fourth decision item). Each name is double-quoted, so every YAML reader
// reads the same string.
func valuesFragment(names []string) string {
	var b strings.Builder
	b.WriteString("# Generated by the threshold-config assembler (ADR-042): the ConfigMaps\n" +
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

// writeFileAtomic writes b to p through a temporary file in p's directory
// renamed over it, mode 0600: a reader never sees half of either file.
func writeFileAtomic(p string, b []byte) error {
	tmp, err := os.CreateTemp(filepath.Dir(p), "."+filepath.Base(p)+".tmp-")
	if err != nil {
		return err
	}
	name := tmp.Name()
	// After a successful rename there is nothing left to remove.
	defer func() { _ = os.Remove(name) }()
	err = tmp.Chmod(0o600)
	if err == nil {
		_, err = tmp.Write(b)
	}
	if err == nil {
		err = tmp.Sync()
	}
	if cerr := tmp.Close(); err == nil {
		err = cerr
	}
	if err != nil {
		return err
	}
	return os.Rename(name, p)
}

// runConfdSplit is `da-guard confd-split`. Exit 0: both files written, the
// summary on stdout; 1: the tree cannot ship (named on stderr, nothing
// written); 2: caller error or a tree that could not be read whole.
func runConfdSplit(args []string, _ io.Reader, stdout, errOut io.Writer) int {
	flags := flag.NewFlagSet(programName+" "+confdSplitCmd, flag.ContinueOnError)
	flags.SetOutput(errOut)
	configDir := flags.String("config-dir", "", "conf.d directory to split (required)")
	outDir := flags.String("out-dir", "", "directory to write "+splitManifestFile+" and "+splitValuesFile+" to (required)")
	prefix := flags.String("name", defaultSplitName, "shard name prefix, also the "+shardLabel+" label value")
	namespace := flags.String("namespace", defaultSplitNamespace, "namespace of the ConfigMaps")
	flags.Usage = func() {
		fmt.Fprintf(errOut, "Usage: %s %s --config-dir <conf.d> --out-dir <dir> [--name P] [--namespace NS]\n", programName, confdSplitCmd)
		fmt.Fprintf(errOut, "Write the tree as immutable ConfigMaps of at most %d bytes each, named\n"+
			"<name>-<content hash>, to <dir>/%s, and the helm values listing them\n"+
			"(thresholdConfig.configMaps) to <dir>/%s (ADR-042). Prints\n"+
			"{configmaps, files, manifest, values} on stdout.\n\n", shardDataLimitBytes, splitManifestFile, splitValuesFile)
		flags.PrintDefaults()
		fmt.Fprintf(errOut, "\nExit codes:\n  0  written\n  1  the tree cannot ship (nothing written)\n  2  caller error, or a tree not read whole\n")
	}
	if err := flags.Parse(args); err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return exitOK
		}
		return exitCallerErr
	}
	fail := func(rc int, format string, a ...any) int {
		fmt.Fprintf(errOut, "%s %s: "+format+"\n", append([]any{programName, confdSplitCmd}, a...)...)
		return rc
	}
	if flags.NArg() > 0 {
		return fail(exitCallerErr, "unexpected argument %q", flags.Arg(0))
	}
	if *configDir == "" || *outDir == "" {
		return fail(exitCallerErr, "--config-dir and --out-dir are required")
	}
	if p := shardNameProblem(*prefix); p != "" {
		return fail(exitCallerErr, "%s", p)
	}
	if errs := validation.IsDNS1123Label(*namespace); len(errs) > 0 {
		return fail(exitCallerErr, "--namespace %q: %s", *namespace, strings.Join(errs, "; "))
	}
	if st, err := os.Stat(*configDir); err != nil || !st.IsDir() {
		return fail(exitCallerErr, "--config-dir %q is not a directory", *configDir)
	}
	if outDirIsWalked(*configDir, *outDir) {
		return fail(exitCallerErr, "--out-dir %q is inside --config-dir, where the next run would read "+
			"its %s as a config file; write it elsewhere (or below a `.`-prefixed directory)", *outDir, splitManifestFile)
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
		fmt.Fprintf(errOut, "%s %s: %s was not read whole, so nothing was written:\n", programName, confdSplitCmd, *configDir)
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

	values := map[string][]byte{}
	var big []string
	for _, rel := range rels {
		data := scan.Files[rel].Data
		if data == nil {
			data = []byte{}
		}
		if len(data) > shardDataLimitBytes {
			big = append(big, fmt.Sprintf("%s: %d bytes", rel, len(data)))
		}
		values[keys[rel]] = data
	}
	if len(big) > 0 {
		fmt.Fprintf(errOut, "%s %s: %d file(s) hold more than %d bytes, the most one shard carries "+
			"(ADR-042), so no split can ship them; split the file, or move what it repeats into a "+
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
		name := *prefix + "-" + shardDigest(shard)
		doc, err := shardManifest(name, *namespace, *prefix, group, values)
		if err != nil {
			return fail(exitCallerErr, "cannot serialize %s: %v", name, err)
		}
		if i > 0 {
			manifest = append(manifest, "---\n"...)
		}
		manifest = append(manifest, doc...)
		names = append(names, name)
	}

	manifestPath := filepath.Join(*outDir, splitManifestFile)
	valuesPath := filepath.Join(*outDir, splitValuesFile)
	// Both targets judged before either is written: a fresh manifest beside
	// stale values (or the reverse) deploys a list that does not match the
	// objects applied.
	for _, p := range []string{manifestPath, valuesPath} {
		if st, err := os.Lstat(p); err == nil && !st.Mode().IsRegular() {
			return fail(exitCallerErr, "cannot write %s: not a regular file; check --out-dir", p)
		} else if err != nil && !errors.Is(err, fs.ErrNotExist) {
			return fail(exitCallerErr, "cannot write %s: %v", p, err)
		}
	}
	// The manifest first: values naming ConfigMaps the manifest lacks would
	// leave pods waiting for objects that never come.
	if err := os.MkdirAll(*outDir, 0o755); err != nil {
		return fail(exitCallerErr, "--out-dir: %v", err)
	}
	if err := writeFileAtomic(manifestPath, manifest); err != nil {
		return fail(exitCallerErr, "cannot write %s: %v", manifestPath, err)
	}
	if err := writeFileAtomic(valuesPath, []byte(valuesFragment(names))); err != nil {
		return fail(exitCallerErr, "cannot write %s (%s was written): %v", valuesPath, manifestPath, err)
	}
	if err := writeJSON(stdout, confdSplitOut{ConfigMaps: names, Files: len(rels),
		Manifest: manifestPath, Values: valuesPath}); err != nil {
		return fail(exitCallerErr, "stdout: %v", err)
	}
	return exitOK
}
