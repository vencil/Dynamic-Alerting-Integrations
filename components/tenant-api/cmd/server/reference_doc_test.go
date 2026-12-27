package main

// components/tenant-api/REFERENCE.md is generated here, from what the server
// really serves and reads: the router and the API route table with the swagger
// text of each operation, the settings table, and every metric family with its
// HELP. The test fails when the committed file differs, so an endpoint, a
// setting or a metric cannot ship undocumented, and its description is
// written once, in the code.
//
//	make tenant-api-reference
//
// rewrites the file (UPDATE_GOLDEN=1 on this test). docs/swagger.json is
// itself generated (make api-docs), so run that first after an annotation
// changes.
//
// NOT COVERED: whether a description, or a route's Bar, is true.

import (
	"encoding/json"
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"testing"

	"github.com/go-chi/chi/v5"
	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/threshold-exporter/pkg/metricdecl"
)

var (
	referencePath = filepath.Join("..", "..", "REFERENCE.md")
	handlerDir    = filepath.Join("..", "..", "internal", "handler")
)

// referenceOpenRoutes are the routes outside the API table: they need no
// identity and carry no swagger annotation.
var referenceOpenRoutes = map[string]string{
	"/health":  "Liveness probe: always 200.",
	"/ready":   "Readiness probe: 503 when the config directory cannot be read or the API socket does not answer; the body names only a fixed reason, the detail is in the log.",
	"/metrics": "Prometheus text format; the families are listed under 指標.",
}

// referenceTags orders the swagger tags and names their sections.
var referenceTags = []struct{ tag, title string }{
	{"identity", "身分"},
	{"tenants", "租戶"},
	{"groups", "群組"},
	{"views", "Saved view"},
	{"tasks", "非同步工作"},
	{"prs", "待審的 PR／MR"},
	{"federation", "聯邦"},
	{"audit", "存取稽核"},
}

// gateNames says what each gate asks for.
var gateNames = map[gate]string{
	gateAuthenticated:  "signed in",
	gateAnyTenantRead:  "read on some tenant",
	gateAnyTenantWrite: "write on some tenant",
	gatePlatformRead:   "read on `*`",
	gatePlatformWrite:  "write on `*`",
	gateTenantRead:     "read on the tenant",
	gateTenantWrite:    "write on the tenant",
	gateAudit:          "admin on `*` by a rule with no `org-scope`",
}

type swaggerOp struct {
	Summary     string   `json:"summary"`
	Description string   `json:"description"`
	Tags        []string `json:"tags"`
	Parameters  []struct {
		Name        string `json:"name"`
		In          string `json:"in"`
		Required    bool   `json:"required"`
		Description string `json:"description"`
	} `json:"parameters"`
	Responses map[string]struct {
		Description string `json:"description"`
	} `json:"responses"`
}

// placeholder reports the text swag fills in when an annotation gives none.
func placeholder(code, text string) bool {
	n, err := strconv.Atoi(code)
	return text == "" || (err == nil && text == http.StatusText(n))
}

// normalizeRoutePattern drops the "/" chi reports on an r.Route sub-root.
func normalizeRoutePattern(p string) string {
	if len(p) > 1 {
		return strings.TrimSuffix(p, "/")
	}
	return p
}

// issueRefs drops issue numbers, which mean nothing to a reader of the page:
// a parenthesis holding only them, then the ones that share it with text.
var issueRefs = []*regexp.Regexp{
	regexp.MustCompile(`\s*\(#\d+(?:, #\d+)*\)`),
	regexp.MustCompile(`#\d+(?:, #\d+)*(?:, breaking)?[:;,] ?`),
	regexp.MustCompile(`, #\d+`),
}

// identifierWord is a name with an underscore in it (a field, a code, a file).
var identifierWord = regexp.MustCompile(`--?[a-z][a-z-]+[a-z]=[a-z-]+|\b_?[A-Za-z0-9]+(?:_[A-Za-z0-9]+)+(?:\.[a-z][a-z_]*)*|\b_[A-Za-z][A-Za-z0-9]*(?:\.[a-z][a-z_]*)*`)

