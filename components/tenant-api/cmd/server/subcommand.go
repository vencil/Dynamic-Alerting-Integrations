package main

import (
	"flag"
	"fmt"
	"io"
	"os"
)

// subcommandFunc runs one subcommand with the arguments after its name and
// returns the exit code.
type subcommandFunc func(args []string, stdin io.Reader, stdout, stderr io.Writer) int

// subcommands are the verbs tenant-api runs in place of the server, each with
// its own flags: `tenant-api <name> ...`.
var subcommands = map[string]subcommandFunc{
	"state":          runStateCmd,   // #2884: state restore / show
	"config":         runConfigCmd,  // ADR-203 §12: config check
	"log-projection": runLogProjCmd, // #4212: Vector's tenant log projection config
}

// subcommandOf is the subcommand argv names, or nil when argv runs the server.
func subcommandOf(argv []string) subcommandFunc {
	if len(argv) < 2 {
		return nil
	}
	return subcommands[argv[1]]
}

// newSubcommandFlags is a subcommand's flag set: its errors and usage go to
// stderr, and a parse error is returned, not fatal.
func newSubcommandFlags(name, usage string, stderr io.Writer) *flag.FlagSet {
	fs := flag.NewFlagSet(name, flag.ContinueOnError)
	fs.SetOutput(stderr)
	fs.Usage = func() { fmt.Fprintln(stderr, usage) }
	return fs
}

// parseSubcommandFlags parses args into fs, then refuses an unknown TA_*
// variable as the server does (env_check.go). false is a usage error,
// already reported on stderr: the subcommand exits 2.
func parseSubcommandFlags(fs *flag.FlagSet, args []string, stderr io.Writer) bool {
	if err := fs.Parse(args); err != nil {
		return false
	}
	return checkTAEnv(os.Environ(), stderr)
}
