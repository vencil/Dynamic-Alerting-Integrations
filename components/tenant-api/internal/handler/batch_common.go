package handler

// batch_common.go holds the byte-identical logic shared by the tenant batch
// (tenant_batch.go) and group batch (group_batch.go) handlers: per-op access
// gating, result→async conversion, summary formatting, and the 202 pending
// response. Keeping one copy prevents the two paths from drifting apart.

import (
	"errors"
	"fmt"
	"log/slog"
	"maps"
	"net/http"
	"path/filepath"

	"github.com/vencil/tenant-api/internal/async"
	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/errkind"
	"github.com/vencil/tenant-api/internal/gitops"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/tenant-api/internal/tenantorg"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
	"gopkg.in/yaml.v3"
)

// gateBatchOp runs the per-op access gate of a batch op: tenant-id
// validation followed by the org-scoped write permission check (ADR-027 §7)
// on the tenant's labels as meta reads them. It returns the error
// BatchResult and true when the op is refused, or a zero BatchResult and
// false when it passes.
func gateBatchOp(tenantID string, p *rbac.VerifiedPrincipal, rbacMgr *rbac.Manager, tenantOrg *tenantorg.Manager, meta ScopeMetaFunc) (BatchResult, bool) {
	if err := confd.ValidateWritableTenantID(tenantID); err != nil {
		return gateRefusal(tenantID, errkind.InvalidTenantID, err.Error()), true
	}
	if !OrgAllowed(rbacMgr, tenantOrg, p, tenantID, rbac.PermWrite, meta) {
		return gateRefusal(tenantID, errkind.Forbidden, batchOpWriteDeniedText(tenantID)), true
	}
	return BatchResult{}, false
}

// batchGates judges a batch's ops, in request order, on the served tree
// outside the writer lock — the one gating loop of every batch, direct and
// PR mode, /tenants/batch and /groups/{id}/batch. Per op: the tenant id and
// the write scope on the tenant's labels (gateBatchOp), the write scope on the
// labels the op leaves (gateBatchOpPostStateAt) and the label gate
// (gateBatchOpLabelsAt). A refused op is not laid under the tenant's later
// ops: nothing of it lands.
type batchGates struct {
	reads     *batchReads
	p         *rbac.VerifiedPrincipal
	rbacMgr   *rbac.Manager
	tenantOrg *tenantorg.Manager
}

// judge gates ops. When every op passes it returns what each was judged on,
// for its in-lock verdict (batchOp: comparePre, gatePost, firstOp), and nil
// results. When any is refused it returns the results of a rejected batch:
// the refusals, and not_applied for every other op.
func (g batchGates) judge(ops []BatchOperation) ([]batchOp, []BatchResult) {
	judged := make([]batchOp, len(ops))
	var results []BatchResult
	refuse := func(i int, res BatchResult) {
		if results == nil {
			results = make([]BatchResult, len(ops))
		}
		results[i] = res
	}
	// included[t]: t's earlier ops of this request that passed, in order.
	included := map[string][]BatchOperation{}
	// lastPost[t]: the post-state gate of t's last op that passed.
	lastPost := map[string]writeGate{}
	passed := make([]bool, len(ops))
	for i, op := range ops {
		// An invalid id reads as unlabeled here (ResolveTenantFile refuses it
		// before any read) and is refused by gateBatchOp.
		pre := writeGate{scopePairOf(g.reads.meta, op.TenantID), tenantOrgsKey(g.tenantOrg, op.TenantID)}
		if res, failed := gateBatchOp(op.TenantID, g.p, g.rbacMgr, g.tenantOrg, fixedScopeMeta(pre.pair)); failed {
			refuse(i, res)
			continue
		}
		post := writeGate{scopePairOf(g.reads.stackedMeta(op.TenantID, append(append([]BatchOperation(nil), included[op.TenantID]...), op)), op.TenantID), pre.orgs}
		if res, failed := gateBatchOpPostStateAt(post.pair, op, g.p, g.rbacMgr, g.tenantOrg); failed {
			refuse(i, res)
			continue
		}
		// ADR-027 §7: only a platform administrator changes the labels
		// (label_guard.go); judged again under the lock.
		if res, failed := gateBatchOpLabelsAt(g.rbacMgr, g.p, op, g.reads.labelsBefore(included[op.TenantID], op), post.pair); failed {
			refuse(i, res)
			continue
		}
		// The in-lock pre-state of a tenant's later op is its file with the
		// earlier ops laid over it: compared with the post-state of the op
		// before it.
		prev, seen := lastPost[op.TenantID]
		if !seen {
			prev = pre
		}
		lastPost[op.TenantID] = post
		judged[i] = batchOp{index: i, op: op, comparePre: prev, gatePost: post, firstOp: !seen}
		included[op.TenantID] = append(included[op.TenantID], op)
		passed[i] = true
	}
	if results == nil {
		return judged, nil
	}
	for i, op := range ops {
		if passed[i] {
			results[i] = BatchResult{TenantID: op.TenantID, Status: resultNotApplied, Message: msgNotApplied}
		}
	}
	return nil, results
}

