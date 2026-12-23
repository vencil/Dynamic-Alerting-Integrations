//config:layer value

package config

// custom_alert_render.go — the compiled custom-alert pack as the rule file
// Prometheus loads. ⛔ The one serialisation: `da-guard compile-custom-alerts`
// hands this text to da-tools, and `da-guard confd-split` puts it into the
// ConfigMap it writes beside the shards. No other code dumps the groups.

import (
	"bytes"
	"fmt"
	"sort"
	"strings"

	yamlv3 "gopkg.in/yaml.v3"
)

// EmptyRulesYAML is the rule file of a pack with no rules: a file Prometheus
// loads as holding none, so applying it takes the previous rules away.
const EmptyRulesYAML = "groups: []\n"

// RulesYAML is the pack as a rule file: `groups:` in pack order, a multi-line
// expr as a block scalar, and each declaration (Declarations) as a comment
// directly above the rule it names, where check_cluster_identity.py reads it
// (a rule has no field for one). A declaration naming a rule the pack does not
// record is an error: it would otherwise be dropped without a word.
func (p CustomAlertPack) RulesYAML() ([]byte, error) {
	if len(p.Groups) == 0 {
		if len(p.Declarations) > 0 {
			return nil, fmt.Errorf("custom-alert pack: %d declaration(s) and no rule", len(p.Declarations))
		}
		return []byte(EmptyRulesYAML), nil
	}
	placed := map[string]bool{}
	groups := &yamlv3.Node{Kind: yamlv3.SequenceNode}
	for _, g := range p.Groups {
		n, err := p.ruleNode(g, placed)
		if err != nil {
			return nil, err
		}
		groups.Content = append(groups.Content, n)
	}
	var missing []string
	for name := range p.Declarations {
		if !placed[name] {
			missing = append(missing, name)
		}
	}
	if len(missing) > 0 {
		sort.Strings(missing)
		return nil, fmt.Errorf("custom-alert pack: declaration(s) for rule(s) it does not record: %s",
			strings.Join(missing, ", "))
	}
	root := &yamlv3.Node{Kind: yamlv3.MappingNode, Content: []*yamlv3.Node{stringNode("groups"), groups}}
	var buf bytes.Buffer
	enc := yamlv3.NewEncoder(&buf)
	enc.SetIndent(2)
	if err := enc.Encode(root); err != nil {
		return nil, err
	}
	if err := enc.Close(); err != nil {
		return nil, err
	}
	return buf.Bytes(), nil
}

// ruleNode is v — the ordered maps, lists and strings CompileCustomAlertPack
// builds — as a YAML node. Another type is an error, not a guess at its text.
func (p CustomAlertPack) ruleNode(v any, placed map[string]bool) (*yamlv3.Node, error) {
	switch v := v.(type) {
	case string:
		return stringNode(v), nil
	case []any:
		n := &yamlv3.Node{Kind: yamlv3.SequenceNode}
		for _, item := range v {
			c, err := p.ruleNode(item, placed)
			if err != nil {
				return nil, err
			}
			n.Content = append(n.Content, c)
		}
		return n, nil
	case orderedMap:
		n := &yamlv3.Node{Kind: yamlv3.MappingNode}
		for _, kv := range v {
			c, err := p.ruleNode(kv.Value, placed)
			if err != nil {
				return nil, err
			}
			n.Content = append(n.Content, stringNode(kv.Key), c)
		}
		if name, ok := v.get("record").(string); ok {
			if text := p.Declarations[name]; text != "" {
				n.HeadComment = "# " + text
				placed[name] = true
			}
		}
		return n, nil
	default:
		return nil, fmt.Errorf("custom-alert pack: a value of type %T", v)
	}
}

// stringNode is s as a string scalar: tagged, so a text another YAML type
// would claim ("0", "true") is quoted, and a block scalar over several lines.
func stringNode(s string) *yamlv3.Node {
	n := &yamlv3.Node{Kind: yamlv3.ScalarNode, Tag: "!!str", Value: s}
	if strings.Contains(s, "\n") {
		n.Style = yamlv3.LiteralStyle
	}
	return n
}

// EachExpr calls f with the name (record or alert) and expr of every rule of
// the pack, in pack order, and stops at f's first error.
func (p CustomAlertPack) EachExpr(f func(rule, expr string) error) error {
	var walk func(v any) error
	walk = func(v any) error {
		switch v := v.(type) {
		case []any:
			for _, item := range v {
				if err := walk(item); err != nil {
					return err
				}
			}
		case orderedMap:
			if expr, ok := v.get("expr").(string); ok {
				name, ok := v.get("record").(string)
				if !ok {
					name, _ = v.get("alert").(string)
				}
				return f(name, expr)
			}
			for _, kv := range v {
				if err := walk(kv.Value); err != nil {
					return err
				}
			}
		}
		return nil
	}
	for _, g := range p.Groups {
		if err := walk(g); err != nil {
			return err
		}
	}
	return nil
}
