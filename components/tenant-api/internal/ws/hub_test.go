package ws

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

// allowAll / allowAllFor admit every event (#3123): these tests exercise the
// hub's delivery mechanics, not its per-subscriber filtering.
func allowAll(Event) bool { return true }

func allowAllFor(*http.Request) Filter { return allowAll }

// waitForClientCount polls h.ClientCount() until it matches want or the
// timeout expires. Mirrors the ticker-with-deadline pattern in
// async/taskmanager_test.go to replace blind time.Sleep — see
// TRK-219.
func waitForClientCount(t *testing.T, h *Hub, want int, timeout time.Duration) {
	t.Helper()
	deadline := time.NewTimer(timeout)
	defer deadline.Stop()
	tick := time.NewTicker(time.Millisecond)
	defer tick.Stop()

	for {
		if h.ClientCount() == want {
			return
		}
		select {
		case <-deadline.C:
			t.Fatalf("waitForClientCount: want %d clients within %v, got %d", want, timeout, h.ClientCount())
		case <-tick.C:
		}
	}
}

func TestSubscribeUnsubscribe(t *testing.T) {
	t.Parallel()
	h := NewHub()

	// Subscribe a client
	ch := h.Subscribe(allowAll)
	if ch == nil {
		t.Fatal("Subscribe returned nil channel")
	}

	// Verify client is in the hub
	h.mu.RLock()
	if len(h.clients) != 1 {
		t.Errorf("expected 1 client, got %d", len(h.clients))
	}
	h.mu.RUnlock()

	// Unsubscribe the client
	h.Unsubscribe(ch)

	// Verify client is removed
	h.mu.RLock()
	if len(h.clients) != 0 {
		t.Errorf("expected 0 clients after unsubscribe, got %d", len(h.clients))
	}
	h.mu.RUnlock()
}

func TestBroadcast(t *testing.T) {
	t.Parallel()
	h := NewHub()

	// Subscribe two clients
	ch1 := h.Subscribe(allowAll)
	ch2 := h.Subscribe(allowAll)

	evt := Event{
		Type:      "config_change",
		TenantID:  "tenant-a",
		Timestamp: time.Now(),
		Detail:    "test update",
	}

	// Broadcast event
	h.Broadcast(evt)

	// Both clients should receive the event
	select {
	case received := <-ch1:
		if received.Type != evt.Type {
			t.Errorf("ch1: expected type %q, got %q", evt.Type, received.Type)
		}
	case <-time.After(1 * time.Second):
		t.Fatal("ch1: timeout waiting for event")
	}

	select {
	case received := <-ch2:
		if received.Type != evt.Type {
			t.Errorf("ch2: expected type %q, got %q", evt.Type, received.Type)
		}
	case <-time.After(1 * time.Second):
		t.Fatal("ch2: timeout waiting for event")
	}
}

func TestConcurrentBroadcasts(t *testing.T) {
	t.Parallel()
	h := NewHub()

	// Subscribe multiple clients
	numClients := 10
	clients := make([]chan Event, numClients)
	for i := 0; i < numClients; i++ {
		clients[i] = h.Subscribe(allowAll)
	}

	// Broadcast multiple events concurrently
	numEvents := 5
	var wg sync.WaitGroup
	for i := 0; i < numEvents; i++ {
		wg.Add(1)
		go func(idx int) {
			defer wg.Done()
			evt := Event{
				Type:      "config_change",
				TenantID:  "tenant-x",
				Timestamp: time.Now(),
				Detail:    "concurrent event",
			}
			h.Broadcast(evt)
		}(i)
	}
	wg.Wait()

	// Each client should receive all events
	for cidx, ch := range clients {
		received := 0
		timeout := time.After(5 * time.Second)
	clientLoop:
		for received < numEvents {
			select {
			case <-ch:
				received++
			case <-timeout:
				t.Errorf("client %d: only received %d/%d events before timeout", cidx, received, numEvents)
				break clientLoop
			}
		}
	}
}

