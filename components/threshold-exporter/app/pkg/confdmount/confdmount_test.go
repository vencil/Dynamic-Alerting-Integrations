package confdmount

import (
	"errors"
	"math/rand"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestEncodeDecode_Contract(t *testing.T) {
	t.Parallel()
	ok := map[string]string{
		"db-a.yaml":                  "db-a.yaml",
		"_defaults.yaml":             "_defaults.yaml",
		"finance/us/_defaults.yaml":  "finance..us.._defaults.yaml",
		"team-a/db_b.v2.yml":         "team-a..db_b.v2.yml",
		"a/b/c/d.yaml":               "a..b..c..d.yaml",
		"A-1/_routing_profiles.yaml": "A-1.._routing_profiles.yaml",
	}
	for rel, key := range ok {
		got, err := EncodeKey(rel)
		if err != nil || got != key {
			t.Errorf("EncodeKey(%q) = %q, %v; want %q", rel, got, err, key)
		}
		back, err := DecodeKey(key)
		if err != nil || back != rel {
			t.Errorf("DecodeKey(%q) = %q, %v; want %q", key, back, err, rel)
		}
	}
}

func TestEncodeKey_Refuses(t *testing.T) {
	t.Parallel()
	for _, rel := range []string{
		"", "/abs.yaml", "a//b.yaml", "a/./b.yaml", "a/../b.yaml", "a/",
		"a..b/c.yaml",                 // a segment holding the separator
		".hidden/c.yaml", "a/.c.yaml", // starts with '.'
		"a./c.yaml",           // ends with '.': `a...c.yaml` would not decode back
		"db b.yaml", "é.yaml", // characters a key may not hold
		strings.Repeat("a", 250) + "/x.yaml", // 257 bytes once encoded
	} {
		if k, err := EncodeKey(rel); err == nil {
			t.Errorf("EncodeKey(%q) = %q, want a refusal", rel, k)
		}
	}
}

func TestDecodeKey_RefusesWhatEncodeCannotProduce(t *testing.T) {
	t.Parallel()
	for _, key := range []string{
		"a...b",  // splits into `a` / `.b`: `.b` starts with '.'
		"a....b", // `a` / `` / `b`: an empty segment
		"..a",    // `` / `a`
		"a..",    // `a` / ``
		".a",     // hidden
		"a.",     // ends with '.'
		"x..y z", // a space
		"",       // empty
		strings.Repeat("a", MaxKeyBytes+1),
	} {
		if rel, err := DecodeKey(key); err == nil {
			t.Errorf("DecodeKey(%q) = %q, want a refusal", key, rel)
		}
	}
	// The limit itself is accepted.
	if _, err := DecodeKey(strings.Repeat("a", MaxKeyBytes)); err != nil {
		t.Errorf("a %d-byte key: %v", MaxKeyBytes, err)
	}
}

// Encode and decode are inverse on everything they accept: every random
// string over the key alphabet either fails to decode, or decodes to a path
// that encodes back to exactly that key (injectivity of the encoding), and
// every random valid path round-trips.
func TestEncodeDecode_InverseOnRandomInputs(t *testing.T) {
	t.Parallel()
	r := rand.New(rand.NewSource(4266))
	alpha := "ab.-_.."
	for range 20000 {
		n := 1 + r.Intn(12)
		var b strings.Builder
		for range n {
			b.WriteByte(alpha[r.Intn(len(alpha))])
		}
		key := b.String()
		rel, err := DecodeKey(key)
		if err != nil {
			continue
		}
		back, err := EncodeKey(rel)
		if err != nil || back != key {
			t.Fatalf("DecodeKey(%q) = %q, but EncodeKey gives %q, %v", key, rel, back, err)
		}
	}
	segAlpha := "ab-_."
	for range 20000 {
		var segs []string
		for range 1 + r.Intn(4) {
			var b strings.Builder
			for range 1 + r.Intn(6) {
				b.WriteByte(segAlpha[r.Intn(len(segAlpha))])
			}
			segs = append(segs, b.String())
		}
		rel := strings.Join(segs, "/")
		key, err := EncodeKey(rel)
		if err != nil {
			continue
		}
		back, err := DecodeKey(key)
		if err != nil || back != rel {
			t.Fatalf("EncodeKey(%q) = %q, but DecodeKey gives %q, %v", rel, key, back, err)
		}
	}
}

func TestCheckSet(t *testing.T) {
	t.Parallel()
	reasons := func(rels ...string) []string {
		var out []string
		for _, e := range CheckSet(rels) {
			out = append(out, e.Error())
		}
		return out
	}
	if got := reasons("a.yaml", "team/b.yaml", "team/_defaults.yaml", "_defaults.yaml"); len(got) != 0 {
		t.Fatalf("a valid set refused: %v", got)
	}
	cases := map[string][]string{
		"case-insensitive file":      {"db-a.yaml", "DB-A.yaml"},
		"case-insensitive directory": {"Team/a.yaml", "team/b.yaml"},
		"file is also a directory":   {"team", "team/a.yaml"},
		"file vs directory, case":    {"TEAM", "team/a.yaml"},
		"a path breaking a rule":     {"ok.yaml", "a..b/c.yaml"},
	}
	for name, set := range cases {
		if got := reasons(set...); len(got) == 0 {
			t.Errorf("%s: %v accepted", name, set)
		}
	}
}

// ── Materialize ───────────────────────────────────────────────────────

func write(t *testing.T, p, body string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
		t.Fatal(err)
	}
}

