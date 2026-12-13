package scrape

import (
	"sync"

	"github.com/prometheus/client_golang/prometheus"
)

// ConfigInfo is da_config_info{config_hash}: which bytes the exporter is
// serving, as an info series — always 1, the identity in the label.
//
// config_hash is the installed config's identity: in directory mode the
// walk's (pkg/config treeIdentity — the value `da-guard parse-tree` and every
// da-guard document's config_hash report for the same tree), in single-file
// mode the SHA-256 of that file's bytes. No series before the first install.
//
// A collector of its own, not a GaugeVec: a GaugeVec moves from one hash to
// the next in two steps (set the new label, delete the old), and a scrape
// between them sees two identities or none. Collect reads the one value
// under a lock, so every scrape sees exactly one.
type ConfigInfo struct {
	desc *prometheus.Desc
	mu   sync.RWMutex
	hash string
}

// NewConfigInfo builds the collector with no identity yet.
func NewConfigInfo() *ConfigInfo {
	return &ConfigInfo{desc: prometheus.NewDesc(
		"da_config_info",
		"The config this exporter serves. Info metric, always 1; the label config_hash names it: in directory mode the identity of the conf.d walk (one record per kept file, its root-relative key and SHA-256, so a rename is another config), the value `da-guard parse-tree` and every da-guard document's config_hash report for the same tree; in single-file mode the SHA-256 of the file's bytes. Replaced at every config install, so a reload that left a file out because it did not parse still moves it (da_config_parse_failure_total names that file). No series before the first install. To tell whether a pod serves the tree you wrote, compare this label with `da-guard parse-tree --config-dir <that tree>`'s config_hash.",
		[]string{"config_hash"}, nil,
	)}
}

// Set installs hash as the served identity; "" removes the series.
func (c *ConfigInfo) Set(hash string) {
	c.mu.Lock()
	c.hash = hash
	c.mu.Unlock()
}

// Describe implements prometheus.Collector.
func (c *ConfigInfo) Describe(ch chan<- *prometheus.Desc) { ch <- c.desc }

// Collect implements prometheus.Collector.
func (c *ConfigInfo) Collect(ch chan<- prometheus.Metric) {
	c.mu.RLock()
	hash := c.hash
	c.mu.RUnlock()
	if hash == "" {
		return
	}
	ch <- prometheus.MustNewConstMetric(c.desc, prometheus.GaugeValue, 1, hash)
}
