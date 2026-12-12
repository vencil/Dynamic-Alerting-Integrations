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
	"github.com/vencil/threshold-exporter/pkg/confdmount"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

type cfgT = cfg.ThresholdConfig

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

// logProjCMClient is a fake API server holding a state ConfigMap, conf.d as
// two shards and the index the threshold-exporter chart renders over them,
// and the (empty) output ConfigMap, as `log-projection run` finds them in a
// cluster.
func logProjCMClient() *fake.Clientset {
	return fake.NewClientset(
		&corev1.ConfigMap{
			ObjectMeta: metav1.ObjectMeta{Name: "tenant-api-state", Namespace: "tenant-api"},
			Data: map[string]string{
				"_account_registry.yaml": "schema_version: v1\nnext_account_id: 1001\nallocations:\n  t1: 1000\n",
			},
		},
		&corev1.ConfigMap{
			ObjectMeta: metav1.ObjectMeta{Name: "threshold-config-index", Namespace: "monitoring"},
			Data:       map[string]string{ConfdIndexKey: `["threshold-config-aaaa","threshold-config-bbbb"]`},
		},
		&corev1.ConfigMap{
			ObjectMeta: metav1.ObjectMeta{Name: "threshold-config-aaaa", Namespace: "monitoring"},
			Data:       map[string]string{"_defaults.yaml": "defaults:\n  cpu: 80\n"},
		},
		&corev1.ConfigMap{
			ObjectMeta: metav1.ObjectMeta{Name: "threshold-config-bbbb", Namespace: "monitoring"},
			Data:       map[string]string{"t1.yaml": "tenants:\n  t1:\n    cpu: 70\n    _log_projection: enable\n"},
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
	src, out, err := logProjIO(sf, "threshold-config-index", "monitoring", "vector-projection", "vector", newClient)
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
	src, out, err := logProjIO(sf, "threshold-config-index", "monitoring", "vector-projection", "vector",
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

func confdFromIndex(t *testing.T, objs ...*corev1.ConfigMap) (*cfgT, error) {
	t.Helper()
	client := fake.NewClientset()
	for _, o := range objs {
		o.Namespace = "monitoring"
		if _, err := client.CoreV1().ConfigMaps("monitoring").Create(context.Background(), o, metav1.CreateOptions{}); err != nil {
			t.Fatal(err)
		}
	}
	read, err := confdSource("idx", "monitoring", "", func() (kubernetes.Interface, error) { return client, nil })
	if err != nil {
		t.Fatal(err)
	}
	return read(context.Background())
}

func cm(name string, data map[string]string) *corev1.ConfigMap {
	return &corev1.ConfigMap{ObjectMeta: metav1.ObjectMeta{Name: name}, Data: data}
}

// ADR-042 (#4477): every ConfigMap the index lists is read, and together they
// are one conf.d; a shard the index does not list is not read.
func TestConfdSource_ReadsEveryListedShard(t *testing.T) {
	c, err := confdFromIndex(t,
		cm("idx", map[string]string{ConfdIndexKey: `["s1","s2"]`}),
		cm("s1", map[string]string{"t1.yaml": "tenants:\n  t1:\n    _log_projection: enable\n"}),
		cm("s2", map[string]string{"t2.yaml": "tenants:\n  t2:\n    _log_projection: enable\n"}),
		cm("s-old", map[string]string{"t3.yaml": "tenants:\n  t3:\n    _log_projection: enable\n"}))
	if err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{"t1", "t2"} {
		if _, ok := c.Tenants[want]; !ok {
			t.Errorf("tenant %s not read: %v", want, c.Tenants)
		}
	}
	if _, ok := c.Tenants["t3"]; ok {
		t.Error("a shard the index does not list was read")
	}
}

// The reads that cannot give one conf.d fail the whole read (the runner then
// writes nothing and the last config stays in force).
func TestConfdSource_RefusesWhatIsNotOneConfd(t *testing.T) {
	// Each case names the reason it must be refused for: two checks can
	// refuse the same input (a name listed twice also puts its keys in "two"
	// ConfigMaps), and a test that only asks for an error keeps passing when
	// the check it names is gone.
	cases := map[string]struct {
		objs []*corev1.ConfigMap
		why  string
	}{
		"no index": {[]*corev1.ConfigMap{cm("s1", map[string]string{"t1.yaml": "tenants: {}\n"})},
			"get index ConfigMap"},
		"index without its key": {[]*corev1.ConfigMap{cm("idx", map[string]string{"other": `["s1"]`})},
			"no key " + ConfdIndexKey},
		"index not a JSON list": {[]*corev1.ConfigMap{cm("idx", map[string]string{ConfdIndexKey: `s1`})},
			"not a JSON array"},
		"empty index": {[]*corev1.ConfigMap{cm("idx", map[string]string{ConfdIndexKey: `[]`})},
			"lists no ConfigMap"},
		"a name twice": {[]*corev1.ConfigMap{cm("idx", map[string]string{ConfdIndexKey: `["s1","s1"]`}),
			cm("s1", map[string]string{"t1.yaml": "tenants: {}\n"})},
			`lists "s1" twice`},
		"not a ConfigMap name": {[]*corev1.ConfigMap{cm("idx", map[string]string{ConfdIndexKey: `["S_1"]`})},
			"not a ConfigMap name"},
		"a listed shard missing": {[]*corev1.ConfigMap{cm("idx", map[string]string{ConfdIndexKey: `["s1","s2"]`}),
			cm("s1", map[string]string{"t1.yaml": "tenants: {}\n"})},
			"get ConfigMap monitoring/s2"},
		"one key in two shards": {[]*corev1.ConfigMap{cm("idx", map[string]string{ConfdIndexKey: `["s1","s2"]`}),
			cm("s1", map[string]string{"t1.yaml": "tenants: {}\n"}),
			cm("s2", map[string]string{"t1.yaml": "tenants: {}\n"})},
			`key "t1.yaml" is in both ConfigMap s1 and s2`},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			_, err := confdFromIndex(t, tc.objs...)
			if err == nil {
				t.Fatal("read as a conf.d")
			}
			if !strings.Contains(err.Error(), tc.why) {
				t.Fatalf("refused, but not for %q: %v", tc.why, err)
			}
		})
	}
}

// confd-split writes a file that is not valid UTF-8 to binaryData, and the
// exporter's projected volume mounts it: the generator reads it too, and a
// key in binaryData counts for the one-key-in-two-ConfigMaps refusal.
func TestConfdSource_ReadsBinaryData(t *testing.T) {
	bin := func(name string, data map[string]string) *corev1.ConfigMap {
		c := cm(name, nil)
		c.BinaryData = map[string][]byte{}
		for k, v := range data {
			c.BinaryData[k] = []byte(v)
		}
		return c
	}
	c, err := confdFromIndex(t,
		cm("idx", map[string]string{ConfdIndexKey: `["s1","s2"]`}),
		cm("s1", map[string]string{"t1.yaml": "tenants:\n  t1:\n    _log_projection: enable\n"}),
		bin("s2", map[string]string{"t2.yaml": "tenants:\n  t2:\n    _log_projection: enable\n"}))
	if err != nil {
		t.Fatal(err)
	}
	if _, ok := c.Tenants["t2"]; !ok {
		t.Fatalf("t2 from binaryData not read: %v", c.Tenants)
	}
	_, err = confdFromIndex(t,
		cm("idx", map[string]string{ConfdIndexKey: `["s1","s2"]`}),
		cm("s1", map[string]string{"t1.yaml": "tenants: {}\n"}),
		bin("s2", map[string]string{"t1.yaml": "tenants: {}\n"}))
	if err == nil || !strings.Contains(err.Error(), `key "t1.yaml" is in both ConfigMap s1 and s2`) {
		t.Fatalf("a key in data of one and binaryData of another was not refused: %v", err)
	}
}

// The shards carry path-encoded keys (ADR-016): they are decoded by the
// exporter's own decoder, so a key that breaks the encoding is refused as
// the exporter refuses it, not loaded as a flat file.
func TestLoadConfdFiles_DecodesAsTheExporterDoes(t *testing.T) {
	// fin/_defaults.yaml reaches t1 only through the decoded tree: loaded
	// as the flat mount, t1 is still read but without cpu: 50.
	c, err := loadConfdFiles(map[string]string{
		confdmount.MarkerKey:  confdmount.MarkerValue,
		"_defaults.yaml":      "defaults:\n  cpu: 80\n",
		"fin.._defaults.yaml": "defaults:\n  cpu: 50\n",
		"fin..t1.yaml":        "tenants:\n  t1:\n    _log_projection: enable\n",
	})
	if err != nil {
		t.Fatal(err)
	}
	if got := c.Tenants["t1"]["cpu"].Default; got != "50" {
		t.Fatalf("t1 under fin/ did not inherit fin/_defaults.yaml (cpu %q): %v", got, c.Tenants)
	}
	if _, err := loadConfdFiles(map[string]string{
		confdmount.MarkerKey: confdmount.MarkerValue,
		"a...b.yaml":         "tenants:\n  t1: {}\n",
	}); err == nil {
		t.Fatal("a key that breaks the encoding was loaded")
	}
}
