// Package confdlayout answers one question about a file in a conf.d tree as
// the Python route generator lays it out: whether a basename is a domain
// policy file (IsDomainPolicyFile).
//
// It reads no file. It was in pkg/routingpolicy (#2899) and moved
// out before ADR-036 step 3 deleted that package with its PyYAML
// imitation (#2905), so it outlived it.
//
// Why not pkg/confdname: that package is restricted to the
// exporter's walker's name rules, and `_domain_policy.yaml` is a name only
// the route generator gives meaning to. Why not pkg/config: it reads the
// exporter's effective config, which has no notion of a routing level.
package confdlayout

// policyFileNames are the domain policy file names the Python reader takes
// policies from (exact spelling, case-sensitive: _grar_parse._POLICY_FILENAMES).
var policyFileNames = [...]string{"_domain_policy.yaml", "_domain_policy.yml"}

// IsDomainPolicyFile reports whether name is a `_domain_policy.yaml` /
// `.yml` basename.
func IsDomainPolicyFile(name string) bool {
	for _, v := range policyFileNames {
		if v == name {
			return true
		}
	}
	return false
}
