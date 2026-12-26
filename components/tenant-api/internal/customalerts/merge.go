// Package customalerts performs comment-preserving, AST-level edits of a
// tenant's `_custom_alerts` list inside its (human-authored) GitOps
// tenant.yaml (ADR-105 §3, #741).
//
// The cardinal rule (review Reef 1 — "YAML comments wipeout"): NEVER do a
// struct round-trip (`yaml.Unmarshal(file,&T)` → mutate → `yaml.Marshal`),
// which silently destroys every comment, blank line, and custom indentation
// an SRE put in the file. Instead we walk the yaml.v3 document Node tree,
// surgically replace (or delete) ONLY the `_custom_alerts` value node, and
// re-encode — leaving the rest of the tree (and its comments) intact.
//
// Empty input deletes the key entirely (review Reef 2 — no `_custom_alerts: []`
// debris).
package customalerts

import (
	"fmt"
	"sort"

	"gopkg.in/yaml.v3"

	"github.com/vencil/threshold-exporter/pkg/confedit"
	"github.com/vencil/threshold-exporter/pkg/config"

	"github.com/vencil/tenant-api/internal/tenantdoc"
)

// MergeCustomAlerts replaces the `tenants.<tenantID>._custom_alerts` sequence
// in rawYAML with recipes (or deletes the key if recipes is empty), preserving
// the rest of the document — including comments — via yaml.Node surgery.
//
// recipes is the desired full list (the client owns the array; this is a
// collection-replace, not a per-item merge).
func MergeCustomAlerts(rawYAML, tenantID string, recipes []map[string]any) (string, error) {
	doc, err := tenantdoc.Open(rawYAML, tenantID)
	if err != nil {
		return "", err
	}

	const key = confedit.CustomAlertsKey
	if len(recipes) == 0 {
		// Reef 2: delete the key + value pair entirely, leaving no debris.
		confedit.DeleteMapValue(doc.Tenant, key)
	} else {
		// Build the replacement sequence with CANONICAL key order + quoting —
		// a raw map encode would alphabetise keys (metric/name/recipe…) and
		// drop the source's quotes on `value:severity`, producing churny,
		// non-hand-written-looking diffs. Order + style are emission quality.
		seq := &yaml.Node{Kind: yaml.SequenceNode, Tag: "!!seq"}
		for _, r := range recipes {
			seq.Content = append(seq.Content, recipeNode(r))
		}
		confedit.SetMapValue(doc.Tenant, key, seq)
	}

	return doc.Encode()
}

// recipeFieldOrder is the canonical emission order for a recipe's keys —
// logical (recipe → identity → metric(s) → params → routing), from the recipe
// contract the exporter embeds (config.RecipeFieldOrder, #3229). Keys not
// listed are appended after (sorted) so a future schema field is never
// silently dropped.
var recipeFieldOrder = config.RecipeFieldOrder()

// recipeNode builds an ordered, properly-quoted mapping node for one recipe.
func recipeNode(r map[string]any) *yaml.Node {
	m := &yaml.Node{Kind: yaml.MappingNode, Tag: "!!map"}
	emit := func(k string) {
		v, ok := r[k]
		if !ok {
			return
		}
		m.Content = append(m.Content,
			tenantdoc.KeyNode(k), tenantdoc.ValueNode(v))
	}
	seen := map[string]bool{}
	for _, k := range recipeFieldOrder {
		if _, ok := r[k]; ok {
			emit(k)
			seen[k] = true
		}
	}
	// Forward-safety: any key not in the canonical order (e.g. a future schema
	// field) still gets emitted, sorted, rather than dropped.
	var extra []string
	for k := range r {
		if !seen[k] {
			extra = append(extra, k)
		}
	}
	sort.Strings(extra)
	for _, k := range extra {
		emit(k)
	}
	return m
}

// stringTypedContractFields are the recipe fields whose authored TEXT is
// read as written and therefore MUST arrive as JSON strings (schema type:
// string): quantile (#1017, enters the recipe_id slug) and objective
// (ADR-105 §11, read by the exporter's resolver and the custom-alert compiler,
// both pkg/config, #3229). The map value is the example quoted in the violation message;
// both come from the recipe contract (config.RecipeQuotedTextFields, #3229).
var stringTypedContractFields, stringTypedContractFieldNames = config.RecipeQuotedTextFields()

// StringTypedFieldViolations rejects any recipe whose string-typed contract
// field (quantile, objective — see stringTypedContractFields) arrives as a
// non-string JSON value (number/bool/null) — one violation per offending
// field, carrying the same `_custom_alerts[N]` locator prefix the write
// preflight validator uses so the portal modal can point at the offending card.
//
// WHY reject instead of normalise (#1017): the field TEXT is what the
// exporter and the compiler read. A JSON number has already lost its authored
// text (0.990 → float64 → "0.99"), and tenantdoc.ValueNode would emit it as a BARE YAML
// scalar — which YAML dialects disagree on (YAML 1.1 readers such as PyYAML
// read a dotless exponent like 95e-2 as a string, yaml.v3 as a float), so a
// reader of the file other than pkg/config can see another recipe than the
// one compiled. The schema is string-only
// (tenant-config.schema.json), so the write plane fails loud here, symmetric
// with the conf.d schema CI gate (check_confd_schema.py).
func StringTypedFieldViolations(recipes []map[string]any) []string {
	var viol []string
	for i, r := range recipes {
		for _, field := range stringTypedContractFieldNames { // sorted: deterministic order
			v, present := r[field]
			if !present {
				continue
			}
			if _, ok := v.(string); ok {
				continue
			}
			name, _ := r["name"].(string)
			viol = append(viol, fmt.Sprintf(
				"_custom_alerts[%d] (name %q): %s must be a JSON string (e.g. %s), got %T — "+
					"the %s text is read as written; a number has lost that text and a bare "+
					"YAML number is read differently by YAML dialects (#1017)",
				i, name, field, stringTypedContractFields[field], v, field))
		}
	}
	return viol
}
