package main

// The checks `write` runs on --input before decoding it: Go's
// encoding/json silently turns invalid UTF-8 and an unpaired surrogate escape
// into U+FFFD (two different keys could then become one), keeps the last of
// two members with the same name, and matches a struct field's name in any
// case. Each of those is a caller error here, so what is written is exactly
// what was sent.

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"

	"github.com/vencil/threshold-exporter/pkg/strictjson"
)

// checkInputText refuses input strictjson.CheckText refuses (bytes that are
// not UTF-8, a \u escape of a surrogate that does not form a valid pair), or
// that gives one member twice in any object.
func checkInputText(raw []byte) error {
	if err := strictjson.CheckText(raw); err != nil {
		return err
	}
	return checkDuplicateMembers(raw)
}

// checkDuplicateMembers refuses an object that names one member twice.
func checkDuplicateMembers(raw []byte) error {
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	var walk func() error
	walk = func() error {
		tok, err := dec.Token()
		if err != nil {
			return err
		}
		d, ok := tok.(json.Delim)
		if !ok {
			return nil
		}
		switch d {
		case '{':
			seen := map[string]bool{}
			for dec.More() {
				kt, err := dec.Token()
				if err != nil {
					return err
				}
				k, _ := kt.(string)
				if seen[k] {
					return fmt.Errorf("the member %q is given twice in one object", k)
				}
				seen[k] = true
				if err := walk(); err != nil {
					return err
				}
			}
		case '[':
			for dec.More() {
				if err := walk(); err != nil {
					return err
				}
			}
		}
		_, err = dec.Token() // the closing delimiter
		return err
	}
	if err := walk(); err != nil && !errors.Is(err, io.EOF) {
		return err
	}
	return nil
}

// checkMemberNames refuses a member whose name is not spelled exactly as
// the input names it (encoding/json would match "FILES" to "files"). Which
// members an entry may combine is takeInput's. A shape error (a list where
// an object goes) is left to decodeStrict.
func checkMemberNames(raw []byte) error {
	var top map[string]json.RawMessage
	if err := json.Unmarshal(raw, &top); err != nil {
		return err
	}
	for k := range top {
		if k != "files" && k != "expect_config_hash" {
			return fmt.Errorf("unknown member %q (files, expect_config_hash)", k)
		}
	}
	var files []json.RawMessage
	if err := json.Unmarshal(top["files"], &files); err != nil {
		return nil
	}
	known := map[string]bool{"path": true, "ops": true, "create": true, "head_comment": true, "foot_comment": true,
		"replace": true, "from": true, "delete": true, "tenants": true, "copy": true}
	for i, f := range files {
		var m map[string]json.RawMessage
		if err := json.Unmarshal(f, &m); err != nil {
			return nil
		}
		for k := range m {
			if !known[k] {
				return fmt.Errorf("files[%d]: unknown member %q (path, and ops, create (+ replace, head_comment, foot_comment), from, copy (+ replace) or delete (+ tenants))", i, k)
			}
		}
		var ops []json.RawMessage
		if err := json.Unmarshal(m["ops"], &ops); err != nil {
			continue
		}
		for j, o := range ops {
			var om map[string]json.RawMessage
			if err := json.Unmarshal(o, &om); err != nil {
				continue
			}
			for k := range om {
				if k != "op" && k != "path" && k != "value" {
					return fmt.Errorf("files[%d]: op %d: unknown member %q", i, j, k)
				}
			}
		}
	}
	return nil
}
