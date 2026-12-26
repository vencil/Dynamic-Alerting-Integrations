package routingedit

import (
	"encoding/json"
	"errors"
	"reflect"
	"strings"
	"testing"

	"gopkg.in/yaml.v3"
)

const doc = `# owner: payments
tenants:
  t-a:
    mysql_connections: "70" # baseline
    _routing_profile: team-a
    _routing:
      # who is paged
      receiver:
        type: webhook
        url: https://hooks.example.com/A # rotate yearly
        http_config:
          authorization:
            credentials: {secret: {key: hook}}
      group_wait: 30s # ops asked
      group_by: [alertname, cluster]
      group_interval: null
      routes:
        - match: {team: x}
          receiver: {type: webhook, url: "https://hooks.example.com/X"} # x
        - match: {team: y}
          receiver:
            type: slack
            api_url: {secret: {key: slack}}
`

// read is what a form is given: the routing with its markers, as JSON.
func read(t *testing.T, raw string) (*string, string) {
	t.Helper()
	r, err := Read(raw, "t-a")
	if err != nil {
		t.Fatal(err)
	}
	b, err := json.Marshal(MarkKept(r.Routing))
	if err != nil {
		t.Fatal(err)
	}
	return r.Profile, string(b)
}

func merge(t *testing.T, raw string, profile *string, routing string) string {
	t.Helper()
	out, err := Merge(raw, "t-a", profile, json.RawMessage(routing))
	if err != nil {
		t.Fatal(err)
	}
	return out
}

func TestReadShowsNoCredential(t *testing.T) {
	t.Parallel()
	profile, got := read(t, doc)
	if profile == nil || *profile != "team-a" {
		t.Errorf("profile = %v", profile)
	}
	if strings.Contains(got, "hooks.example.com") {
		t.Errorf("a written-out credential is shown: %s", got)
	}
	for _, want := range []string{`"url":{"kept":"/receiver/url"}`, `"http_config":{"kept":"/receiver/http_config"}`,
		`"url":{"kept":"/routes/0/receiver/url"}`, `"api_url":{"secret":{"key":"slack"}}`} {
		if !strings.Contains(got, want) {
			t.Errorf("lacks %s: %s", want, got)
		}
	}
}

// What a form reads and sends back unchanged leaves the file byte for byte.
func TestSendingBackWhatWasReadChangesNothing(t *testing.T) {
	t.Parallel()
	profile, routing := read(t, doc)
	if out := merge(t, doc, profile, routing); out != doc {
		t.Errorf("the file changed:\n%s", out)
	}
}

func TestAnEditKeepsEverythingElse(t *testing.T) {
	t.Parallel()
	profile, routing := read(t, doc)
	out := merge(t, doc, profile, strings.Replace(routing, `"30s"`, `"45s"`, 1))
	if want := strings.Replace(doc, "group_wait: 30s # ops asked", `group_wait: "45s" # ops asked`, 1); out != want {
		t.Errorf("got:\n%s", out)
	}
}

// A marker names its value, not its place: routes reordered around it keep
// their own credential.
func TestReorderedRoutesKeepTheirCredentials(t *testing.T) {
	t.Parallel()
	out := merge(t, doc, nil, `{"routes":[
		{"match":{"team":"y"},"receiver":{"type":"slack","api_url":{"secret":{"key":"slack"}}}},
		{"match":{"team":"z"},"receiver":{"type":"webhook","url":{"kept":"/routes/0/receiver/url"}}}]}`)
	r, err := Read(out, "t-a")
	if err != nil {
		t.Fatal(err)
	}
	routes := r.Routing.(map[string]any)["routes"].([]any)
	url := routes[1].(map[string]any)["receiver"].(map[string]any)["url"]
	if len(routes) != 2 || url != "https://hooks.example.com/X" {
		t.Errorf("routes = %v", routes)
	}
	if r.Profile != nil || strings.Contains(out, "_routing_profile") {
		t.Errorf("the profile was not removed:\n%s", out)
	}
	if !strings.Contains(out, "# owner: payments") || !strings.Contains(out, `mysql_connections: "70" # baseline`) {
		t.Errorf("the rest of the file changed:\n%s", out)
	}
}

func TestRemoveDisableAndCreate(t *testing.T) {
	t.Parallel()
	if out := merge(t, doc, nil, `null`); strings.Contains(out, "_routing") {
		t.Errorf("null leaves the key:\n%s", out)
	}
	if out := merge(t, doc, nil, `"disable"`); !strings.Contains(out, `_routing: "disable"`) {
		t.Errorf("disable:\n%s", out)
	}
	team := "team-b"
	for _, raw := range []string{"tenants:\n  t-a: {}\n", "tenants:\n  t-a:\n"} {
		out := merge(t, raw, &team, `{"receiver":{"type":"email","to":["a@example.com"]},"n":3,"on":true}`)
		var got struct{ Tenants map[string]map[string]any }
		if err := yaml.Unmarshal([]byte(out), &got); err != nil {
			t.Fatal(err)
		}
		want := map[string]any{"_routing_profile": "team-b", "_routing": map[string]any{
			"receiver": map[string]any{"type": "email", "to": []any{"a@example.com"}}, "n": 3, "on": true}}
		if !reflect.DeepEqual(got.Tenants["t-a"], want) || strings.Contains(out, "{") {
			t.Errorf("from %q:\n%s", raw, out)
		}
		if strings.Index(out, "receiver") > strings.Index(out, `"n":`) {
			t.Errorf("the keys are not in the order sent:\n%s", out)
		}
	}
}

