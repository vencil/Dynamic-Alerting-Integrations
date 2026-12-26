// Package routingedit reads and rewrites a tenant's notification routing —
// `_routing_profile` and `_routing` — inside its tenant file, for GET and PUT
// /tenants/{id}/routing (ADR-203 §10).
//
// It knows nothing of what a routing means: which receiver types exist, which
// fields they take and what a profile supplies are the route generator's to
// judge. It knows two things about the text:
//
//   - A credential never leaves in the clear, not even to a caller who may
//     write. Where the file writes one out, Read puts a marker
//     `{"kept": "<JSON Pointer>"}` that says where in the stored `_routing`
//     the value is; a marker sent back is replaced by that value. The pointer,
//     not the position, says which value is meant, so routes can be reordered
//     or removed around it. A reference to a Kubernetes Secret names no
//     credential and is shown as written.
//   - What an edit leaves equal keeps its text and comments (reconcile).
package routingedit

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"reflect"
	"slices"
	"strconv"
	"strings"

	"gopkg.in/yaml.v3"

	"github.com/vencil/threshold-exporter/pkg/confedit"

	"github.com/vencil/tenant-api/internal/credmask"
	"github.com/vencil/tenant-api/internal/tenantdoc"
)

// The two keys of a tenant's routing.
const (
	ProfileKey = "_routing_profile"
	RoutingKey = "_routing"
)

// keptKey is the one key of a marker.
const keptKey = "kept"

// Routing is what a tenant's own file says about its routing. A nil Profile
// or Routing is a key the file does not have.
type Routing struct {
	Profile *string
	// Routing is the decoded `_routing`: a mapping, or whatever else is
	// written there (`disable`).
	Routing any
}

// ErrIndirection: the tenant's routing is written with an anchor, an alias
// or a merge key, or its profile is no plain value. It is neither read nor
// edited here: an alias can carry a credential into a field no rule by key
// name covers, and changing an anchor changes every place that uses it.
var ErrIndirection = errors.New("the tenant's routing uses a YAML anchor, alias or merge key, or its profile is not a plain value")

// checkDirect is ErrIndirection for a tenant's section that is one.
func checkDirect(tenant *yaml.Node) error {
	if confedit.MapValue(tenant, "<<") != nil {
		return ErrIndirection
	}
	if n := confedit.MapValue(tenant, ProfileKey); n != nil && (n.Kind != yaml.ScalarNode || n.Anchor != "") {
		return ErrIndirection
	}
	if n := confedit.MapValue(tenant, RoutingKey); n != nil && indirect(n) {
		return ErrIndirection
	}
	return nil
}

func indirect(n *yaml.Node) bool {
	return n.Kind == yaml.AliasNode || n.Anchor != "" || n.Tag == "!!merge" || slices.ContainsFunc(n.Content, indirect)
}

// Read is the routing rawYAML writes for tenantID, credentials included, or
// ErrIndirection.
func Read(rawYAML, tenantID string) (Routing, error) {
	d, err := tenantdoc.Open(rawYAML, tenantID)
	if err != nil {
		return Routing{}, err
	}
	if err := checkDirect(d.Tenant); err != nil {
		return Routing{}, err
	}
	var out Routing
	profile, err := decodeKey(d.Tenant, ProfileKey)
	if err != nil {
		return Routing{}, err
	}
	if profile != nil {
		s := fmt.Sprint(profile)
		out.Profile = &s
	}
	out.Routing, err = decodeKey(d.Tenant, RoutingKey)
	return out, err
}

func decodeKey(tenant *yaml.Node, key string) (any, error) {
	n := confedit.MapValue(tenant, key)
	if n == nil {
		return nil, nil
	}
	return decode(n)
}

// decode is n's value with every mapping keyed by strings, as JSON needs.
func decode(n *yaml.Node) (any, error) {
	var v any
	if err := n.Decode(&v); err != nil {
		return nil, fmt.Errorf("decode the tenant's routing: %w", err)
	}
	return stringKeys(v), nil
}

func stringKeys(v any) any {
	switch t := v.(type) {
	case map[string]any:
		for k, e := range t {
			t[k] = stringKeys(e)
		}
	case map[any]any:
		out := make(map[string]any, len(t))
		for k, e := range t {
			out[fmt.Sprint(k)] = stringKeys(e)
		}
		return out
	case []any:
		for i, e := range t {
			t[i] = stringKeys(e)
		}
	}
	return v
}

