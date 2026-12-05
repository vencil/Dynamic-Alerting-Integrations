package logprojection

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"strconv"
	"strings"

	"github.com/vencil/threshold-exporter/pkg/tenantid"
	"gopkg.in/yaml.v3"
)

// The placeholders a template carries (helm/vector renders the template; this
// package fills it). The template holds every line of VRL and every routing
// condition; Render only puts data where these stand.
const (
	// PlaceholderAccountMap stands, inside a string, for the tenant_id →
	// AccountID map as a JSON object (a VRL object literal):
	// {"tenant-a":1000,"tenant-b":1001}.
	PlaceholderAccountMap = "__DA_ACCOUNT_MAP__"
	// PlaceholderVisibleMap stands, inside a string, for the tenant_id →
	// selected fields map of the tenants that made a selection, as a JSON
	// object: {"tenant-b":["status","path"]}.
	PlaceholderVisibleMap = "__DA_VISIBLE_MAP__"
	// PlaceholderAccountID, in the KEY of a mapping entry, makes that entry
	// one per projected tenant: the entry is repeated, in AccountID order,
	// with the placeholder replaced by the tenant's AccountID in the key and
	// in every string beneath it. With no projected tenant the entry is
	// dropped. Anywhere else it is an error.
	PlaceholderAccountID = "__DA_ACCOUNT_ID__"
	// PlaceholderConfigHash stands, exactly once and inside a string, for
	// the hash of the config it is in (ConfigHash). The template puts it in
	// a metric Vector exports, so a Vector pod tells which config it runs:
	// Vector keeps running its old config when a new one cannot be loaded,
	// and counts no failed reload.
	PlaceholderConfigHash = "__DA_CONFIG_HASH__"
)

// placeholderPrefix starts every placeholder; one left in the output is an
// error (a misspelt placeholder would otherwise reach Vector as text).
const placeholderPrefix = "__DA_"

// Render fills ps into the template (a YAML document) and returns the config
// with its hash (ConfigHash). It refuses a template that does not carry
// PlaceholderAccountMap, a per-tenant entry and PlaceholderConfigHash once,
// so a template from another chart, or a broken one, never reaches Vector as
// a configuration without any tenant routing in it, or as one no Vector pod
// can be seen to run.
func Render(template []byte, ps []Projection) (config []byte, hash string, err error) {
	out, err := render(template, ps)
	if err != nil {
		return nil, "", err
	}
	hash = ConfigHash(out)
	return bytes.Replace(out, []byte(PlaceholderConfigHash), []byte(hash), 1), hash, nil
}

// ConfigHash is the hash of a rendered config, taken while
// PlaceholderConfigHash still stands in it: the first 16 hex digits of its
// SHA-256. Equal inputs give equal configs and equal hashes.
func ConfigHash(withPlaceholder []byte) string {
	sum := sha256.Sum256(withPlaceholder)
	return hex.EncodeToString(sum[:])[:16]
}

func render(template []byte, ps []Projection) ([]byte, error) {
	var doc yaml.Node
	if err := yaml.Unmarshal(template, &doc); err != nil {
		return nil, fmt.Errorf("template: %w", err)
	}
	if doc.Kind != yaml.DocumentNode || len(doc.Content) != 1 || doc.Content[0].Kind != yaml.MappingNode {
		return nil, fmt.Errorf("template: not one YAML mapping")
	}
	accountMap, visibleMap, err := dataMaps(ps)
	if err != nil {
		return nil, err
	}
	r := &renderer{accountMap: accountMap, visibleMap: visibleMap, ps: ps}
	if err := r.walk(doc.Content[0]); err != nil {
		return nil, err
	}
	if !r.sawAccountMap {
		return nil, fmt.Errorf("template: no %s", PlaceholderAccountMap)
	}
	if !r.sawPerTenant {
		return nil, fmt.Errorf("template: no entry whose key holds %s", PlaceholderAccountID)
	}
	if r.hashes != 1 {
		return nil, fmt.Errorf("template: %s stands %d times, not once", PlaceholderConfigHash, r.hashes)
	}
	var buf bytes.Buffer
	enc := yaml.NewEncoder(&buf)
	enc.SetIndent(2)
	if err := enc.Encode(&doc); err != nil {
		return nil, fmt.Errorf("render: %w", err)
	}
	if err := enc.Close(); err != nil {
		return nil, fmt.Errorf("render: %w", err)
	}
	out := buf.Bytes()
	// The hash placeholder is filled by Render, after this check.
	if rest := bytes.Replace(out, []byte(PlaceholderConfigHash), nil, 1); bytes.Contains(rest, []byte(placeholderPrefix)) {
		i := bytes.Index(rest, []byte(placeholderPrefix))
		end := i + len(placeholderPrefix) + 32
		if end > len(out) {
			end = len(out)
		}
		return nil, fmt.Errorf("template: placeholder left unfilled near %q", string(rest[i:end]))
	}
	return out, nil
}

