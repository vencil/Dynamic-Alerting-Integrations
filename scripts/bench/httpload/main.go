// Command httpload is both sides of the OBI overhead measurement
// (tests/obi-e2e/overhead.py): `serve` is the measured application, `load`
// sends it requests at a fixed rate and prints one JSON result.
//
// The rate does not follow the answers: request i is due at start + i/rate
// whether or not earlier ones came back, and its latency counts from that due
// time. A generator that waits for each answer would send less while the server
// is slow, and hide exactly the delay being measured.
package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"runtime"
	"slices"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
)

type result struct {
	Sent   int     `json:"sent"`
	Failed int64   `json:"failed"`
	RPS    float64 `json:"rps"`
	P50    float64 `json:"p50_us"`
	P99    float64 `json:"p99_us"`
}

func main() {
	if len(os.Args) < 2 {
		log.Fatal("usage: httpload serve | load [flags]")
	}
	switch os.Args[1] {
	case "serve":
		serve()
	case "load":
		load(os.Args[2:])
	default:
		log.Fatalf("unknown command %q", os.Args[1])
	}
}

func serve() {
	http.HandleFunc("/orders", func(w http.ResponseWriter, _ *http.Request) {
		_, _ = io.WriteString(w, "ok")
	})
	server := &http.Server{Addr: ":8080", ReadHeaderTimeout: 10 * time.Second}
	log.Fatal(server.ListenAndServe())
}

func load(args []string) {
	flags := flag.NewFlagSet("load", flag.ExitOnError)
	url := flags.String("url", "", "what to request")
	rate := flags.Int("rate", 500, "requests per second")
	seconds := flags.Int("seconds", 10, "how long")
	conns := flags.Int("conns", 32, "keep-alive connections")
	_ = flags.Parse(args)
	if *rate < 1 || *seconds < 1 || *conns < 1 {
		log.Fatal("-rate, -seconds and -conns must be positive")
	}

	client := &http.Client{
		Timeout:   10 * time.Second,
		Transport: &http.Transport{MaxIdleConnsPerHost: *conns},
	}
	total := *rate * *seconds
	latency := make([]time.Duration, total)
	due := make(chan int, total)
	start := time.Now().Add(10 * time.Millisecond)
	at := func(i int) time.Time {
		return start.Add(time.Duration(i) * time.Second / time.Duration(*rate))
	}

	var failed atomic.Int64
	var workers sync.WaitGroup
	for range *conns {
		workers.Add(1)
		go func() {
			defer workers.Done()
			for i := range due {
				if !get(client, *url) {
					failed.Add(1)
				}
				latency[i] = time.Since(at(i))
			}
		}()
	}

	// nanosleep on a thread of its own: Go's timers may fire up to 1 ms late,
	// more than the latencies measured here. A signal ends it early, so again.
	runtime.LockOSThread()
	for i := range total {
		for wait := time.Until(at(i)); wait > 0; wait = time.Until(at(i)) {
			ts := syscall.NsecToTimespec(wait.Nanoseconds())
			_ = syscall.Nanosleep(&ts, nil)
		}
		due <- i
	}
	close(due)
	workers.Wait()
	elapsed := time.Since(start)

	slices.Sort(latency)
	quantile := func(q float64) float64 {
		return float64(latency[int(q*float64(total-1))].Nanoseconds()) / 1e3
	}
	out, err := json.Marshal(result{
		Sent: total, Failed: failed.Load(), RPS: float64(total) / elapsed.Seconds(),
		P50: quantile(0.50), P99: quantile(0.99),
	})
	if err != nil {
		log.Fatal(err)
	}
	fmt.Println(string(out))
}

func get(client *http.Client, url string) bool {
	resp, err := client.Get(url)
	if err != nil {
		return false
	}
	defer func() { _ = resp.Body.Close() }()
	_, err = io.Copy(io.Discard, resp.Body)
	return err == nil && resp.StatusCode == http.StatusOK
}
