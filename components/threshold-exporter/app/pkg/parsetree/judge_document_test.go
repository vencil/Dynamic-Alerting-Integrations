package parsetree

// JudgeDocument hands pkg/config's decode entries the document it parsed, so
// they decode it instead of parsing the bytes again (#4535). That is the
// same input only if the node is yaml.Unmarshal's: over every corpus row and
// the shapes below, a file JudgeDocument reads yields a node deep-equal to
// yaml.Unmarshal(data, &doc)'s, or nil exactly where that node holds no
// document; and its verdict is Judge's.

import (
	"reflect"
	"testing"

	"gopkg.in/yaml.v3"
)

func assertJudgeDocumentIsUnmarshal(t *testing.T, where string, data []byte) {
	t.Helper()
	doc, bad := JudgeDocument(data)
	want := Judge(data)
	switch {
	case (bad == nil) != (want == nil):
		t.Errorf("%s: JudgeDocument %v, Judge %v", where, bad, want)
		return
	case bad != nil:
		if *bad != *want {
			t.Errorf("%s: JudgeDocument %+v, Judge %+v", where, *bad, *want)
		}
		if doc != nil {
			t.Errorf("%s: a refused file handed over a document", where)
		}
		return
	}
	var u yaml.Node
	if err := yaml.Unmarshal(data, &u); err != nil {
		t.Errorf("%s: read by parse-tree, refused by yaml.Unmarshal: %v", where, err)
		return
	}
	if doc == nil {
		// No document: the decode entry parses the bytes itself, so only
		// a node that holds nothing may be left out.
		if u.Kind != 0 && len(u.Content) != 0 {
			t.Errorf("%s: no document handed over, yaml.Unmarshal reads %v", where, u.Content[0].Kind)
		}
		return
	}
	if !reflect.DeepEqual(*doc, u) {
		t.Errorf("%s: the handed-over node differs from yaml.Unmarshal's", where)
	}
}

func TestJudgeDocumentIsUnmarshalsNode(t *testing.T) {
	t.Parallel()
	c, docs, _ := loadCorpus(t)
	for _, r := range c.Rows {
		assertJudgeDocumentIsUnmarshal(t, "row "+r.Name, fileBytes(t, "row "+r.Name, r))
	}
	for _, r := range c.MergeKeyRows {
		src := docs[r.ID]
		r.Doc, r.Encoding = src.Doc, src.Encoding
		assertJudgeDocumentIsUnmarshal(t, "merge_key row "+r.ID, fileBytes(t, "merge_key row "+r.ID, r))
	}
	for name, doc := range map[string]string{
		"empty":                 "",
		"comments only":         "# a\n# b\n",
		"null document":         "~\n",
		"document marker alone": "---\n",
		"marker and comment":    "---\n# c\n",
		"byte order mark":       "\ufefftenants:\n  t1:\n    x: \"80\"\n",
		"plain tenant":          "tenants:\n  t1:\n    x: \"80\"\n    _metadata: {owner: a}\n",
		"anchor and alias":      "a: &a {x: 1}\nb: *a\n",
		"inline merge":          "a:\n  <<: {x: 1}\n  x: 2\n",
		"block scalars":         "a: |\n  one\n  two\nb: >-\n  folded\n  text\n",
		"comments kept":         "# head\na: 1 # line\n# foot\n",
		"flow and quotes":       "a: ['x', \"y\", z]\nb: {'k': \"v\"}\n",
		"explicit tags":         "a: !!str 1\nb: !!int \"2\"\n",
		"defaults block":        "defaults:\n  mysql_connections: 80\ntenants:\n  t1:\n    mysql_connections: \"90\"\n",
	} {
		assertJudgeDocumentIsUnmarshal(t, name, []byte(doc))
	}
}
