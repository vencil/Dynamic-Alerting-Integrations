package main

// What docs/ (the OpenAPI document swag writes) says about each operation's
// request — query parameters, body, consumes, X-DA-Base-Hash — is generated
// from the routes' declarations (internal/apidoc): this test walks the
// router, so it is where they are written. `make api-docs` runs it twice:
// with TENANT_API_WRITE_API_DOCS=anchors before swag (the body types' anchor
// files), and with =1 after swag and gen-error-contract. Without it, the test
// fails while the committed docs differ from what it would write.

import (
	"bytes"
	"io/fs"
	"net/http"
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"strconv"
	"strings"
	"testing"

	"github.com/go-chi/chi/v5"
	"sigs.k8s.io/yaml"

	"github.com/vencil/tenant-api/internal/apidoc"
	"github.com/vencil/tenant-api/internal/handler"
)

// writeAPIDocsEnv makes TestAPIDocsRequests write docs/ instead of checking
// it ("1"), or write the anchor files swag reads ("anchors").
const writeAPIDocsEnv = "TENANT_API_WRITE_API_DOCS"

// module is tenant-api's module path: the anchor files go into its packages.
const module = "github.com/vencil/tenant-api"

// apidocBody is a route's body declaration as internal/apidoc reads it.
func apidocBody(b *handler.BodyRoute) apidoc.Body {
	if b == nil {
		return apidoc.Body{}
	}
	kind := map[handler.BodyKind]apidoc.BodyKind{
		handler.BodyNone: apidoc.NoBody, handler.BodyJSON: apidoc.JSONBody,
		handler.BodyRaw: apidoc.RawBody, handler.BodyIgnored: apidoc.IgnoredBody,
	}[b.Kind]
	presence := map[handler.Presence]apidoc.Presence{
		handler.NotAccepted: apidoc.NotAccepted, handler.Optional: apidoc.Optional, handler.Required: apidoc.Required,
	}[b.BaseHash]
	return apidoc.Body{Kind: kind, Type: b.Type, MediaType: b.MediaType,
		BaseHash: presence, BaseHashName: handler.BaseHashHeader, BaseHashDoc: b.BaseHashDoc}
}

// routeDecls is every route of the socket router (built with all its
// conditional routes) keyed as the OpenAPI document keys its operations:
// the method in lower case, the path without chi's trailing slash.
func routeDecls(t *testing.T) map[apidoc.Op]apidoc.Route {
	t.Helper()
	out := map[apidoc.Op]apidoc.Route{}
	err := chi.Walk(buildRouterAllRoutes(t), func(method, route string, h http.Handler, _ ...func(http.Handler) http.Handler) error {
		q, ok := h.(*handler.QueryRoute)
		if !ok {
			t.Errorf("%s %s: endpoint is not a handler.QueryRoute", method, route)
			return nil
		}
		if len(route) > 1 {
			route = strings.TrimSuffix(route, "/")
		}
		out[apidoc.Op{Method: strings.ToLower(method), Path: route}] = apidoc.Route{Query: q.Spec, Body: apidocBody(q.Body)}
		return nil
	})
	if err != nil {
		t.Fatalf("chi.Walk: %v", err)
	}
	return out
}

func TestAPIDocsRequests(t *testing.T) {
	// Not parallel: it may write docs/.
	routes := routeDecls(t)
	if os.Getenv(writeAPIDocsEnv) == "anchors" {
		writeAnchors(t, routes)
		return
	}
	docs := filepath.Join("..", "..", "docs")
	want := map[string][]byte{}
	for _, n := range []string{"swagger.json", "docs.go"} {
		b, err := os.ReadFile(filepath.Join(docs, n))
		if err != nil {
			t.Fatal(err)
		}
		if want[n], err = apidoc.Patch(b, routes, n, n == "docs.go"); err != nil {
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
			t.Errorf("docs/%s: what it says of the requests is not the routes' declarations; run `make api-docs`", n)
		}
	}
}

// writeAnchors writes the anchor file of every package holding a JSON body
// type (apidoc.Anchors), for swag to read; `make api-docs` removes them.
func writeAnchors(t *testing.T, routes map[apidoc.Op]apidoc.Route) {
	var types []reflect.Type
	for _, r := range routes {
		if r.Body.Kind == apidoc.JSONBody {
			types = append(types, r.Body.Type)
		}
	}
	files, err := apidoc.Anchors(types, module, module+"/cmd/server", apiPackages(t))
	if err != nil {
		t.Fatal(err)
	}
	for rel, b := range files {
		if err := os.WriteFile(filepath.Join("..", "..", rel, apidoc.AnchorFile), b, 0o644); err != nil {
			t.Fatal(err)
		}
	}
}

// apiPackages is the import path of every package under internal/ that holds
// a swag @Router annotation: a handler package, whose own body types its
// handlers name from inside it.
func apiPackages(t *testing.T) map[string]bool {
	t.Helper()
	out := map[string]bool{}
	root := filepath.Join("..", "..")
	err := filepath.WalkDir(filepath.Join(root, "internal"), func(p string, d fs.DirEntry, err error) error {
		if err != nil || d.IsDir() || !strings.HasSuffix(p, ".go") || strings.HasSuffix(p, "_test.go") || d.Name() == apidoc.AnchorFile {
			return err
		}
		b, err := os.ReadFile(p)
		if err != nil {
			return err
		}
		if routerAnnotation.Match(b) {
			rel, err := filepath.Rel(root, filepath.Dir(p))
			if err != nil {
				return err
			}
			out[module+"/"+filepath.ToSlash(rel)] = true
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	return out
}

var routerAnnotation = regexp.MustCompile(`(?m)^\s*//\s*@Router\s`)

// requestAnnotation is a swag annotation of what a request takes — a query or
// body @Param, the X-DA-Base-Hash @Param, @Accept, on a comment line of its
// own as swag reads it: the routes declare those,
// and the document's are generated from the declarations.
var requestAnnotation = regexp.MustCompile(`^\s*//\s*@(Param\s+\S+\s+(query|body)\s|Param\s+X-DA-Base-Hash\s|Accept\b)`)

func TestNoRequestAnnotations(t *testing.T) {
	t.Parallel()
	var found []string
	for _, root := range []string{filepath.Join("..", "..", "internal"), "."} {
		err := filepath.WalkDir(root, func(path string, d fs.DirEntry, err error) error {
			if err != nil || d.IsDir() || !strings.HasSuffix(path, ".go") || d.Name() == apidoc.AnchorFile {
				return err
			}
			b, err := os.ReadFile(path)
			if err != nil {
				return err
			}
			for i, line := range strings.Split(string(b), "\n") {
				if requestAnnotation.MatchString(line) {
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
		t.Errorf("request annotation(s): declare the query (handler.WithQuery), the body "+
			"(handler.JSONBody / RawBody) and X-DA-Base-Hash (WithBaseHash) where the route is "+
			"built — docs/ is generated from that:\n  %s", strings.Join(found, "\n  "))
	}
}
