package main

import (
	"errors"
	"fmt"
	"reflect"
	"strings"

	"github.com/prometheus/alertmanager/config"
	"go.yaml.in/yaml/v3"
)

// A quoted `null` or `~` the deployed Alertmanager cannot load.
//
// This module's go.yaml.in/yaml/v2 is newer than the deployed Alertmanager's:
// both consumers' libraries share one build list and Prometheus asks for the
// higher version. v2.4.5 changed one thing in how a config is read: before it,
// a scalar spelled `null` or `~` went round the field's own decoding
// (its UnmarshalYAML, the allocation of its pointer) even when quoted. The
// text was then stored as it is, which only a text field can take: a URL, a
// pointer to a secret or a Jira field refuses it, and a regular expression is
// left nil and panics later. config.Load here takes all of them, so they are
// refused after it.
//
// quoted_null_test.go runs every key of the config through both this module
// and tests/alertmanager-inhibit, which links the deployed Alertmanager with
// its own YAML library. It turns red when this refuses what that loads: once
// the deployed version carries the fix, this file is to be deleted.

// errQuotedNull is the refusal. ⛔ A constant: no text of the file.
var errQuotedNull = errors.New("a quoted `null` or `~` in a field that is not plain text: the deployed " +
	"Alertmanager fails to load it (write the value you mean, or leave the key out)")

// refuseQuotedNull returns errQuotedNull, with the line and the field, when
// *top*, a config config.Load accepts, holds such a value.
//
// It refuses one spelling the deployed version takes: after the non-specific
// tag, `! "null"`, whose mark the YAML node does not keep. Nobody writes it by
// accident, and the refusal says what to write.
func refuseQuotedNull(top *yaml.Node) error {
	w := quotedNulls{seen: map[typedNode]bool{}}
	return w.walk(top, reflect.TypeFor[config.Config](), "")
}

type typedNode struct {
	node *yaml.Node
	typ  reflect.Type
}

type quotedNulls struct {
	seen map[typedNode]bool // an anchor is read once per type it is used as
}

// walk checks *node*, read as a *t*. *path* is where it is, in Alertmanager's
// own field names and places in lists: of a map's key it says only `{}`, as
// that is text of the file.
func (w *quotedNulls) walk(node *yaml.Node, t reflect.Type, path string) error {
	n := deref(node)
	if n == nil || w.seen[typedNode{n, t}] {
		return nil
	}
	w.seen[typedNode{n, t}] = true
	if isQuotedNull(n) {
		if t.Kind() == reflect.String || t.Kind() == reflect.Interface {
			return nil
		}
		return fmt.Errorf("line %d: %s: %w", n.Line, strings.TrimPrefix(path, "."), errQuotedNull)
	}
	for t.Kind() == reflect.Pointer {
		t = t.Elem()
	}
	switch {
	case n.Kind == yaml.SequenceNode && t.Kind() == reflect.Slice:
		for i, item := range n.Content {
			if err := w.walk(item, t.Elem(), fmt.Sprintf("%s[%d]", path, i)); err != nil {
				return err
			}
		}
	case n.Kind == yaml.MappingNode && (t.Kind() == reflect.Struct || t.Kind() == reflect.Map):
		return w.mapping(n, t, path)
	}
	return nil
}

// mapping checks every value *n* writes or merges in, not the one that wins:
// go-yaml v2 decodes each in turn into the same field, so one that a later key
// or an earlier `<<` overrides fails the load too.
func (w *quotedNulls) mapping(n *yaml.Node, t reflect.Type, path string) error {
	for i := 0; i+1 < len(n.Content); i += 2 {
		k, v := n.Content[i], n.Content[i+1]
		if isMerge(k) {
			sources, err := mergeSources(v)
			if err != nil {
				return err
			}
			for _, src := range sources {
				if err := w.walk(src, t, path); err != nil {
					return err
				}
			}
			continue
		}
		key := deref(k).Value
		child, ok := yamlFieldType(t, key)
		if !ok {
			continue
		}
		at := path + "." + key
		if t.Kind() == reflect.Map {
			at = path + "{}"
		}
		if err := w.walk(v, child, at); err != nil {
			return err
		}
	}
	return nil
}

// isQuotedNull is a scalar spelled `null` or `~` that YAML reads as text
// because of how it is written (quotes, a block scalar), not by a tag: a
// tagged one is read by its tag in both versions.
func isQuotedNull(n *yaml.Node) bool {
	const text = yaml.DoubleQuotedStyle | yaml.SingleQuotedStyle | yaml.LiteralStyle | yaml.FoldedStyle
	return n.Kind == yaml.ScalarNode && n.Style&text != 0 && n.Style&yaml.TaggedStyle == 0 &&
		(n.Value == "null" || n.Value == "~")
}

// yamlFieldType is the type go-yaml decodes the key *key* of *t* into: a
// map's element, or the struct field of that yaml key, through `,inline`
// ones.
func yamlFieldType(t reflect.Type, key string) (reflect.Type, bool) {
	if t.Kind() == reflect.Map {
		return t.Elem(), true
	}
	var rest reflect.Type
	for i := range t.NumField() {
		f := t.Field(i)
		if !f.IsExported() {
			continue
		}
		name, opts := tagParts(f.Tag.Get("yaml"))
		if name == "-" {
			continue
		}
		if has(opts, "inline") {
			in := f.Type
			for in.Kind() == reflect.Pointer {
				in = in.Elem()
			}
			if in.Kind() == reflect.Map {
				rest = in.Elem()
			} else if got, ok := yamlFieldType(in, key); ok {
				return got, true
			}
			continue
		}
		if name == "" {
			name = strings.ToLower(f.Name)
		}
		if name == key {
			return f.Type, true
		}
	}
	return rest, rest != nil
}
