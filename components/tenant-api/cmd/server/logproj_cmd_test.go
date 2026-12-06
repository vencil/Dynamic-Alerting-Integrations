package main

import (
	"bytes"
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	corev1 "k8s.io/api/core/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/client-go/kubernetes"
	"k8s.io/client-go/kubernetes/fake"
	"k8s.io/client-go/rest"

	"github.com/vencil/tenant-api/internal/federation/logprojection"
)

func logProjFixture(t *testing.T) (confd, state, tpl string) {
	t.Helper()
	root := t.TempDir()
	confd = filepath.Join(root, "conf.d")
	state = filepath.Join(root, "state")
	for _, d := range []string{confd, state} {
		if err := os.MkdirAll(d, 0o755); err != nil {
			t.Fatal(err)
		}
	}
	write := func(p, s string) {
		if err := os.WriteFile(p, []byte(s), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	write(filepath.Join(confd, "_defaults.yaml"), "defaults:\n  cpu: 80\n")
	write(filepath.Join(confd, "t1.yaml"), "tenants:\n  t1:\n    cpu: 70\n    _log_projection: enable\n")
	write(filepath.Join(state, "_account_registry.yaml"), "schema_version: v1\nnext_account_id: 1001\nallocations:\n  t1: 1000\n")
	tpl = filepath.Join("..", "..", "internal", "federation", "logprojection", "testdata", "template.yaml")
	return confd, state, tpl
}

func TestLogProjRender_WritesTheConfig(t *testing.T) {
	confd, state, tpl := logProjFixture(t)
	var out, errb bytes.Buffer
	rc := runLogProjCmd([]string{"render", "--config-dir", confd, "--state-from", state, "--template", tpl}, nil, &out, &errb)
	if rc != 0 {
		t.Fatalf("rc %d: %s", rc, errb.String())
	}
	if !strings.Contains(out.String(), `"t1":1000`) || !strings.Contains(out.String(), "  vl_tenant:\n") {
		t.Errorf("%s", out.String())
	}
}

func TestLogProjRender_ExitCodes(t *testing.T) {
	confd, state, tpl := logProjFixture(t)
	bad := filepath.Join(t.TempDir(), "bad")
	if err := os.MkdirAll(bad, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(bad, "_account_registry.yaml"),
		[]byte("schema_version: v1\nnext_account_id: 1001\nallocations: {t1: 1000, t2: 1000}\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	// A template from a chart before 0.16.0 (one sink per tenant) is an input
	// that cannot be used: nothing is written.
	old := filepath.Join(t.TempDir(), "old.yaml")
	if err := os.WriteFile(old, []byte("h: __DA_CONFIG_HASH__\na: '__DA_ACCOUNT_MAP__'\nvl_tenant___DA_ACCOUNT_ID__: {}\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	for name, tc := range map[string]struct {
		args []string
		rc   int
	}{
		"older chart's template": {[]string{"render", "--config-dir", confd, "--state-from", state, "--template", old}, 1},
		"no subcommand":          {nil, 2},
		"unknown":                {[]string{"show"}, 2},
		"missing flag":           {[]string{"render", "--config-dir", confd, "--template", tpl}, 2},
		"stray argument":         {[]string{"render", "--config-dir", confd, "--state-from", state, "--template", tpl, "x"}, 2},
		"damaged ledger":         {[]string{"render", "--config-dir", confd, "--state-from", bad, "--template", tpl}, 1},
		"missing template":       {[]string{"render", "--config-dir", confd, "--state-from", state, "--template", "/nonexistent"}, 1},
		"missing conf.d":         {[]string{"render", "--config-dir", "/nonexistent", "--state-from", state, "--template", tpl}, 1},
		"run missing flags":      {[]string{"run", "--template", tpl}, 2},
	} {
		var out, errb bytes.Buffer
		if rc := runLogProjCmd(tc.args, nil, &out, &errb); rc != tc.rc {
			t.Errorf("%s: rc %d, want %d (%s)", name, rc, tc.rc, errb.String())
		}
		if tc.rc != 0 && out.Len() != 0 {
			t.Errorf("%s: wrote output on failure", name)
		}
	}
}

func TestLoadConfdFiles_RefusesANonFileKey(t *testing.T) {
	for _, k := range []string{"../x.yaml", "a/b.yaml", "..", ""} {
		if _, err := loadConfdFiles(map[string]string{k: "tenants: {}\n"}); err == nil {
			t.Errorf("key %q loaded", k)
		}
	}
	c, err := loadConfdFiles(map[string]string{"_defaults.yaml": "defaults:\n  cpu: 80\n",
		"t1.yaml": "tenants:\n  t1:\n    _log_projection: enable\n"})
	if err != nil {
		t.Fatal(err)
	}
	if c.Tenants["t1"]["_log_projection"].Default != "enable" {
		t.Errorf("%v", c.Tenants["t1"])
	}
}

// #4212 review: a conf.d file the walk cannot read (a dangling symlink) fails
// the load; served without it, that tenant would read as not projected.
func TestLogProjRender_AnUnreadableConfdFileIsAnInputError(t *testing.T) {
	confd, state, tpl := logProjFixture(t)
	if err := os.Symlink(filepath.Join(confd, "missing.yaml"), filepath.Join(confd, "t2.yaml")); err != nil {
		t.Fatal(err)
	}
	var out, errb bytes.Buffer
	if rc := runLogProjCmd([]string{"render", "--config-dir", confd, "--state-from", state, "--template", tpl}, nil, &out, &errb); rc != 1 {
		t.Fatalf("rc %d (%s)", rc, errb.String())
	}
	if !strings.Contains(errb.String(), "unreadable") {
		t.Errorf("%s", errb.String())
	}
}

// logProjCMClient is a fake API server holding a state ConfigMap, a conf.d
// ConfigMap and the (empty) output ConfigMap, as `log-projection run` finds
// them in a cluster.
func logProjCMClient() *fake.Clientset {
	return fake.NewClientset(
		&corev1.ConfigMap{
			ObjectMeta: metav1.ObjectMeta{Name: "tenant-api-state", Namespace: "tenant-api"},
			Data: map[string]string{
				"_account_registry.yaml": "schema_version: v1\nnext_account_id: 1001\nallocations:\n  t1: 1000\n",
			},
		},
		&corev1.ConfigMap{
			ObjectMeta: metav1.ObjectMeta{Name: "threshold-config", Namespace: "monitoring"},
			Data: map[string]string{
				"_defaults.yaml": "defaults:\n  cpu: 80\n",
				"t1.yaml":        "tenants:\n  t1:\n    cpu: 70\n    _log_projection: enable\n",
			},
		},
		&corev1.ConfigMap{ObjectMeta: metav1.ObjectMeta{Name: "vector-projection", Namespace: "vector"}},
	)
}

// `run` reads its inputs and its output every interval; the Kubernetes client
// behind them is built once for the process, not once per read (#4212).
func TestLogProjIO_BuildsTheClientOnce(t *testing.T) {
	client := logProjCMClient()
	built := 0
	newClient := func() (kubernetes.Interface, error) {
		built++
		return client, nil
	}
	sf := stateFlags{Kind: "configmap", ConfigMapName: "tenant-api-state", Namespace: "tenant-api"}
	src, out, err := logProjIO(sf, "threshold-config", "monitoring", "vector-projection", "vector", newClient)
	if err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()
	for i := 0; i < 3; i++ {
		if _, err := out.Get(ctx); err != nil {
			t.Fatalf("read %d: output: %v", i, err)
		}
		state, err := src.State(ctx)
		if err != nil {
			t.Fatalf("read %d: state: %v", i, err)
		}
		if _, ok := state["_account_registry.yaml"]; !ok {
			t.Fatalf("read %d: state has no ledger: %v", i, state)
		}
		c, err := src.Confd(ctx)
		if err != nil {
			t.Fatalf("read %d: confd: %v", i, err)
		}
		if _, ok := c.Tenants["t1"]; !ok {
			t.Fatalf("read %d: conf.d has no t1", i)
		}
	}
	if built != 1 {
		t.Fatalf("client built %d times for 3 intervals of both inputs, want 1", built)
	}
}

// A client that cannot be built stops `run` at start (rc 1), not every
// interval as a read failure.
func TestLogProjIO_AClientThatCannotBeBuiltIsAStartError(t *testing.T) {
	sf := stateFlags{Kind: "configmap", ConfigMapName: "tenant-api-state", Namespace: "tenant-api"}
	_, _, err := logProjIO(sf, "", "", "vector-projection", "vector", func() (kubernetes.Interface, error) { return nil, errors.New("no in-cluster config") })
	if err == nil || !strings.Contains(err.Error(), "no in-cluster config") {
		t.Fatalf("err = %v, want the client error", err)
	}
}

// A state read in flight ends with the ctx the runner passes, which SIGTERM
// cancels; it does not run on to its own timeout (#4212).
func TestLogProjIO_StateReadEndsWithTheContext(t *testing.T) {
	release := make(chan struct{})
	defer close(release)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		select {
		case <-r.Context().Done():
		case <-release:
		}
	}))
	defer srv.Close()
	newClient := func() (kubernetes.Interface, error) {
		return kubernetes.NewForConfig(&rest.Config{Host: srv.URL})
	}
	sf := stateFlags{Kind: "configmap", ConfigMapName: "tenant-api-state", Namespace: "tenant-api", ConfigDir: t.TempDir()}
	src, _, err := logProjIO(sf, "", "", "vector-projection", "vector", newClient)
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan error, 1)
	go func() {
		_, err := src.State(ctx)
		done <- err
	}()
	time.Sleep(100 * time.Millisecond)
	cancel()
	select {
	case err := <-done:
		if err == nil {
			t.Fatal("a cancelled read returned no error")
		}
	case <-time.After(3 * time.Second):
		t.Fatal("the state read did not end within 3s of its context being cancelled")
	}
}

// `run` end to end against a fake API server: the output ConfigMap gets the
// config, its hash and the record; Helm's labels and annotations stay; a
// second run with nothing changed writes nothing.
func TestLogProjRun_WritesTheOutputConfigMap(t *testing.T) {
	client := logProjCMClient()
	cm, _ := client.CoreV1().ConfigMaps("vector").Get(context.Background(), "vector-projection", metav1.GetOptions{})
	cm.Labels = map[string]string{"app.kubernetes.io/managed-by": "Helm"}
	cm.Annotations = map[string]string{"meta.helm.sh/release-name": "vector"}
	if _, err := client.CoreV1().ConfigMaps("vector").Update(context.Background(), cm, metav1.UpdateOptions{}); err != nil {
		t.Fatal(err)
	}
	_, _, tplPath := logProjFixture(t)
	tpl, err := os.ReadFile(tplPath)
	if err != nil {
		t.Fatal(err)
	}
	sf := stateFlags{Kind: "configmap", ConfigMapName: "tenant-api-state", Namespace: "tenant-api"}
	src, out, err := logProjIO(sf, "threshold-config", "monitoring", "vector-projection", "vector",
		func() (kubernetes.Interface, error) { return client, nil })
	if err != nil {
		t.Fatal(err)
	}
	r := &logprojection.Runner{Source: src, Template: tpl, Out: out}
	ctx := context.Background()
	if err := r.Once(ctx); err != nil {
		t.Fatal(err)
	}
	got, err := client.CoreV1().ConfigMaps("vector").Get(ctx, "vector-projection", metav1.GetOptions{})
	if err != nil {
		t.Fatal(err)
	}
	hash := got.Annotations[logprojection.HashAnnotation]
	if len(hash) != 16 || !strings.Contains(got.Data[logprojection.ConfigKey], "config_hash: "+hash) ||
		!strings.Contains(got.Data[logprojection.ConfigKey], `"t1":1000`) {
		t.Fatalf("output: hash %q\n%s", hash, got.Data[logprojection.ConfigKey])
	}
	if got.Data[logprojection.AccountsKey] != "{\"t1\":1000}\n" {
		t.Errorf("record: %q", got.Data[logprojection.AccountsKey])
	}
	if got.Labels["app.kubernetes.io/managed-by"] != "Helm" || got.Annotations["meta.helm.sh/release-name"] != "vector" {
		t.Errorf("Helm's metadata lost: %v %v", got.Labels, got.Annotations)
	}
	if err := r.Once(ctx); err != nil {
		t.Fatal(err)
	}
	again, _ := client.CoreV1().ConfigMaps("vector").Get(ctx, "vector-projection", metav1.GetOptions{})
	if again.ResourceVersion != got.ResourceVersion {
		t.Errorf("an unchanged result was written again (%s → %s)", got.ResourceVersion, again.ResourceVersion)
	}
}

// The output ConfigMap is the chart's; a missing one is a wrong name, never
// created here.
func TestLogProjRun_AMissingOutputIsAnErrorNotCreated(t *testing.T) {
	client := fake.NewClientset()
	store := &logprojection.ConfigMapStore{Client: client, Namespace: "vector", Name: "vector-projection"}
	if _, err := store.Get(context.Background()); err == nil {
		t.Fatal("a missing output ConfigMap read as empty")
	}
}
