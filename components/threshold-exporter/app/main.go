package main

// Boot wiring for the threshold-exporter binary. Three concerns,
// one per helper:
//
//   - loadEnvOverrides — apply CONFIG_PATH / CONFIG_DIR / LISTEN_ADDR
//                        env vars on top of flag.Parse()
//   - buildServer      — assemble the http.Server with hardened
//                        timeouts (Gosec G112 ReadHeaderTimeout)
//   - runUntilSignal   — block on SIGINT/SIGTERM, then close the
//                        watch loop, debounce timer, and graceful-
//                        shutdown the HTTP server with a 15s budget
//
// HTTP handlers live in handlers.go (read-only API) and
// handler_simulate.go (POST /api/v1/tenants/simulate).

import (
	"context"
	"flag"
	"log"
	"net/http"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	"github.com/jonboulle/clockwork"
)

var (
	configPath           string
	configDir            string
	configDecodeDir      string
	listenAddr           string
	reloadInterval       time.Duration
	scanDebounce         time.Duration
	freeOSMemAfterReload bool
	shardOwnerStatus     string
	ownShardsList        string
	ownShardsAs          string
)

func init() {
	flag.StringVar(&configPath, "config", "", "Path to a single config file (legacy mode); -config-dir wins when both are set")
	flag.StringVar(&configDir, "config-dir", "", "Path to the conf.d directory (recommended). With neither -config-dir nor -config: "+defaultConfigDir+" when that directory exists, else "+defaultConfigFile)
	// The -config-dir mount is a path-encoded ConfigMap (keys carry
	// the conf.d paths, pkg/confdmount); decode it into this directory and
	// load that. Chart value thresholdConfig.pathEncoded.
	flag.StringVar(&configDecodeDir, "config-decode-dir", "", "Decode the path-encoded ConfigMap mounted at -config-dir into this directory (empty or made by the decoder, never a symlink) and load the tree from there; a mount without the encoding marker is copied as is. Unset, a mount that carries the marker is refused and the last good config stays. Chart value thresholdConfig.pathEncoded")
	flag.StringVar(&listenAddr, "listen", ":8080", "HTTP listen address")
	// ADR-207 §Decision item 7: the shard-owner init container's status file
	// (shard_owner_status.go); the chart passes it when shard-owner is on.
	flag.StringVar(&shardOwnerStatus, "shard-owner-status", "", "Read the shard-owner init container's status file at start and serve it as "+shardOwnerUnownedMetric+" (unset: the gauge is not served)")
	// The chart's shard-owner init container (shard_owner.go).
	flag.StringVar(&ownShardsList, "own-shards", "", "Run as the shard-owner init container: make -own-shards-as an owner of these ConfigMaps (space separated), write the outcome to -shard-owner-status and exit 0")
	flag.StringVar(&ownShardsAs, "own-shards-as", "", "The ReplicaSet -own-shards adds as an owner")
	flag.DurationVar(&reloadInterval, "reload-interval", 30*time.Second, "How often the config is checked for changes")
	// ADR-200/ADR-201: coalesce bursts of file changes into a single
	// hierarchical reload. Set to 0 to disable (synchronous reload per
	// detected diff).
	flag.DurationVar(&scanDebounce, "scan-debounce", DefaultDebounceWindow, "Window that merges a burst of conf.d changes into one reload (0: reload on every detected change)")
	// #459 opt-in lever: call runtime/debug.FreeOSMemory() after each reload
	// so the Go runtime returns idle heap to the OS instead of holding the
	// high-water mark under sustained reload pressure. Default off — costs one
	// extra STW GC per reload, only worth it under abnormally high reload
	// cadence. Pairs with GOMEMLIMIT (set via env). See helm/threshold-exporter/README.en.md.
	flag.BoolVar(&freeOSMemAfterReload, "free-os-mem-after-reload", false, "Call runtime/debug.FreeOSMemory() after each reload to return idle heap to the OS, at the cost of one more GC per reload; only worth it under sustained frequent reloads")
}

// shutdownTimeout caps how long the graceful HTTP shutdown will wait
// for in-flight requests to drain. Long enough for a /metrics scrape
// (typically <1s) to finish; short enough that a misbehaving client
// can't keep the Pod alive past the K8s terminationGracePeriodSeconds.
const shutdownTimeout = 15 * time.Second