// referenceText is s, plain text from an annotation or a HELP, as one line of
// markdown: outside backquotes, names with an underscore are set as code and
// `<`, `*` and `[` are escaped.
func referenceText(s string) string {
	s = strings.Join(strings.Fields(s), " ")
	for _, re := range issueRefs {
		s = re.ReplaceAllString(s, "")
	}
	parts := strings.Split(s, "`")
	for i := 0; i < len(parts); i += 2 {
		parts[i] = strings.NewReplacer("<", "&lt;", "*", `\*`, "[", `\[`).Replace(parts[i])
		parts[i] = identifierWord.ReplaceAllString(parts[i], "`$0`")
	}
	return strings.Join(parts, "`")
}

func referenceCell(s string) string { return strings.ReplaceAll(referenceText(s), "|", `\|`) }

func referenceEndpoints(t *testing.T, b *strings.Builder) {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join("..", "..", "docs", "swagger.json"))
	if err != nil {
		t.Fatal(err)
	}
	var doc struct {
		Paths map[string]map[string]swaggerOp `json:"paths"`
	}
	if err := json.Unmarshal(raw, &doc); err != nil {
		t.Fatal(err)
	}

	served := map[string]bool{}
	if err := chi.Walk(buildRouterAllRoutes(t), func(method, route string, _ http.Handler, _ ...func(http.Handler) http.Handler) error {
		served[method+" "+normalizeRoutePattern(route)] = true
		return nil
	}); err != nil {
		t.Fatal(err)
	}

	b.WriteString("## HTTP 端點\n\n不需要身分的端點，TCP port 與 Unix socket 都提供：\n\n| 方法 | 路徑 | 說明 |\n|---|---|---|\n")
	for _, p := range []string{"/health", "/ready", "/metrics"} {
		if !served["GET "+p] {
			t.Errorf("GET %s is described but not served", p)
		}
		delete(served, "GET "+p)
		fmt.Fprintf(b, "| GET | `%s` | %s |\n", p, referenceCell(referenceOpenRoutes[p]))
	}

	type row struct {
		method, path, access string
		only                 bool
		op                   swaggerOp
	}
	byTag := map[string][]row{}
	for _, rt := range apiRoutes(&handler.Deps{}) {
		r := row{method: rt.Method, path: normalizeRoutePattern(apiV1Prefix + rt.Mount + rt.Path), only: rt.Only != nil}
		key := r.method + " " + r.path
		if !served[key] {
			t.Errorf("%s is in apiRoutes but the router does not serve it", key)
		}
		delete(served, key)
		op, ok := doc.Paths[r.path][strings.ToLower(r.method)]
		switch {
		case !ok || len(op.Tags) != 1:
			t.Errorf("%s: docs/swagger.json has no operation with one tag; annotate the handler and run make api-docs", key)
			continue
		case op.Summary == "" || strings.TrimSpace(op.Description) == "":
			t.Errorf("%s: no @Summary or no @Description; write them and run make api-docs", key)
		}
		if r.access = gateNames[rt.Gate]; r.access == "" {
			t.Errorf("%s: gate %d has no name in gateNames", key, rt.Gate)
		}
		if rt.Bar != "" {
			r.access += "; " + rt.Bar
		}
		r.op = op
		byTag[op.Tags[0]] = append(byTag[op.Tags[0]], r)
	}
	for key := range served {
		t.Errorf("the router serves %s, which is in neither apiRoutes nor referenceOpenRoutes", key)
	}

	b.WriteString(`
其餘都在 ` + "`/api/v1`" + ` 底下，只在 Unix socket 上提供，由同一個 pod 的 oauth2-proxy 轉入。「權限」是 ` + "`_rbac.yaml`" + ` 要給呼叫者的；有分號的，後半是端點自己再檢查的條件。請求與回應本文的欄位見 [swagger.yaml](docs/swagger.yaml)。

| 方法 | 路徑 | 權限 | 摘要 |
|---|---|---|---|
`)
	known := map[string]bool{}
	for _, tag := range referenceTags {
		known[tag.tag] = true
		for _, r := range byTag[tag.tag] {
			fmt.Fprintf(b, "| %s | [`%s`](#%s) | %s | %s |\n", r.method, r.path, operationAnchor(r.method, r.path), strings.ReplaceAll(r.access, "|", `\|`), referenceCell(r.op.Summary))
		}
	}
	for tag := range byTag {
		if !known[tag] {
			t.Errorf("swagger tag %q has no section in referenceTags", tag)
		}
	}
	for _, tag := range referenceTags {
		fmt.Fprintf(b, "\n### %s\n", tag.title)
		for _, r := range byTag[tag.tag] {
			fmt.Fprintf(b, "\n#### `%s %s`\n\n%s\n\n", r.method, r.path, referenceText(r.op.Description))
			fmt.Fprintf(b, "- 權限：%s\n", r.access)
			if r.only {
				switch {
				case strings.HasPrefix(r.path, apiV1Prefix+"/federation"):
					b.WriteString("- 只在設定了 `TA_FEDERATION_KEY` 時提供\n")
				default:
					b.WriteString("- 只在 PR／MR 寫回模式提供\n")
				}
			}
			for _, p := range r.op.Parameters {
				if p.In == "body" || p.In == "path" {
					continue // the swagger document has the body; the path names its own
				}
				req := ""
				if p.Required {
					req = "，必填"
				}
				fmt.Fprintf(b, "- `%s`（%s%s）：%s\n", p.Name, p.In, req, referenceText(p.Description))
			}
			codes := make([]string, 0, len(r.op.Responses))
			for c := range r.op.Responses {
				codes = append(codes, c)
			}
			sort.Strings(codes)
			fmt.Fprintf(b, "- 狀態碼：%s\n", strings.Join(codes, "、"))
			for _, c := range codes {
				if d := r.op.Responses[c].Description; !placeholder(c, d) {
					fmt.Fprintf(b, "  - %s：%s\n", c, referenceText(d))
				}
			}
		}
	}
}

