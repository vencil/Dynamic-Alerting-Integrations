package views

import (
	"os"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/testutil"
)

const sampleViewsYAML = `views:
  prod-finance:
    label: Production Finance
    description: All production tenants in finance domain
    created_by: admin@example.com
    filters:
      environment: production
      domain: finance
  critical-silent:
    label: Critical + Silent
    created_by: user@example.com
    filters:
      tier: tier-1
      operational_mode: silent
`

// TestParseConfig_Valid tests parsing a valid views YAML document.
func TestParseConfig_Valid(t *testing.T) {
	t.Parallel()
	cfg, err := ParseConfig([]byte(sampleViewsYAML))
	if err != nil {
		t.Fatalf("ParseConfig: %v", err)
	}
	if len(cfg.Views) != 2 {
		t.Fatalf("expected 2 views, got %d", len(cfg.Views))
	}

	v := cfg.Views["prod-finance"]
	if v.Label != "Production Finance" {
		t.Errorf("label = %q, want %q", v.Label, "Production Finance")
	}
	if v.Description != "All production tenants in finance domain" {
		t.Errorf("description = %q", v.Description)
	}
	if v.CreatedBy != "admin@example.com" {
		t.Errorf("created_by = %q", v.CreatedBy)
	}
	if len(v.Filters) != 2 || v.Filters["environment"] != "production" {
		t.Errorf("filters = %v", v.Filters)
	}

	v2 := cfg.Views["critical-silent"]
	if v2.Label != "Critical + Silent" {
		t.Errorf("second view label = %q", v2.Label)
	}
	if v2.Description != "" {
		t.Errorf("second view description should be empty, got %q", v2.Description)
	}
	if len(v2.Filters) != 2 {
		t.Errorf("second view filters = %d, want 2", len(v2.Filters))
	}
}

// TestParseConfig_Empty tests parsing empty YAML (no views).
func TestParseConfig_Empty(t *testing.T) {
	t.Parallel()
	cfg, err := ParseConfig([]byte(""))
	if err != nil {
		t.Fatalf("ParseConfig: %v", err)
	}
	if len(cfg.Views) != 0 {
		t.Errorf("expected 0 views for empty input, got %d", len(cfg.Views))
	}
}

// TestParseConfig_InvalidYAML tests parsing invalid YAML.
func TestParseConfig_InvalidYAML(t *testing.T) {
	t.Parallel()
	_, err := ParseConfig([]byte("{{invalid"))
	if err == nil {
		t.Error("expected error for invalid YAML")
	}
}

// TestMarshalConfig_RoundTrip tests that parsing and marshaling are symmetric.
func TestMarshalConfig_RoundTrip(t *testing.T) {
	t.Parallel()
	original, err := ParseConfig([]byte(sampleViewsYAML))
	if err != nil {
		t.Fatalf("ParseConfig: %v", err)
	}

	data, err := MarshalConfig(original)
	if err != nil {
		t.Fatalf("MarshalConfig: %v", err)
	}

	roundTrip, err := ParseConfig(data)
	if err != nil {
		t.Fatalf("ParseConfig roundtrip: %v", err)
	}

	if len(roundTrip.Views) != len(original.Views) {
		t.Errorf("roundtrip views = %d, want %d", len(roundTrip.Views), len(original.Views))
	}

	for id, v := range original.Views {
		rt, ok := roundTrip.Views[id]
		if !ok {
			t.Errorf("missing view %q after roundtrip", id)
			continue
		}
		if rt.Label != v.Label {
			t.Errorf("view %q label = %q, want %q", id, rt.Label, v.Label)
		}
		if rt.Description != v.Description {
			t.Errorf("view %q description = %q, want %q", id, rt.Description, v.Description)
		}
		if rt.CreatedBy != v.CreatedBy {
			t.Errorf("view %q created_by = %q, want %q", id, rt.CreatedBy, v.CreatedBy)
		}
		if len(rt.Filters) != len(v.Filters) {
			t.Errorf("view %q filters = %d, want %d", id, len(rt.Filters), len(v.Filters))
		}
		for k, f := range v.Filters {
			if rt.Filters[k] != f {
				t.Errorf("view %q filter %q = %q, want %q", id, k, rt.Filters[k], f)
			}
		}
	}
}

// TestValidateViewID tests view ID validation.
func TestValidateViewID(t *testing.T) {
	t.Parallel()
	tests := []struct {
		id      string
		wantErr bool
	}{
		{"prod-finance", false},
		{"critical_silent", false},
		{"view-123", false},
		{"a", false},
		{"view_with_many_chars_and_numbers_12345", false},

		// Invalid cases
		{"", true},                        // empty
		{"UPPERCASE", true},               // uppercase
		{"has space", true},               // space
		{"has.dot", true},                 // dot
		{"has/slash", true},               // slash
		{"has@at", true},                  // at sign
		{string(make([]byte, 129)), true}, // too long (129 chars)
		{"view-with-CAPS", true},          // mixed case with uppercase
	}

	for _, tt := range tests {
		name := tt.id
		if name == "" {
			name = "(empty)"
		}
		if len(name) > 20 {
			name = name[:20] + "..."
		}
		t.Run(name, func(t *testing.T) {
			err := ValidateViewID(tt.id)
			if (err != nil) != tt.wantErr {
				t.Errorf("ValidateViewID(%q) error = %v, wantErr = %v", tt.id, err, tt.wantErr)
			}
		})
	}
}

