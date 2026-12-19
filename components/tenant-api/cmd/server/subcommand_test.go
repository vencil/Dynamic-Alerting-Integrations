package main

import "testing"

// TestSubcommandOf: only argv[1] picks a subcommand; anything else, flags
// included, runs the server.
func TestSubcommandOf(t *testing.T) {
	t.Parallel()
	for _, argv := range [][]string{{"tenant-api", "state"}, {"tenant-api", "config", "check"}, {"tenant-api", "log-projection"}} {
		if subcommandOf(argv) == nil {
			t.Errorf("subcommandOf(%q) = nil, want the %s subcommand", argv, argv[1])
		}
	}
	for _, argv := range [][]string{nil, {"tenant-api"}, {"tenant-api", "-addr=:8080"}, {"tenant-api", "states"}, {"tenant-api", "-x", "state"}} {
		if subcommandOf(argv) != nil {
			t.Errorf("subcommandOf(%q) picked a subcommand, want the server", argv)
		}
	}
}
