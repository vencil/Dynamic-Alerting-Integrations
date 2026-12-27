package main

// components/threshold-exporter/REFERENCE.md is generated here, from what the
// binary really serves and reads: the route table (routes()), the flags with
// their usage strings, the environment variables the source reads, and every
// metric family with its HELP. The test fails when the committed file differs,
// so an endpoint, flag, variable or metric cannot ship undocumented, and its
// description is written once, in the code.
//
//	make exporter-reference
//
// rewrites the file (UPDATE_GOLDEN=1 on this test).
//
// NOT COVERED: whether a description is true; the Go runtime, process and
// promhttp families client_golang adds to /metrics (the page names them).

import (
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"
)

var referencePath = filepath.Join("..", "REFERENCE.md")

// referenceEnvOnly describes the environment variables that override no flag
// (a paired one is described by its flag's usage). Every such variable the
// source reads is either here or in referenceEnvLeftOut.
var referenceEnvOnly = map[string]string{
	"OPERATOR_CRD_SOURCE": "When not empty, `threshold_exporter_config_info` reports `config_source=\"operator\"` (unless a `.git-revision` file makes it `git-sync`). Changes nothing else.",
	"GOMEMLIMIT":          "Soft memory limit, applied by the Go runtime; the exporter only logs it at start.",
}

// referenceEnvLeftOut: variables the operator does not set, and why.
var referenceEnvLeftOut = map[string]string{
	"KUBERNETES_SERVICE_HOST": "set by kubelet in every pod; read by -own-shards only",
	"KUBERNETES_SERVICE_PORT": "set by kubelet in every pod; read by -own-shards only",
}

// referenceCell is s as a markdown table cell.
func referenceCell(s string) string { return strings.ReplaceAll(s, "|", `\|`) }

func referenceEndpoints(t *testing.T, b *strings.Builder) {
	t.Helper()
	m := newTestManager(nil)
	b.WriteString("## HTTP 端點\n\n| 方法 | 路徑 | 查詢參數 | 說明 |\n|---|---|---|---|\n")
	for _, rt := range routes(m, NewThresholdCollector(m)) {
		method, path, ok := strings.Cut(rt.pattern, " ")
		if !ok {
			method, path = "不限", rt.pattern
		}
		if rt.doc == "" {
			t.Errorf("route %q has no doc; write one in routes.go", rt.pattern)
		}
		query := "不讀"
		if !rt.queryIgnored {
			var names []string
			for _, d := range rt.query.Decls() {
				if _, documented := d.Doc(); documented {
					names = append(names, "`"+d.Name()+"`")
				}
			}
			query = "不接受"
			if len(names) > 0 {
				query = strings.Join(names, "、")
			}
		}
		fmt.Fprintf(b, "| %s | `%s` | %s | %s |\n", method, path, query, referenceCell(rt.doc))
	}
	b.WriteString(`
- 有寫方法的端點：其他方法回 405 並帶 ` + "`Allow`" + `（` + "`GET`" + ` 也接受 ` + "`HEAD`" + `）；沒列出的查詢參數、同名參數出現兩次、空值或格式不對回 400。
- 只有 ` + "`POST`" + ` 端點收請求本文；其他端點收到非空的本文回 400。
`)
}

func referenceFlags(t *testing.T, b *strings.Builder) {
	t.Helper()
	fset, files := opsParsePackage(t)
	flags, env := opsSourceFlagsAndEnv(t, fset, files)
	if len(flags) < 5 || len(env) < 3 {
		t.Fatalf("read too little: %d flags, %d variables", len(flags), len(env))
	}
	envOf := map[string]string{} // bound variable -> environment variable
	var envOnly []string
	for name, e := range env {
		_, described := referenceEnvOnly[name]
		_, leftOut := referenceEnvLeftOut[name]
		switch {
		case e.flagVar != "" && (described || leftOut):
			t.Errorf("%s overrides a flag; drop it from referenceEnvOnly and referenceEnvLeftOut", name)
		case e.flagVar != "":
			envOf[e.flagVar] = name
		case described == leftOut:
			t.Errorf("%s (read at %s) must be in exactly one of referenceEnvOnly and referenceEnvLeftOut", name, e.pos)
		case described:
			envOnly = append(envOnly, name)
		}
	}
	for _, m := range []map[string]string{referenceEnvOnly, referenceEnvLeftOut} {
		for name := range m {
			if _, ok := env[name]; !ok {
				t.Errorf("%s is described here but no source file reads it; remove it", name)
			}
		}
	}
	names := make([]string, 0, len(flags))
	for name := range flags {
		names = append(names, name)
	}
	sort.Strings(names)
	sort.Strings(envOnly)

	b.WriteString("\n## 旗標與環境變數\n\n同一列的環境變數有值時蓋過旗標。\n\n| 旗標 | 環境變數 | 預設 | 說明 |\n|---|---|---|---|\n")
	for _, name := range names {
		f := flag.Lookup(name)
		if f == nil {
			t.Fatalf("-%s is defined at %s but not registered", name, flags[name].pos)
		}
		def, ev := "（空）", "—"
		if f.DefValue != "" {
			def = "`" + f.DefValue + "`"
		}
		if e := envOf[flags[name].bound]; e != "" {
			ev = "`" + e + "`"
		}
		fmt.Fprintf(b, "| `-%s` | %s | %s | %s |\n", name, ev, def, referenceCell(f.Usage))
	}
	for _, name := range envOnly {
		fmt.Fprintf(b, "| — | `%s` | — | %s |\n", name, referenceCell(referenceEnvOnly[name]))
	}
}

