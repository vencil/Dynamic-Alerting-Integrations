package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"os/exec"
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	"github.com/prometheus/alertmanager/config"
	commoncfg "github.com/prometheus/common/config"
)

// deployedVerdict is one line of tests/alertmanager-inhibit/judge.
type deployedVerdict struct {
	Loads  bool            `json:"loads"`
	Config json.RawMessage `json:"config"`
}

// deployedVerdicts is the deployed Alertmanager's answer to each of *docs*.
func deployedVerdicts(t *testing.T, docs []string) []deployedVerdict {
	t.Helper()
	root, err := filepath.Abs("../..")
	if err != nil {
		t.Fatal(err)
	}
	bin := filepath.Join(t.TempDir(), "judge")
	build := exec.Command("sh", filepath.Join(root, "scripts/ops/go_build.sh"),
		filepath.Join(root, "tests/alertmanager-inhibit"), "./judge", bin)
	if out, err := build.CombinedOutput(); err != nil {
		t.Fatalf("building the judge: %v\n%s", err, out)
	}
	var in, out, errOut bytes.Buffer
	enc := json.NewEncoder(&in)
	for _, d := range docs {
		if err := enc.Encode(d); err != nil {
			t.Fatal(err)
		}
	}
	cmd := exec.Command(bin)
	cmd.Stdin, cmd.Stdout, cmd.Stderr = &in, &out, &errOut
	if err := cmd.Run(); err != nil {
		t.Fatalf("judge: %v\n%s", err, errOut.String())
	}
	var got []deployedVerdict
	for dec := json.NewDecoder(&out); dec.More(); {
		var v deployedVerdict
		if err := dec.Decode(&v); err != nil {
			t.Fatal(err)
		}
		got = append(got, v)
	}
	if len(got) != len(docs) {
		t.Fatalf("judge answered %d of %d configs", len(got), len(docs))
	}
	return got
}

// writtenCase is a config holding *value* at *path*.
type writtenCase struct{ path, value, doc string }

// caseValues are written at every path: the spellings of null, and values
// next to them that are not one.
var caseValues = []string{`"null"`, `'~'`, `!!str null`, `!!null 'null'`, `null`, `~`, `""`, `"Null"`, `nullx`}

// receiverFields are the fields an integration needs to load. An integration
// Alertmanager adds fails the test until it is listed.
var receiverFields = map[string]map[string]string{
	"discord_configs":    {"webhook_url": "http://h/"},
	"email_configs":      {"to": "a@b.c", "from": "a@b.c", "smarthost": "'h:25'"},
	"incidentio_configs": {"url": "http://h/", "alert_source_token": "t"},
	"jira_configs":       {"api_url": "http://h/", "project": "p", "issue_type": "t"},
	"mattermost_configs": {"webhook_url": "http://h/"},
	"msteams_configs":    {"webhook_url": "http://h/"},
	"msteamsv2_configs":  {"webhook_url": "http://h/"},
	"opsgenie_configs":   {"api_key": "k"},
	"pagerduty_configs":  {"routing_key": "r"},
	"pushover_configs":   {"user_key": "u", "token": "t"},
	"rocketchat_configs": {"token": "t", "token_id": "i", "channel": "c"},
	"slack_configs":      {"api_url": "http://h/", "channel": "c"},
	"sns_configs":        {"topic_arn": "t", "sigv4": "{region: r}"},
	"telegram_configs":   {"bot_token": "t", "chat_id": "1"},
	"victorops_configs":  {"api_key": "k", "routing_key": "r"},
	"webex_configs":      {"room_id": "r", "http_config": "{authorization: {credentials: x}}"},
	"webhook_configs":    {"url": "http://h/"},
	"wechat_configs":     {"api_secret": "k", "corp_id": "c"},
}

// oauth2Fields are the fields an oauth2 block needs to load: without them no
// key below it (oauth2.tls_config.*) is compared.
var oauth2Fields = map[string]string{"client_id": "i", "client_secret": "s", "token_url": "http://h/"}

type caseBuilder struct{ cases []writtenCase }

func indirect(typ reflect.Type) reflect.Type {
	for typ.Kind() == reflect.Pointer {
		typ = typ.Elem()
	}
	return typ
}

// eachKey calls *f* with every yaml key of struct *typ*, through `,inline`.
func eachKey(typ reflect.Type, f func(key string, typ reflect.Type)) {
	typ = indirect(typ)
	if typ.Kind() != reflect.Struct {
		return
	}
	for i := range typ.NumField() {
		sf := typ.Field(i)
		name, opts := tagParts(sf.Tag.Get("yaml"))
		switch {
		case !sf.IsExported() || name == "-":
		case has(opts, "inline"):
			eachKey(sf.Type, f)
		case name == "":
			f(strings.ToLower(sf.Name), sf.Type)
		default:
			f(name, sf.Type)
		}
	}
}

