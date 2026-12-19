package handler

import (
	"fmt"
	"net/http"
	"strings"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/errkind"
	"github.com/vencil/tenant-api/internal/gitops"
	"github.com/vencil/threshold-exporter/pkg/confedit"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
	"github.com/vencil/threshold-exporter/pkg/parsetree"
	"gopkg.in/yaml.v3"
)

// tenantFileNotLoadableError refuses a PARTIAL write (PUT .../custom-alerts,
// the tenant and group batch patches) into an existing tenant file that
// tenantConfigError rejects (#2373 review F1). Those writes merge the client's
// change into the file's current content, and GET cannot vouch for that
// content — it answers such a file with config_error and without the derived
// fields — so a client editing from GET (the portal's custom-alerts modal
// reads the missing list as []) would write its partial view back over the
// real one. The whole-file PUT /tenants/{id} does not go through here.
//
// The message says who can repair the file through the API, which is not
// every caller: since #3064 a git-managed file (one that is not YAML, say) is
// refused first with TENANT_GIT_MANAGED and repaired in git, so only an
// API-shaped file gets here, and the whole-file PUT replaces rather than
// merges — but when that PUT's end-of-life guard cannot read the current
// file, only a caller with write permission on all tenants may replace it,
// the file counted as having no end-of-life usage (#2405), and any other
// caller is refused with 400. A file parse-tree refuses is always such a file
// (#3206: eolGuardErrs judges the base first), so for it the message says so
// outright and names the kind (Kind); for another unloadable file it says
// the PUT replaces it unless that guard refuses, and what to do then
// (gitops.MsgPlatformWriteRepair, the same text the guard's 400 gives).
// Pinned by TestPutTenant_RepairsFileExporterRejects and
// TestTenantFileNotLoadable_SaysWhoCanRepair.
type tenantFileNotLoadableError struct {
	TenantID string
	Reason   string
	// Kind is parse-tree's kind when parse-tree refuses the file ("" when
	// it reads it and only the typed decode fails).
	Kind parsetree.Kind
	// Detail (configErrorNotRoundTrippable only): where the merged file
	// first differs from the base with the edit applied — a path in the
	// tenant's own block, never another tenant's (verifyPartialWrite).
	Detail string
}

func (e *tenantFileNotLoadableError) Error() string {
	if e.Reason == configErrorNotRoundTrippable {
		return fmt.Sprintf("tenant %s: a partial update re-encodes the config file, and here it would also "+
			"change content the update does not edit (config_error: %s; first difference: %s); nothing was "+
			"written. Rewrite the tenant file in plain form (a whole-file PUT /api/v1/tenants/{id} replaces it)",
			e.TenantID, e.Reason, e.Detail)
	}
	head := fmt.Sprintf("tenant %s: its config file cannot be loaded as a tenant config (config_error: %s",
		e.TenantID, e.Reason)
	if e.Kind != "" {
		return fmt.Sprintf("%s; parse-tree kind %s), so threshold-exporter skips it and a partial update is "+
			"refused; nothing was written. Repair the tenant file first: %s", head, e.Kind, gitops.MsgPlatformWriteRepair)
	}
	return fmt.Sprintf("%s), so threshold-exporter skips it and a partial update is refused; nothing was "+
		"written. Repair the tenant file first: a whole-file PUT /api/v1/tenants/{id} replaces it, unless its "+
		"end-of-life check cannot read the current file — then %s", head, gitops.MsgPlatformWriteRepair)
}

// ErrorKind: TENANT_CONFIG_NOT_LOADABLE (#3226) — the per-op result of a
// batch op refused for it.
func (e *tenantFileNotLoadableError) ErrorKind() errkind.Kind { return errkind.TenantConfigNotLoadable }

// Unwrap makes the refusal gitops.ErrMergeBaseNotLoadable (errors.Is) for
// callers that tell it apart without this type.
func (e *tenantFileNotLoadableError) Unwrap() error { return gitops.ErrMergeBaseNotLoadable }

// checkPartialWriteBase returns a *tenantFileNotLoadableError when existing —
// tenantID's file that a partial write would merge into — is not a usable
// tenant config. Empty bytes (no file yet) are not refused: that is a new
// tenant. (Whether the merge itself kept everything else is checked after
// it, on its result: verifyPartialWrite, #2903.)
func checkPartialWriteBase(tenantID string, existing []byte) error {
	if reason := tenantConfigError(existing); reason != "" {
		kind, _ := cfg.UnreadableKindOf(confd.Judge(existing))
		return &tenantFileNotLoadableError{TenantID: tenantID, Reason: reason, Kind: kind}
	}
	return nil
}

// writeTenantFileNotLoadable answers a refused partial write: 409 with its own
// code (not CONFLICT: a refresh-and-retry cannot succeed), naming the tenant,
// the config_error and, when parse-tree refuses the file, its kind
// (parse_tree_kind, #3206).
func writeTenantFileNotLoadable(w http.ResponseWriter, r *http.Request, e *tenantFileNotLoadableError) {
	extra := map[string]any{"tenant_id": e.TenantID, "config_error": e.Reason}
	if e.Kind != "" {
		extra["parse_tree_kind"] = string(e.Kind)
	}
	WriteErrorEnvelope(w, r, http.StatusConflict, ErrorResponse{
		Error: e.Error(),
		Code:  errcode.TenantConfigNotLoadable,
		Extra: extra,
	})
}