// referenceConstTypes is the type of each family the collector emits as a
// const metric: its declaration (NewDesc) does not say it, the sample does.
func referenceConstTypes(t *testing.T) map[string]string {
	t.Helper()
	out := map[string]string{}
	for _, cfg := range helpFixtures(t) {
		mch := make(chan prometheus.Metric, 64)
		go func() {
			NewThresholdCollector(newTestManager(cfg)).Collect(mch)
			close(mch)
		}()
		for m := range mch {
			var d dto.Metric
			if err := m.Write(&d); err != nil {
				t.Fatal(err)
			}
			name, _ := descNameHelp(t, m.Desc())
			switch {
			case d.Gauge != nil:
				out[name] = "gauge"
			case d.Counter != nil:
				out[name] = "counter"
			case d.Histogram != nil:
				out[name] = "histogram"
			}
		}
	}
	return out
}

func referenceMetrics(t *testing.T, b *strings.Builder) {
	t.Helper()
	src, helps, types := collectSourceMetrics(t), servedHelps(t), referenceConstTypes(t)
	names := make([]string, 0, len(src))
	for name := range src {
		names = append(names, name)
	}
	// The families the alert rules read (user_*, tenant_*) come first.
	rank := func(name string) int {
		if strings.HasPrefix(name, "user_") {
			return 0
		}
		if strings.HasPrefix(name, "tenant_") {
			return 1
		}
		return 2
	}
	sort.Slice(names, func(i, j int) bool {
		if a, b := rank(names[i]), rank(names[j]); a != b {
			return a < b
		}
		return names[i] < names[j]
	})
	if len(names) < 20 {
		t.Fatalf("read too little: %d families", len(names))
	}
	b.WriteString("\n## 指標\n\n`/metrics` 另外送出 Go runtime（`go_*`）、行程（`process_*`）與 scrape handler（`promhttp_*`）的標準指標，不列在這裡。\n\n| 指標 | 型別 | label |\n|---|---|---|\n")
	for _, name := range names {
		m := src[name]
		if m.Type == "" {
			m.Type = types[name]
		}
		// da_config_info is served by its own collector, which no fixture runs.
		if m.Type == "" && strings.HasSuffix(name, "_info") {
			m.Type = "gauge"
		}
		if m.Type == "" {
			t.Errorf("%s: no fixture emits it, so its type is unknown; extend helpFixtures", name)
		}
		if helps[name] == "" {
			t.Errorf("%s: no HELP read", name)
		}
		labels := "—"
		switch {
		case m.Dynamic:
			labels = "依設定，見說明"
		case len(m.Labels) > 0:
			labels = "`" + strings.Join(m.Labels, "`、`") + "`"
		}
		fmt.Fprintf(b, "| [`%s`](#%s) | %s | %s |\n", name, name, m.Type, labels)
	}
	for _, name := range names {
		fmt.Fprintf(b, "\n### `%s`\n\n%s\n", name, referenceEscape(helps[name]))
	}
}

// referenceEscape keeps a HELP, which is plain text, from being read as
// markdown or HTML: `<`, `*` and `[` outside backquotes are escaped.
func referenceEscape(help string) string {
	parts := strings.Split(help, "`")
	for i := 0; i < len(parts); i += 2 {
		parts[i] = strings.NewReplacer("<", "&lt;", "*", `\*`, "[", `\[`).Replace(parts[i])
	}
	return strings.Join(parts, "`")
}

func TestReferenceDocIsGenerated(t *testing.T) {
	var b strings.Builder
	b.WriteString(`# threshold-exporter 參考：端點、旗標、指標

<!-- 產生物，不要手改：說明寫在 app/ 的原始碼（路由表的 doc、旗標的 usage、指標的 HELP），改完跑 make exporter-reference。 -->

> 這頁由程式產生，列出 exporter 提供的每個端點、旗標與指標，說明沿用程式裡的英文。用法與設定寫法見 [README](README.md)。

[HTTP 端點](#http-端點) · [旗標與環境變數](#旗標與環境變數) · [指標](#指標)

`)
	referenceEndpoints(t, &b)
	referenceFlags(t, &b)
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
	if string(got) != want {
		g, w := strings.Split(string(got), "\n"), strings.Split(want, "\n")
		for i := range w {
			if i >= len(g) || g[i] != w[i] {
				line := "(end of file)"
				if i < len(g) {
					line = g[i]
				}
				t.Fatalf("REFERENCE.md is stale from line %d; run `make exporter-reference`\n  committed: %s\n  generated: %s", i+1, line, w[i])
			}
		}
		t.Fatal("REFERENCE.md has lines past the generated end; run `make exporter-reference`")
	}
}
