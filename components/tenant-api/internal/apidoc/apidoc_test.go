package apidoc

import (
	"bytes"
	"encoding/json"
	"reflect"
	"strings"
	"testing"
)

// A swag-shaped document: one anchor operation, a PUT that takes a JSON body
// (of inner → leaf), a GET, and definitions — one stale additionalProperties:
// false on a definition no body reaches.
const swagDoc = `{
    "swagger": "2.0",
    "paths": {
        "/thing/{id}": {
            "get": {
                "produces": [
                    "application/json"
                ],
                "parameters": [
                    {
                        "type": "string",
                        "name": "id",
                        "in": "path",
                        "required": true
                    }
                ],
                "responses": {}
            },
            "put": {
                "description": "d",
                "produces": [
                    "application/json"
                ],
                "parameters": [
                    {
                        "type": "string",
                        "name": "id",
                        "in": "path",
                        "required": true
                    }
                ],
                "responses": {}
            }
        },
        "/x-body-anchor/internal-thing": {
            "post": {
                "parameters": [
                    {
                        "name": "b0",
                        "in": "body",
                        "required": true,
                        "schema": {
                            "$ref": "#/definitions/internal_apidoc.Req"
                        }
                    }
                ],
                "responses": {}
            }
        }
    },
    "definitions": {
        "internal_apidoc.Leaf": {
            "type": "object",
            "properties": {
                "n": {
                    "type": "string"
                }
            }
        },
        "internal_apidoc.Req": {
            "type": "object",
            "properties": {
                "leaves": {
                    "type": "array",
                    "items": {
                        "$ref": "#/definitions/internal_apidoc.Leaf"
                    }
                },
                "free": {
                    "type": "object",
                    "additionalProperties": {
                        "type": "string"
                    }
                }
            }
        },
        "internal_apidoc.Resp": {
            "type": "object",
            "properties": {
                "n": {
                    "type": "string"
                }
            },
            "additionalProperties": false
        }
    }
}`

type Req struct{}

func routesFor() map[Op]Route {
	return map[Op]Route{
		{Method: "get", Path: "/thing/{id}"}: {},
		{Method: "put", Path: "/thing/{id}"}: {Body: Body{Kind: JSONBody, Type: reflect.TypeFor[*Req](),
			MediaType: "application/json", BaseHash: Required, BaseHashName: "X-DA-Base-Hash", BaseHashDoc: "hash"}},
	}
}

func TestPatch(t *testing.T) {
	out, err := Patch([]byte(swagDoc), routesFor(), "swagger.json", false)
	if err != nil {
		t.Fatal(err)
	}
	var doc struct {
		Paths       map[string]map[string]map[string]any
		Definitions map[string]map[string]any
	}
	if err := json.Unmarshal(out, &doc); err != nil {
		t.Fatal(err)
	}
	if _, ok := doc.Paths["/x-body-anchor/internal-thing"]; ok {
		t.Error("the anchor operation is still there")
	}
	put := doc.Paths["/thing/{id}"]["put"]
	got, _ := json.Marshal([]any{put["consumes"], put["parameters"]})
	// (keys sorted: this re-encodes the decoded document)
	want := `[["application/json"],[{"in":"path","name":"id","required":true,"type":"string"},` +
		`{"description":"hash","in":"header","name":"X-DA-Base-Hash","required":true,"type":"string"},` +
		`{"in":"body","name":"body","required":true,"schema":{"$ref":"#/definitions/internal_apidoc.Req"}}]]`
	if string(got) != want {
		t.Errorf("PUT request =\n%s\nwant\n%s", got, want)
	}
	if _, ok := doc.Paths["/thing/{id}"]["get"]["consumes"]; ok {
		t.Error("GET has a consumes")
	}
	for name, closed := range map[string]bool{
		"internal_apidoc.Req": true, "internal_apidoc.Leaf": true, "internal_apidoc.Resp": false,
	} {
		if got := doc.Definitions[name]["additionalProperties"] == false; got != closed {
			t.Errorf("%s: additionalProperties false = %v, want %v", name, got, closed)
		}
	}
	// The map's own additionalProperties (its value schema) is untouched.
	free := doc.Definitions["internal_apidoc.Req"]["properties"].(map[string]any)["free"].(map[string]any)
	if _, ok := free["additionalProperties"].(map[string]any); !ok {
		t.Errorf("the free-form map lost its value schema: %v", free)
	}

	// Idempotent: the drift check re-patches the committed document.
	again, err := Patch(out, routesFor(), "swagger.json", false)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(again, out) {
		t.Errorf("a second pass changed the document:\n%s", again)
	}
}

