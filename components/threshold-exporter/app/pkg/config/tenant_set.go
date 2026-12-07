package config

import (
	"fmt"
	"path"
	"sort"

	"github.com/vencil/threshold-exporter/pkg/confdname"
)

// TenantSet is the answer to "which tenants does this conf.d tree hold", for
// a reader that is not the exporter but must agree with it (tenant-api's
// fleet checks, AccountID backfill and orphan detection, #4609).
//
// ⛔ IDs IS declaredTenantIDs, NOT A SECOND RULE. A tenant exists when some
// tenant (non-`_`) file declares it on the walker's own full decode — at any
// depth, several to a file — which is what /metrics, /effective's Locate and
// the federation token check (#4601) all read. A file's NAME says nothing:
// `team-a-pair.yaml` declaring `pa` and `pb` holds two tenants and no
// `team-a-pair`.
//
// ⛔ Unread IS WHY A READER MAY NOT TREAT IDs AS COMPLETE. A file whose
// declarations the walk could not read declares nothing on the exporter, but
// it may be a live tenant whose file just broke. A reader for whom
// under-counting is the dangerous direction (the orphan detector: every
// artifact of a hidden tenant would be flagged; the empty-fleet guards: a
// lost AccountID ledger would look like Day 0) must read a non-empty Unread
// as "the set may be larger" (#1680). That is the reader's call, not this
// type's: IDs is exactly the exporter's set either way.
type TenantSet struct {
	// IDs is every declared tenant, sorted, each once — a tenant declared in
	// two files (the exporter rejects the whole tree for it, Conflict) is
	// still one tenant that exists.
	IDs []string
	// Unread is the root-relative slash path of every entry that could
	// declare tenants but was not read for them, sorted, each once:
	//
	//   - a tenant (non-`_`) file the full decode rejected (TreeFile.ParseFailed);
	//   - an Unreadable entry (stat_error, read_error, special_file), unless
	//     its base name is `_`-prefixed: such a file is never parsed for
	//     tenants, so it hides none;
	//   - a directory the walk could not list (walk_error), whatever its
	//     name: the walk descends `_` directories too, and nothing under it
	//     was seen;
	//   - a symlink to a directory the walk does not descend
	//     (NotFiles, directory_symlink). A config-named real directory
	//     (directory) is descended like any other and hides nothing.
	Unread []string
	// Empty is the root-relative slash path of every tenant (non-`_`) file
	// that was read and parses but declares no tenant, sorted: an empty
	// file, comments only, `tenants:` null or `{}` — a shell someone made
	// ahead of the tenant (no tool here writes one), a file emptied to
	// offboard its tenants, or one truncated in place. It
	// holds no tenant on the exporter, and is not in Unread: nothing in it
	// was missed. A reader whose dangerous direction is "the fleet looks
	// empty" (the AccountID ledger guards) counts it all the same, because
	// a truncation is what those guards defend against.
	Empty []string
	// Declaring maps the root-relative slash path of every tenant (non-`_`)
	// file that declares at least one tenant to the ids it declares, sorted.
	// A tenant declared in two files is under both. Files turns it around
	// (tenant-api's list and GET of a tenant with no root file of its name,
	// #4623). The orphan detector reads IDs and Unread alone: it remembers
	// nothing of what a file declared before it turned Empty (#4633).
	Declaring map[string][]string
}

// TenantSet returns the tree's TenantSet. An unlistable root (RootWalkErr)
// is an error, not an empty set: nothing at all was seen.
func (s *TreeScan) TenantSet() (TenantSet, error) {
	if s.RootWalkErr != nil {
		return TenantSet{}, fmt.Errorf("conf.d root %s cannot be listed: %w", s.AbsRoot, s.RootWalkErr)
	}
	declared := declaredTenantIDs(s)
	ids := make([]string, 0, len(declared))
	for id := range declared {
		ids = append(ids, id)
	}
	sort.Strings(ids)

	unread := map[string]struct{}{}
	empty := []string{}
	declaring := map[string][]string{}
	for key, f := range s.Files {
		switch {
		case isPlatformKey(key):
		case f.ParseFailed:
			unread[key] = struct{}{}
		case len(f.TenantIDs) == 0:
			empty = append(empty, key)
		default:
			held := append([]string(nil), f.TenantIDs...)
			sort.Strings(held)
			declaring[key] = held
		}
	}
	sort.Strings(empty)
	for _, u := range s.Unreadable {
		if u.Reason != UnreadableWalkError && confdname.IsReserved(path.Base(u.RelKey)) {
			continue
		}
		unread[u.RelKey] = struct{}{}
	}
	for _, nf := range s.NotFiles {
		if nf.Reason == NotFileDirLink {
			unread[nf.RelKey] = struct{}{}
		}
	}
	out := TenantSet{IDs: ids, Unread: make([]string, 0, len(unread)), Empty: empty, Declaring: declaring}
	for k := range unread {
		out.Unread = append(out.Unread, k)
	}
	sort.Strings(out.Unread)
	return out, nil
}

// Files is, for each tenant exactly one file declares, the root-relative
// slash path of that file — what Locate answers, as a path under the root.
// A tenant two files declare (the exporter rejects the tree for it,
// Conflict) is not in it: no one file is its own. It is Declaring turned
// around, not a second walk of the scan. A reader that shows a tenant's
// content reads it from this file (tenant-api's list and GET of a tenant
// with no file of its own name, #4623).
func (t TenantSet) Files() map[string]string {
	files := make(map[string]string, len(t.IDs))
	twice := map[string]struct{}{}
	for key, ids := range t.Declaring {
		for _, id := range ids {
			if _, dup := files[id]; dup {
				twice[id] = struct{}{}
			}
			files[id] = key
		}
	}
	for id := range twice {
		delete(files, id)
	}
	return files
}
