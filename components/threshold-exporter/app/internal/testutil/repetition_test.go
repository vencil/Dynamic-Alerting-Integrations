package testutil

import "testing"

// N consecutive runs of one test keep every cell exactly once, whatever the
// matrix size against N, and the run after them starts the cycle again.
func TestRepetitionShard_ConsecutiveRunsKeepEachCellOnce(t *testing.T) {
	t.Parallel()
	for _, n := range []int{1, 3, 10} {
		for _, cells := range []int{0, 1, 7, 28, 1440} {
			var counts repetitionCounts
			seen := make([]int, cells)
			for run := 0; run < n; run++ {
				keep, _, _ := counts.shard("T", n)
				for i := range cells {
					if keep(i) {
						seen[i]++
					}
				}
			}
			for i, c := range seen {
				if c != 1 {
					t.Fatalf("n=%d cells=%d: cell %d kept %d times over %d runs, want 1", n, cells, i, c, n)
				}
			}
			if _, k, _ := counts.shard("T", n); k != 0 {
				t.Errorf("n=%d: run %d is shard %d, want the cycle to restart at 0", n, n, k)
			}
		}
	}
}

// Each test name keeps its own count: another test's runs do not move it.
func TestRepetitionShard_CountsPerTestName(t *testing.T) {
	t.Parallel()
	var counts repetitionCounts
	counts.next("A")
	counts.next("A")
	if k := counts.next("B"); k != 0 {
		t.Errorf("first run of B is run %d, want 0", k)
	}
	if k := counts.next("A"); k != 2 {
		t.Errorf("third run of A is run %d, want 2", k)
	}
}

// Under -count=1 (this package's own run, or any) every cell is kept.
func TestRepetitionShard_CountOneKeepsEverything(t *testing.T) {
	if testCount() != 1 {
		t.Skipf("-test.count=%d", testCount())
	}
	keep := RepetitionShard(t)
	for i := range 100 {
		if !keep(i) {
			t.Fatalf("cell %d dropped under -count=1", i)
		}
	}
}
