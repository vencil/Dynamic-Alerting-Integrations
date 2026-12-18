package testutil

import "github.com/vencil/tenant-api/internal/statestore"

// DirStore returns a directory state store at dir (statestore.NewDir, no
// write hook), for building a groups / views / federation-policy manager over
// records kept as files under dir. It panics if the store cannot be opened:
// in a test that is a broken fixture, not a case to handle.
func DirStore(dir string) statestore.Store {
	s, err := statestore.NewDir(dir, nil)
	if err != nil {
		panic(err)
	}
	return s
}
