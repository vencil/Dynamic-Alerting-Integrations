//config:layer value

package config

// `_partition_owners` (ADR-040): the partitions of a shared database its
// owner hands to other tenants.
//
// A top-level reserved key of the tenant that OWNS the exporter (the
// namespace tenant every series of a shared instance is attributed to). Its
// value is a YAML list of mappings, one per partition:
//
//	_partition_owners:
//	  - db_name: ORCL/APP_PDB   # the `db_name` the exporter's series carry
//	    label: tablespace       # the partition label (partitionLabels)
//	    value: APP_A_DATA       # its exact value, no regex
//	    tenant: tenant-x        # the tenant the partition belongs to
//
// `db_name` is the database's own name, as the exporter's queries read it
// from the database (rule-packs/exporters/<pack>.yaml), so one entry covers
// every instance of a multi-node database (Oracle RAC, DB2 with several
// members), and a node added later needs no new entry.
//
// /metrics serves one da_partition_owner{tenant=<owner>, db_name,
// <label>=<value>, partition_tenant} series per entry; the rule packs join a
// partition-level metric on (tenant, db_name, <label>) against it and move
// the series to partition_tenant (scripts/tools/_lib_partition_owner.py).
// The owner's own tenant is part of the join key, so an entry can only move
// series that are already the owner's.
//
// The declaration is the owner's, never the partition tenant's: a tenant can
// edit its own file through tenant-api, and a claim written there would let
// one tenant take another's tablespace.
//
// The value is judged whole (partitionOwnersOf): one entry the exporter does
// not read and none is served. Two judgements need more than the value —
// whether the target tenant exists and whether it is the owner itself
// (partitionOwnersTreeProblem); the exporter applies them too
// (ResolvePartitionOwners), so a value the key verdict refuses is never
// half-served.

import (
	"fmt"
	"sort"
	"strings"

	"github.com/vencil/threshold-exporter/pkg/tenantid"
	"gopkg.in/yaml.v3"
)

// partitionOwnersKey is the reserved key.
const partitionOwnersKey = "_partition_owners"

// partitionLabels is the partition labels an entry may name, sorted. Every
// one is a label the rule packs join on (scripts/tools/_lib_partition_owner.py
// PARTITION_METRICS; tests/rulepacks/test_partition_owner.py holds the two
// equal). The served series carries every one of them, the ones an entry
// does not name empty, so the family keeps one label set.
var partitionLabels = []string{"tablespace"}

// PartitionLabels is partitionLabels, sorted.
func PartitionLabels() []string { return sortedCopy(partitionLabels) }

func isPartitionLabel(l string) bool {
	i := sort.SearchStrings(partitionLabels, l)
	return i < len(partitionLabels) && partitionLabels[i] == l
}

// The fields of an entry.
const (
	partitionFieldDBName = "db_name"
	partitionFieldLabel  = "label"
	partitionFieldValue  = "value"
	partitionFieldTenant = "tenant"
)

var partitionFields = []string{partitionFieldDBName, partitionFieldLabel, partitionFieldValue, partitionFieldTenant}

// maxPartitionOwnerEntries is the most entries one owner's
// `_partition_owners` may hold. Each entry is one da_partition_owner
// series per exporter replica and one more row on the right-hand side of
// every partition-level rule's join, so the count is the owner's own
// cardinality: unbounded, one file could grow both without limit. It is the
// same budget a tenant's threshold rows get by default
// (DefaultMaxMetricsPerTenant), held apart because that one is tunable and
// truncates, while this one is a judgement of the value: a longer list is
// not read at all, as any other problem, so which entries are served never
// depends on their order.
const maxPartitionOwnerEntries = 500

// partitionShapeText is the tail every shape problem ends with.
func partitionShapeText() string {
	return "each entry is a mapping of db_name, label (" + strings.Join(partitionLabels, ", ") +
		"), value and tenant, every field a non-empty string"
}

// PartitionOwner is one entry of `_partition_owners`.
type PartitionOwner struct {
	// DBName: the `db_name` label of the exporter's series.
	DBName string
	// Label: the partition label (one of PartitionLabels).
	Label string
	// Value: the partition label's exact value.
	Value string
	// Tenant: the tenant the partition is handed to.
	Tenant string
}

// partitionKey is what makes two entries the same partition.
func (p PartitionOwner) partitionKey() [3]string { return [3]string{p.DBName, p.Label, p.Value} }