func TestAMarkerThatNamesNoStoredCredentialIsRefused(t *testing.T) {
	t.Parallel()
	for _, ptr := range []string{"/receiver/api_url", "/routes/7/receiver/url", "/routes/x/receiver/url", "/group_wait",
		"/receiver", "/"} {
		_, err := Merge(doc, "t-a", nil, json.RawMessage(`{"receiver":{"type":"webhook","url":{"kept":"`+ptr+`"}}}`))
		var bad *BodyError
		if !errors.As(err, &bad) || bad.Field != "_routing.receiver.url" {
			t.Errorf("%s: %v", ptr, err)
		}
	}
	// Nor in a field that is shown, nor once changed; none is stored as text.
	for _, body := range []string{
		`{"receiver":{"type":"slack","channel":{"kept":"/receiver/url"}}}`,
		`{"receiver":{"type":"webhook","url":{"kept":"x"}}}`,
		`{"receiver":{"type":"webhook","url":{"kept":"/receiver/url","n":1}}}`,
	} {
		_, err := Merge(doc, "t-a", nil, json.RawMessage(body))
		var bad *BodyError
		if !errors.As(err, &bad) {
			t.Errorf("%s: %v", body, err)
		}
	}
	// A label or a header may be called so.
	merge(t, doc, nil, `{"routes":[{"match":{"kept":"x"},"receiver":{"type":"webhook","url":"https://e.example.com","http_config":{"http_headers":{"kept":{"values":["v"]}}}}}]}`)
}

func TestARoutingWithIndirectionIsNeitherReadNorEdited(t *testing.T) {
	t.Parallel()
	for name, body := range map[string]string{
		"shared receiver":   "    _routing: {overrides: [{alertname: A, receiver: &r {type: webhook, url: https://h/1}}, {alertname: B, receiver: *r}]}\n",
		"copied credential": "    _routing: {receiver: {type: slack, api_url: &u https://h/1, title: *u}}\n",
		"merge key":         "    _routing: {<<: {group_wait: 30s}}\n",
		"above":             "    <<: {_routing: {group_wait: 30s}}\n",
		"alias":             "    _metadata: &m {a: b}\n    _routing: *m\n",
		"profile":           "    _routing_profile: {url: https://h/1}\n",
	} {
		raw := "tenants:\n  t-a:\n" + body
		if _, err := Read(raw, "t-a"); !errors.Is(err, ErrIndirection) {
			t.Errorf("%s: read: %v", name, err)
		}
		if _, err := Merge(raw, "t-a", nil, json.RawMessage("null")); !errors.Is(err, ErrIndirection) {
			t.Errorf("%s: merge: %v", name, err)
		}
	}
	// One elsewhere in the tenant is none of the routing's.
	if _, err := Read("tenants:\n  t-a:\n    _metadata: {a: &m b, c: *m}\n    _routing: disable\n", "t-a"); err != nil {
		t.Error(err)
	}
}

func TestCommentsStayWithTheirRoute(t *testing.T) {
	t.Parallel()
	raw := "tenants:\n  t-a:\n    _routing:\n      routes:\n        - match: {team: x} # pays\n        - match: {team: y} # ops\n"
	if out := merge(t, raw, nil, `{"routes":[{"match":{"team":"z"}}]}`); strings.Contains(out, "# pays") {
		t.Errorf("a removed route's comment moved onto another:\n%s", out)
	}
	if out := merge(t, raw, nil, `{"routes":[{"match":{"team":"y"}}]}`); !strings.Contains(out, "# ops") || strings.Contains(out, "# pays") {
		t.Errorf("the kept route lost its comment:\n%s", out)
	}
}

func TestOnlyASecretReferenceIsShown(t *testing.T) {
	t.Parallel()
	for v, shown := range map[string]bool{
		`{"secret":{"key":"k"}}`:                true,
		`{"secret":{"key":"k","shared":"s"}}`:   true,
		`{"secret":{"key":"k","value":"p"}}`:    false,
		`{"secret":{"shared":"s"}}`:             false,
		`{"secret":"p"}`:                        false,
		`{"secret":{"key":"k"},"password":"p"}`: false,
	} {
		var ref any
		if err := json.Unmarshal([]byte(v), &ref); err != nil {
			t.Fatal(err)
		}
		_, kept := MarkKept(map[string]any{"api_url": ref}).(map[string]any)["api_url"].(map[string]any)["kept"]
		if kept == shown {
			t.Errorf("%s: shown = %v, want %v", v, !kept, shown)
		}
	}
}
