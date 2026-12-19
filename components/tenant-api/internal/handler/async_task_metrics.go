package handler

// Async task panics (#2913): async.Manager.runTask recovers a TaskFunc that
// panics; a recovered panic is still a bug, so famAsyncTaskPanicsTotal counts
// them, read live from the manager at scrape time (0 with none installed).

import (
	"fmt"
	"io"
	"sync/atomic"

	"github.com/vencil/tenant-api/internal/async"
)

var activeTaskManager atomic.Pointer[async.Manager]

// SetAsyncTaskSource installs the task manager /metrics reads the family above
// from. Called once at startup.
func SetAsyncTaskSource(m *async.Manager) { activeTaskManager.Store(m) }

func writeAsyncTaskMetrics(w io.Writer) {
	var panics int64
	if m := activeTaskManager.Load(); m != nil {
		panics = m.PanicCount()
	}
	famAsyncTaskPanicsTotal.writeHeader(w)
	_, _ = fmt.Fprintf(w, "tenant_api_async_task_panics_total %d\n", panics)
}