// partitionOwnersOf is the one reading of a `_partition_owners` value: the
// entries in the order written, or the reason the exporter reads none of it.
// A problem is built from constants and indexes only — never from the value.
func partitionOwnersOf(sv ScheduledValue) (entries []PartitionOwner, problem string) {
	if sv.deleted {
		return nil, ""
	}
	node, structured, err := structureOf(sv)
	if !structured {
		if strings.TrimSpace(sv.Default) == "" {
			return nil, ""
		}
		return nil, "it is not a list: " + partitionShapeText()
	}
	if err != nil || node == nil || node.Kind != yaml.SequenceNode {
		return nil, "it is not a list: " + partitionShapeText()
	}
	if n := len(node.Content); n > maxPartitionOwnerEntries {
		return nil, fmt.Sprintf("it has %d entries, more than the %d one tenant may declare: "+
			"hand over fewer partitions (the ones not handed over stay with this tenant)", n, maxPartitionOwnerEntries)
	}
	first := make(map[[3]string]int, len(node.Content))
	for i, item := range node.Content {
		if item.Kind != yaml.MappingNode {
			return nil, fmt.Sprintf("entry [%d] is not a mapping: %s", i, partitionShapeText())
		}
		fields := make(map[string]string, 4)
		for j := 0; j+1 < len(item.Content); j += 2 {
			k, v := item.Content[j], item.Content[j+1]
			if !slicesContains(partitionFields, k.Value) {
				return nil, fmt.Sprintf("entry [%d] has a field other than db_name, label, value and tenant: %s", i, partitionShapeText())
			}
			if _, dup := fields[k.Value]; dup {
				return nil, fmt.Sprintf("entry [%d] writes a field twice: %s", i, partitionShapeText())
			}
			if v.Kind != yaml.ScalarNode || v.Tag != "!!str" || strings.TrimSpace(v.Value) == "" {
				return nil, fmt.Sprintf("entry [%d] has a field that is not a non-empty string: %s", i, partitionShapeText())
			}
			fields[k.Value] = v.Value
		}
		for _, f := range partitionFields {
			if _, ok := fields[f]; !ok {
				return nil, fmt.Sprintf("entry [%d] lacks a field: %s", i, partitionShapeText())
			}
		}
		p := PartitionOwner{DBName: fields[partitionFieldDBName], Label: fields[partitionFieldLabel],
			Value: fields[partitionFieldValue], Tenant: fields[partitionFieldTenant]}
		switch {
		case !isPartitionLabel(p.Label):
			return nil, fmt.Sprintf("entry [%d] names a label that is not a partition label (allowed labels: %s)",
				i, strings.Join(partitionLabels, ", "))
		case !tenantid.Valid(p.Tenant):
			return nil, fmt.Sprintf("entry [%d] names a tenant that is not a tenant id (%s)", i, tenantid.Description)
		}
		if j, dup := first[p.partitionKey()]; dup {
			return nil, fmt.Sprintf("entries [%d] and [%d] declare the same partition (db_name, label and value): "+
				"a partition belongs to one tenant — keep one of them", j, i)
		}
		first[p.partitionKey()] = i
		entries = append(entries, p)
	}
	return entries, ""
}

func slicesContains(list []string, s string) bool {
	for _, x := range list {
		if x == s {
			return true
		}
	}
	return false
}

// partitionOwnersTreeProblem judges entries of owner's `_partition_owners`
// against the tenants the conf.d tree declares (known): "" when every entry
// hands its partition to a declared tenant other than owner. known nil
// means the tenants are not known to the caller, and only the owner check
// is made.
func partitionOwnersTreeProblem(owner string, entries []PartitionOwner, known map[string]bool) string {
	for i, p := range entries {
		switch {
		case p.Tenant == owner:
			return fmt.Sprintf("entry [%d] hands the partition to the tenant that declares it, which already has it: remove the entry", i)
		case known != nil && !known[p.Tenant]:
			return fmt.Sprintf("entry [%d] hands the partition to a tenant no conf.d file declares: "+
				"declare that tenant first, or hand the partition to a declared one", i)
		}
	}
	return ""
}

// partitionOwnersProblem is the `partition_owners` check's problem: the
// value alone (the tree's judgement is partitionOwnersTreeProblem's).
func partitionOwnersProblem(_ string, sv ScheduledValue) string {
	_, problem := partitionOwnersOf(sv)
	return problem
}

// partitionOwnersReading is the check's reading: the entries as a set, and
// for a value the exporter does not read the text itself.
func partitionOwnersReading(_ string, sv ScheduledValue) any {
	entries, problem := partitionOwnersOf(sv)
	if problem != "" {
		return "unread|raw=" + sv.Default
	}
	rows := make([]string, len(entries))
	for i, p := range entries {
		rows[i] = strings.Join([]string{p.DBName, p.Label, p.Value, p.Tenant}, "\x00")
	}
	sort.Strings(rows)
	return strings.Join(rows, "\x01")
}

