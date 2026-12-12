package main

import "io"

// testCtx is the cmdCtx dispatch() hands subcommand name, for a test that
// runs one subcommand's entry point directly.
func testCtx(name string, stdin io.Reader, stdout, errOut io.Writer) *cmdCtx {
	return &cmdCtx{name: name, stdin: stdin, stdout: stdout, errOut: errOut}
}

// runParseTreeIO is runParseTree as dispatch() runs it.
func runParseTreeIO(args []string, stdin io.Reader, stdout, errOut io.Writer) int {
	return runParseTree(testCtx(parseTreeCmd, stdin, stdout, errOut), args)
}

// runWriteIO is the `write` subcommand named cmd, as dispatch() runs it.
func runWriteIO(cmd string, args []string, stdin io.Reader, stdout, errOut io.Writer) int {
	return runWriteCmd(testCtx(cmd, stdin, stdout, errOut), args)
}
