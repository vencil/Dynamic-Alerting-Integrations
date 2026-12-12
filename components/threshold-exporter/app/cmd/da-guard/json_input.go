package main

// Every JSON input da-guard reads goes through pkg/strictjson, the one
// reading tenant-api's request bodies use too (#4723): a name given twice, a
// name that is not a field (case included), anything after the value, bytes
// that are not UTF-8 and an unpaired surrogate escape are each refused, where
// encoding/json would pick one reading of them without saying so. The
// golangci forbidigo rule tagged #4723 keeps json.Unmarshal and
// json.NewDecoder out of this package's non-test files.
//
// What strictjson leaves to its caller is null: like encoding/json it reads
// null into a pointer, slice or map as nil, so each entry refuses the nils
// its input may not hold.

import (
	"errors"
	"fmt"

	"github.com/vencil/threshold-exporter/pkg/strictjson"
)

// decodeStringList reads raw as exactly one JSON array of strings: null,
// at the top or as an element, is refused.
func decodeStringList(raw []byte) ([]string, error) {
	var list *[]*string
	if err := strictjson.Decode(raw, &list); err != nil {
		return nil, err
	}
	if list == nil {
		return nil, errors.New("$: null, not an array")
	}
	out := make([]string, len(*list))
	for i, s := range *list {
		if s == nil {
			return nil, fmt.Errorf("$[%d]: null, not a string", i)
		}
		out[i] = *s
	}
	return out, nil
}