// tree lists dst's files (relative, slash) with their content, OwnerFile left out.
func tree(t *testing.T, dst string) map[string]string {
	t.Helper()
	out := map[string]string{}
	err := filepath.WalkDir(dst, func(p string, d os.DirEntry, err error) error {
		if err != nil || d.IsDir() {
			return err
		}
		rel, _ := filepath.Rel(dst, p)
		if rel == OwnerFile {
			return nil
		}
		b, err := os.ReadFile(p)
		out[filepath.ToSlash(rel)] = string(b)
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
	return out
}

func equalTree(t *testing.T, got, want map[string]string) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("tree = %v, want %v", got, want)
	}
	for k, v := range want {
		if got[k] != v {
			t.Fatalf("tree = %v, want %v", got, want)
		}
	}
}

// kubeletMount builds a ConfigMap volume the way the kubelet's
// AtomicWriter does: the keys as regular files in `..<gen>`, `..data`
// pointing at it, and each key a top-level symlink through `..data`.
// Calling it again on the same src swaps `..data` atomically to a new
// generation and removes the old one.
func kubeletMount(t *testing.T, src, gen string, keys map[string]string) {
	t.Helper()
	genDir := filepath.Join(src, ".."+gen)
	if err := os.MkdirAll(genDir, 0o755); err != nil {
		t.Fatal(err)
	}
	for k, v := range keys {
		write(t, filepath.Join(genDir, k), v)
	}
	old, _ := os.Readlink(filepath.Join(src, "..data"))
	tmp := filepath.Join(src, "..data_tmp")
	if err := os.Symlink(".."+gen, tmp); err != nil {
		t.Fatal(err)
	}
	if err := os.Rename(tmp, filepath.Join(src, "..data")); err != nil {
		t.Fatal(err)
	}
	ents, _ := os.ReadDir(src)
	for _, e := range ents {
		if !strings.HasPrefix(e.Name(), "..") {
			if _, ok := keys[e.Name()]; !ok {
				_ = os.Remove(filepath.Join(src, e.Name()))
			}
		}
	}
	for k := range keys {
		link := filepath.Join(src, k)
		if _, err := os.Lstat(link); err == nil {
			continue
		}
		if err := os.Symlink(filepath.Join("..data", k), link); err != nil {
			t.Fatal(err)
		}
	}
	if old != "" {
		_ = os.RemoveAll(filepath.Join(src, old))
	}
}