// MarkKept returns a copy of routing with every credential it writes out
// replaced by its marker.
func MarkKept(routing any) any { return markKept(routing, "") }

func markKept(v any, at string) any {
	switch t := v.(type) {
	case map[string]any:
		out := make(map[string]any, len(t))
		for k, e := range t {
			ptr := at + "/" + pointerEscaper.Replace(k)
			if credmask.IsCredentialKey(k) && e != nil && !isSecretRef(e) {
				out[k] = map[string]any{keptKey: ptr}
				continue
			}
			out[k] = markKept(e, ptr)
		}
		return out
	case []any:
		out := make([]any, len(t))
		for i, e := range t {
			out[i] = markKept(e, at+"/"+strconv.Itoa(i))
		}
		return out
	}
	return v
}

// isSecretRef reports whether v is `{secret: {key: …}}` or `{secret:
// {shared: …, key: …}}` and nothing else (tenant-config.schema.json
// secretRef): names, no credential.
func isSecretRef(v any) bool {
	m, ok := v.(map[string]any)
	if !ok || len(m) != 1 {
		return false
	}
	ref, ok := m["secret"].(map[string]any)
	if !ok || ref["key"] == nil {
		return false
	}
	for k, e := range ref {
		if _, text := e.(string); !text || (k != "key" && k != "shared") {
			return false
		}
	}
	return true
}

var (
	pointerEscaper   = strings.NewReplacer("~", "~0", "/", "~1")
	pointerUnescaper = strings.NewReplacer("~1", "/", "~0", "~")
)

// BodyError is a problem with the routing a caller sent, at Field.
type BodyError struct{ Field, Reason string }

func (e *BodyError) Error() string { return e.Field + ": " + e.Reason }

// Merge returns rawYAML with tenantID's routing replaced. A nil profile and
// a JSON null routing remove their key. The error is a *BodyError when it is
// about what the caller sent, else about the file (ErrIndirection included).
func Merge(rawYAML, tenantID string, profile *string, routing json.RawMessage) (string, error) {
	d, err := tenantdoc.Open(rawYAML, tenantID)
	if err != nil {
		return "", err
	}
	if err := checkDirect(d.Tenant); err != nil {
		return "", err
	}
	stored, err := decodeKey(d.Tenant, RoutingKey)
	if err != nil {
		return "", err
	}
	want, err := bodyNode(routing, stored)
	if err != nil {
		return "", err
	}
	if profile == nil {
		confedit.DeleteMapValue(d.Tenant, ProfileKey)
	} else {
		set(d.Tenant, ProfileKey, tenantdoc.ValueNode(*profile))
	}
	if isNull(want) {
		confedit.DeleteMapValue(d.Tenant, RoutingKey)
	} else {
		set(d.Tenant, RoutingKey, want)
	}
	return d.Encode()
}

func isNull(n *yaml.Node) bool {
	return n.Kind == yaml.ScalarNode && n.Tag == "!!null"
}

func set(m *yaml.Node, key string, want *yaml.Node) {
	if old := confedit.MapValue(m, key); old != nil {
		want = reconcile(old, want)
	}
	confedit.SetMapValue(m, key, want)
}

// reconcile is want written over old: every part whose value did not change
// is old's own node, so its spelling, comments and order stay.
func reconcile(old, want *yaml.Node) *yaml.Node {
	if sameValue(old, want) {
		return old
	}
	switch {
	case old.Kind == yaml.MappingNode && want.Kind == yaml.MappingNode:
		content := make([]*yaml.Node, 0, len(want.Content))
		for i := 0; i+1 < len(old.Content); i += 2 {
			if v := confedit.MapValue(want, old.Content[i].Value); v != nil {
				content = append(content, old.Content[i], reconcile(old.Content[i+1], v))
			}
		}
		for i := 0; i+1 < len(want.Content); i += 2 {
			if confedit.MapValue(old, want.Content[i].Value) == nil {
				content = append(content, want.Content[i], want.Content[i+1])
			}
		}
		old.Content = content
		return old
	case old.Kind == yaml.SequenceNode && want.Kind == yaml.SequenceNode:
		old.Content = reconcileItems(old.Content, want.Content)
		return old
	}
	want.HeadComment, want.LineComment, want.FootComment = old.HeadComment, old.LineComment, old.FootComment
	return want
}

