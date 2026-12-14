package testutil

import (
	"flag"
	"strconv"
	"sync"
	"testing"
)

// repetitions counts, per test name, how many times this process has run
// that test: -test.count=N runs every test N times in one binary.
var repetitions repetitionCounts

type repetitionCounts struct {
	mu   sync.Mutex
	runs map[string]int
}

// next returns how many times name ran before this call, and counts this one.
func (r *repetitionCounts) next(name string) int {
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.runs == nil {
		r.runs = map[string]int{}
	}
	k := r.runs[name]
	r.runs[name] = k + 1
	return k
}

// RepetitionShard splits a deterministic matrix between the repetitions of
// t: under -test.count=N the k-th run of t (counted from 0) keeps the cells
// i with i%N == k%N, so N consecutive runs check every cell exactly once
// instead of every cell N times. Under -count=1 it keeps every cell, so
// PR CI and a local reproduction run the whole matrix.
//
// The cell index is the caller's: number the matrix's cells (or subtests)
// in a fixed order and ask keep(i) before running cell i. A matrix whose
// checks span cells (a count over the whole run, a must-trigger control)
// keeps the cells those checks need outside the split.
func RepetitionShard(t testing.TB) (keep func(i int) bool) {
	t.Helper()
	keep, k, n := repetitions.shard(t.Name(), testCount())
	if n > 1 {
		t.Logf("repetition %d of %d: this run checks the cells i with i%%%d == %d", k+1, n, n, k)
	}
	return keep
}

// shard counts one more run of name and returns the cells that run keeps
// under n repetitions, with its shard k.
func (r *repetitionCounts) shard(name string, n int) (keep func(i int) bool, k, nOut int) {
	k = r.next(name) % n
	return func(i int) bool { return i%n == k }, k, n
}

// testCount is the binary's -test.count, 1 when it is unset or not a
// positive number.
func testCount() int {
	f := flag.Lookup("test.count")
	if f == nil {
		return 1
	}
	n, err := strconv.Atoi(f.Value.String())
	if err != nil || n < 1 {
		return 1
	}
	return n
}