func TestPatch_FailsClosed(t *testing.T) {
	routes := routesFor()
	delete(routes, Op{Method: "get", Path: "/thing/{id}"})
	if _, err := Patch([]byte(swagDoc), routes, "f", false); err == nil || !strings.Contains(err.Error(), "has no route") {
		t.Errorf("an operation without a route: %v", err)
	}
	routes = routesFor()
	routes[Op{Method: "post", Path: "/other"}] = Route{Body: Body{Kind: RawBody, MediaType: "application/yaml"}}
	if _, err := Patch([]byte(swagDoc), routes, "f", false); err == nil || !strings.Contains(err.Error(), "POST /other") {
		t.Errorf("a route with a body and no operation: %v", err)
	}
	routes = routesFor()
	type Missing struct{}
	routes[Op{Method: "put", Path: "/thing/{id}"}] = Route{Body: Body{Kind: JSONBody, Type: reflect.TypeFor[Missing](), MediaType: "application/json"}}
	if _, err := Patch([]byte(swagDoc), routes, "f", false); err == nil || !strings.Contains(err.Error(), "has no definition") {
		t.Errorf("a body type without a definition: %v", err)
	}
}

func TestDefName(t *testing.T) {
	typ := reflect.TypeFor[Req]() // github.com/vencil/tenant-api/internal/apidoc.Req
	for names, want := range map[string]string{
		"internal_apidoc.Req":                              "internal_apidoc.Req",
		"github_com_vencil_tenant-api_internal_apidoc.Req": "github_com_vencil_tenant-api_internal_apidoc.Req",
		"apidoc.Req":                     "apidoc.Req",
		"internal_apidoc.Req apidoc.Req": "error: could be any",
		"internal_other.Req":             "error: has no definition",
	} {
		set := map[string]bool{}
		for _, n := range strings.Fields(names) {
			set[n] = true
		}
		got, err := defName(typ, set)
		if err != nil {
			got = "error: " + err.Error()
		}
		if !strings.HasPrefix(got, want) && !strings.Contains(got, strings.TrimPrefix(want, "error: ")) {
			t.Errorf("defName(%s) = %q, want %q", names, got, want)
		}
	}
}

type Local struct{}

func TestAnchors(t *testing.T) {
	const module = "github.com/vencil/tenant-api"
	files, err := Anchors([]reflect.Type{reflect.TypeFor[Req](), reflect.TypeFor[*Local](), reflect.TypeFor[Req]()},
		module, module+"/cmd/server", map[string]bool{module + "/internal/apidoc": true})
	if err != nil {
		t.Fatal(err)
	}
	got := string(files["internal/apidoc"])
	for _, want := range []string{"package apidoc\n", "// @Router /x-body-anchor/internal-apidoc [post]\n",
		"// @Param b0 body Local true \" \"\n", "// @Param b1 body Req true \" \"\n"} {
		if !strings.Contains(got, want) {
			t.Errorf("anchor in its own package lacks %q:\n%s", want, got)
		}
	}
	// Not a handler package: named from cmd/server, by its import path.
	files, err = Anchors([]reflect.Type{reflect.TypeFor[Req]()}, module, module+"/cmd/server", nil)
	if err != nil {
		t.Fatal(err)
	}
	got = string(files["cmd/server"])
	for _, want := range []string{"package main\n", "\t\"" + module + "/internal/apidoc\"\n",
		"// @Param b0 body apidoc.Req true \" \"\n", "var _ apidoc.Req\n"} {
		if !strings.Contains(got, want) {
			t.Errorf("anchor from cmd/server lacks %q:\n%s", want, got)
		}
	}
}