// batchReads are the reads of the served tree one batch request's gates
// share: one read of the root platform layer — every op's labels resolve
// through it, so two ops cannot see two versions of it — one conf.d walk for
// tenants no root file declares (declaringLookup), and each tenant's block on
// disk, read once. The gates run in one goroutine; batchReads is not safe
// for concurrent use.
type batchReads struct {
	src    *platformMetadataSource
	meta   ScopeMetaFunc // the tenant's labels as WriteScopeMeta reads them
	blocks map[string]map[string]any
}

func newBatchReads(configDir string, w *gitops.Writer) *batchReads {
	src := &platformMetadataSource{configDir: configDir}
	return &batchReads{src: src, meta: writeScopeMetaWith(src, newDeclaringLookup(configDir, w)), blocks: map[string]map[string]any{}}
}

// block is tenantID's block on disk (scopeBlockOnDisk), read once per
// request; each call returns its own copy to lay ops over.
func (b *batchReads) block(tenantID string) map[string]any {
	block, ok := b.blocks[tenantID]
	if !ok {
		block = scopeBlockOnDisk(b.src.configDir, tenantID)
		b.blocks[tenantID] = block
	}
	return maps.Clone(block)
}

// stackedMeta reads the tenant's environment/domain from its block on disk
// with ops laid over it (applyBatchEdit), read as a proposed body is: over
// the root platform layer. No ops: the block on disk alone, read the same way
// (the "before" of the label check, labelsBefore).
func (b *batchReads) stackedMeta(tenantID string, ops []BatchOperation) ScopeMetaFunc {
	block := b.block(tenantID)
	for _, o := range ops {
		applyBatchEdit(block, o)
	}
	body, err := yaml.Marshal(map[string]any{"tenants": map[string]any{tenantID: block}})
	if err != nil {
		// Not reachable for a block decoded from YAML plus string patches;
		// an unreadable proposal reads as unlabeled, as an unreadable file does.
		return func(string) (string, string) { return "", "" }
	}
	return b.src.scopeMetaOver(body)
}

// labelsBefore is the "before" of a batch op's label check outside the lock,
// after its scope gates: the tenant's block on disk with prior (the tenant's
// earlier ops of the request) laid over it (stackedMeta). Labels its file
// holds that cannot be read are left to the verdict under the lock (unknown
// here, which the early check lets through).
func (b *batchReads) labelsBefore(prior []BatchOperation, op BatchOperation) labelState {
	if !touchesScopeMetadata(op) || !scopeLabelsOnTreeFrom(b.src, op.TenantID).known {
		return labelState{}
	}
	return labelState{scopePairOf(b.stackedMeta(op.TenantID, prior), op.TenantID), true}
}

// batchOpWriteDeniedText is a batch op's refusal by the write scope on the
// tenant as it is (gateBatchOp).
func batchOpWriteDeniedText(tenantID string) string {
	return "insufficient permissions for tenant " + tenantID
}

// proposedScopeDeniedText is the refusal by the write scope on the state a
// write leaves (#1597): put for a PUT body, else a batch op.
func proposedScopeDeniedText(tenantID string, put bool) string {
	if put {
		return "insufficient permissions for the tenant metadata this write proposes" +
			" — the environment/domain in the body places tenant " + tenantID + " outside your scope (#1597)"
	}
	return "insufficient permissions for the tenant metadata this op proposes — its environment/domain would place tenant " +
		tenantID + " outside your scope (#1597)"
}

// gateRefusal is a batch op's "error" result for a refusal of its access
// gate, answered as kind k: kindTable's code (#3226) and msg.
func gateRefusal(tenantID string, k errkind.Kind, msg string) BatchResult {
	return BatchResult{TenantID: tenantID, Status: "error", Message: msg, Code: kindSpecOf(k).Code}
}

// scopeMetadataKeys are the tenant keys a batch op can write that decide the
// tenant's environment/domain (#2830): today `_profile`, whose profile's
// `_metadata` the tenant reads when no layer writes its own — derived from
// the registry (cfg.ScopeMetadataKeys). `_metadata` itself is not one: a
// batch cannot set it (cfg.PatchableAsString, #2859).
var scopeMetadataKeys = cfg.ScopeMetadataKeys()

// gateBatchOpPostStateAt is the post-state half of a batch op's write gate,
// the batch twin of requireOrgWriteProposedAt: gateBatchOp authorized the op
// against the tenant's metadata on disk; an op that sets a
// scopeMetadataKeys key is authorized again against the metadata the tenant
// will have once it is written, so a caller scoped to environment=production
// cannot move a tenant to dev by patching its `_profile`. post is that
// metadata (batchReads.stackedMeta, with the same tenant's earlier ops of
// the request laid under this one), which the caller keeps to pass to the in-lock
// re-judgement.
func gateBatchOpPostStateAt(post scopePair, op BatchOperation, p *rbac.VerifiedPrincipal, rbacMgr *rbac.Manager, tenantOrg *tenantorg.Manager) (BatchResult, bool) {
	if !touchesScopeMetadata(op) {
		return BatchResult{}, false
	}
	if !OrgAllowed(rbacMgr, tenantOrg, p, op.TenantID, rbac.PermWrite, fixedScopeMeta(post)) {
		return gateRefusal(op.TenantID, errkind.Forbidden, proposedScopeDeniedText(op.TenantID, false)), true
	}
	return BatchResult{}, false
}

