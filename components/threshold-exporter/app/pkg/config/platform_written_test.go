package config

// A root platform file's `tenants:` and `profiles:` bodies are read once:
// the typed decode records them (parseRootPlatformFile), and the platform
// overlay, the profile set, the build and the resolver read that record.
// These pin that the record misses no file the old second decode read, and
// that each reader takes the one decode instead of making its own.

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"testing"

	"gopkg.in/yaml.v3"
)

// platformRecordCorpus is root platform files of every shape the record
// reads: the tenant-file corpus (writtenRecordCorpus, its typed refusals
// included) plus `profiles:` and `optional_overrides:` shapes (a null
// threshold beside a value), keys
// inside a body the generic decode refuses, broken tags and aliases, and a
// second document.
func platformRecordCorpus() []string {
	return append(writtenRecordCorpus(),
		"profiles:\n  gold:\n    cpu: 1\n  silver:\n",
		"profiles:\n  gold: 5\n",
		"profiles:\n  gold: [1]\n",
		"profiles: [a]\n",
		"profiles:\n  gold:\n    cpu: {default: [1]}\n",
		"profiles:\n  gold:\n    cpu: null\n    mysql_threads_running: 4\n",
		"profiles:\n  gold:\n    'disk{mount=\"/\"}': 70\n",
		"profiles:\n  gold:\n    <<: {cpu: 1}\n",
		"optional_overrides: [cpu, mysql_threads_running]\n",
		"optional_overrides: {a: 1}\n",
		"optional_overrides: [[1]]\n",
		"optional_overrides: [{a: 1}]\n",
		"optional_overrides: null\nprofiles: null\ntenants: null\n",
		"defaults:\n  cpu: 5\noptional_overrides: [cpu]\nprofiles:\n  gold:\n    cpu: 1\n",
		"state_filters: 5\nprofiles:\n  gold:\n    cpu: 1\n",
		"tenants:\n  t1:\n    cpu: {[1]: 2}\n",
		"profiles:\n  gold:\n    _routing: {[a]: b}\n",
		"tenants:\n  t1:\n    cpu: !!int abc\n",
		"x: !!bool maybe\ntenants:\n  t1:\n    cpu: 1\n",
		"x: {[1]: 2}\ntenants:\n  t1:\n    cpu: 1\n",
		"tenants:\n  !!binary dDE=:\n    cpu: 1\n",
		"tenants:\n  t1:\n    _profile: [a]\n  t2:\n    _profile: {a: b}\n  t3:\n    _profile: {<<: {default: x}}\n",
		"tenants:\n  t1:\n    cpu: 1\n---\ntenants:\n  t2:\n    cpu: 2\n",
		"tenants:\n  t1:\n    ? [a]\n    : 1\n",
		"tenants:\n  t1: {}\n  t2: null\n  t3: ~\n",
		"tenants:\n  1: {cpu: 1}\n  true: {cpu: 2}\n",
	)
}

// TestTheTypedDecodeOfAPlatformFileRecordsEveryBlock: parseRootPlatformFile
// gives ParseConfigFile's verdict, and every file it accepts carries a
// record of its own bytes whose blocks the generic decode could read — so
// no file a reader decoded again for its `tenants:` or `profiles:` is
// missing from the record. Measured when the second decode was retired:
// the generic decode refuses no file the typed one accepts (parse-tree
// refuses first what it refuses), while it accepts many the typed one
// refuses; those contribute nothing either way.
func TestTheTypedDecodeOfAPlatformFileRecordsEveryBlock(t *testing.T) {
	t.Parallel()
	taken, refused := 0, 0
	for _, in := range platformRecordCorpus() {
		b := []byte(in)
		cfg, err := parseRootPlatformFile(b)
		if _, want := ParseConfigFile(b); fmt.Sprint(err) != fmt.Sprint(want) {
			t.Errorf("%q: verdict %v, ParseConfigFile's %v", in, err, want)
		}
		if err != nil {
			refused++
			if cfg.platformRecord() != nil {
				t.Errorf("%q: a refused file kept a record", in)
			}
			continue
		}
		taken++
		sum := sha256.Sum256(b)
		if cfg.writtenOf(hex.EncodeToString(sum[:])) == nil {
			t.Errorf("%q: the typed decode kept no record of its bytes", in)
		}
		if cfg.writtenOf(hex.EncodeToString(make([]byte, sha256.Size))) != nil {
			t.Errorf("%q: the record answers for bytes it was not decoded from", in)
		}
		var tenants struct {
			Tenants map[string]any `yaml:"tenants"`
		}
		var profiles struct {
			Profiles          map[string]any `yaml:"profiles"`
			OptionalOverrides []any          `yaml:"optional_overrides"`
		}
		if err := yaml.Unmarshal(b, &tenants); err != nil {
			t.Errorf("%q: the typed decode accepts it, the generic `tenants:` decode does not: %v", in, err)
		}
		if err := yaml.Unmarshal(b, &profiles); err != nil {
			t.Errorf("%q: the typed decode accepts it, the generic `profiles:` decode does not: %v", in, err)
		}
	}
	if taken < 25 || refused < 15 {
		t.Fatalf("taken %d, refused %d — the corpus no longer covers both verdicts", taken, refused)
	}
}

