package main

import (
	"flag"
	"io"
	"regexp"
	"strings"
	"testing"
	"time"
)

var (
	settingEnvRe  = regexp.MustCompile(`^(TA_|TENANT_API_|GIT_COMMITTER_)[A-Z0-9_]+$`)
	settingFlagRe = regexp.MustCompile(`^[a-z][a-z0-9-]*$`)
)

func isNumeric(t settingType) bool { return t == typeDuration || t == typeInt }

func TestSettings_RowsAreWellFormed(t *testing.T) {
	t.Parallel()
	if len(settings) < 40 {
		t.Fatalf("only %d settings", len(settings))
	}
	for _, s := range settings {
		name := s.Env + "/" + s.Flag
		switch {
		case s.Env == "" && s.Flag == "":
			t.Errorf("a row has neither a variable nor a flag: %+v", s)
		case s.Env != "" && !settingEnvRe.MatchString(s.Env):
			t.Errorf("%s: variable name %q", name, s.Env)
		case s.Flag != "" && !settingFlagRe.MatchString(s.Flag):
			t.Errorf("%s: flag name %q", name, s.Flag)
		case s.Type < typeString || s.Type > typeInt:
			t.Errorf("%s: no type", name)
		case strings.TrimSpace(s.Usage) == "":
			t.Errorf("%s: no usage", name)
		case isNumeric(s.Type) && s.Range == 0:
			t.Errorf("%s: a duration or int needs a range", name)
		case !isNumeric(s.Type) && (s.Range != 0 || s.Max != 0):
			t.Errorf("%s: a range on a non-numeric setting", name)
		case s.Type == typeBool && s.Default != "false":
			// Every switch defaults to the fail-closed false (dev-rules §14): an
			// unset or blank variable keeps it.
			t.Errorf("%s: a bool setting must default to false", name)
		}
		if isNumeric(s.Type) {
			if _, err := parseNumber(&s, s.Default); err != nil {
				t.Errorf("%s: the default %q is %v", name, s.Default, err)
			}
		}
	}
}

// emptyEnv is an environment with nothing set.
func emptyEnv() envSource { return newFakeEnv(nil).envSource }

// TestSettings_ServerFlagsAreTheTable: the server registers exactly the
// table's flags, each with the table's default and a usage naming its variable.
func TestSettings_ServerFlagsAreTheTable(t *testing.T) {
	t.Parallel()
	fs := flag.NewFlagSet("t", flag.ContinueOnError)
	registerServerFlags(fs, emptyEnv())
	registered := map[string]*flag.Flag{}
	fs.VisitAll(func(f *flag.Flag) { registered[f.Name] = f })
	for _, s := range settings {
		if s.Flag == "" {
			continue
		}
		f, ok := registered[s.Flag]
		if !ok {
			t.Errorf("--%s is in the settings table but the server does not register it", s.Flag)
			continue
		}
		delete(registered, s.Flag)
		want := s.Default
		if s.Type == typeDuration {
			d, _ := time.ParseDuration(s.Default)
			want = d.String()
		}
		if s.Type == typeString || s.Type == typeOpenString || s.Type == typeInt || s.Type == typeDuration {
			if f.DefValue != want {
				t.Errorf("--%s: default %q, table %q", s.Flag, f.DefValue, want)
			}
		}
		if s.Env != "" && !strings.Contains(f.Usage, "$"+s.Env) {
			t.Errorf("--%s: usage does not name %s: %q", s.Flag, s.Env, f.Usage)
		}
	}
	for name := range registered {
		t.Errorf("the server registers --%s, which the settings table does not declare", name)
	}
}

// TestSettings_EveryVariableIsRead: the server reads every variable of the
// table — through a flag's default or readServerEnv.
func TestSettings_EveryVariableIsRead(t *testing.T) {
	t.Parallel()
	read := map[string]bool{}
	env := newFakeEnv(nil)
	env.lookup = func(k string) (string, bool) { read[k] = true; return "", false }
	registerServerFlags(flag.NewFlagSet("t", flag.ContinueOnError), env.envSource)
	readServerEnv(env.envSource)
	for _, s := range settings {
		if s.Env != "" && !read[s.Env] {
			t.Errorf("%s is in the settings table but the server never reads it", s.Env)
		}
	}
}