func TestMaterialize_DecodesKubeletMount(t *testing.T) {
	t.Parallel()
	src, dst := t.TempDir(), filepath.Join(t.TempDir(), "tree")
	kubeletMount(t, src, "2026_12_02_01", map[string]string{
		MarkerKey:                     MarkerValue + "\n",
		"_defaults.yaml":              "defaults: {}\n",
		"finance..us.._defaults.yaml": "defaults: {x: 1}\n",
		"finance..us..db-a.yaml":      "tenants: {db-a: {}}\n",
	})
	res, err := Materialize(src, dst)
	if err != nil {
		t.Fatal(err)
	}
	if !res.Encoded || res.Generation != "..2026_12_02_01" || res.Files != 3 || res.Written != 3 {
		t.Fatalf("result = %+v", res)
	}
	equalTree(t, tree(t, dst), map[string]string{
		"_defaults.yaml":            "defaults: {}\n",
		"finance/us/_defaults.yaml": "defaults: {x: 1}\n",
		"finance/us/db-a.yaml":      "tenants: {db-a: {}}\n",
	})

	// An unchanged file is not rewritten: same inode, so the walker's
	// mtime fast path holds.
	before, _ := os.Stat(filepath.Join(dst, "_defaults.yaml"))
	kubeletMount(t, src, "2026_12_02_02", map[string]string{
		MarkerKey:                MarkerValue + "\n",
		"_defaults.yaml":         "defaults: {}\n",
		"finance..us..db-a.yaml": "tenants: {db-a: {y: 2}}\n",
		"ops..db-b.yaml":         "tenants: {db-b: {}}\n",
	})
	res, err = Materialize(src, dst)
	if err != nil {
		t.Fatal(err)
	}
	if res.Written != 2 || res.Removed != 1 || res.Generation != "..2026_12_02_02" {
		t.Fatalf("result = %+v", res)
	}
	after, _ := os.Stat(filepath.Join(dst, "_defaults.yaml"))
	if !os.SameFile(before, after) {
		t.Fatal("an unchanged file was rewritten")
	}
	equalTree(t, tree(t, dst), map[string]string{
		"_defaults.yaml":       "defaults: {}\n",
		"finance/us/db-a.yaml": "tenants: {db-a: {y: 2}}\n",
		"ops/db-b.yaml":        "tenants: {db-b: {}}\n",
	})
	// Nothing changed: nothing written.
	res, err = Materialize(src, dst)
	if err != nil || res.Changed() {
		t.Fatalf("second identical decode: %+v, %v", res, err)
	}
}

func TestMaterialize_MirrorsAMountWithoutTheMarker(t *testing.T) {
	t.Parallel()
	src, dst := t.TempDir(), t.TempDir()
	kubeletMount(t, src, "g1", map[string]string{
		"db-a.yaml": "a\n",
		"a..b.yaml": "kept as it is\n", // no marker: not decoded
	})
	res, err := Materialize(src, dst)
	if err != nil || res.Encoded {
		t.Fatalf("%+v, %v", res, err)
	}
	equalTree(t, tree(t, dst), map[string]string{"db-a.yaml": "a\n", "a..b.yaml": "kept as it is\n"})
}

func TestMaterialize_FileAndDirectorySwapPlaces(t *testing.T) {
	t.Parallel()
	src, dst := t.TempDir(), t.TempDir()
	kubeletMount(t, src, "g1", map[string]string{MarkerKey: MarkerValue, "team": "f\n", "x..y.yaml": "1\n"})
	if _, err := Materialize(src, dst); err != nil {
		t.Fatal(err)
	}
	kubeletMount(t, src, "g2", map[string]string{MarkerKey: MarkerValue, "team..a.yaml": "a\n", "x": "2\n"})
	if _, err := Materialize(src, dst); err != nil {
		t.Fatal(err)
	}
	equalTree(t, tree(t, dst), map[string]string{"team/a.yaml": "a\n", "x": "2\n"})
	if _, err := os.Stat(filepath.Join(dst, "x", "y.yaml")); err == nil {
		t.Fatal("stale directory kept")
	}
}

func TestMaterialize_RefusesAndWritesNothing(t *testing.T) {
	t.Parallel()
	cases := map[string]map[string]string{
		"undecodable key":   {MarkerKey: MarkerValue, "a...b.yaml": "x"},
		"case collision":    {MarkerKey: MarkerValue, "t..a.yaml": "x", "T..b.yaml": "y"},
		"file is directory": {MarkerKey: MarkerValue, "t": "x", "t..b.yaml": "y"},
		"unknown encoding":  {MarkerKey: "path-v9", "a.yaml": "x"},
	}
	for name, keys := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			src, dst := t.TempDir(), t.TempDir()
			write(t, filepath.Join(dst, OwnerFile), "")
			write(t, filepath.Join(dst, "prev.yaml"), "previous generation\n")
			kubeletMount(t, src, "g1", keys)
			if _, err := Materialize(src, dst); err == nil {
				t.Fatal("accepted")
			}
			equalTree(t, tree(t, dst), map[string]string{"prev.yaml": "previous generation\n"})
		})
	}
}

