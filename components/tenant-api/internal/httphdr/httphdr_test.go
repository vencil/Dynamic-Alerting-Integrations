package httphdr

import (
	"net/http/httptest"
	"testing"
)

func TestLine(t *testing.T) {
	t.Parallel()
	for _, c := range []struct {
		name      string
		lines     []string
		wantValue string
		wantLines int
	}{
		{"absent", nil, "", 0},
		{"one line", []string{"a"}, "a", 1},
		{"one blank line", []string{""}, "", 1},
		{"two lines", []string{"a", "b"}, "", 2},
		{"two equal lines", []string{"a", "a"}, "", 2},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			r := httptest.NewRequest("GET", "/", nil)
			for _, l := range c.lines {
				r.Header.Add("X-Test", l)
			}
			v, n := Line(r, "x-test")
			if v != c.wantValue || n != c.wantLines {
				t.Errorf("Line = (%q, %d), want (%q, %d)", v, n, c.wantValue, c.wantLines)
			}
		})
	}
}
