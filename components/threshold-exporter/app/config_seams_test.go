package main

import (
	"log"

	"github.com/jonboulle/clockwork"
)

// The test-only setters of the seams NewConfigManager fixes at construction
// (WithMetrics, WithLogger, WithClock, WithFreeOSMemAfterReload). They write
// the field with no lock, as the getters read it with none: call them before
// anything that reads the manager runs on another goroutine (WatchLoop, a
// reload, a scrape). Defined in a _test.go file so production code cannot
// reach them.

// SetMetrics sets the config metrics the manager writes.
func (m *ConfigManager) SetMetrics(metrics *configMetrics) { m.metrics = metrics }

// SetLogger sets the logger the manager writes to.
func (m *ConfigManager) SetLogger(logger *log.Logger) { m.logger = logger }

// SetClock sets the manager's clock (WatchLoop's ticker, the debounce and
// expiry timers, Now).
func (m *ConfigManager) SetClock(c clockwork.Clock) { m.clock = c }

// SetFreeOSMemAfterReload sets the -free-os-mem-after-reload lever.
func (m *ConfigManager) SetFreeOSMemAfterReload(enabled bool) { m.freeOSMemAfterReload = enabled }