// dataMaps is the two JSON objects, encoded, never pasted. A tenant id that
// breaks the tenant-id rule is refused here too (Compute already leaves such
// a tenant out): the text lands in a file Vector interpolates `$NAME` in.
func dataMaps(ps []Projection) (accountMap, visibleMap string, err error) {
	acct := make(map[string]uint32, len(ps))
	vis := map[string][]string{}
	for _, p := range ps {
		if !tenantid.Valid(p.TenantID) {
			return "", "", fmt.Errorf("tenant id %q breaks the tenant-id rule", p.TenantID)
		}
		acct[p.TenantID] = p.AccountID
		if p.VisibleFields != nil {
			vis[p.TenantID] = append([]string{}, *p.VisibleFields...)
		}
	}
	a, err := encodeJSON(acct)
	if err != nil {
		return "", "", err
	}
	v, err := encodeJSON(vis)
	if err != nil {
		return "", "", err
	}
	return a, v, nil
}

// encodeJSON is json.Marshal without the HTML escapes (`\u003c`), which are
// JSON but not VRL string syntax.
func encodeJSON(v any) (string, error) {
	var b bytes.Buffer
	enc := json.NewEncoder(&b)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(v); err != nil {
		return "", err
	}
	return strings.TrimSuffix(b.String(), "\n"), nil
}

type renderer struct {
	accountMap, visibleMap      string
	ps                          []Projection
	sawAccountMap, sawPerTenant bool
	hashes                      int
}

// walk fills n in place. A per-tenant entry is expanded where it stands.
func (r *renderer) walk(n *yaml.Node) error {
	switch n.Kind {
	case yaml.MappingNode:
		var out []*yaml.Node
		for i := 0; i+1 < len(n.Content); i += 2 {
			k, v := n.Content[i], n.Content[i+1]
			if strings.Contains(k.Value, PlaceholderAccountID) {
				r.sawPerTenant = true
				// The hash names the whole config, so it stands once outside
				// every per-tenant entry; inside one it would be counted once
				// per tenant and pass only with exactly one.
				if holds(k, PlaceholderConfigHash) || holds(v, PlaceholderConfigHash) {
					return fmt.Errorf("template: line %d: %s inside a per-tenant entry", k.Line, PlaceholderConfigHash)
				}
				for _, p := range r.ps {
					id := strconv.FormatUint(uint64(p.AccountID), 10)
					kk, vv := clone(k), clone(v)
					if err := replaceID(kk, id); err != nil {
						return err
					}
					if err := replaceID(vv, id); err != nil {
						return err
					}
					if err := r.walk(vv); err != nil {
						return err
					}
					out = append(out, kk, vv)
				}
				continue
			}
			if err := r.scalar(k); err != nil {
				return err
			}
			if err := r.walk(v); err != nil {
				return err
			}
			out = append(out, k, v)
		}
		seen := make(map[string]bool, len(out)/2)
		for i := 0; i < len(out); i += 2 {
			if seen[out[i].Value] {
				return fmt.Errorf("template: line %d: key %q twice after filling the per-tenant entries", n.Line, out[i].Value)
			}
			seen[out[i].Value] = true
		}
		n.Content = out
	case yaml.SequenceNode:
		for _, c := range n.Content {
			if err := r.walk(c); err != nil {
				return err
			}
		}
	case yaml.ScalarNode:
		return r.scalar(n)
	case yaml.AliasNode:
		return fmt.Errorf("template: line %d: an alias cannot be filled", n.Line)
	}
	return nil
}

func (r *renderer) scalar(n *yaml.Node) error {
	if n.Kind != yaml.ScalarNode {
		return nil
	}
	if strings.Contains(n.Value, PlaceholderAccountID) {
		return fmt.Errorf("template: line %d: %s outside a per-tenant entry", n.Line, PlaceholderAccountID)
	}
	if strings.Contains(n.Value, PlaceholderAccountMap) {
		r.sawAccountMap = true
		n.Value = strings.ReplaceAll(n.Value, PlaceholderAccountMap, r.accountMap)
	}
	n.Value = strings.ReplaceAll(n.Value, PlaceholderVisibleMap, r.visibleMap)
	r.hashes += strings.Count(n.Value, PlaceholderConfigHash)
	return nil
}

// holds reports whether s stands in any string of n.
func holds(n *yaml.Node, s string) bool {
	if strings.Contains(n.Value, s) {
		return true
	}
	for _, c := range n.Content {
		if holds(c, s) {
			return true
		}
	}
	return false
}

// replaceID puts id where PlaceholderAccountID stands in every string of n.
func replaceID(n *yaml.Node, id string) error {
	if n.Kind == yaml.AliasNode {
		return fmt.Errorf("template: line %d: an alias cannot be filled", n.Line)
	}
	n.Value = strings.ReplaceAll(n.Value, PlaceholderAccountID, id)
	for _, c := range n.Content {
		if err := replaceID(c, id); err != nil {
			return err
		}
	}
	return nil
}

func clone(n *yaml.Node) *yaml.Node {
	c := *n
	c.Content = make([]*yaml.Node, len(n.Content))
	for i, ch := range n.Content {
		c.Content[i] = clone(ch)
	}
	return &c
}
