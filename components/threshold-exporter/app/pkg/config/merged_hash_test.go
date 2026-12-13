package config

import (
	"strconv"
	"testing"
	"time"
)

// What merged_hash hashes (merged_hash.go): one value per threshold, the one
// the winning layer wrote, in the spelling and the YAML kind it wrote, and
// nothing read off the clock. Each tree is a root `_defaults.yaml`, the
// subtree levels under it and tenant tx in the deepest directory, hashed on
// every road that prints a merged_hash (mergedHashOfTree), so the roads are
// held to one answer while the semantics are pinned.

// hashTree is one tree of these tests: the defaults chain, root first, each
// level one directory deeper (`_defaults.yaml`, `l1/_defaults.yaml`,
// `l1/l2/_defaults.yaml`, …), and the tenant file in the deepest one.
type hashTree struct {
	levels []string
	tenant string
}

// mergedHashOfTree is tenant tx's merged_hash for tr as /effective answers
// at `at` (ResolveEffective), failing the test unless the exporter's
// (ComputeMergedHash) and /simulate's (SimulateEffective) are the same.
func mergedHashOfTree(t *testing.T, tr hashTree, at time.Time) string {
	t.Helper()
	files := map[string]string{}
	chain := make([][]byte, len(tr.levels))
	dir := ""
	for i, level := range tr.levels {
		if i > 0 {
			dir += "l" + strconv.Itoa(i) + "/"
		}
		files[dir+"_defaults.yaml"] = level
		chain[i] = []byte(level)
	}
	files[dir+"tx.yaml"] = tr.tenant
	dir = t.TempDir()
	writeMergeTree(t, dir, files)
	ec, err := ResolveEffective(dir, "tx", at)
	if err != nil {
		t.Fatalf("ResolveEffective: %v", err)
	}
	parsed := make([]ChainDefaults, len(chain))
	for i, b := range chain {
		parsed[i] = ParseChainDefaults(b)
	}
	exporter, err := ComputeMergedHash(ParseTenantDoc([]byte(tr.tenant)), "tx", parsed, TenantLayers{})
	if err != nil {
		t.Fatalf("ComputeMergedHash: %v", err)
	}
	sim, err := SimulateEffective(SimulateRequest{TenantID: "tx", TenantYAML: []byte(tr.tenant), DefaultsChainYAML: chain})
	if err != nil {
		t.Fatalf("SimulateEffective: %v", err)
	}
	if exporter != ec.MergedHash || sim.MergedHash != ec.MergedHash {
		t.Fatalf("merged_hash: /effective %s, exporter %s, /simulate %s — one input, three answers",
			ec.MergedHash, exporter, sim.MergedHash)
	}
	return ec.MergedHash
}

// lv is a defaults level writing key at value (YAML text).
func lv(key, value string) string { return "defaults:\n  " + key + ": " + value + "\n" }

// tenantTx is tenant tx's file writing key at value (YAML text); key ""
// writes nothing.
func tenantTx(key, value string) string {
	if key == "" {
		return "tenants:\n  tx: {}\n"
	}
	return "tenants:\n  tx:\n    " + key + ": " + value + "\n"
}

// TestMergedHash_OneValuePerThreshold pins that a threshold written under its
// two spellings across layers hashes as the one value /metrics serves, in the
// spelling of the layer that wins: as the tree that writes that spelling on
// every layer, and whatever value the losing spelling holds.
func TestMergedHash_OneValuePerThreshold(t *testing.T) {
	t.Parallel()
	const canon, retired = "mysql_threads_running", "mysql_cpu"
	cases := []struct {
		name               string
		twoSpellings, same hashTree
		// shadowedMoved is twoSpellings with only the losing spelling's
		// value changed.
		shadowedMoved hashTree
	}{{
		name:          "a subtree level's retired spelling over the root's canonical one",
		twoSpellings:  hashTree{[]string{lv(canon, "30"), lv(retired, "40")}, tenantTx("", "")},
		same:          hashTree{[]string{lv(retired, "30"), lv(retired, "40")}, tenantTx("", "")},
		shadowedMoved: hashTree{[]string{lv(canon, "31"), lv(retired, "40")}, tenantTx("", "")},
	}, {
		name:          "a subtree level's canonical spelling over the root's retired one",
		twoSpellings:  hashTree{[]string{lv(retired, "30"), lv(canon, "40")}, tenantTx("", "")},
		same:          hashTree{[]string{lv(canon, "30"), lv(canon, "40")}, tenantTx("", "")},
		shadowedMoved: hashTree{[]string{lv(retired, "31"), lv(canon, "40")}, tenantTx("", "")},
	}, {
		name:          "the tenant's retired spelling over the chain's canonical one",
		twoSpellings:  hashTree{[]string{lv(canon, "80")}, tenantTx(retired, `"60"`)},
		same:          hashTree{[]string{lv(retired, "80")}, tenantTx(retired, `"60"`)},
		shadowedMoved: hashTree{[]string{lv(canon, "81")}, tenantTx(retired, `"60"`)},
	}}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got := mergedHashOfTree(t, tc.twoSpellings, fixedNow)
			if want := mergedHashOfTree(t, tc.same, fixedNow); got != want {
				t.Errorf("two spellings hash %s, the winning spelling on every layer %s: the losing spelling is still hashed", got, want)
			}
			if moved := mergedHashOfTree(t, tc.shadowedMoved, fixedNow); moved != got {
				t.Errorf("the losing spelling's value moved merged_hash (%s → %s): /metrics serves none of it", got, moved)
			}
		})
	}
}

