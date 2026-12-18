package testutil

import "os"

// UpdateGoldenEnv is the one switch of this module's golden tests: set, a
// golden test rewrites its expected file from what this build produces
// instead of comparing against it. Read the diff before committing it.
const UpdateGoldenEnv = "UPDATE_GOLDEN"

// UpdateGolden reports whether UpdateGoldenEnv is set.
func UpdateGolden() bool { return os.Getenv(UpdateGoldenEnv) != "" }
