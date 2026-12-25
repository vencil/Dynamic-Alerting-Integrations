package gitops

import (
	"fmt"
	"strings"
	"sync"
)

// repoLocs are where the repository is, as git reports it from w.gitDir.
// None of them moves while the Writer serves — a checkout, a commit, a
// branch switch or a worktree add moves none of them — so git is asked
// once (Writer.repo, on first use rather than in NewWriter), not on every
// write. The repository must exist at w.gitDir before that first use: asked
// earlier from a directory inside some other repository, rev-parse answers
// for the outer one, and that answer would be kept.
type repoLocs struct {
	top          string // rev-parse --show-toplevel
	prefix       string // rev-parse --show-prefix: w.gitDir under top, "" or ending in "/"
	absGitDir    string // rev-parse --absolute-git-dir: the serving worktree's own git dir
	objectFormat string // rev-parse --show-object-format
	commonDir    string // rev-parse --path-format=absolute --git-common-dir
}

// repoLocCache holds repoLocs once one ask has succeeded. A failed ask is
// not kept: the next caller asks again (a Writer can be made before its
// repository exists).
type repoLocCache struct {
	lock sync.Mutex // not "mu": that name is the tree lock (TestTreeLock_OnlyTheHelpersLockDirectly)
	locs *repoLocs
}

// known is the locations if repo has asked already, else nil. It runs no git.
func (c *repoLocCache) known() *repoLocs {
	c.lock.Lock()
	defer c.lock.Unlock()
	return c.locs
}

// repo returns the repository's locations, asking git (one read-only
// rev-parse) the first time only. Safe outside w.mu.
func (w *Writer) repo() (repoLocs, error) {
	c := &w.repoLocs
	c.lock.Lock()
	defer c.lock.Unlock()
	if c.locs != nil {
		return *c.locs, nil
	}
	out, err := w.git(readAt(w.gitDir), "rev-parse",
		"--show-toplevel", "--show-prefix", "--absolute-git-dir", "--show-object-format",
		"--path-format=absolute", "--git-common-dir")
	if err != nil {
		return repoLocs{}, err
	}
	lines := strings.Split(strings.TrimSuffix(string(out), "\n"), "\n")
	if len(lines) != 5 {
		return repoLocs{}, fmt.Errorf("git rev-parse: want 5 lines, got %q", out)
	}
	for i := range lines {
		lines[i] = strings.TrimSpace(lines[i])
	}
	c.locs = &repoLocs{top: lines[0], prefix: lines[1], absGitDir: lines[2], objectFormat: lines[3], commonDir: lines[4]}
	return *c.locs, nil
}