// --- the partial-write invariant -------------------------------------
//
// #2903 (ADR-036 §4): a partial write — a batch patch (mergePatchYAML), PUT
// .../custom-alerts (customalerts.MergeCustomAlerts) — decodes the tenant
// file into yaml.v3 nodes, edits tenants.<id> and re-encodes the WHOLE file.
// The route generator only judges the result; it cannot tell a value the
// edit meant to change from one the re-encode changed on its own (a block
// scalar's leading blank line, a plain scalar the encoder now quotes, an
// alias that now names another anchor, an anchored block another tenant
// aliases).
//
// So the result must keep, outside what the edit replaces, the very same
// written YAML: parsed back into nodes, every node has the same kind, style
// (flow or block, plain or which quotes), tag as written (explicit or
// implicit), scalar text, anchor and — for an alias — the same target, node
// for node; the documents are as many, and the file defines the same anchors
// in the same order (yaml.v3 lets an anchor be defined twice, so removing one
// definition can re-point an alias to an equal-looking node). The same
// characters mean the same to every reader, whichever one reads them. On top
// of that, the edited keys of the tenant's block must, decoded, be exactly
// what the edit says (a set key holds its new value, an unset key is gone) —
// a `<<` merge key can still supply a key whose explicit entry was removed.
// Comments and positions are not compared.
//
// Anything else is refused before the write: config_error
// not_round_trippable, the first difference named only inside the written
// tenant's own block. The parser's own error text never reaches the client.

// configErrorNotRoundTrippable is the config_error of a partial write whose
// re-encode would change content the write does not edit.
const configErrorNotRoundTrippable = "not_round_trippable"

// partialEdit is one key of tenants.<id> a partial write changes. set with
// checkValue: the merged file must hold value there (a batch patch value,
// always a string, written double-quoted); set without checkValue: the key
// must be there, its value is the write's own (custom alerts, validated
// elsewhere); !set: the key must be gone.
type partialEdit struct {
	key        string
	set        bool
	checkValue bool
	value      string
}

// verifyPartialWrite returns a *tenantFileNotLoadableError (Reason
// configErrorNotRoundTrippable) unless merged keeps base's written YAML
// everywhere outside the edits to tenants.<tenantID>, and the edited keys
// read as the edits say. An empty base (a new file) has nothing to keep.
// names is the caller's tenantNamesFor: which other tenants' paths the
// refusal may name (describePath).
//
// The invariant itself is confedit.Verify (ADR-036 §4: the one writer's
// check, shared with `da-guard write`); this maps the edits onto it and its
// first difference onto the refusal's text.
func verifyPartialWrite(base, merged []byte, tenantID string, edits []partialEdit, names gitops.TenantNames) error {
	// The tenant's block: a batch patch for a tenant the file does not hold
	// yet adds it (confedit.OpEnsure); one the file holds is compared, all
	// but its edited keys.
	ce := make([]confedit.Edit, 0, len(edits)+1)
	ce = append(ce, confedit.Edit{Path: []string{"tenants", tenantID}, Op: confedit.OpEnsure})
	for _, e := range edits {
		ed := confedit.Edit{Path: []string{"tenants", tenantID, e.key}, Op: confedit.OpSet}
		switch {
		case !e.set:
			ed.Op = confedit.OpUnset
		case e.checkValue:
			v := e.value
			ed.Value = &v
		}
		ce = append(ce, ed)
	}
	d := confedit.Verify(base, merged, ce)
	if d == nil {
		return nil
	}
	var detail string
	switch d.Kind {
	case confedit.DiffBaseUnparseable:
		detail = "the current file does not parse" // the parser's text may quote other tenants' values
	case confedit.DiffMergedUnparseable:
		detail = "the merged file would not parse"
	case confedit.DiffNode:
		detail = describePath(d.Path, tenantID, names)
	case confedit.DiffEditParent:
		detail = fmt.Sprintf("tenants.%s would not be a mapping", tenantID)
	case confedit.DiffEditDecode:
		detail = fmt.Sprintf("tenants.%s would not decode", tenantID)
	case confedit.DiffEditKey:
		detail = strings.Join(d.Path, ".") // an edited key of the tenant's own block
	default: // the document count, no document, the anchors: no path
		detail = d.String()
	}
	return &tenantFileNotLoadableError{TenantID: tenantID, Reason: configErrorNotRoundTrippable, Detail: detail}
}

// parseAllDocs decodes every document of data (confedit.ParseAll).
func parseAllDocs(data []byte) ([]*yaml.Node, error) { return confedit.ParseAll(data) }

// describePath names a difference for the refusal message: a path in the
// written tenant's own block, or in the block of a tenant names shows
// (tenantNamesFor: one the caller may read), in full; anything else only as
// "another place in the file".
func describePath(path []string, tenantID string, names gitops.TenantNames) string {
	if len(path) >= 2 && path[0] == "tenants" && (path[1] == tenantID || names.Shown(path[1])) {
		return strings.Join(path, ".")
	}
	return "another place in the file"
}
