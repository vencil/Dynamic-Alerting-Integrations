package async

import (
	"context"
	"errors"
	"fmt"
	"sync"
	"testing"
	"time"
)

// TestSubmit_QueueFullRefusesWithoutBlocking: with every worker busy and
// QueueCapacity tasks queued, Submit used to block on the send while holding
// mu — and the workers need mu to record an outcome, so nothing drained and
// every Get froze with it. It must refuse with ErrQueueFull at once, register
// nothing, and leave Get answering.
func TestSubmit_QueueFullRefusesWithoutBlocking(t *testing.T) {
	t.Parallel()
	m := NewManager(1)
	release := make(chan struct{})
	defer m.Close()
	defer close(release) // LIFO: the worker is released before Close waits on it

	running := make(chan struct{}, 1)
	busy := func(ctx context.Context) ([]TaskResult, error) {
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
	for i := 0; i < QueueCapacity; i++ {
		if _, err := m.Submit(fmt.Sprintf("queued-%d", i), "", busy); err != nil {
			t.Fatalf("Submit(queued-%d) with room in the queue: %v", i, err)
		}
	}

	done := make(chan error, 1)
	go func() {
		_, err := m.Submit("one-too-many", "", busy)
		done <- err
	}()
	select {
	case err := <-done:
		if !errors.Is(err, ErrQueueFull) {
			t.Fatalf("Submit on a full queue = %v, want ErrQueueFull", err)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("Submit on a full queue blocked: it must refuse with ErrQueueFull, not wait for room")
	}
	if _, ok := m.Get("one-too-many"); ok {
		t.Error("a refused task is registered: GET /tasks/{id} would show a task that never runs")
	}

	got := make(chan bool, 1)
	go func() {
		_, ok := m.Get("running")
		got <- ok
	}()
	select {
	case ok := <-got:
		if !ok {
			t.Error("Get(running) = not found")
		}
	case <-time.After(5 * time.Second):
		t.Fatal("Get blocked behind a full queue")
	}
}

// TestSubmit_ConcurrentCloseDoesNotPanic: Close used to close workCh while a
// Submit could be about to send on it — a send on a closed channel panics.
// Run under -race.
func TestSubmit_ConcurrentCloseDoesNotPanic(t *testing.T) {
	t.Parallel()
	for round := 0; round < 50; round++ {
		m := NewManager(2)
		var wg sync.WaitGroup
		for i := 0; i < 8; i++ {
			wg.Add(1)
			go func(i int) {
				defer wg.Done()
				_, err := m.Submit(fmt.Sprintf("r%d-%d", round, i), "", func(context.Context) ([]TaskResult, error) { return nil, nil })
				if err != nil && !errors.Is(err, ErrQueueFull) {
					t.Errorf("Submit racing Close: %v", err)
				}
			}(i)
		}
		wg.Add(1)
		go func() {
			defer wg.Done()
			_ = m.Close()
		}()
		wg.Wait()
		_ = m.Close()
	}
}
