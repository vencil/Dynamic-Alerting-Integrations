package config

import (
	"reflect"
	"slices"
	"testing"
	"unsafe"
)

// TestPatchTenantsFieldCoverage holds PatchTenants to "prev with tenants
// patched": every ThresholdConfig field, exported or not, comes out of a
// patch that changes nothing equal to prev's, unless patchRebuiltFields names
// it. A field added to ThresholdConfig is filled here by reflection, so a
// patch that drops it fails this test until the field is listed (and its
// reset written) or carried.
func TestPatchTenantsFieldCoverage(t *testing.T) {
	typ := reflect.TypeOf(ThresholdConfig{})
	names := map[string]bool{}
	for i := 0; i < typ.NumField(); i++ {
		names[typ.Field(i).Name] = true
	}
	for _, name := range patchRebuiltFields {
		if !names[name] {
			t.Errorf("patchRebuiltFields names %q, which is not a ThresholdConfig field", name)
		}
	}

	var prev ThresholdConfig
	pv := reflect.ValueOf(&prev).Elem()
	for i := 0; i < typ.NumField(); i++ {
		f := settable(pv.Field(i))
		if !fillNonZero(f) {
			t.Fatalf("ThresholdConfig.%s: kind %s has no non-zero filler here; add one", typ.Field(i).Name, f.Kind())
		}
	}
	prev.Tenants = map[string]map[string]ScheduledValue{"t1": {"k": {Default: "1"}}}

	got := PatchTenants(&prev, map[string]ThresholdConfig{}, map[string]ThresholdConfig{}, nil, nil, nil, nil)
	gv := reflect.ValueOf(&got).Elem()

	for i := 0; i < typ.NumField(); i++ {
		name := typ.Field(i).Name
		was, now := settable(pv.Field(i)), settable(gv.Field(i))
		switch {
		case name == "Tenants":
			if !reflect.DeepEqual(was.Interface(), now.Interface()) {
				t.Errorf("Tenants: a patch with no change gave %v, want prev's %v", now.Interface(), was.Interface())
			}
			if was.UnsafePointer() == now.UnsafePointer() {
				t.Error("Tenants: the patch must not write into prev's map")
			}
		case name == "expiry":
			// Rebuilt, not reset: the patched tree is decided as nothing
			// time-boxed (a fresh state), never prev's decision.
			if now.UnsafePointer() == was.UnsafePointer() || !reflect.DeepEqual(now.Interface(), reflect.ValueOf(&expiryState{}).Interface()) {
				t.Errorf("expiry: PatchTenants gave %#v, want a fresh &expiryState{} (nothing time-boxed)", now.Interface())
			}
		case slices.Contains(patchRebuiltFields, name):
			if !now.IsZero() {
				t.Errorf("%s is in patchRebuiltFields but PatchTenants carried prev's value %v; reset it, or move it off the list",
					name, now.Interface())
			}
		default:
			if !reflect.DeepEqual(was.Interface(), now.Interface()) {
				t.Errorf("%s is not in patchRebuiltFields, so PatchTenants must carry it: got %#v, want prev's %#v",
					name, now.Interface(), was.Interface())
			}
		}
	}
}

// settable is v made readable and writable whether or not its field is
// exported.
func settable(v reflect.Value) reflect.Value {
	return reflect.NewAt(v.Type(), unsafe.Pointer(v.UnsafeAddr())).Elem()
}

// fillNonZero sets v to some non-zero value of its type, and reports whether
// it knows how.
func fillNonZero(v reflect.Value) bool {
	switch v.Kind() {
	case reflect.Bool:
		v.SetBool(true)
	case reflect.Int, reflect.Int8, reflect.Int16, reflect.Int32, reflect.Int64:
		v.SetInt(7)
	case reflect.Uint, reflect.Uint8, reflect.Uint16, reflect.Uint32, reflect.Uint64:
		v.SetUint(7)
	case reflect.Float32, reflect.Float64:
		v.SetFloat(7)
	case reflect.String:
		v.SetString("x")
	case reflect.Pointer:
		v.Set(reflect.New(v.Type().Elem()))
	case reflect.Map:
		v.Set(reflect.MakeMap(v.Type()))
	case reflect.Slice:
		v.Set(reflect.MakeSlice(v.Type(), 1, 1))
	case reflect.Struct:
		for i := 0; i < v.NumField(); i++ {
			if fillNonZero(settable(v.Field(i))) {
				return true
			}
		}
		return false
	default:
		return false
	}
	return true
}

// TestReclaimTenantFromMirrorsTheFullMergePrecedence pins the ordering rule
// that no end-to-end fixture can reach.
//
// `reclaimTenantFrom` must resolve a tenant the way `mergePartialConfigs`
// does — sorted filename, last writer wins — so the fast path lands where a
// restart would. But a tree in which TWO files still declare the tenant after
// the edit has no "where a restart would land": a full load rejects it outright
// with DuplicateTenantError. Measured while trying to build that fixture. So
// the precedence is pinned here, directly, instead of being asserted through a
// tree that cannot exist. Without this, swapping last-writer for first-writer
// leaves the whole package green.
func TestReclaimTenantFromMirrorsTheFullMergePrecedence(t *testing.T) {
	t.Parallel()
	sv := func(v string) map[string]ScheduledValue {
		return map[string]ScheduledValue{"mysql_connections": {Default: v}}
	}
	configs := map[string]ThresholdConfig{
		"b.yaml":    {Tenants: map[string]map[string]ScheduledValue{"dup": sv("22")}},
		"a.yaml":    {Tenants: map[string]map[string]ScheduledValue{"dup": sv("11")}},
		"c.yaml":    {Tenants: map[string]map[string]ScheduledValue{"dup": sv("33")}},
		"only.yaml": {Tenants: map[string]map[string]ScheduledValue{"solo": sv("7")}},
	}
	if got, ok := reclaimTenantFrom(configs, indexTenantDeclarations(configs), "dup"); !ok || got["mysql_connections"].Default != "33" {
		t.Fatalf("dup resolved to %v (ok=%v), want c.yaml's 33 — sorted filename, LAST writer wins, "+
			"which is what mergePartialConfigs does", got, ok)
	}
	if got, ok := reclaimTenantFrom(configs, indexTenantDeclarations(configs), "solo"); !ok || got["mysql_connections"].Default != "7" {
		t.Fatalf("solo resolved to %v (ok=%v), want 7", got, ok)
	}
	if _, ok := reclaimTenantFrom(configs, indexTenantDeclarations(configs), "nobody"); ok {
		t.Fatal("a tenant no file declares must not be reported as surviving")
	}
}
