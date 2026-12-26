// Package tenantdoc opens one tenant's block of a conf.d tenant file for a
// comment-preserving edit: the file is decoded into yaml.v3 nodes, only the
// tenant's keys an edit names are changed, and the same tree is re-encoded.
// A struct round-trip would drop every comment of the file.
package tenantdoc

import (
	"encoding/json"
	"fmt"
	"sort"
	"strings"

	"gopkg.in/yaml.v3"

	"github.com/vencil/threshold-exporter/pkg/confedit"
)

// Doc is a decoded tenant file with the block of one tenant.
type Doc struct {
	doc yaml.Node
	// Tenant is the mapping node at tenants.<id>.
	Tenant *yaml.Node
}

// Open decodes rawYAML and finds tenants.<tenantID>. A tenant declared with
// no value (`t-a:`) is an empty mapping.
func Open(rawYAML, tenantID string) (*Doc, error) {
	d := &Doc{}
	if err := yaml.Unmarshal([]byte(rawYAML), &d.doc); err != nil {
		return nil, fmt.Errorf("parse tenant yaml: %w", err)
	}
	if d.doc.Kind != yaml.DocumentNode || len(d.doc.Content) == 0 {
		return nil, fmt.Errorf("tenant yaml is not a document")
	}
	root := d.doc.Content[0]
	if root.Kind != yaml.MappingNode {
		return nil, fmt.Errorf("tenant yaml root is not a mapping")
	}
	tenants := confedit.MapValue(root, "tenants")
	if tenants == nil || tenants.Kind != yaml.MappingNode {
		return nil, fmt.Errorf("tenant yaml has no `tenants:` mapping")
	}
	d.Tenant = confedit.MapValue(tenants, tenantID)
	if d.Tenant != nil && d.Tenant.Kind == yaml.ScalarNode && d.Tenant.ShortTag() == "!!null" {
		d.Tenant.Kind, d.Tenant.Tag, d.Tenant.Value, d.Tenant.Style = yaml.MappingNode, "!!map", "", 0
	}
	if d.Tenant == nil || d.Tenant.Kind != yaml.MappingNode {
		return nil, fmt.Errorf("tenant yaml has no `tenants.%s` mapping", tenantID)
	}
	if len(d.Tenant.Content) == 0 {
		d.Tenant.Style = 0 // `t-a: {}`: what is added goes in as a block
	}
	return d, nil
}

// Encode re-encodes the file. confedit.Encode: implicit tags cleared, the
// platform's 2-space conf.d indent, under which a file round-trips
// unchanged. A file authored with another indent (e.g. 4-space) is re-emitted
// at 2 spaces — comments survive, but the whole file reflows to convention.
func (d *Doc) Encode() (string, error) {
	out, err := confedit.Encode(&d.doc)
	if err != nil {
		return "", fmt.Errorf("re-encode tenant yaml: %w", err)
	}
	return string(out), nil
}

// KeyNode is a mapping key written plain.
func KeyNode(k string) *yaml.Node {
	return &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!str", Value: k}
}

// ValueNode renders a decoded value. Every string is quoted or a block
// (#2903), whatever it holds: a plain scalar is read by each YAML reader by
// its own rules (`1:20` is an integer to PyYAML, `2001-12-14t21:59:43` a
// datetime), so only a quoted one or a block scalar is a string to all of
// them. A string with a line break is a literal block (`|`), so a diff shows
// its lines, when that block reads back as the same text; any other string
// is double-quoted (confedit.BlockStringNode, the one writer's rule). Numbers
// and bools encode as their type, mapping keys sorted.
func ValueNode(v any) *yaml.Node {
	switch t := v.(type) {
	case string:
		return confedit.BlockStringNode(t)
	case json.Number:
		tag := "!!int"
		if strings.ContainsAny(t.String(), ".eE") {
			tag = "!!float"
		}
		return &yaml.Node{Kind: yaml.ScalarNode, Tag: tag, Value: t.String()}
	case map[string]any:
		keys := make([]string, 0, len(t))
		for k := range t {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		n := &yaml.Node{Kind: yaml.MappingNode, Tag: "!!map"}
		for _, k := range keys {
			n.Content = append(n.Content, confedit.KeyNode(k), ValueNode(t[k]))
		}
		return n
	case []any:
		n := &yaml.Node{Kind: yaml.SequenceNode, Tag: "!!seq"}
		for _, e := range t {
			n.Content = append(n.Content, ValueNode(e))
		}
		return n
	}
	var n yaml.Node
	_ = n.Encode(v) // numbers / bools / null
	return &n
}
