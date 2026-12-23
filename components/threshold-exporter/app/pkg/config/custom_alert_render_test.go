package config

import (
	"strings"
	"testing"
)

func TestRulesYAML_CommentsTheRuleADeclarationNames(t *testing.T) {
	t.Parallel()
	pack := CustomAlertPack{Groups: []orderedMap{{{"name", "g"}, {"rules", []any{
		orderedMap{{"record", "a:b"}, {"expr", "(\n  up\n)\n> 0"}},
		orderedMap{{"alert", "A"}, {"expr", "0"}, {"for", "1m"}},
	}}}}, Declarations: map[string]string{"a:b": "why"}}
	got, err := pack.RulesYAML()
	if err != nil {
		t.Fatal(err)
	}
	want := `groups:
  - name: g
    rules:
      # why
      - record: a:b
        expr: |-
          (
            up
          )
          > 0
      - alert: A
        expr: "0"
        for: 1m
`
	if string(got) != want {
		t.Errorf("got\n%s\nwant\n%s", got, want)
	}
	pack.Declarations = map[string]string{"a:c": "why"}
	if _, err := pack.RulesYAML(); err == nil || !strings.Contains(err.Error(), "a:c") {
		t.Errorf("a declaration for a rule the pack lacks: err = %v", err)
	}
	if got, err := (CustomAlertPack{}).RulesYAML(); err != nil || string(got) != EmptyRulesYAML {
		t.Errorf("an empty pack: %q, %v", got, err)
	}
	if _, err := (CustomAlertPack{Groups: []orderedMap{{{"limit", 3}}}}).RulesYAML(); err == nil {
		t.Error("an int value was serialised")
	}
}