// TestNewManager_NoFile tests Manager creation when no _views.yaml file exists.
func TestNewManager_NoFile(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	mgr := NewManager(testutil.DirStore(dir))

	cfg := mgr.Get()
	if len(cfg.Views) != 0 {
		t.Errorf("expected 0 views when no file exists, got %d", len(cfg.Views))
	}

	list := mgr.ListViews()
	if len(list) != 0 {
		t.Errorf("expected empty list, got %d", len(list))
	}
}

// TestNewManager_WithFile tests Manager creation with an existing _views.yaml file.
func TestNewManager_WithFile(t *testing.T) {
	t.Parallel()
	dir, _ := testutil.MkTempYAML(t, "_views.yaml", sampleViewsYAML)

	mgr := NewManager(testutil.DirStore(dir))

	list := mgr.ListViews()
	if len(list) != 2 {
		t.Fatalf("expected 2 views, got %d", len(list))
	}

	// Verify sorted order
	if list[0].ID != "critical-silent" {
		t.Errorf("first view (sorted) = %q, want %q", list[0].ID, "critical-silent")
	}
	if list[1].ID != "prod-finance" {
		t.Errorf("second view (sorted) = %q, want %q", list[1].ID, "prod-finance")
	}
}

// TestManager_GetView tests retrieving a single view by ID.
func TestManager_GetView(t *testing.T) {
	t.Parallel()
	dir, _ := testutil.MkTempYAML(t, "_views.yaml", sampleViewsYAML)

	mgr := NewManager(testutil.DirStore(dir))

	t.Run("found", func(t *testing.T) {
		v, ok := mgr.GetView("prod-finance")
		if !ok {
			t.Fatal("expected to find prod-finance view")
		}
		if v.Label != "Production Finance" {
			t.Errorf("label = %q", v.Label)
		}
		if v.CreatedBy != "admin@example.com" {
			t.Errorf("created_by = %q", v.CreatedBy)
		}
	})

	t.Run("not_found", func(t *testing.T) {
		_, ok := mgr.GetView("nonexistent")
		if ok {
			t.Error("expected not to find nonexistent view")
		}
	})
}

// TestManager_ListViews tests listing all views in sorted order.
func TestManager_ListViews(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()

	// Create a config with multiple views in non-alphabetical order
	multiViewYAML := `views:
  zebra-view:
    label: Zebra
    filters:
      env: prod
  alpha-view:
    label: Alpha
    filters:
      env: dev
  mike-view:
    label: Mike
    filters:
      env: staging
`
	testutil.WriteYAML(t, dir, "_views.yaml", multiViewYAML)

	mgr := NewManager(testutil.DirStore(dir))
	list := mgr.ListViews()

	if len(list) != 3 {
		t.Fatalf("expected 3 views, got %d", len(list))
	}

	// Verify alphabetical order
	expectedOrder := []string{"alpha-view", "mike-view", "zebra-view"}
	for i, expected := range expectedOrder {
		if list[i].ID != expected {
			t.Errorf("view[%d] ID = %q, want %q", i, list[i].ID, expected)
		}
	}
}

// TestManager_Reload tests reloading the views config after file changes.
func TestManager_Reload(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()

	// Start with initial config
	initialYAML := `views:
  view-1:
    label: View One
    filters:
      env: prod
`
	testutil.WriteYAML(t, dir, "_views.yaml", initialYAML)

	mgr := NewManager(testutil.DirStore(dir))
	initial := mgr.Get()
	if len(initial.Views) != 1 {
		t.Errorf("initial views = %d, want 1", len(initial.Views))
	}

	// Update the file
	updatedYAML := `views:
  view-1:
    label: View One
    filters:
      env: prod
  view-2:
    label: View Two
    filters:
      env: staging
  view-3:
    label: View Three
    filters:
      env: dev
`
	testutil.WriteYAML(t, dir, "_views.yaml", updatedYAML)

	// Before reload, should still see old config
	beforeReload := mgr.Get()
	if len(beforeReload.Views) != 1 {
		t.Errorf("before reload views = %d, want 1", len(beforeReload.Views))
	}

	// After reload, should see new config
	if err := mgr.Reload(); err != nil {
		t.Fatalf("Reload: %v", err)
	}
	afterReload := mgr.Get()
	if len(afterReload.Views) != 3 {
		t.Errorf("after reload views = %d, want 3", len(afterReload.Views))
	}

	// Verify new views exist
	if _, ok := afterReload.Views["view-2"]; !ok {
		t.Error("expected to find view-2 after reload")
	}
	if _, ok := afterReload.Views["view-3"]; !ok {
		t.Error("expected to find view-3 after reload")
	}
}