func TestSlowClientDisconnected(t *testing.T) {
	t.Parallel()
	h := NewHub()

	// Subscribe a slow client (not reading)
	_ = h.Subscribe(allowAll)

	// Fill the slow client's buffer (capacity 16)
	for i := 0; i < 16; i++ {
		h.Broadcast(Event{
			Type:      "config_change",
			TenantID:  "tenant-slow",
			Timestamp: time.Now(),
		})
	}

	// Now subscribe a normal client (after slow buffer is full)
	normalCh := h.Subscribe(allowAll)

	// Broadcast one more — should trigger disconnection of slow client
	// but normal client just subscribed and has an empty buffer
	triggerEvt := Event{
		Type:      "config_change",
		TenantID:  "tenant-trigger",
		Timestamp: time.Now(),
	}
	h.Broadcast(triggerEvt)

	// Normal client should still be connected (slow client removed synchronously)
	h.mu.RLock()
	numClients := len(h.clients)
	h.mu.RUnlock()

	// Should have 1 client (the normal one) — slow client removed
	if numClients != 1 {
		t.Errorf("expected 1 client (slow disconnected), got %d", numClients)
	}

	// Normal client should receive the trigger event
	select {
	case received := <-normalCh:
		if received.TenantID != "tenant-trigger" {
			t.Errorf("normalCh: expected 'tenant-trigger', got %q", received.TenantID)
		}
	case <-time.After(1 * time.Second):
		t.Fatal("normalCh: timeout waiting for event")
	}
}

func TestSSEEndpoint(t *testing.T) {
	t.Parallel()
	h := NewHub()

	// Use a cancelable context so we can stop the handler
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()

	// Create test request with cancelable context
	req := httptest.NewRequest("GET", "/api/v1/events", nil).WithContext(ctx)
	w := httptest.NewRecorder()

	// Start the handler in a goroutine; wait for it to finish before reading body
	done := make(chan struct{})
	go func() {
		h.Handler(allowAllFor)(w, req)
		close(done)
	}()

	// Wait until the handler has subscribed (no time.Sleep — see TRK-219).
	waitForClientCount(t, h, 1, time.Second)

	// Broadcast an event
	evt := Event{
		Type:      "config_change",
		TenantID:  "tenant-portal",
		Timestamp: time.Now(),
		Detail:    "config updated",
	}
	h.Broadcast(evt)

	// Cancel the context to stop the handler. ServeHTTP drains any pending
	// events from the channel before returning (see hub.go), so the body
	// is guaranteed to contain the broadcast event by the time done fires.
	cancel()

	select {
	case <-done:
	case <-time.After(2 * time.Second):
		t.Fatal("handler did not finish in time")
	}

	// Read the response body (safe: handler goroutine has exited)
	body := w.Body.String()

	// Verify SSE headers are set
	headers := w.Header()
	if contentType := headers.Get("Content-Type"); contentType != "text/event-stream" {
		t.Errorf("expected Content-Type: text/event-stream, got %q", contentType)
	}

	if cacheControl := headers.Get("Cache-Control"); cacheControl != "no-cache" {
		t.Errorf("expected Cache-Control: no-cache, got %q", cacheControl)
	}
	// #4831: no CORS grant — with "*" any web page could read the stream.
	if acao, ok := headers["Access-Control-Allow-Origin"]; ok {
		t.Errorf("the stream grants cross-origin reads: Access-Control-Allow-Origin %q", acao)
	}

	// Verify response contains SSE formatted events
	lines := strings.Split(body, "\n")
	if len(lines) == 0 {
		t.Fatal("no response data")
	}

	// Look for the "connected" event and the broadcast event
	foundConnected := false
	foundBroadcast := false

	for _, line := range lines {
		if !strings.HasPrefix(line, "data: ") {
			continue
		}

		jsonData := strings.TrimPrefix(line, "data: ")
		if jsonData == "" {
			continue
		}

		var receivedEvt Event
		if err := json.Unmarshal([]byte(jsonData), &receivedEvt); err != nil {
			continue
		}

		if receivedEvt.Type == "connected" {
			foundConnected = true
		}
		if receivedEvt.Type == "config_change" && receivedEvt.TenantID == "tenant-portal" {
			foundBroadcast = true
		}
	}

	if !foundConnected {
		t.Error("did not receive 'connected' event")
	}
	if !foundBroadcast {
		t.Error("did not receive broadcast event")
	}
}