// at adds the cases for a value of type *typ* that *doc* puts in a config,
// and for everything up to *depth* levels below it.
func (b *caseBuilder) at(path string, typ reflect.Type, depth int, doc func(string) string) {
	for _, v := range caseValues {
		b.cases = append(b.cases, writtenCase{path, v, doc(v)})
	}
	if depth == 0 {
		return
	}
	switch typ = indirect(typ); typ.Kind() {
	case reflect.Struct:
		eachKey(typ, func(key string, ft reflect.Type) {
			b.at(path+"."+key, ft, depth-1, func(v string) string {
				fields := key + ": " + v
				if typ == reflect.TypeFor[commoncfg.OAuth2]() {
					for k, val := range oauth2Fields {
						if k != key {
							fields += ", " + k + ": " + val
						}
					}
				}
				return doc("{" + fields + "}")
			})
		})
	case reflect.Slice:
		b.at(path+"[]", typ.Elem(), depth-1, func(v string) string { return doc("[" + v + "]") })
	case reflect.Map:
		b.at(path+"{}", typ.Elem(), depth-1, func(v string) string { return doc("{k: " + v + "}") })
	}
}

// everyKeyCases writes caseValues at every key of Alertmanager's config.
func everyKeyCases(t *testing.T) []writtenCase {
	t.Helper()
	b := &caseBuilder{}
	// Deep enough for http_config.oauth2.tls_config.*; a route nests itself,
	// so it gets less.
	const depth, routeDepth = 8, 3
	eachKey(reflect.TypeFor[config.Config](), func(key string, typ reflect.Type) {
		if key == "route" || key == "receivers" {
			return
		}
		b.at(key, typ, depth, func(v string) string {
			return "route: {receiver: a}\nreceivers: [{name: a}]\n" + key + ": " + v + "\n"
		})
	})
	eachKey(reflect.TypeFor[config.Route](), func(key string, typ reflect.Type) {
		b.at("route.routes[]."+key, typ, routeDepth, func(v string) string {
			return "route: {receiver: a, routes: [{" + key + ": " + v + "}]}\nreceivers: [{name: a}]\n"
		})
	})
	eachKey(reflect.TypeFor[config.Receiver](), func(list string, typ reflect.Type) {
		if typ.Kind() != reflect.Slice {
			return
		}
		needs, ok := receiverFields[list]
		if !ok {
			t.Errorf("receiverFields has no entry for %s", list)
			return
		}
		eachKey(typ.Elem(), func(key string, ft reflect.Type) {
			b.at(list+"[]."+key, ft, depth, func(v string) string {
				fields := key + ": " + v
				for k, val := range needs {
					if k != key {
						fields += ", " + k + ": " + val
					}
				}
				return "route: {receiver: a}\nreceivers: [{name: a, " + list + ": [{" + fields + "}]}]\n"
			})
		})
	})
	return b.cases
}

// stricterThanDeployed are the keys where this module's loader refuses a
// quoted null the deployed one takes: it checks the URL, which the deployed
// YAML library skips. Refusing it is the safe side.
var stricterThanDeployed = map[string]bool{"webhook_configs[].url": true}

