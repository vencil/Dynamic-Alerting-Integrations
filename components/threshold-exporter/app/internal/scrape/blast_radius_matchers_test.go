package scrape

import (
	"bytes"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"

	"gopkg.in/yaml.v3"
)

// blastSelector is a da_config_blast_radius_* series selector: the metric
// name and its `{...}` body, which may span lines.
var blastSelector = regexp.MustCompile(`da_config_blast_radius_[a-z_]*\{([^}]*)\}`)

// blastMatcher is one label matcher inside a selector body: the label, the
// operator and the quoted value.
var blastMatcher = regexp.MustCompile(`\b(reason|scope|effect)\s*(=~|!~|!=|=)\s*"([^"]*)"`)

// searchableText is what a file says to a reader of its selectors: a
// Markdown file as written; a YAML file as the strings it decodes to, so a
// rule group embedded in a ConfigMap value (escaped and folded across lines
// on disk) reads as the PromQL it holds.
func searchableText(t *testing.T, path string, b []byte) string {
	t.Helper()
	if filepath.Ext(path) == ".md" {
		return string(b)
	}
	var out strings.Builder
	dec := yaml.NewDecoder(bytes.NewReader(b))
	for {
		var doc yaml.Node
		if err := dec.Decode(&doc); err != nil {
			if errors.Is(err, io.EOF) {
				break
			}
			t.Fatalf("%s: %v", path, err)
		}
		collectScalars(&doc, &out)
	}
	return out.String()
}

func collectScalars(n *yaml.Node, out *strings.Builder) {
	if n.Kind == yaml.ScalarNode {
		out.WriteString(n.Value)
		out.WriteByte('\n')
		// A ConfigMap value can itself be a YAML document (a rule group).
		var inner yaml.Node
		if strings.Contains(n.Value, "\n") && yaml.Unmarshal([]byte(n.Value), &inner) == nil {
			collectScalars(&inner, out)
		}
	}
	for _, c := range n.Content {
		collectScalars(c, out)
	}
}

// blastValueFiles are the files that may match on a blast-radius label
// value: the rule packs, the rendered rule ConfigMaps, and the docs.
func blastValueFiles(t *testing.T, root string) []string {
	t.Helper()
	var files []string
	for _, dir := range []string{"rule-packs", "docs"} {
		err := filepath.WalkDir(filepath.Join(root, dir), func(p string, d fs.DirEntry, err error) error {
			if err != nil {
				return err
			}
			if d.IsDir() {
				return nil
			}
			ext := filepath.Ext(p)
			if (dir == "docs" && ext == ".md") || (dir == "rule-packs" && (ext == ".yaml" || ext == ".yml")) {
				files = append(files, p)
			}
			return nil
		})
		if err != nil {
			t.Fatalf("walk %s: %v", dir, err)
		}
	}
	// Both globs _lib_consumer_read.CONFIGMAP_RULES declares
	// (tests/shared/test_rule_source_globs_declared_once.py holds them equal).
	for _, glob := range []string{"configmap-rules-*.yaml", "configmap-rules-*.yml"} {
		cms, err := filepath.Glob(filepath.Join(root, "k8s", "03-monitoring", glob))
		if err != nil {
			t.Fatal(err)
		}
		files = append(files, cms...)
	}
	return files
}

// repoRoot is the nearest ancestor of the working directory holding
// rule-packs/.
func repoRoot(t *testing.T) string {
	t.Helper()
	dir, err := os.Getwd()
	if err != nil {
		t.Fatal(err)
	}
	for {
		if fi, err := os.Stat(filepath.Join(dir, "rule-packs")); err == nil && fi.IsDir() {
			return dir
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			t.Fatal("no ancestor directory holds rule-packs/")
		}
		dir = parent
	}
}

