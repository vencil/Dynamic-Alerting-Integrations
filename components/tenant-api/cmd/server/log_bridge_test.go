package main

import (
	"bytes"
	"encoding/json"
	"go/ast"
	"go/parser"
	"go/token"
	"log/slog"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"
)

// The stdlib log bridge (configureLogger): log.Fatalf exits right after its
// Write, so a line the bridge drops is a refusal to start that prints
// nothing. With TA_LOG_LEVEL=warn|error the bridge used to emit every line at
// INFO, and every startup FATAL vanished.
func TestSlogLogWriter_LevelFromPrefix(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name    string
		level   slog.Level // the handler's threshold (TA_LOG_LEVEL)
		line    string
		want    bool // the line reaches the output
		wantLvl string
	}{
		{"fatal at error", slog.LevelError, "FATAL: rbac init: boom\n", true, "ERROR"},
		{"bug at error", slog.LevelError, "BUG: write-mode \"x\" has no wiring arm\n", true, "ERROR"},
		{"fatal at warn", slog.LevelWarn, "FATAL: listen: boom\n", true, "ERROR"},
		{"warn at warn", slog.LevelWarn, "WARN: something\n", true, "WARN"},
		{"warn at error", slog.LevelError, "WARN: something\n", false, ""},
		{"info at warn", slog.LevelWarn, "INFO: something\n", false, ""},
		{"unprefixed at info", slog.LevelInfo, "a third-party line\r\n", true, "INFO"},
		{"unprefixed at warn", slog.LevelWarn, "a third-party line\n", false, ""},
		{"net/http panic at warn", slog.LevelWarn, "http: panic serving 10.0.0.1:5555: boom\n", true, "WARN"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			var buf bytes.Buffer
			w := slogLogWriter{logger: slog.New(slog.NewJSONHandler(&buf, &slog.HandlerOptions{Level: tc.level}))}
			if n, err := w.Write([]byte(tc.line)); err != nil || n != len(tc.line) {
				t.Fatalf("Write = %d, %v; want %d, nil", n, err, len(tc.line))
			}
			if !tc.want {
				if buf.Len() != 0 {
					t.Errorf("line %q at threshold %v was emitted: %s", tc.line, tc.level, buf.String())
				}
				return
			}
			var rec struct {
				Level string `json:"level"`
				Msg   string `json:"msg"`
			}
			if err := json.Unmarshal(buf.Bytes(), &rec); err != nil {
				t.Fatalf("line %q at threshold %v: output %q is not one JSON record: %v", tc.line, tc.level, buf.String(), err)
			}
			if wantMsg := strings.TrimRight(tc.line, "\r\n"); rec.Msg != wantMsg {
				t.Errorf("msg = %q, want %q", rec.Msg, wantMsg)
			}
			if rec.Level != tc.wantLvl {
				t.Errorf("level = %q, want %q", rec.Level, tc.wantLvl)
			}
		})
	}
}

// TestFatalLogCallsCarryAnErrorPrefix: the bridge reads a line's level from
// its prefix (logLinePrefixes), so a log.Fatal* / log.Panic* call whose text
// does not start with a prefix mapped to LevelError would be dropped under
// TA_LOG_LEVEL=error — the silent exit this guards against. Every such call
// in this package must start with a string literal carrying one.
func TestFatalLogCallsCarryAnErrorPrefix(t *testing.T) {
	t.Parallel()
	files, err := filepath.Glob("*.go")
	if err != nil {
		t.Fatal(err)
	}
	fset := token.NewFileSet()
	checked := 0
	for _, f := range files {
		if strings.HasSuffix(f, "_test.go") {
			continue
		}
		file, err := parser.ParseFile(fset, f, nil, 0)
		if err != nil {
			t.Fatalf("parse %s: %v", f, err)
		}
		ast.Inspect(file, func(n ast.Node) bool {
			call, ok := n.(*ast.CallExpr)
			if !ok {
				return true
			}
			sel, ok := call.Fun.(*ast.SelectorExpr)
			if !ok {
				return true
			}
			pkg, ok := sel.X.(*ast.Ident)
			if !ok || pkg.Name != "log" {
				return true
			}
			if name := sel.Sel.Name; !strings.HasPrefix(name, "Fatal") && !strings.HasPrefix(name, "Panic") {
				return true
			}
			checked++
			pos := fset.Position(call.Pos())
			text, ok := leadingLiteral(call)
			if !ok {
				t.Errorf("%s: log.%s's text does not start with a string literal, so its level cannot be checked", pos, sel.Sel.Name)
				return true
			}
			if logLineLevel(text) != slog.LevelError {
				t.Errorf("%s: log.%s(%q…) has no prefix logLinePrefixes maps to LevelError; under TA_LOG_LEVEL=error the bridge would drop it", pos, sel.Sel.Name, text)
			}
			return true
		})
	}
	if checked == 0 {
		t.Fatal("found no log.Fatal* call in this package: the scan is broken, not the package clean")
	}
}

// leadingLiteral is the string literal a call's first argument starts with
// (the argument itself, or the leftmost operand of a + chain).
func leadingLiteral(call *ast.CallExpr) (string, bool) {
	if len(call.Args) == 0 {
		return "", false
	}
	e := call.Args[0]
	for {
		bin, ok := e.(*ast.BinaryExpr)
		if !ok || bin.Op != token.ADD {
			break
		}
		e = bin.X
	}
	lit, ok := e.(*ast.BasicLit)
	if !ok || lit.Kind != token.STRING {
		return "", false
	}
	s, err := strconv.Unquote(lit.Value)
	return s, err == nil
}

// TestCheckReloadInterval: time.NewTicker panics on a non-positive duration,
// and every WatchLoop ticks on --reload-interval.
func TestCheckReloadInterval(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		d    time.Duration
		want bool // accepted
	}{
		{0, false},
		{-time.Second, false},
		{time.Nanosecond, true},
		{30 * time.Second, true},
	} {
		err := checkReloadInterval(tc.d)
		if (err == nil) != tc.want {
			t.Errorf("checkReloadInterval(%v) = %v, want accepted=%v", tc.d, err, tc.want)
		}
		if err != nil && !strings.Contains(err.Error(), "-reload-interval") {
			t.Errorf("checkReloadInterval(%v) = %q, want it to name the flag", tc.d, err)
		}
	}
}
