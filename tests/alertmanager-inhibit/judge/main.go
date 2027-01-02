// judge loads Alertmanager configs the way the deployed Alertmanager does:
// this module links its version and, unlike components/da-read, its YAML
// library. components/da-read's tests compare their own answers with it.
//
// Standard input is one JSON string per line, a config each; standard output
// is one line per config: {"loads": true, "config": <as encoding/json writes
// it, null when it cannot>} or {"loads": false}. A panic of the loader is a
// config that does not load.
package main

import (
	"bufio"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"

	"github.com/prometheus/alertmanager/config"
	commoncfg "github.com/prometheus/common/config"
)

type verdict struct {
	Loads  bool            `json:"loads"`
	Config json.RawMessage `json:"config,omitempty"`
}

func load(text string) (cfg *config.Config, err error) {
	defer func() {
		if r := recover(); r != nil {
			err = fmt.Errorf("panic: %v", r)
		}
	}()
	return config.Load(text)
}

func judge(in io.Reader, out io.Writer) error {
	dec, w := json.NewDecoder(in), bufio.NewWriter(out)
	enc := json.NewEncoder(w)
	for {
		var text string
		if err := dec.Decode(&text); errors.Is(err, io.EOF) {
			return w.Flush()
		} else if err != nil {
			return err
		}
		var v verdict
		if cfg, err := load(text); err == nil {
			v.Loads = true
			if b, err := json.Marshal(cfg); err == nil {
				v.Config = b
			}
		}
		if err := enc.Encode(v); err != nil {
			return err
		}
	}
}

func main() {
	commoncfg.MarshalSecretValue = true // a secret read differently must show
	if err := judge(os.Stdin, os.Stdout); err != nil {
		fmt.Fprintln(os.Stderr, "judge:", err)
		os.Exit(1)
	}
}