// TestMergedHash_AScheduleIsTheWinningLayersWhole pins that a schedule is
// hashed as the one layer that wins it wrote it: over a lower layer's
// schedule it takes none of that schedule's leaves (the lower night window
// is not hashed), so it hashes as the same schedule over a lower scalar.
func TestMergedHash_AScheduleIsTheWinningLayersWhole(t *testing.T) {
	t.Parallel()
	const key = "redis_connected_clients"
	night := "\n    default: \"150\"\n    overrides:\n      - window: \"22:00-06:00\"\n        value: \"300\""
	over := "\n    default: \"160\""
	tenantOver := "tenants:\n  tx:\n    " + key + ":\n      default: \"160\"\n"
	root := lv("redis_memory", "70")
	cases := []struct {
		name                     string
		overSchedule, overScalar hashTree
	}{{
		name:         "the tenant's schedule over a subtree level's",
		overSchedule: hashTree{[]string{root, lv(key, night)}, tenantOver},
		overScalar:   hashTree{[]string{root, lv(key, `"150"`)}, tenantOver},
	}, {
		name:         "a deeper subtree level's schedule over a shallower one's",
		overSchedule: hashTree{[]string{root, lv(key, night), lv(key, over)}, tenantTx("", "")},
		overScalar:   hashTree{[]string{root, lv(key, `"150"`), lv(key, over)}, tenantTx("", "")},
	}}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got, want := mergedHashOfTree(t, tc.overSchedule, fixedNow), mergedHashOfTree(t, tc.overScalar, fixedNow)
			if got != want {
				t.Errorf("schedule over a schedule hashes %s, the same schedule over a scalar %s: the lower schedule's leaves are still hashed", got, want)
			}
		})
	}
}

// TestMergedHash_TheKindWrittenIsHashed pins that the value is hashed as
// written: the same number written as an int, as a string and in hex are
// three hashes, though /metrics serves one value for all three. (An int and
// a float of the same value are one JSON number, `80` and `80.0` alike, as
// they always were.)
func TestMergedHash_TheKindWrittenIsHashed(t *testing.T) {
	t.Parallel()
	seen := map[string]string{}
	for _, v := range []string{`80`, `"80"`, `0x50`} {
		h := mergedHashOfTree(t, hashTree{[]string{lv("redis_memory", "70")}, tenantTx("redis_connected_clients", v)}, fixedNow)
		if prev, dup := seen[h]; dup {
			t.Errorf("%s and %s hash alike (%s): the value as written is not hashed", prev, v, h)
		}
		seen[h] = v
	}
}

// TestMergedHash_AnExpiryPassingMovesNothing pins that `expires:` is not
// read: the hash of a tree whose time-boxed value expires between two
// instants is the same at both, so a reload with no file edited sees no
// change.
func TestMergedHash_AnExpiryPassingMovesNothing(t *testing.T) {
	t.Parallel()
	tr := hashTree{
		[]string{lv("redis_connected_clients", "100")},
		"tenants:\n  tx:\n    redis_connected_clients:\n      default: \"90\"\n      expires: \"2026-09-01T00:00:00Z\"\n",
	}
	expiry := time.Date(2026, 9, 1, 0, 0, 0, 0, time.UTC)
	before, after := mergedHashOfTree(t, tr, expiry.Add(-time.Hour)), mergedHashOfTree(t, tr, expiry.Add(time.Hour))
	if before != after {
		t.Errorf("merged_hash %s before the expiry, %s after it, with no file edited", before, after)
	}
}