func TestSSEStreamingFormat(t *testing.T) {
	t.Parallel()
	h := NewHub()

	// Use a cancelable context so we can stop the handler
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()

	req := httptest.NewRequest("GET", "/api/v1/events", nil).WithContext(ctx)
	w := httptest.NewRecorder()

	// Run handler in goroutine
	done := make(chan struct{})
	go func() {
		h.Handler(allowAllFor)(w, req)
		close(done)
	}()

	// Wait until the handler has subscribed (no time.Sleep — see TRK-219).
	waitForClientCount(t, h, 1, time.Second)

	// Broadcast an event
	evt := Event{
		Type:      "task_update",
		TaskID:    "task-123",
		Timestamp: time.Now(),
	}
	h.Broadcast(evt)

	// Cancel the context to stop the handler. ServeHTTP drains pending
	// events before returning, so the body is complete by the time done fires.
	cancel()

	// Wait for handler to finish
	select {
	case <-done:
	case <-time.After(2 * time.Second):
		t.Fatal("handler did not finish in time")
	}

	// Verify streaming format
	body := w.Body.String()
	if !strings.Contains(body, "data: {") {
		t.Error("response does not contain SSE formatted data")
	}

	// Verify each event ends with double newline
	if !strings.Contains(body, "\n\n") {
		t.Error("response does not contain proper SSE event separator (\\n\\n)")
	}

	// Try to parse events from response
	records := strings.Split(body, "\n\n")
	eventCount := 0
	for _, record := range records {
		if !strings.HasPrefix(record, "data: ") {
			continue
		}
		eventCount++
	}

	// Should have at least 2 events: connected + broadcast
	if eventCount < 2 {
		t.Errorf("expected at least 2 events, parsed %d", eventCount)
	}
}

func TestShutdownBroadcastsThenCloses(t *testing.T) {
	t.Parallel()
	h := NewHub()
	ch := h.Subscribe(allowAll)

	h.Shutdown(2 * time.Second)

	// The buffered server_shutdown event must be delivered BEFORE the close is
	// observed (Go drains buffered values before a closed receive yields ok=false).
	evt, ok := <-ch
	if !ok {
		t.Fatal("channel closed without delivering the server_shutdown event first")
	}
	if evt.Type != "server_shutdown" {
		t.Errorf("expected type server_shutdown, got %q", evt.Type)
	}
	if evt.ReconnectDelayMs != 2000 {
		t.Errorf("expected reconnect_delay_ms 2000, got %d", evt.ReconnectDelayMs)
	}

	// The next receive must observe the close.
	if _, ok := <-ch; ok {
		t.Error("expected channel to be closed after the shutdown event")
	}

	if n := h.ClientCount(); n != 0 {
		t.Errorf("expected 0 clients after Shutdown, got %d", n)
	}
}

// TestShutdownUnblocksServeHTTP is the load-bearing #675 test: a live SSE
// streaming goroutine must RETURN promptly after Hub.Shutdown. Without it,
// http.Server.Shutdown would block on the never-idle stream for the full grace
// period and then sever it abruptly.
func TestShutdownUnblocksServeHTTP(t *testing.T) {
	t.Parallel()
	h := NewHub()

	req := httptest.NewRequest("GET", "/api/v1/events", nil)
	w := httptest.NewRecorder()

	done := make(chan struct{})
	go func() {
		h.Handler(allowAllFor)(w, req)
		close(done)
	}()

	// Wait until the handler subscribed (no time.Sleep — see TRK-219).
	waitForClientCount(t, h, 1, time.Second)

	h.Shutdown(2 * time.Second)

	select {
	case <-done:
	case <-time.After(2 * time.Second):
		t.Fatal("ServeHTTP did not return after Hub.Shutdown — SSE stream would hang srv.Shutdown")
	}

	// The client must have been told to reconnect before the disconnect.
	foundShutdown := false
	for _, line := range strings.Split(w.Body.String(), "\n") {
		if !strings.HasPrefix(line, "data: ") {
			continue
		}
		var evt Event
		if err := json.Unmarshal([]byte(strings.TrimPrefix(line, "data: ")), &evt); err != nil {
			continue
		}
		if evt.Type == "server_shutdown" {
			foundShutdown = true
			if evt.ReconnectDelayMs != 2000 {
				t.Errorf("expected reconnect_delay_ms 2000, got %d", evt.ReconnectDelayMs)
			}
		}
	}
	if !foundShutdown {
		t.Error("client did not receive server_shutdown event before disconnect")
	}
}