// TestSettings_FlagDefaultComesFromItsVariable: a set variable is the flag's
// default; the command line still wins.
func TestSettings_FlagDefaultComesFromItsVariable(t *testing.T) {
	t.Parallel()
	env := newFakeEnv(map[string]string{"TA_ADDR": ":9090", "TA_READ_TIMEOUT": "7s", "TA_RATE_LIMIT_PER_MIN": "0"})
	fs := flag.NewFlagSet("t", flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	f := registerServerFlags(fs, env.envSource)
	if f.Addr != ":9090" || f.ReadTimeout != 7*time.Second || f.RateLimitPerMin != 0 {
		t.Fatalf("from the environment: addr %q, read timeout %v, rate limit %d", f.Addr, f.ReadTimeout, f.RateLimitPerMin)
	}
	if err := fs.Parse([]string{"--addr=:7070"}); err != nil {
		t.Fatal(err)
	}
	if f.Addr != ":7070" {
		t.Fatalf("the command line did not win: %q", f.Addr)
	}
}

// numericCases is the parse contract of the duration and int settings: a
// full-string parse (a numeric PREFIX like "65536x" is not the number, #795
// F4), surrounding whitespace trimmed, never negative, zero only where the
// row allows it, and no more than the row's ceiling.
var numericCases = []struct {
	env, raw string
	want     int64 // when ok
	ok       bool
}{
	{"TA_MAX_BODY_BYTES", "4096", 4096, true},
	{"TA_MAX_BODY_BYTES", "  8192  ", 8192, true},
	{"TA_MAX_BODY_BYTES", "0", 0, false},
	{"TA_MAX_BODY_BYTES", "-1", 0, false},
	{"TA_MAX_BODY_BYTES", "abc", 0, false},
	{"TA_MAX_BODY_BYTES", "1048576x", 0, false},
	{"TA_MAX_BATCH_BODY_BYTES", "262144x", 0, false},
	{"TA_MAX_TENANT_DOC_BYTES", "65536x", 0, false},
	{"TA_MAX_TENANT_DOC_BYTES", "0", 0, false},
	{"TA_RATE_LIMIT_PER_MIN", "0", 0, true},
	{"TA_RATE_LIMIT_PER_MIN", "250", 250, true},
	{"TA_RATE_LIMIT_PER_MIN", "100rpm", 0, false},
	{"TA_RATE_LIMIT_PER_MIN", "-1", 0, false},
	{"TA_RATE_LIMIT_PER_MIN", "9223372036854775808", 0, false}, // past int on any platform
	{"TA_WRITE_QUEUE_DEPTH", "0", 0, true},
	{"TA_WRITE_QUEUE_DEPTH", "10000", 10000, true},
	{"TA_WRITE_QUEUE_DEPTH", "10001", 0, false},
	{"TA_WRITE_QUEUE_DEPTH", "3000000000", 0, false},
	{"TA_FEDERATION_HISTORY_MAX_REVOKED", "0", 0, false},
	{"TENANT_API_GIT_TIMEOUT", "250ms", int64(250 * time.Millisecond), true},
	{"TENANT_API_GIT_TIMEOUT", "0s", 0, false},
	{"TENANT_API_GIT_TIMEOUT", "-3s", 0, false},
	{"TA_GIT_FETCH_TIMEOUT", "not-a-duration", 0, false},
	{"TA_READ_TIMEOUT", "0s", 0, true},
	{"TA_READ_TIMEOUT", "-1s", 0, false},
	{"TA_FEDERATION_TOKEN_TTL", "-4h", 0, false},
}

func TestSettings_NumericParseContract(t *testing.T) {
	t.Parallel()
	for _, tc := range numericCases {
		s := settingIndex[tc.env]
		got, err := parseNumber(s, strings.TrimSpace(tc.raw))
		if (err == nil) != tc.ok || (tc.ok && got != tc.want) {
			t.Errorf("%s=%q: (%d, %v), want ok=%v %d", tc.env, tc.raw, got, err, tc.ok, tc.want)
		}
	}
}

// TestSettings_UnusableNumberRefusesTheStart: a duration or int variable the
// contract refuses stops the start, naming the variable, the value and the
// default; it is never read as the default (D8).
func TestSettings_UnusableNumberRefusesTheStart(t *testing.T) {
	t.Parallel()
	for _, tc := range numericCases {
		if tc.ok {
			continue
		}
		env := newFakeEnv(map[string]string{tc.env: tc.raw})
		s := settingIndex[tc.env]
		switch s.Type {
		case typeInt:
			env.EnvInt(tc.env)
		case typeDuration:
			env.EnvDuration(tc.env)
		}
		if len(env.failed) != 1 {
			t.Errorf("%s=%q: %d failures, want 1", tc.env, tc.raw, len(env.failed))
			continue
		}
		msg := env.failed[0].Error()
		for _, want := range []string{tc.env, strings.TrimSpace(tc.raw), "Refusing to start", s.Default} {
			if !strings.Contains(msg, want) {
				t.Errorf("%s=%q: the refusal does not name %q: %s", tc.env, tc.raw, want, msg)
			}
		}
	}
	// Unset and blank are the default, not a refusal.
	env := newFakeEnv(map[string]string{"TA_MAX_BODY_BYTES": "  "})
	if got := env.EnvInt("TA_MAX_BODY_BYTES"); got != 1<<20 || len(env.failed) != 0 {
		t.Errorf("blank TA_MAX_BODY_BYTES: %d, failures %v", got, env.failed)
	}
}

// TestCheckFlagRanges: a numeric flag given on the command line is held to
// its setting's range, as its variable is; the flag package already refuses
// one that does not parse.
func TestCheckFlagRanges(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		args []string
		bad  string // the flag named in the refusal; "" = accepted
	}{
		{nil, ""},
		{[]string{"--reload-interval=1ns"}, ""},
		{[]string{"--read-timeout=0s"}, ""},
		{[]string{"--rate-limit-per-min=0"}, ""},
		{[]string{"--reload-interval=0s"}, "-reload-interval"},
		{[]string{"--reload-interval=-1s"}, "-reload-interval"},
		{[]string{"--read-timeout=-1s"}, "-read-timeout"},
		{[]string{"--rate-limit-per-min=-1"}, "-rate-limit-per-min"},
		{[]string{"--federation-history-max-revoked=0"}, "-federation-history-max-revoked"},
	} {
		fs := flag.NewFlagSet("t", flag.ContinueOnError)
		fs.SetOutput(io.Discard)
		registerServerFlags(fs, emptyEnv())
		if err := fs.Parse(tc.args); err != nil {
			t.Fatalf("%v: %v", tc.args, err)
		}
		err := checkFlagRanges(fs)
		switch {
		case tc.bad == "" && err != nil:
			t.Errorf("%v refused: %v", tc.args, err)
		case tc.bad != "" && (err == nil || !strings.Contains(err.Error(), tc.bad)):
			t.Errorf("%v: %v, want a refusal naming %s", tc.args, err, tc.bad)
		}
	}
}
