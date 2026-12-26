package main

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"time"

	"k8s.io/client-go/kubernetes"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/federation/account"
	"github.com/vencil/tenant-api/internal/statestore"
)

// runStateInitRegistry runs `tenant-api state init-registry [--dry-run]`
// (#5236). newClient builds the client the federation token store is read
// with.
func runStateInitRegistry(args []string, stdout, stderr io.Writer, newClient func() (kubernetes.Interface, error)) int {
	fs := newSubcommandFlags("tenant-api state init-registry", stateCmdUsage, stderr)
	dryRun := fs.Bool("dry-run", false, "Print what would be written; write nothing")
	author := fs.String("author", "state-init-registry", "Name recorded in the write's audit event")
	sf := registerStateFlags(fs, processEnv)
	ff := registerFederationStoreFlags(fs, processEnv)
	if !parseSubcommandFlags(fs, args, stderr) {
		return 2
	}
	if fs.NArg() > 0 {
		fmt.Fprintln(stderr, stateCmdUsage)
		return 2
	}
	if ff.KeyPath == "" {
		// Without federation neither the high-water mark nor the live tokens
		// can be read, and nothing uses the registry.
		fmt.Fprintln(stderr, "state init-registry: needs federation on (TA_FEDERATION_KEY): the AccountID high-water mark and the logs tokens that would show earlier allocations live in the federation token store")
		return 2
	}
	fail := func(err error) int {
		fmt.Fprintf(stderr, "state init-registry: %v; nothing written\n", err)
		return 1
	}
	if err := refuseLegacyRegistry(sf.ConfigDir); err != nil {
		return fail(err)
	}
	fleet, err := countTenants(sf.ConfigDir)
	if err != nil {
		return fail(fmt.Errorf("count tenants in --config-dir %s for the safety margin: %w", sf.ConfigDir, err))
	}
	margin := account.DefaultRestoreMargin(fleet)
	tokens, mark, err := federationRestoreInputs(*ff, newClient)
	if err != nil {
		return fail(fmt.Errorf("read live logs tokens and the AccountID high-water mark: %w", err))
	}
	s, err := wireStateStore(*sf)
	if err != nil {
		return fail(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
	defer cancel()
	next, err := account.InitRegistry(ctx, s, account.InitEvidence{Mark: mark, Tokens: tokens}, margin, *dryRun, *author)
	if err != nil {
		// No "nothing written" here: a failed store write may have taken
		// effect (statestore.Store). A refusal says why it refused.
		fmt.Fprintf(stderr, "state init-registry: %v\n", err)
		return 1
	}
	mode := "init-registry"
	if *dryRun {
		mode = "dry run"
	}
	fmt.Fprintf(stdout, "%s into %s\n", mode, s.Describe())
	fmt.Fprintf(stdout, "%s: create — no allocations, next_account_id %d (%d + a safety margin of %d)\n",
		statestore.KeyAccountRegistry, next, account.FirstTenantAccountID, margin)
	fmt.Fprintln(stdout, "note: this is for a platform enabling federation for the first time. If federation was ever enabled here before, "+
		"use `tenant-api state restore` instead: a registry and token store lost together leave nothing for this command to detect, "+
		"and tenants would get new AccountIDs that cannot read their earlier logs.")
	return 0
}

// refuseLegacyRegistry refuses while conf.d still holds a non-blank registry
// file, the record's home before #2856. The server imports it at startup only
// into an empty slot, so an empty registry written here would shut its
// allocations out.
func refuseLegacyRegistry(configDir string) error {
	p := filepath.Join(configDir, account.RegistryFileName)
	b, err := os.ReadFile(p)
	if errors.Is(err, os.ErrNotExist) {
		return nil
	}
	if err != nil {
		return err
	}
	if len(bytes.TrimSpace(b)) == 0 {
		return nil
	}
	return fmt.Errorf("%s still holds a registry: AccountIDs were allocated here before; the server imports that file when it starts (its log says why if it could not)", p)
}

// countTenants counts the tenants dir's files declare, as the exporter reads
// them. A file that cannot be read for its tenants may hide some (#4609), so
// it is an error naming the file rather than a short count.
func countTenants(dir string) (int, error) {
	tenants, err := confd.ScanTenants(dir)
	if err != nil {
		return 0, err
	}
	if len(tenants.Unread) > 0 {
		return 0, fmt.Errorf("these files cannot be read for their tenants, so the count may be short; repair them: %s", strings.Join(tenants.Unread, ", "))
	}
	return len(tenants.IDs), nil
}
