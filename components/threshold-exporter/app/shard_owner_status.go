package main

// ADR-042 §Decision item 7: the chart's shard-owner init container adds this
// pod's ReplicaSet to the ownerReferences of every shard it mounts, and
// never fails the pod. What it could not do it writes, as `<N> <ReplicaSet>`, to a
// file on a volume the exporter container mounts too (the chart's
// shard-owner-status volume); the exporter reads that file once at start —
// the init container runs once per pod, before it — and serves the number
// as da_shard_owner_unowned_shards{replicaset}, which the platform rule
// pack alerts on.

import (
	"fmt"
	"log"
	"os"
	"strconv"
	"strings"

	"github.com/prometheus/client_golang/prometheus"
)

// shardOwnerUnownedMetric names the gauge (its GaugeOpts spells it out:
// da-guard metric-labels reads the literal); its HELP says what each value
// means.
const shardOwnerUnownedMetric = "da_shard_owner_unowned_shards"

// shardOwnerStatusUnreadable is the gauge's value when the status file
// cannot be read or does not hold one non-negative integer: whether the
// shards are owned is not known, which the alert treats as not owned.
const shardOwnerStatusUnreadable = -1

// readShardOwnerStatus reads the init container's status file: one line
// `<N> <ReplicaSet>` — N a non-negative integer, the number of listed
// shards it could not add the ReplicaSet to as an owner (all of them when it
// could not read the ReplicaSet) — optionally ending in a newline.
func readShardOwnerStatus(path string) (int, string, error) {
	b, err := os.ReadFile(path) // #nosec G304 -- the operator's -shard-owner-status flag
	if err != nil {
		return 0, "", err
	}
	line := strings.TrimSuffix(string(b), "\n")
	f := strings.Split(line, " ")
	if len(f) == 2 && f[1] != "" && !strings.ContainsAny(f[1], "\n\t") {
		if n, err := strconv.Atoi(f[0]); err == nil && n >= 0 && strconv.Itoa(n) == f[0] {
			return n, f[1], nil
		}
	}
	return 0, "", fmt.Errorf("%s holds %q, not `<N> <ReplicaSet>`", path, line)
}

// newShardOwnerGauge is da_shard_owner_unowned_shards{replicaset}, read
// from the status file at path once: shardOwnerStatusUnreadable with an
// empty replicaset, logged, when it cannot be read. Each replica of one
// ReplicaSet serves its own reading; any one at 0 means every shard is
// owned (the owners are per ReplicaSet), which the alert's aggregation
// reads.
func newShardOwnerGauge(path string, logger *log.Logger) prometheus.Collector {
	g := prometheus.NewGaugeVec(prometheus.GaugeOpts{
		Name: "da_shard_owner_unowned_shards", // a literal: da-guard metric-labels reads it
		Help: "Shards (ADR-042) the shard-owner init container could not add this pod's ReplicaSet (label replicaset) to as an owner: 0 when it owns every one; -1, replicaset empty, when the init container's status file could not be read. A shard no pod of a ReplicaSet made it an owner of can be garbage-collected while that ReplicaSet is still retained, and a rollback to it, or a new pod of it after older ReplicaSets are pruned, finds the shard missing.",
	}, []string{"replicaset"})
	n, rs, err := readShardOwnerStatus(path)
	if err != nil {
		logger.Printf("WARN: shard-owner status: %v; %s reads %d", err, shardOwnerUnownedMetric, shardOwnerStatusUnreadable)
		g.WithLabelValues("").Set(shardOwnerStatusUnreadable)
		return g
	}
	g.WithLabelValues(rs).Set(float64(n))
	return g
}
