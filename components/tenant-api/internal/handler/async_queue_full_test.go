package handler

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/async"
	"github.com/vencil/tenant-api/internal/errcode"
)

// An ?async=true batch whose task queue is full is the write plane shedding
// load: the retryable 503 WRITE_OVERLOADED with Retry-After, like the write
// admission queue's — not a 500 that pages as a server fault, and never a
// request that waits for room (async.ErrQueueFull).
func TestSubmitTask_QueueFullIsWriteOverloaded(t *testing.T) {
	t.Parallel()
	m := async.NewManager(1)
	release := make(chan struct{})
	defer m.Close()
	defer close(release) // LIFO: the worker is released before Close waits on it

	running := make(chan struct{}, 1)
	busy := func(ctx context.Context) ([]async.TaskResult, error) {
		select {
		case running <- struct{}{}:
		default:
		}
		select {
		case <-release:
		case <-ctx.Done():
		}
		return nil, nil
	}
	if _, err := m.Submit("running", "", busy); err != nil {
		t.Fatalf("Submit(running): %v", err)
	}
	select {
	case <-running:
	case <-time.After(5 * time.Second):
		t.Fatal("the worker never started the first task")
	}
	for i := 0; i < async.QueueCapacity; i++ {
		if _, err := m.Submit(fmt.Sprintf("queued-%d", i), "", busy); err != nil {
			t.Fatalf("Submit(queued-%d): %v", i, err)
		}
	}

	rec := httptest.NewRecorder()
	req := httptest.NewRequest(http.MethodPost, "/api/v1/tenants/batch?async=true", nil)
	submitTask(rec, req, &Deps{Tasks: m}, async.NewTaskID(), nil, busy)

	if rec.Code != http.StatusServiceUnavailable {
		t.Fatalf("status = %d, want 503; body %s", rec.Code, rec.Body)
	}
	if ra := rec.Header().Get("Retry-After"); ra == "" {
		t.Error("no Retry-After on the 503")
	}
	var body struct {
		Code errcode.Code `json:"code"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatalf("body %q: %v", rec.Body, err)
	}
	if body.Code != errcode.WriteOverloaded {
		t.Errorf("code = %q, want %q", body.Code, errcode.WriteOverloaded)
	}
}