// operationAnchor is GitHub's anchor of the heading "`METHOD /path`".
func operationAnchor(method, path string) string {
	return strings.ToLower(method) + "-" + strings.NewReplacer("/", "", "{", "", "}", "").Replace(path)
}

func referenceSettings(t *testing.T, b *strings.Builder) {
	t.Helper()
	b.WriteString(`
## 旗標與環境變數

旗標與環境變數都給時以旗標為準。說明中的 Required 表示沒設就拒絕啟動。

| 環境變數 | 旗標 | 型別 | 預設 | 說明 |
|---|---|---|---|---|
`)
	for _, s := range settings {
		env, fl, def := "—", "—", "（空）"
		if s.Env != "" {
			env = "`" + s.Env + "`"
		}
		if s.Flag != "" {
			fl = "`--" + s.Flag + "`"
		}
		if s.Default != "" {
			def = "`" + s.Default + "`"
		}
		typ := map[settingType]string{typeString: "字串", typeOpenString: "字串", typeBool: "布林", typeDuration: "時間長度", typeInt: "整數"}[s.Type]
		if typ == "" {
			t.Errorf("%s%s: type %d has no name", s.Env, s.Flag, s.Type)
		}
		switch {
		case s.Max > 0:
			typ += fmt.Sprintf("，0–%d", s.Max)
		case s.Range == rangePositive:
			typ += "，大於 0"
		}
		fmt.Fprintf(b, "| %s | %s | %s | %s | %s |\n", env, fl, typ, def, referenceCell(s.Usage))
	}
	b.WriteString(`
- **值不能用就拒絕啟動**，不會退回預設：時間長度（` + "`30s`、`5m`" + `）或整數解析不了、為負、超出範圍；布林不是 ` + "`1`／`t`／`true`／`0`／`f`／`false`" + ` 這類寫法（` + "`yes`、`on`" + ` 不收）。未設或只有空白就是預設；` + "`TA_RBAC_PATH`、`TA_WRITE_MODE`" + ` 例外，設成空的也拒絕啟動。
- **` + "`TA_`" + ` 開頭但不在表上的環境變數，拒絕啟動**，打錯的名稱不會被默默忽略。
`)
}

// referenceHelps reads each family's HELP off internal/handler's
// metricFamily{typeLine, help} literals (metric_families.go).
func referenceHelps(t *testing.T) map[string]string {
	t.Helper()
	f, err := parser.ParseFile(token.NewFileSet(), filepath.Join(handlerDir, "metric_families.go"), nil, 0)
	if err != nil {
		t.Fatal(err)
	}
	out := map[string]string{}
	ast.Inspect(f, func(n ast.Node) bool {
		lit, ok := n.(*ast.CompositeLit)
		if !ok {
			return true
		}
		if id, ok := lit.Type.(*ast.Ident); !ok || id.Name != "metricFamily" || len(lit.Elts) != 2 {
			return true
		}
		var v [2]string
		for i, e := range lit.Elts {
			bl, ok := e.(*ast.BasicLit)
			if !ok {
				t.Fatalf("metric_families.go: a metricFamily field is not one string literal")
			}
			if v[i], err = strconv.Unquote(bl.Value); err != nil {
				t.Fatal(err)
			}
		}
		out[strings.Fields(v[0])[2]] = v[1]
		return true
	})
	return out
}