// reconcileItems pairs each wanted item with an old one of the same value
// wherever it was (a reordered list), else, in a list of the same length,
// with the old one at its place. With items added or removed the place says
// nothing: another item's comments would move onto it.
func reconcileItems(old, want []*yaml.Node) []*yaml.Node {
	out := make([]*yaml.Node, len(want))
	used := make([]bool, len(old))
	for i, w := range want {
		for j, o := range old {
			if !used[j] && sameValue(o, w) {
				out[i], used[j] = o, true
				break
			}
		}
	}
	for i, w := range want {
		switch {
		case out[i] != nil:
		case len(old) == len(want) && !used[i]:
			out[i], used[i] = reconcile(old[i], w), true
		default:
			out[i] = w
		}
	}
	return out
}

func sameValue(a, b *yaml.Node) bool {
	x, errX := decode(a)
	y, errY := decode(b)
	return errX == nil && errY == nil && reflect.DeepEqual(x, y)
}

// bodyNode is the caller's `_routing` as nodes, its keys in the order sent,
// every marker replaced by the value it points at in stored.
func bodyNode(routing json.RawMessage, stored any) (*yaml.Node, error) {
	dec := json.NewDecoder(bytes.NewReader(routing))
	dec.UseNumber()
	return jsonNode(dec, stored, RoutingKey, false)
}

func jsonNode(dec *json.Decoder, stored any, field string, credential bool) (*yaml.Node, error) {
	tok, err := dec.Token()
	if err != nil {
		return nil, &BodyError{field, "is not JSON"}
	}
	switch tok {
	case json.Delim('['):
		n := &yaml.Node{Kind: yaml.SequenceNode, Tag: "!!seq"}
		for dec.More() {
			e, err := jsonNode(dec, stored, fmt.Sprintf("%s[%d]", field, len(n.Content)), false)
			if err != nil {
				return nil, err
			}
			n.Content = append(n.Content, e)
		}
		_, err := dec.Token()
		return n, err
	case json.Delim('{'):
		n := &yaml.Node{Kind: yaml.MappingNode, Tag: "!!map"}
		for dec.More() {
			t, err := dec.Token()
			if err != nil {
				return nil, &BodyError{field, "is not JSON"}
			}
			k, _ := t.(string)
			v, err := jsonNode(dec, stored, field+"."+k, credmask.IsCredentialKey(k))
			if err != nil {
				return nil, err
			}
			n.Content = append(n.Content, confedit.KeyNode(k), v)
		}
		if _, err := dec.Token(); err != nil {
			return nil, &BodyError{field, "is not JSON"}
		}
		ptr, marker := keptPointer(n)
		if marker && !credential || !marker && credential && looksKept(n) {
			return nil, &BodyError{field, `"kept" is a marker for a stored credential, sent back exactly as it was read, in the field it was read from or another credential field`}
		}
		if marker {
			v, ok := keptValue(stored, ptr)
			if !ok {
				return nil, &BodyError{field, "the stored value it keeps is not there any more; reload and enter the value again"}
			}
			return tenantdoc.ValueNode(v), nil
		}
		return n, nil
	}
	return tenantdoc.ValueNode(tok), nil
}

// keptPointer is the pointer of a marker node.
func keptPointer(n *yaml.Node) (string, bool) {
	if len(n.Content) != 2 || n.Content[0].Value != keptKey || n.Content[1].Kind != yaml.ScalarNode ||
		!strings.HasPrefix(n.Content[1].Value, "/") {
		return "", false
	}
	return n.Content[1].Value, true
}

// looksKept reports whether n has a plain value under the marker's key: a
// marker someone changed, not a mapping (of headers, say) with that key.
func looksKept(n *yaml.Node) bool {
	v := confedit.MapValue(n, keptKey)
	return v != nil && v.Kind == yaml.ScalarNode
}

// keptValue is the credential ptr points at in stored; false when nothing is
// there, or what is there is not one MarkKept marks.
func keptValue(stored any, ptr string) (any, bool) {
	parts := strings.Split(ptr[1:], "/")
	v := stored
	for i, p := range parts {
		p = pointerUnescaper.Replace(p)
		switch t := v.(type) {
		case map[string]any:
			e, ok := t[p]
			if !ok {
				return nil, false
			}
			v = e
		case []any:
			at, err := strconv.Atoi(p)
			if err != nil || at < 0 || at >= len(t) {
				return nil, false
			}
			v = t[at]
		default:
			return nil, false
		}
		if i == len(parts)-1 && !credmask.IsCredentialKey(p) {
			return nil, false
		}
	}
	return v, v != nil
}