// undeclaredBlastValues reports how many label values the text matches
// da_config_blast_radius_* on, and one message per value that the exporter
// never emits.
func undeclaredBlastValues(rel, text string) (checked int, bad []string) {
	allowed := map[string]map[string]bool{"reason": {}, "scope": {}, "effect": {}}
	for _, r := range BlastReasons {
		allowed["reason"][string(r)] = true
	}
	for _, s := range BlastScopes {
		allowed["scope"][string(s)] = true
	}
	for _, e := range BlastEffects() {
		allowed["effect"][string(e)] = true
	}
	reported := map[string]bool{}
	for _, sel := range blastSelector.FindAllStringSubmatch(text, -1) {
		for _, mt := range blastMatcher.FindAllStringSubmatch(sel[1], -1) {
			label, op, value := mt[1], mt[2], mt[3]
			values := []string{value}
			if op == "=~" || op == "!~" {
				values = strings.Split(value, "|")
			}
			for _, v := range values {
				checked++
				if key := sel[0] + "\x00" + v; !allowed[label][v] && !reported[key] {
					reported[key] = true
					bad = append(bad, fmt.Sprintf("%s: %s%s%q in %q: %q is not a %s value the exporter emits", rel, label, op, value, sel[0], v, label))
				}
			}
		}
	}
	return checked, bad
}

// Every reason=, scope= and effect= value a rule pack, rule ConfigMap or doc
// matches da_config_blast_radius_* on is one the exporter emits
// (BlastReasons, BlastScopes, BlastEffects): a value outside them matches no
// series, so the alert or the documented query is silently empty.
//
// No file has to use such a matcher, so finding none is not a failure; that
// the scan would see one is TestUndeclaredBlastValuesReadsEachFileForm's job.
func TestBlastRadiusMatchersUseDeclaredValues(t *testing.T) {
	t.Parallel()
	root := repoRoot(t)
	scanned := map[string]int{"rule-packs": 0, "docs": 0, "k8s": 0}
	for _, f := range blastValueFiles(t, root) {
		b, err := os.ReadFile(f)
		if err != nil {
			t.Fatal(err)
		}
		rel, err := filepath.Rel(root, f)
		if err != nil {
			t.Fatal(err)
		}
		rel = filepath.ToSlash(rel)
		text := searchableText(t, f, b)
		if strings.TrimSpace(text) != "" {
			scanned[strings.SplitN(rel, "/", 2)[0]]++
		}
		_, bad := undeclaredBlastValues(rel, text)
		for _, msg := range bad {
			t.Error(msg)
		}
	}
	for dir, n := range scanned {
		if n == 0 {
			t.Errorf("the scan read nothing under %s/ (moved?)", dir)
		}
	}
}

// The scan finds a matcher in each form a file can hold one, accepts a
// declared value and reports an undeclared one.
func TestUndeclaredBlastValuesReadsEachFileForm(t *testing.T) {
	t.Parallel()
	good := string(BlastEffects()[0])
	for _, tc := range []struct{ name, file, body string }{
		{"markdown", "a.md", "Read `da_config_blast_radius_tenants_affected{effect=\"%s\"}`.\n"},
		{"rule pack", "a.yaml", "groups:\n- rules:\n  - expr: |\n      da_config_blast_radius_tenants_affected_sum{\n        effect=~\"%s\"}\n"},
		{"rule ConfigMap", "a.yaml", "data:\n  r.yml: \"groups:\\n- rules:\\n  - expr: da_config_blast_radius_tenants_affected_count{effect=\\\"%s\\\"}\\n\"\n"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			text := searchableText(t, tc.file, []byte(fmt.Sprintf(tc.body, good)))
			if checked, bad := undeclaredBlastValues(tc.file, text); checked == 0 || len(bad) != 0 {
				t.Errorf("declared value %q: checked=%d bad=%v, want it read and accepted", good, checked, bad)
			}
			text = searchableText(t, tc.file, []byte(fmt.Sprintf(tc.body, "no-such-effect")))
			if _, bad := undeclaredBlastValues(tc.file, text); len(bad) == 0 {
				t.Error("undeclared value was not reported")
			}
		})
	}
}