func TestMaterialize_RefusesATargetItDoesNotOwn(t *testing.T) {
	t.Parallel()
	src := t.TempDir()
	kubeletMount(t, src, "g1", map[string]string{"a.yaml": "a"})

	foreign := t.TempDir()
	write(t, filepath.Join(foreign, "keep-me.txt"), "mine")
	if _, err := Materialize(src, foreign); err == nil {
		t.Fatal("decoded into a directory holding someone else's files")
	}
	if b, _ := os.ReadFile(filepath.Join(foreign, "keep-me.txt")); string(b) != "mine" {
		t.Fatal("a foreign file was touched")
	}

	real := t.TempDir()
	link := filepath.Join(t.TempDir(), "link")
	if err := os.Symlink(real, link); err != nil {
		t.Fatal(err)
	}
	if _, err := Materialize(src, link); err == nil {
		t.Fatal("decoded into a symlinked root")
	}
	if _, err := Materialize(src, filepath.Join(src, "inside")); err == nil {
		t.Fatal("decoded into the mount itself")
	}
	// A decode directory that does not exist yet, under a link into the
	// mount: the link is resolved through the missing tail, and nothing is
	// written into the mount.
	viaLink := filepath.Join(t.TempDir(), "to-mount")
	if err := os.Symlink(src, viaLink); err != nil {
		t.Fatal(err)
	}
	if _, err := Materialize(src, filepath.Join(viaLink, "out", "deeper")); err == nil {
		t.Fatal("decoded into the mount through a link above a missing directory")
	}
	if _, err := os.Lstat(filepath.Join(src, "out")); err == nil {
		t.Fatal("a directory was created inside the mount")
	}
}

func TestMaterialize_RefusesANestedMount(t *testing.T) {
	t.Parallel()
	src, dst := t.TempDir(), t.TempDir()
	write(t, filepath.Join(src, "team", "a.yaml"), "a")
	if _, err := Materialize(src, dst); err == nil {
		t.Fatal("a mount holding a directory was accepted")
	}
}

// A swap that lands between reading the keys and re-checking `..data` is
// retried, so the result is ONE generation, never a mix: the first attempt
// reads g1, the kubelet swaps to g2 before the re-check, and the snapshot
// returned is g2 whole.
func TestReadMount_RetriesAcrossASwap(t *testing.T) {
	t.Parallel()
	src := t.TempDir()
	kubeletMount(t, src, "g1", map[string]string{"a.yaml": "1", "b.yaml": "1"})
	attempts := 0
	snap, err := readMountWith(src, func(n int) {
		attempts = n + 1
		if n == 0 {
			kubeletMount(t, src, "g2", map[string]string{"a.yaml": "2", "b.yaml": "2"})
		}
	})
	if err != nil {
		t.Fatal(err)
	}
	if attempts != 2 || snap.generation != "..g2" ||
		string(snap.files["a.yaml"]) != "2" || string(snap.files["b.yaml"]) != "2" {
		t.Fatalf("attempts=%d generation=%q files=%v", attempts, snap.generation, snap.files)
	}
	// A mount that never settles is an error, not a mixed snapshot.
	gen := 3
	_, err = readMountWith(src, func(int) {
		kubeletMount(t, src, "g"+strings.Repeat("x", gen), map[string]string{"a.yaml": "x"})
		gen++
	})
	if err == nil {
		t.Fatal("a mount swapped on every attempt was accepted")
	}
}

func TestRefuseEncodedRoot(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	if err := RefuseEncodedRoot(dir); err != nil {
		t.Fatalf("plain dir refused: %v", err)
	}
	kubeletMount(t, dir, "g1", map[string]string{MarkerKey: MarkerValue, "a..b.yaml": "x"})
	var ere *EncodedRootError
	if err := RefuseEncodedRoot(dir); !errors.As(err, &ere) {
		t.Fatalf("encoded mount not refused: %v", err)
	}
}