// TestManager_Reload_NoFile tests reloading when the file is deleted.
func TestManager_Reload_NoFile(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()

	// Start with a file
	initialYAML := `views:
  view-1:
    label: View One
    filters:
      env: prod
`
	filePath := testutil.WriteYAML(t, dir, "_views.yaml", initialYAML)

	mgr := NewManager(testutil.DirStore(dir))
	initial := mgr.Get()
	if len(initial.Views) != 1 {
		t.Errorf("initial views = %d, want 1", len(initial.Views))
	}

	// Delete the file
	if err := os.Remove(filePath); err != nil {
		t.Fatalf("remove file: %v", err)
	}

	// Reload should handle gracefully (file not found)
	if err := mgr.Reload(); err != nil {
		t.Fatalf("Reload with missing file: %v", err)
	}

	// Should revert to empty config
	afterReload := mgr.Get()
	if len(afterReload.Views) != 0 {
		t.Errorf("after reload with no file, views = %d, want 0", len(afterReload.Views))
	}
}

// TestManager_Reload_HashCaching tests that Reload skips parsing if hash unchanged.
func TestManager_Reload_HashCaching(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()

	yaml := `views:
  view-1:
    label: View One
    filters:
      env: prod
`
	testutil.WriteYAML(t, dir, "_views.yaml", yaml)

	mgr := NewManager(testutil.DirStore(dir))
	first := mgr.Get()
	initialHash := mgr.LastHash()

	// Reload without file changes
	if err := mgr.Reload(); err != nil {
		t.Fatalf("Reload: %v", err)
	}
	second := mgr.Get()

	// Should be the same config object (cached)
	if len(second.Views) != len(first.Views) {
		t.Errorf("views changed after reload without file changes")
	}
	if initialHash == "" {
		t.Error("expected hash to be populated after first load")
	}
}

// parseTreeRefused are views records yaml.v3 alone reads (the first document;
// a `!!binary` or `!` value as a string) and parse-tree refuses (ADR-036 §7
// step 7, #3206): ParseConfig errors on each, and a reload onto one keeps the
// last good snapshot — never the empty config, never the first document.
var parseTreeRefused = []struct{ name, yaml, kind string }{
	{"second document", "views:\n  g1:\n    label: one\n---\nviews:\n  g2:\n    label: two\n", "multiple_documents"},
	{"trailing empty document", "views:\n  g1:\n    label: one\n---\n", "multiple_documents"},
	{"!!binary value", "views:\n  g1:\n    label: !!binary b25l\n", "tag_not_allowed"},
	{"non-specific tag", "views:\n  g1:\n    label: ! \"one\"\n", "non_specific_tag"},
}

func TestParseConfig_ParseTreeRefusal(t *testing.T) {
	t.Parallel()
	for _, c := range parseTreeRefused {
		if cfg, err := ParseConfig([]byte(c.yaml)); err == nil || !strings.Contains(err.Error(), "kind "+c.kind) {
			t.Errorf("%s: ParseConfig = %v, %v; want an error of kind %s", c.name, cfg, err, c.kind)
		}
	}
}

func TestManager_Reload_ParseTreeRefusalKeepsLastGood(t *testing.T) {
	t.Parallel()
	for _, c := range parseTreeRefused {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			dir, _ := testutil.MkTempYAML(t, "_views.yaml", "views:\n  g0:\n    label: zero\n")
			mgr := NewManager(testutil.DirStore(dir))
			if _, ok := mgr.GetView("g0"); !ok {
				t.Fatal("precondition: g0 loaded")
			}
			testutil.WriteYAML(t, dir, "_views.yaml", c.yaml)
			if err := mgr.Reload(); err == nil || !strings.Contains(err.Error(), "kind "+c.kind) {
				t.Fatalf("Reload = %v, want an error of kind %s", err, c.kind)
			}
			if _, ok := mgr.GetView("g0"); !ok {
				t.Error("after the refused reload g0 is gone; want the last good snapshot")
			}
			if _, ok := mgr.GetView("g1"); ok {
				t.Error("after the refused reload g1 of the refused record is visible")
			}
		})
	}
}

// A record parse-tree refuses at startup is the initial-load failure it
// always was for this manager: logged, and the manager starts from the empty
// config — not from the refused record's first document.
func TestNewManager_ParseTreeRefusalStartsEmpty(t *testing.T) {
	t.Parallel()
	for _, c := range parseTreeRefused {
		dir, _ := testutil.MkTempYAML(t, "_views.yaml", c.yaml)
		if _, ok := NewManager(testutil.DirStore(dir)).GetView("g1"); ok {
			t.Errorf("%s: g1 of the refused record was loaded", c.name)
		}
	}
}