// partitionOwnersFullProblem is the value judged in full for owner: the
// value's own problem, else the tree's against known.
func partitionOwnersFullProblem(owner string, sv ScheduledValue, known map[string]bool) string {
	entries, problem := partitionOwnersOf(sv)
	if problem != "" {
		return problem
	}
	return partitionOwnersTreeProblem(owner, entries, known)
}

// PartitionOwners is one owner's served declarations.
type PartitionOwners struct {
	// Owner: the tenant that declares them (the tenant of the series).
	Owner string
	// Entries: in the order written; never empty.
	Entries []PartitionOwner
}

// ResolvePartitionOwners is every tenant whose `_partition_owners` the
// exporter serves, sorted by tenant. An owner whose value the exporter does
// not read — its own problem, an entry handing a partition to itself or to a
// tenant the tree does not declare — serves none of it: its partitions stay
// its own. "The tree" is tenantUniverse: a config narrowed to some tenants
// (OnlyTenants, `da-guard served-values --tenant`) still judges an entry
// against every tenant, as the whole-tree run and the collector do.
func (c *ThresholdConfig) ResolvePartitionOwners() []PartitionOwners {
	known := c.tenantUniverse()
	var out []PartitionOwners
	for owner, overrides := range c.Tenants {
		sv, ok := overrides[partitionOwnersKey]
		if !ok {
			continue
		}
		entries, problem := partitionOwnersOf(sv)
		if problem != "" || len(entries) == 0 || partitionOwnersTreeProblem(owner, entries, known) != "" {
			continue
		}
		out = append(out, PartitionOwners{Owner: owner, Entries: entries})
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Owner < out[j].Owner })
	return out
}

// WithKnownTenants is c with the tenants of the whole conf.d tree set to
// ids, for a caller that judges a part of the tree (tenant-api judges one
// tenant body over the root platform files): `_partition_owners` is then
// judged against ids instead of the tenants c itself holds.
func (c ThresholdConfig) WithKnownTenants(ids []string) ThresholdConfig {
	known := make(map[string]bool, len(ids))
	for _, id := range ids {
		known[id] = true
	}
	c.knownTenants = known
	return c
}

// DeclaresPartitionOwners reports whether any tenant of c writes
// `_partition_owners` — the only case in which a caller judging part of the
// tree needs the tree's tenants (ScanTenantIDs).
func (c *ThresholdConfig) DeclaresPartitionOwners() bool {
	for _, keys := range c.Tenants {
		if _, ok := keys[partitionOwnersKey]; ok {
			return true
		}
	}
	return false
}

// ScanTenantIDs is every tenant a conf.d walk by the exporter's own walker
// (ScanDirTree: the files and declarations the exporter loads) found. A tree
// the exporter would refuse — a tenant declared in two files — is an error.
// The walk is the caller's: tenant-api's write path bounds its own
// (treeScanTimeout and the stuck-walk breaker), so it is no call here.
func ScanTenantIDs(scan *TreeScan) ([]string, error) {
	if scan.Conflict != nil {
		return nil, scan.Conflict
	}
	ids := make([]string, 0, len(scan.Tenants))
	for id := range scan.Tenants {
		ids = append(ids, id)
	}
	sort.Strings(ids)
	return ids, nil
}

// OnlyTenants is c with Tenants narrowed to ids (their maps shared) — the
// subset a caller computes for part of the tree — still judging
// `_partition_owners` against every tenant c holds (tenantUniverse), as
// tenantLayer's one-tenant copy does.
func (c ThresholdConfig) OnlyTenants(ids []string) ThresholdConfig {
	if c.universeTenants == nil {
		c.universeTenants = c.Tenants
	}
	narrowed := make(map[string]map[string]ScheduledValue, len(ids))
	for _, id := range ids {
		narrowed[id] = c.Tenants[id]
	}
	c.Tenants = narrowed
	return c
}

// SetKnownTenants is WithKnownTenants on m's merged config, for the key
// checks TenantMerge runs on each layer.
func (m *TenantMerge) SetKnownTenants(ids []string) {
	m.display = m.display.WithKnownTenants(ids)
}

// tenantUniverse is the tenants a `_partition_owners` entry may name:
// knownTenants when a caller set it, else the tenants c holds.
func (c *ThresholdConfig) tenantUniverse() map[string]bool {
	if c.knownTenants != nil {
		return c.knownTenants
	}
	tenants := c.universeTenants
	if tenants == nil {
		tenants = c.Tenants
	}
	known := make(map[string]bool, len(tenants))
	for tid := range tenants {
		known[tid] = true
	}
	return known
}