var goldenSeries = regexp.MustCompile(`(?m)^(tenant_api_\w+)\{(\w+)="([^"<]+)"\}`)

func referenceMetrics(t *testing.T, b *strings.Builder) {
	t.Helper()
	decls, err := metricdecl.Exposition(handlerDir)
	if err != nil {
		t.Fatal(err)
	}
	helps := referenceHelps(t)
	golden, err := os.ReadFile(filepath.Join(handlerDir, "testdata", "metrics.golden"))
	if err != nil {
		t.Fatal(err)
	}
	values := map[string][]string{}
	for _, m := range goldenSeries.FindAllStringSubmatch(string(golden), -1) {
		values[m[1]] = append(values[m[1]], "`"+m[3]+"`")
	}
	names := make([]string, 0, len(decls))
	for name := range decls {
		names = append(names, name)
	}
	sort.Strings(names)
	if len(names) < 20 {
		t.Fatalf("read too little: %d families", len(names))
	}
	b.WriteString("\n## 指標\n\n另外附上同一個 pod 的產生器容器的指標（`da_generator_*`），讀得到時才有。\n\n| 指標 | 型別 | label |\n|---|---|---|\n")
	for _, name := range names {
		d := decls[name]
		if d.Dynamic {
			t.Errorf("%s (%s): its label set is not readable off the source; write its series lines whole", name, d.Pos)
		}
		if helps[name] == "" {
			t.Errorf("%s: no HELP read", name)
		}
		labels := "—"
		if len(d.Labels) > 0 {
			labels = "`" + strings.Join(d.Labels, "`、`") + "`"
		}
		fmt.Fprintf(b, "| [`%s`](#%s) | %s | %s |\n", name, name, d.Type, labels)
	}
	for _, name := range names {
		fmt.Fprintf(b, "\n### `%s`\n\n%s\n", name, referenceText(helps[name]))
		if v := values[name]; len(v) > 0 {
			sort.Strings(v)
			fmt.Fprintf(b, "\n`%s` 的值：%s\n", decls[name].Labels[0], strings.Join(v, "、"))
		}
	}
}

func TestReferenceDocIsGenerated(t *testing.T) {
	var b strings.Builder
	b.WriteString(`# tenant-api 參考：端點、設定、指標

<!-- 產生物，不要手改：說明寫在原始碼（handler 的 swagger 標註、cmd/server/routes_table.go 的 Bar、cmd/server/settings.go、internal/handler/metric_families.go 的 HELP），改完跑 make tenant-api-reference。 -->

> 這頁由程式產生，列出 tenant-api 提供的每個端點、設定與指標，說明沿用程式裡的英文。用途與常見操作見 [README](README.md)。

[HTTP 端點](#http-端點) · [旗標與環境變數](#旗標與環境變數) · [指標](#指標)

`)
	referenceEndpoints(t, &b)
	referenceSettings(t, &b)
	referenceMetrics(t, &b)
	if t.Failed() {
		return
	}
	want := b.String()
	if os.Getenv("UPDATE_GOLDEN") != "" {
		if err := os.WriteFile(referencePath, []byte(want), 0o644); err != nil {
			t.Fatal(err)
		}
		return
	}
	got, err := os.ReadFile(referencePath)
	if err != nil {
		t.Fatal(err)
	}
	if string(got) == want {
		return
	}
	g, w := strings.Split(string(got), "\n"), strings.Split(want, "\n")
	for i := range w {
		if i >= len(g) || g[i] != w[i] {
			line := "(end of file)"
			if i < len(g) {
				line = g[i]
			}
			t.Fatalf("REFERENCE.md is stale from line %d; run `make tenant-api-reference`\n  committed: %s\n  generated: %s", i+1, line, w[i])
		}
	}
	t.Fatal("REFERENCE.md has lines past the generated end; run `make tenant-api-reference`")
}