// TestTheBuildAndTheResolverReadOnePlatformDecode: a build handed the root
// platform files a reader decoded first (FlatBuildInput.Platform — the
// exporter's merged_hash runs before its build) keeps those decodes as its
// partials instead of decoding the files again, and a resolver reading that
// build (readBuild) takes its decodes in turn — one record per file, the
// same pointer everywhere. A build handed nothing decodes each file itself,
// to the same record content.
func TestTheBuildAndTheResolverReadOnePlatformDecode(t *testing.T) {
	t.Parallel()
	files := tenantDocTrees()["platform-and-profiles"]
	scan, err := ScanDirTree(writePlatformTree(t, files), nil, nil, discardLogger)
	if err != nil {
		t.Fatal(err)
	}
	read := LoadRootPlatformFiles(scan, nil, scanBytes)
	if len(read) != 2 {
		t.Fatalf("read %d root platform files, want 2", len(read))
	}
	in := FlatBuildInput{Root: scan.AbsRoot, Logger: discardLogger, At: fixedNow, Platform: read}
	handed, err := BuildFlatConfig(scan, in)
	if err != nil {
		t.Fatal(err)
	}
	in.Platform = nil
	own, err := BuildFlatConfig(scan, in)
	if err != nil {
		t.Fatal(err)
	}
	for _, pf := range read {
		w := pf.written()
		if w == nil || (w.tenants == nil && w.profiles == nil) {
			t.Fatalf("%s: no record to share — the test would be vacuous", pf.File)
		}
		h, o := handed.FileConfigs[pf.File], own.FileConfigs[pf.File]
		if got := h.platformRecord(); got != w {
			t.Errorf("%s: the build decoded the file again instead of taking the reader's decode", pf.File)
		}
		if got := o.platformRecord(); got == nil || got == w || !reflect.DeepEqual(got, w) {
			t.Errorf("%s: the build's own decode recorded %+v, the reader's %+v", pf.File, got, w)
		}
	}
	r := newEffectiveResolver(scan)
	readBuild(r, &handed, false, fixedNow)
	for i, pf := range r.platformFiles() {
		if pf.written() != read[i].written() {
			t.Errorf("%s: the resolver decoded the file again instead of reading the build's decode", pf.File)
		}
	}
}

// A reader's decode stands in for the build's only when it is of the bytes
// the build holds: after the file is rewritten, the build decodes the new
// bytes itself, and its record is theirs, not the reader's.
func TestTheBuildDoesNotTakeAReadersDecodeOfOtherBytes(t *testing.T) {
	t.Parallel()
	files := tenantDocTrees()["platform-and-profiles"]
	dir := writePlatformTree(t, files)
	before, err := ScanDirTree(dir, nil, nil, discardLogger)
	if err != nil {
		t.Fatal(err)
	}
	read := LoadRootPlatformFiles(before, nil, scanBytes)
	if len(read) == 0 {
		t.Fatal("no root platform file read — the test would be vacuous")
	}
	edited := read[0].File
	rewritten := map[string]string{edited: files[edited] + "\n# rewritten\n"}
	writeTreeOver(t, dir, rewritten)
	after, err := ScanDirTree(dir, nil, nil, discardLogger)
	if err != nil {
		t.Fatal(err)
	}
	if after.Files[edited].Hash == read[0].Hash {
		t.Fatalf("%s: the rewrite did not change its hash — the test would be vacuous", edited)
	}
	b, err := BuildFlatConfig(after, FlatBuildInput{Root: after.AbsRoot, Logger: discardLogger, At: fixedNow, Platform: read})
	if err != nil {
		t.Fatal(err)
	}
	cfg := b.FileConfigs[edited]
	got := cfg.platformRecord()
	if got == read[0].written() {
		t.Fatalf("%s: the build served the reader's decode of the bytes before the rewrite", edited)
	}
	if cfg.writtenOf(after.Files[edited].Hash) == nil {
		t.Errorf("%s: the build's record is not of the bytes it holds", edited)
	}
}

func writeTreeOver(t *testing.T, dir string, files map[string]string) {
	t.Helper()
	for rel, body := range files {
		if err := os.WriteFile(filepath.Join(dir, filepath.FromSlash(rel)), []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
	}
}