func main() {
	flag.Parse()
	if flagGiven(flag.CommandLine, "own-shards") {
		ownShards(serviceAccountDir, ownShardsAs, strings.Fields(ownShardsList), shardOwnerStatus, log.Default())
		return
	}
	loadEnvOverrides()

	// Auto-detect mode: -config-dir takes precedence, then -config, then default
	resolvedPath := resolveConfigPath()

	// GOMEMLIMIT: the Go runtime reads this env var natively (Go
	// 1.19+) and uses it as a soft heap ceiling, pacing GC harder as the
	// heap approaches the limit — the primary lever for bounding the
	// sys_bytes / heap_idle creep. We don't parse or apply it ourselves;
	// we only surface the effective value so operators can confirm the Pod
	// template wired it through. "unset" = runtime default (effectively
	// unlimited). See helm/threshold-exporter/README.en.md.
	goMemLimit := os.Getenv("GOMEMLIMIT")
	if goMemLimit == "" {
		goMemLimit = "unset (runtime default)"
	}

	log.Printf("threshold-exporter starting")
	log.Printf("  config:      %s", resolvedPath)
	log.Printf("  listen:      %s", listenAddr)
	log.Printf("  reload:      %s", reloadInterval)
	log.Printf("  debounce:    %s", scanDebounce)
	log.Printf("  GOMEMLIMIT:  %s", goMemLimit)
	log.Printf("  free-os-mem: %t", freeOSMemAfterReload)

	// Load initial config
	managerPath := resolvedPath
	opts := []ConfigOption{
		WithDebounce(scanDebounce),
		WithLogger(log.Default()),
		WithMetrics(getConfigMetrics()),
		WithClock(clockwork.NewRealClock()),
		WithFreeOSMemAfterReload(freeOSMemAfterReload),
	}
	if configDecodeDir != "" {
		if configDir == "" {
			log.Fatalf("-config-decode-dir needs -config-dir: the ConfigMap mount it decodes")
		}
		log.Printf("  decode:      %s -> %s", configDir, configDecodeDir)
		managerPath = configDecodeDir
		opts = append(opts, WithDecodeFrom(configDir))
	}
	manager := NewConfigManager(managerPath, opts...)
	if err := manager.LoadInitial(); err != nil {
		log.Fatalf("Failed to load config: %v", err)
	}

	// Create metrics collector
	collector := NewThresholdCollector(manager)
	if shardOwnerStatus != "" {
		log.Printf("  shard-owner: %s", shardOwnerStatus)
		collector.WithRuntime(newShardOwnerGauge(shardOwnerStatus, log.Default()))
	}

	// Start config reload goroutine with stop channel
	stopCh := make(chan struct{})
	go manager.WatchLoop(reloadInterval, stopCh)

	server := buildServer(listenAddr, buildMux(manager, collector))
	runUntilSignal(server, stopCh, manager)
}

// loadEnvOverrides applies env var overrides on top of flag values.
// Env wins over flag when set — convenient for K8s Pod templates that
// pass config via env without rebuilding the command line.
func loadEnvOverrides() {
	if v := os.Getenv("CONFIG_PATH"); v != "" {
		configPath = v
	}
	if v := os.Getenv("CONFIG_DIR"); v != "" {
		configDir = v
	}
	if v := os.Getenv("CONFIG_DECODE_DIR"); v != "" {
		configDecodeDir = v
	}
	if v := os.Getenv("LISTEN_ADDR"); v != "" {
		listenAddr = v
	}
}

// buildServer constructs an http.Server with hardened defaults:
//   - ReadHeaderTimeout (Gosec G112) closes Slowloris-style attacks
//   - MaxHeaderBytes 8 KiB caps header memory per connection
//   - Read/Write/Idle timeouts pinned to values that work for our
//     workload (Prometheus scrape, manual debug, simulate POST)
func buildServer(addr string, handler http.Handler) *http.Server {
	return &http.Server{
		Addr:              addr,
		Handler:           handler,
		ReadTimeout:       5 * time.Second,
		ReadHeaderTimeout: 3 * time.Second,
		WriteTimeout:      10 * time.Second,
		IdleTimeout:       30 * time.Second,
		MaxHeaderBytes:    8192,
	}
}

// runUntilSignal blocks on SIGINT / SIGTERM, then runs an ordered
// shutdown:
//
//  1. close stopCh — terminates manager.WatchLoop goroutine
//  2. manager.Close — releases the debounce timer (safe no-op when
//     debounce.timer is nil)
//  3. server.Shutdown — drains in-flight HTTP requests up to
//     shutdownTimeout, then force-closes
//
// Order matters: close stopCh first so WatchLoop doesn't race with
// manager.Close releasing the timer it might still arm.
func runUntilSignal(server *http.Server, stopCh chan struct{}, manager *ConfigManager) {
	sigCh := make(chan os.Signal, 1)
	signal.Notify(sigCh, syscall.SIGINT, syscall.SIGTERM)

	go func() {
		log.Printf("Listening on %s", server.Addr)
		if err := server.ListenAndServe(); err != http.ErrServerClosed {
			log.Fatalf("HTTP server error: %v", err)
		}
	}()

	<-sigCh
	log.Println("Shutting down...")

	// Stop WatchLoop goroutine
	close(stopCh)

	// Release debounce timer. Safe
	// even on single-file mode — Close is a no-op when debounce.timer is nil.
	manager.Close()

	// Graceful HTTP shutdown with timeout
	ctx, cancel := context.WithTimeout(context.Background(), shutdownTimeout)
	defer cancel()
	if err := server.Shutdown(ctx); err != nil {
		log.Printf("HTTP server shutdown error: %v", err)
	}
	log.Println("Server stopped")
}

// Default config locations, used when neither -config-dir nor -config
// (nor CONFIG_DIR / CONFIG_PATH) is given.
const (
	defaultConfigDir  = "/etc/threshold-exporter/conf.d"
	defaultConfigFile = "/etc/threshold-exporter/config.yaml"
)

// resolveConfigPath determines the config path from the -config-dir /
// -config flags (after loadEnvOverrides) and the default locations.
func resolveConfigPath() string {
	return pickConfigPath(configDir, configPath, defaultConfigDir, defaultConfigFile)
}

// pickConfigPath is resolveConfigPath's rule, with its inputs as parameters:
// dir > file > defaultDir when it exists as a directory > defaultFile.
func pickConfigPath(dir, file, defaultDir, defaultFile string) string {
	if dir != "" {
		return dir
	}
	if file != "" {
		return file
	}
	if info, err := os.Stat(defaultDir); err == nil && info.IsDir() {
		log.Printf("Auto-detected config directory: %s", defaultDir)
		return defaultDir
	}
	log.Printf("Using legacy single-file config: %s", defaultFile)
	return defaultFile
}
