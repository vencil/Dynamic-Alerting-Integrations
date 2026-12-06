package config

// partition_owners_schema_parity_test.go (#4533) — the tenant schema's cap
// on `_partition_owners` is the reader's (maxPartitionOwnerEntries). A schema
// cap above the reader's passes a value at author time that the key verdict
// then refuses whole; one below it refuses a value the exporter would serve.

import (
	"encoding/json"
	"strconv"
	"testing"
)

func TestPartitionOwnersSchemaMaxItemsIsTheReaders(t *testing.T) {
	t.Parallel()
	raw, path := tenantSchemaRaw(t)
	var schema struct {
		Definitions struct {
			TenantConfig struct {
				Properties map[string]struct {
					MaxItems *int `json:"maxItems"`
				} `json:"properties"`
			} `json:"tenantConfig"`
		} `json:"definitions"`
	}
	if err := json.Unmarshal(raw, &schema); err != nil {
		t.Fatalf("parse %s: %v", path, err)
	}
	prop, ok := schema.Definitions.TenantConfig.Properties[partitionOwnersKey]
	if !ok {
		t.Fatalf("%s: definitions.tenantConfig.properties has no %s", path, partitionOwnersKey)
	}
	if prop.MaxItems == nil || *prop.MaxItems != maxPartitionOwnerEntries {
		got := "absent"
		if prop.MaxItems != nil {
			got = strconv.Itoa(*prop.MaxItems)
		}
		t.Fatalf("%s: %s maxItems is %s; the reader's cap (maxPartitionOwnerEntries) is %d",
			path, partitionOwnersKey, got, maxPartitionOwnerEntries)
	}
}