func TestShutdownNoClientsIsNoop(t *testing.T) {
	t.Parallel()
	h := NewHub()
	h.Shutdown(2 * time.Second) // must not panic with zero clients
	if n := h.ClientCount(); n != 0 {
		t.Errorf("expected 0 clients, got %d", n)
	}
}

// TestSubscribeRefusedAfterShutdown guards the late-subscriber race: once
// Shutdown latches, a request reaching ServeHTTP (it runs before srv.Shutdown)
// must NOT open a fresh stream — otherwise it misses the server_shutdown hint
// and keeps srv.Shutdown waiting, recreating the stall this path removes.
func TestSubscribeRefusedAfterShutdown(t *testing.T) {
	t.Parallel()
	h := NewHub()

	h.Shutdown(2 * time.Second)

	// Subscribe is refused (nil) and does not re-populate the client set.
	if ch := h.Subscribe(allowAll); ch != nil {
		t.Error("Subscribe returned a channel after Shutdown; expected nil")
	}
	if n := h.ClientCount(); n != 0 {
		t.Errorf("expected 0 clients after a refused Subscribe, got %d", n)
	}

	// ServeHTTP refuses with 503 and returns promptly (no stream opened).
	req := httptest.NewRequest("GET", "/api/v1/events", nil)
	w := httptest.NewRecorder()
	done := make(chan struct{})
	go func() {
		h.Handler(allowAllFor)(w, req)
		close(done)
	}()
	select {
	case <-done:
	case <-time.After(2 * time.Second):
		t.Fatal("ServeHTTP did not return after shutdown — it should 503 immediately")
	}
	if w.Code != http.StatusServiceUnavailable {
		t.Errorf("expected 503 after shutdown, got %d", w.Code)
	}
	if n := h.ClientCount(); n != 0 {
		t.Errorf("ServeHTTP opened a stream after shutdown; clients=%d", n)
	}
}

func BenchmarkBroadcast(b *testing.B) {
	h := NewHub()

	// Subscribe 10 clients
	for i := 0; i < 10; i++ {
		h.Subscribe(allowAll)
	}

	evt := Event{
		Type:      "config_change",
		TenantID:  "tenant-bench",
		Timestamp: time.Now(),
	}

	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		h.Broadcast(evt)
	}
}

func BenchmarkSubscribeUnsubscribe(b *testing.B) {
	h := NewHub()

	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		ch := h.Subscribe(allowAll)
		h.Unsubscribe(ch)
	}
}

// noFlushWriter is a ResponseWriter that is not an http.Flusher.
type noFlushWriter struct{ h http.Header }

func (w *noFlushWriter) Header() http.Header       { return w.h }
func (*noFlushWriter) Write(b []byte) (int, error) { return len(b), nil }
func (*noFlushWriter) WriteHeader(int)             {}

// #3226: HandlerRefusing hands each refusal to refuse, as its sentinel, with
// nothing of the stream staged (no text/event-stream Content-Type); Handler
// keeps the plain-text answers.
func TestHandlerRefusing_HandsTheRefusalOver(t *testing.T) {
	t.Parallel()
	var got []error
	refuse := func(w http.ResponseWriter, _ *http.Request, err error) {
		got = append(got, err)
		if ct := w.Header().Get("Content-Type"); ct != "" {
			t.Errorf("refusal of %v: Content-Type %q already staged", err, ct)
		}
	}

	h := NewHub()
	h.HandlerRefusing(allowAllFor, refuse)(&noFlushWriter{h: http.Header{}}, httptest.NewRequest("GET", "/api/v1/events", nil))
	h.Shutdown(0)
	h.HandlerRefusing(allowAllFor, refuse)(httptest.NewRecorder(), httptest.NewRequest("GET", "/api/v1/events", nil))
	if len(got) != 2 || !errors.Is(got[0], ErrStreamingUnsupported) || !errors.Is(got[1], ErrShuttingDown) {
		t.Errorf("refusals = %v, want [ErrStreamingUnsupported ErrShuttingDown]", got)
	}

	w := httptest.NewRecorder()
	h.Handler(allowAllFor)(w, httptest.NewRequest("GET", "/api/v1/events", nil))
	if w.Code != http.StatusServiceUnavailable || !strings.Contains(w.Body.String(), "server shutting down") {
		t.Errorf("Handler after shutdown: %d %q, want the plain 503", w.Code, w.Body.String())
	}
}