// touchesScopeMetadata reports whether op's patch sets a scopeMetadataKeys
// key. Its unset cannot remove one: cfg.BatchUnsettable admits neither, and
// widening it to one of them must widen this too.
func touchesScopeMetadata(op BatchOperation) bool {
	for _, k := range scopeMetadataKeys {
		if _, sets := op.Patch[k]; sets {
			return true
		}
	}
	return false
}

// toTaskResults converts batch results into the async pool's TaskResult shape
// (TenantID/Status/Message/Warnings), for the async submission path in both
// handlers.
func toTaskResults(results []BatchResult) []async.TaskResult {
	asyncResults := make([]async.TaskResult, len(results))
	for i, br := range results {
		asyncResults[i] = async.TaskResult{
			TenantID: br.TenantID,
			Status:   br.Status,
			Message:  br.Message,
			Code:     br.Code,
			Warnings: br.Warnings,
		}
	}
	return asyncResults
}

// summarizeBatchResults renders the human-readable summary line ("N
// succeeded", "N succeeded, M failed", "…, K skipped") from batch results,
// shared by both the tenant and group batch sync responses. It is
// async.SummarizeResults over the same results, so the sync response and
// GET /tasks/{id} for an async run cannot word one outcome two ways.
func summarizeBatchResults(results []BatchResult) string {
	return async.SummarizeResults(toTaskResults(results))
}

// write202Pending writes the 202 Accepted async-submission response shared by
// both batch handlers. The writer is passed in so callers using either `rw`
// (tenant) or `w` (group) work unchanged.
func write202Pending(w http.ResponseWriter, task *async.Task) {
	writeJSON(w, http.StatusAccepted, map[string]interface{}{
		"status":   "pending",
		"task_id":  task.ID,
		"poll_url": fmt.Sprintf("/api/v1/tasks/%s", task.ID),
	})
}

// scopeBlockOnDisk is tenants.<tenantID> of the tenant's file in configDir,
// or an empty block for a new tenant — the base of the metadata write-scope
// pre-check (batchReads.stackedMeta), and nothing else. A file that cannot be
// resolved or read is logged and read as empty: the pre-check then judges
// the patch's own metadata, and the write itself refuses a tenant file it
// cannot read before it merges anything (gitops: TargetUnreadableError /
// ErrMergeBaseNotLoadable; ADR-036 §4).
func scopeBlockOnDisk(configDir, tenantID string) map[string]any {
	block := map[string]any{}
	path, err := confd.ResolveTenantFile(configDir, tenantID)
	switch {
	case err == nil:
		data, problem := confd.ReadTenantFile(filepath.Dir(path), filepath.Base(path))
		if problem != confd.ProblemNone {
			slog.Warn("batch scope check: tenant file unreadable, judging the patch alone",
				"tenant", tenantID, "problem", problem)
		} else if err := confd.Judge(data); err != nil {
			// #3206: a file parse-tree refuses is not read either — its first
			// document is not the tenant's metadata (nothing serves it).
			// ⚠️ Visible effect: a caller restricted on environments/domains
			// whose scope the first document's metadata would have failed
			// (an op-level FORBIDDEN scope refusal before) now passes this pre-check and is
			// refused by the write itself with TENANT_CONFIG_NOT_LOADABLE
			// (the op's code; the batch is rejected) — nothing is written
			// either way, and that refusal names only the tenant the caller
			// addressed, its config_error and parse-tree's kind.
			slog.Warn("batch scope check: tenant file refused by parse-tree, judging the patch alone",
				"tenant", tenantID, "error", err)
			data = nil
		}
		for k, v := range tenantBlockOf(data, tenantID) {
			block[k] = v
		}
	case errors.Is(err, confd.ErrTenantFileNotFound):
		// A new tenant: the patches are the whole block.
	default:
		slog.Warn("batch scope check: tenant file not resolved, judging the patch alone",
			"tenant", tenantID, "error", err)
	}
	return block
}

// tenantBlockOf returns `tenants.<tenantID>` of a tenant document as yaml.v3
// reads it, or nil when the document does not parse or does not declare the
// tenant.
func tenantBlockOf(body []byte, tenantID string) map[string]any {
	var doc struct {
		Tenants map[string]map[string]any `yaml:"tenants"`
	}
	if err := yaml.Unmarshal(body, &doc); err != nil {
		return nil
	}
	return doc.Tenants[tenantID]
}

// applyBatchEdit lays one op over a tenant block as mergePatchYAML lays it
// over the file: its patch keys set, then its unset keys removed (the two
// are disjoint — validateBatchEdit).
func applyBatchEdit(block map[string]any, op BatchOperation) {
	for k, v := range op.Patch {
		block[k] = v
	}
	for _, k := range op.Unset {
		delete(block, k)
	}
}
