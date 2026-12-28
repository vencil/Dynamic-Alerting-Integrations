package config

import (
	"bytes"
	"io"
	"log"
	"reflect"
	"strings"
	"testing"
)

func nsTree(entries map[string]string, tenants ...string) *ThresholdConfig {
	c := &ThresholdConfig{NamespaceTenants: entries, Tenants: map[string]map[string]ScheduledValue{}}
	for _, id := range tenants {
		c.Tenants[id] = map[string]ScheduledValue{}
	}
	return c
}

func TestResolveTenantNamespaces(t *testing.T) {
	t.Parallel()
	for name, tc := range map[string]struct {
		c    *ThresholdConfig
		want []TenantNamespace
		// problems: namespace → displaced
		problems map[string]bool
	}{
		"nothing written: the namespace named like the id": {
			c: nsTree(nil, "a", "b"), want: []TenantNamespace{{"a", "a"}, {"b", "b"}}},
		"several namespaces replace the default": {
			c:    nsTree(map[string]string{"shop-read": "shop", "shop-write": "shop"}, "shop", "b"),
			want: []TenantNamespace{{"b", "b"}, {"shop", "shop-read"}, {"shop", "shop-write"}}},
		"the default namespace can be kept by writing it": {
			c:    nsTree(map[string]string{"shop": "shop", "shop-x": "shop"}, "shop"),
			want: []TenantNamespace{{"shop", "shop"}, {"shop", "shop-x"}}},
		"a namespace named like a tenant goes to the one written": {
			c: nsTree(map[string]string{"b": "a"}, "a", "b"), want: []TenantNamespace{{"a", "b"}},
			problems: map[string]bool{"b": true}},
		"two tenants swap": {
			c: nsTree(map[string]string{"b": "a", "a": "b"}, "a", "b"), want: []TenantNamespace{{"a", "b"}, {"b", "a"}}},
		"an undeclared tenant gets nothing, and nobody gets the namespace": {
			c: nsTree(map[string]string{"b": "typo"}, "b"), want: nil, problems: map[string]bool{"b": false}},
		"an entry that is not read still ends the default": {
			c: nsTree(map[string]string{"Shop_Read": "shop"}, "shop"), want: nil, problems: map[string]bool{"Shop_Read": false}},
		"no value": {
			c: nsTree(map[string]string{"x": ""}, "a"), want: []TenantNamespace{{"a", "a"}}, problems: map[string]bool{"x": false}},
	} {
		got := tc.c.ResolveTenantNamespaces()
		if len(got) != len(tc.want) || (len(got) > 0 && !reflect.DeepEqual(got, tc.want)) {
			t.Errorf("%s: got %v, want %v", name, got, tc.want)
		}
		seen := map[string]bool{}
		for _, r := range got {
			if seen[r.Namespace] {
				t.Errorf("%s: namespace %s has two tenants", name, r.Namespace)
			}
			seen[r.Namespace] = true
		}
		problems := map[string]bool{}
		for _, p := range tc.c.NamespaceTenantProblems() {
			problems[p.Namespace] = p.Displaced
		}
		if len(problems) != len(tc.problems) || (len(problems) > 0 && !reflect.DeepEqual(problems, tc.problems)) {
			t.Errorf("%s: problems %v, want %v", name, problems, tc.problems)
		}
	}
}

// A config narrowed to one tenant answers for it as the whole tree does.
func TestResolveTenantNamespacesNarrowed(t *testing.T) {
	t.Parallel()
	whole := nsTree(map[string]string{"b": "a"}, "a", "b")
	only := whole.OnlyTenants([]string{"a"})
	if got, want := only.ResolveTenantNamespaces(), []TenantNamespace{{"a", "b"}}; !reflect.DeepEqual(got, want) {
		t.Errorf("got %v, want %v", got, want)
	}
	only = whole.OnlyTenants([]string{"b"})
	if got := only.ResolveTenantNamespaces(); len(got) != 0 {
		t.Errorf("b's namespace went to a, yet narrowed to b it is served: %v", got)
	}
}

// ⛔ The isolation boundary: only the defaults carrier may claim a namespace.
func TestNamespaceTenantsOnlyFromTheCarrier(t *testing.T) {
	t.Parallel()
	for file, kept := range map[string]bool{"_defaults.yaml": true, "_profiles.yaml": false, "tx.yaml": false, "team/tx.yaml": false} {
		partial, err := ParseConfigFile([]byte("namespace_tenants:\n  b: tx\n"))
		if err != nil {
			t.Fatal(err)
		}
		var buf bytes.Buffer
		applyBoundaryRules(file, &partial, log.New(&buf, "", 0))
		if (len(partial.NamespaceTenants) == 1) != kept {
			t.Errorf("%s: namespace_tenants kept = %v, want %v", file, partial.NamespaceTenants, kept)
		}
		if kept == strings.Contains(buf.String(), "namespace_tenants found in "+file) {
			t.Errorf("%s: log %q", file, buf.String())
		}
	}
}

func TestNamespaceTenantsRepeatedKeyFailsTheFile(t *testing.T) {
	t.Parallel()
	if _, err := ParseConfigFile([]byte("namespace_tenants:\n  b: x\n  b: y\n")); err == nil {
		t.Error("a namespace written twice was accepted")
	}
}

func TestWarnNamespaceTenants(t *testing.T) {
	t.Parallel()
	var buf bytes.Buffer
	WarnNamespaceTenants(nsTree(map[string]string{"x": "gone", "b": "a"}, "a", "b"), log.New(&buf, "", 0))
	if n := strings.Count(buf.String(), "WARN: namespace_tenants: entry"); n != 2 {
		t.Errorf("%d lines, want 2:\n%s", n, buf.String())
	}
	WarnNamespaceTenants(nsTree(nil, "a"), log.New(io.Discard, "", 0))
}

// A row of the wrong type is that row's problem: the file's thresholds and
// its other rows stay.
func TestNamespaceTenantsRowOfTheWrongType(t *testing.T) {
	t.Parallel()
	c, err := ParseConfigFile([]byte("defaults:\n  mysql_connections: 80\nnamespace_tenants:\n" +
		"  shop-write: shop\n  shop-read: [shop]\n  shop-map: {a: b}\n  shop-null:\n"))
	if err != nil {
		t.Fatal(err)
	}
	if c.Defaults["mysql_connections"] != 80 {
		t.Errorf("defaults lost: %v", c.Defaults)
	}
	c.Tenants = map[string]map[string]ScheduledValue{"shop": {}}
	if got, want := c.ResolveTenantNamespaces(), []TenantNamespace{{"shop", "shop-write"}}; !reflect.DeepEqual(got, want) {
		t.Errorf("got %v, want %v", got, want)
	}
	var unread []string
	for _, p := range c.NamespaceTenantProblems() {
		unread = append(unread, p.Namespace)
	}
	if want := []string{"shop-map", "shop-null", "shop-read"}; !reflect.DeepEqual(unread, want) {
		t.Errorf("unread %v, want %v", unread, want)
	}
	if _, err := ParseConfigFile([]byte("namespace_tenants:\n  b: x\n  b: y\n")); err == nil {
		t.Error("a namespace written twice must fail the file")
	}
}
