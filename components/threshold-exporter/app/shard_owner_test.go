package main

import (
	"context"
	"encoding/pem"
	"io"
	"log"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// fakeAPI is a TLS API server that checks what a real one would refuse.
func fakeAPI(t *testing.T, fail func(method, name string, n int) bool) (sa string, calls *[]string) {
	t.Helper()
	calls = &[]string{}
	srv := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		name := filepath.Base(r.URL.Path)
		*calls = append(*calls, r.Method+" "+name)
		if r.Header.Get("Authorization") != "Bearer tok" {
			w.WriteHeader(401)
			return
		}
		if fail(r.Method, name, len(*calls)) {
			w.WriteHeader(403)
			if name == "b" { // a proxy in between answers no Status object
				_, _ = io.WriteString(w, "proxy refused b")
				return
			}
			_, _ = io.WriteString(w, `{"message":"refused `+name+`"}`)
			return
		}
		if r.Method == http.MethodGet {
			if r.URL.Path != "/apis/apps/v1/namespaces/mon/replicasets/rs-1" {
				t.Errorf("GET %s", r.URL)
			}
			_, _ = io.WriteString(w, `{"metadata":{"uid":"u-1"}}`)
			return
		}
		b, _ := io.ReadAll(r.Body)
		want := `{"apiVersion":"v1","kind":"ConfigMap","metadata":{"name":"` + name + `","ownerReferences":[{"apiVersion":"apps/v1","kind":"ReplicaSet","name":"rs-1","uid":"u-1"}]}}`
		q := r.URL.Query()
		if string(b) != want || r.Header.Get("Content-Type") != "application/apply-patch+yaml" ||
			q.Get("fieldManager") != "da-shard-owner-u-1" || q.Get("force") != "false" ||
			!strings.HasPrefix(r.URL.Path, "/api/v1/namespaces/mon/configmaps/") {
			t.Errorf("%s %s %s", r.URL, r.Header, b)
		}
	}))
	t.Cleanup(srv.Close)
	u, _ := url.Parse(srv.URL)
	t.Setenv("KUBERNETES_SERVICE_HOST", u.Hostname())
	t.Setenv("KUBERNETES_SERVICE_PORT", u.Port())
	sa = t.TempDir()
	ca := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: srv.Certificate().Raw})
	for n, b := range map[string]string{"token": "tok\n", "namespace": "mon", "ca.crt": string(ca)} {
		if err := os.WriteFile(filepath.Join(sa, n), []byte(b), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	return sa, calls
}

func TestOwnShards(t *testing.T) {
	never := func(string, string, int) bool { return false }
	for _, tc := range []struct {
		name  string
		fail  func(string, string, int) bool
		want  int
		calls int
		log   string
	}{
		{"every shard", never, 0, 3, "owns every listed shard"},
		{"no ReplicaSet", func(m, _ string, _ int) bool { return m == "GET" }, 2, 3, "cannot read ReplicaSet rs-1: 403 Forbidden: refused rs-1"},
		{"one refused", func(_, n string, _ int) bool { return n == "a" }, 1, 5, "could not add owner rs-1 to a: 403 Forbidden: refused a"},
		{"all refused: tried once after the first", func(m, _ string, _ int) bool { return m == "PATCH" }, 2, 5, "could not add owner rs-1 to b: 403 Forbidden: proxy refused b"},
		{"a retry absorbs it", func(_, _ string, n int) bool { return n == 2 }, 0, 4, "owns every listed shard"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			sa, calls := fakeAPI(t, tc.fail)
			var out strings.Builder
			s, err := newInClusterShardOwner(sa, log.New(&out, "", 0))
			if err != nil {
				t.Fatal(err)
			}
			s.retryDelay = 0
			st := filepath.Join(t.TempDir(), "st")
			if err := writeShardOwnerStatus(st, s.run(context.Background(), "rs-1", []string{"a", "b"}), "rs-1"); err != nil {
				t.Fatal(err)
			}
			n, rs, err := readShardOwnerStatus(st)
			if n != tc.want || rs != "rs-1" || err != nil || len(*calls) != tc.calls || !strings.Contains(out.String(), tc.log) {
				t.Fatalf("n=%d rs=%q err=%v calls=%v log=%s", n, rs, err, *calls, out.String())
			}
		})
	}
}

// The token goes to the API server only: no proxy, no redirect, its CA checked.
func TestShardOwnerClientTalksToTheAPIServerOnly(t *testing.T) {
	sa, _ := fakeAPI(t, func(string, string, int) bool { return false })
	s, err := newInClusterShardOwner(sa, log.New(io.Discard, "", 0))
	if err != nil {
		t.Fatal(err)
	}
	tr := s.client.Transport.(*http.Transport)
	if tr.Proxy != nil || tr.TLSClientConfig.InsecureSkipVerify || tr.TLSClientConfig.RootCAs == nil {
		t.Errorf("transport: %+v", tr)
	}
	if err := s.client.CheckRedirect(nil, nil); err != http.ErrUseLastResponse {
		t.Errorf("a redirect is followed: %v", err)
	}
}

func TestOwnShardsWritesWhatTheRunFound(t *testing.T) {
	sa, _ := fakeAPI(t, func(string, string, int) bool { return false })
	st := filepath.Join(t.TempDir(), "st")
	ownShards(sa, "rs-1", []string{"a", "b"}, st, log.New(io.Discard, "", 0))
	if n, rs, err := readShardOwnerStatus(st); n != 0 || rs != "rs-1" || err != nil {
		t.Fatal(n, rs, err)
	}
}

func TestOwnShardsOutsideACluster(t *testing.T) {
	st := filepath.Join(t.TempDir(), "st")
	ownShards(t.TempDir(), "rs-1", []string{"a"}, st, log.New(io.Discard, "", 0))
	if n, _, err := readShardOwnerStatus(st); n != 1 || err != nil {
		t.Fatal(n, err)
	}
}

// Past the run's time limit no shard is asked for, and each counts as unowned.
func TestOwnShardsStopsAtTheTimeLimit(t *testing.T) {
	sa, calls := fakeAPI(t, func(string, string, int) bool { return false })
	s, err := newInClusterShardOwner(sa, log.New(io.Discard, "", 0))
	if err != nil {
		t.Fatal(err)
	}
	s.retryDelay = 0
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if n := s.run(ctx, "rs-1", []string{"a", "b"}); n != 2 || len(*calls) != 0 {
		t.Fatalf("n=%d calls=%v", n, *calls)
	}
}

// The process ends whatever the list holds, an empty one included: serving
// instead would hold the init container, and the pod, for ever.
func TestMainWithOwnShardsRunsOnceAndExits(t *testing.T) {
	if os.Getenv("SHARD_OWNER_MAIN") != "" {
		main()
		return
	}
	for list, want := range map[string]int{"": 0, "a b": 2} {
		st := filepath.Join(t.TempDir(), "st")
		ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
		defer cancel()
		cmd := exec.CommandContext(ctx, os.Args[0], "-test.run=^TestMainWithOwnShardsRunsOnceAndExits$",
			"-own-shards="+list, "-own-shards-as=rs-1", "-shard-owner-status="+st)
		cmd.Env = append(os.Environ(), "SHARD_OWNER_MAIN=1", "KUBERNETES_SERVICE_HOST=")
		if out, err := cmd.CombinedOutput(); err != nil {
			t.Fatalf("%q: %v\n%s", list, err, out)
		}
		if n, rs, err := readShardOwnerStatus(st); n != want || rs != "rs-1" || err != nil {
			t.Errorf("%q: %d %q %v", list, n, rs, err)
		}
	}
}
