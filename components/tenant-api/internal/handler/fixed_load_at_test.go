package handler

import "time"

// fixedLoadAt is the instant this package's tests hand a pkg/config load or
// merge (#4458): pkg/config takes the instant from its caller and never reads
// the wall clock, and a test that read it would turn red once the real clock
// passed a fixture's `expires:`.
var fixedLoadAt = time.Date(2026, 8, 1, 10, 0, 0, 0, time.UTC)
