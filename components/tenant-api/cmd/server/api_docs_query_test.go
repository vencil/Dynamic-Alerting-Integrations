package main

// The query parameters of docs/ (the OpenAPI document swag writes) are
// generated from the routes' declarations (internal/apidoc): this test walks
// the router, so it is where they are written — `make api-docs` runs it with
// TENANT_API_WRITE_API_DOCS=1 after swag and gen-error-contract. Without it,
// the test fails while the committed docs differ from what it would write.

import (
	"bytes"
	"io/fs"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"testing"

	"github.com/go-chi/chi/v5"
	"sigs.k8s.io/yaml"

	"github.com/vencil/tenant-api/internal/apidoc"
	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/threshold-exporter/pkg/strictquery"
)

// writeAPIDocsEnv makes TestAPIDocsQueryParameters write docs/ instead of
// checking it.
const writeAPIDocsEnv = "TENANT_API_WRITE_API_DOCS"

// routeQueries is every route of the socket router (built with all its
// conditional routes) keyed as the OpenAPI document keys its operations:
// the method in lower case, the path without chi's trailing slash.
func routeQueries(t *testing.T) map[apidoc.Op]strictquery.Spec {
	t.Helper()
	out := map[apidoc.Op]strictquery.Spec{}
	err := chi.Walk(buildRouterAllRoutes(t), func(method, route string, h http.Handler, _ ...func(http.Handler) http.Handler) error {
		q, ok := h.(*handler.QueryRoute)
		if !ok {
			t.Errorf("%s %s: endpoint is not a handler.QueryRoute", method, route)
			return nil
		}
		if len(route) > 1 {
			route = strings.TrimSuffix(route, "/")
		}
		out[apidoc.Op{Method: strings.ToLower(method), Path: route}] = q.Spec
		return nil
	})
	if err != nil {
		t.Fatalf("chi.Walk: %v", err)
	}
	return out
}

func TestAPIDocsQueryParameters(t *testing.T) {
	// Not parallel: it may write docs/.
	routes := routeQueries(t)
	docs := filepath.Join("..", "..", "docs")
	want := map[string][]byte{}
	for _, n := range []string{"swagger.json", "docs.go"} {
		b, err := os.ReadFile(filepath.Join(docs, n))
		if err != nil {
			t.Fatal(err)
		}
		if want[n], err = apidoc.PatchQueryParams(b, routes, n, n == "docs.go"); err != nil {
			t.Fatal(err)
		}
	}
	y, err := yaml.JSONToYAML(want["swagger.json"])
	if err != nil {
		t.Fatal(err)
	}
	want["swagger.yaml"] = y

	write := os.Getenv(writeAPIDocsEnv) == "1"
	for n, b := range want {
		path := filepath.Join(docs, n)
		if write {
			if err := os.WriteFile(path, b, 0o644); err != nil {
				t.Fatal(err)
			}
			continue
		}
		got, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		if !bytes.Equal(got, b) {
			t.Errorf("docs/%s: its query parameters are not the routes' declarations; run `make api-docs`", n)
		}
	}
}

// queryAnnotation is a swag @Param of a query parameter: the routes declare
// those, and the document's are generated from the declarations.
var queryAnnotation = regexp.MustCompile(`@Param\s+\S+\s+query\s`)

func TestNoQueryParamAnnotations(t *testing.T) {
	t.Parallel()
	var found []string
	for _, root := range []string{filepath.Join("..", "..", "internal"), "."} {
		err := filepath.WalkDir(root, func(path string, d fs.DirEntry, err error) error {
			if err != nil || d.IsDir() || !strings.HasSuffix(path, ".go") {
				return err
			}
			b, err := os.ReadFile(path)
			if err != nil {
				return err
			}
			for i, line := range strings.Split(string(b), "\n") {
				if queryAnnotation.MatchString(line) {
					found = append(found, path+":"+strconv.Itoa(i+1))
				}
			}
			return nil
		})
		if err != nil {
			t.Fatal(err)
		}
	}
	if len(found) > 0 {
		t.Errorf("query @Param annotation(s): declare the parameter where the route is "+
			"registered (handler.WithQuery) — docs/ is generated from that:\n  %s", strings.Join(found, "\n  "))
	}
}