// Every key of the config, with null spelled every way: da-read must not take
// what the deployed Alertmanager cannot load, nor read it differently, and
// must not refuse what it loads, whatever the reason (stricterThanDeployed
// lists the exceptions).
func TestAgreesWithTheDeployedAlertmanager(t *testing.T) {
	t.Parallel()
	cases := everyKeyCases(t)
	// Block scalars are text too; a flow mapping cannot hold one.
	for _, v := range []string{"|-\n  null", ">-\n  ~", "!!str |-\n  null"} {
		cases = append(cases, writtenCase{"http_config.proxy_url", v,
			minimal + "global:\n http_config:\n  proxy_url: " + strings.ReplaceAll(v, "\n", "\n ") + "\n"})
	}
	// A value that a `<<` or a later key overrides is decoded all the same.
	for _, v := range []string{
		"{<<: {proxy_url: \"null\"}, proxy_url: http://p/}",
		"{proxy_url: \"null\", <<: {proxy_url: http://p/}}",
		"{<<: [{proxy_url: http://p/}, {proxy_url: '~'}]}",
		"{<<: {proxy_url: 'null'}, proxy_url: null}",
		"{<<: {proxy_url: http://q/}, proxy_url: http://p/}",
	} {
		cases = append(cases, writtenCase{"http_config", v, minimal + "global: {http_config: " + v + "}\n"})
	}
	for _, v := range []string{"{<<: {match_re: {x: \"null\"}}, match_re: {y: b}}", "{<<: {match_re: {x: a}}, match_re: {y: b}}"} {
		cases = append(cases, writtenCase{"route.routes[]", v, "route: {receiver: a, routes: [" + v + "]}\nreceivers: [{name: a}]\n"})
	}
	docs := make([]string, len(cases))
	for i, c := range cases {
		docs[i] = c.doc
	}
	quoted, loaded, oauth2TLS, stricter := 0, 0, 0, map[string]bool{}
	for i, want := range deployedVerdicts(t, docs) {
		c := cases[i]
		_, err := readAlertmanager([]byte(c.doc), false)
		if want.Loads {
			loaded++
			if strings.Contains(c.path, ".oauth2.tls_config.") {
				oauth2TLS++
			}
		}
		switch {
		case err == nil && !want.Loads:
			t.Errorf("%s: %s: da-read takes what the deployed Alertmanager cannot load", c.path, c.value)
		case errors.Is(err, errQuotedNull) && want.Loads:
			t.Errorf("%s: %s: refused as a quoted null, but the deployed Alertmanager loads it: if its "+
				"YAML library has the fix now, delete quoted_null.go", c.path, c.value)
		case errors.Is(err, errQuotedNull):
			quoted++
		case err != nil && want.Loads && err.Error() == loaderRefused && stricterThanDeployed[c.path]:
			stricter[c.path] = true
		case err != nil && want.Loads:
			t.Errorf("%s: %s: da-read refuses what the deployed Alertmanager loads: %v", c.path, c.value, err)
		case err == nil:
			cfg, err := loadAlertmanager([]byte(c.doc))
			if err != nil {
				t.Fatal(err)
			}
			if got, err := json.Marshal(cfg); err != nil || !bytes.Equal(got, want.Config) {
				t.Errorf("%s: %s: read as %s (%v), the deployed Alertmanager reads %s", c.path, c.value, got, err, want.Config)
			}
		}
	}
	// A table that stopped reaching the configs that matter passes nothing.
	if quoted == 0 || oauth2TLS == 0 || loaded < len(cases)/10 || !reflect.DeepEqual(stricter, stricterThanDeployed) {
		t.Errorf("of %d configs, %d load (%d below oauth2.tls_config) and %d are refused as a quoted null; "+
			"stricter on %v, want %v", len(cases), loaded, oauth2TLS, quoted, stricter, stricterThanDeployed)
	}
	t.Logf("%d configs, %d load, %d refused as a quoted null", len(cases), loaded, quoted)
}

func TestQuotedNullIsRefused(t *testing.T) {
	t.Parallel()
	const head = "route:\n  receiver: r\n  routes:\n  - receiver: r\n"
	for name, tc := range map[string]struct{ in, line string }{
		"match_re":    {head + "    match_re: {tenant: \"null\"}\nreceivers: [{name: r}]\n", "line 5: route.routes[0].match_re{}: "},
		"alias":       {head + "    match: {a: &n '~'}\n    match_re: {b: *n}\nreceivers: [{name: r}]\n", "line 5: route.routes[0].match_re{}: "},
		"merged-keys": {head + "    match_re: {<<: {tenant: '~'}}\nreceivers: [{name: r}]\n", "line 5: route.routes[0].match_re{}: "},
		"receiver": {"route: {receiver: r}\nreceivers:\n- name: r\n  webhook_configs:\n  - {url: http://h/, http_config: {proxy_url: \"null\"}}\n",
			"line 5: receivers[0].webhook_configs[0].http_config.proxy_url: "},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			rc, out, errOut := runOn(t, tc.in)
			if rc != exitCallerErr || out != refusedOut || !strings.Contains(errOut, ": "+tc.line+errQuotedNull.Error()) {
				t.Fatalf("rc=%d stdout=%q stderr=%q", rc, out, errOut)
			}
		})
	}
	// A text field takes it, and so does a null that is one.
	for _, in := range []string{
		"route: {receiver: \"null\"}\nreceivers: [{name: 'null'}]\n",
		minimal + "global: {http_config: {proxy_url: null}, smtp_auth_password: \"null\"}\n",
	} {
		if rc, _, errOut := runOn(t, in); rc != exitOK {
			t.Errorf("%q: rc=%d stderr=%q, want it read", in, rc, errOut)
		}
	}
}
