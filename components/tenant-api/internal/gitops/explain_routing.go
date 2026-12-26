package gitops

import (
	"context"
	"fmt"
)

// ExplainedRouting is what a tenant's routing is made of, as the route
// generator reads and merges it (ADR-203 §10). Every credential in it is
// masked by the generator.
type ExplainedRouting struct {
	// Final is the merged routing the tenant's route is rendered from; null
	// when the tenant has none.
	Final map[string]any `json:"final" extensions:"x-nullable"`
	// Inherited is the merge with neither _routing_profile nor _routing:
	// what a tenant that writes nothing gets.
	Inherited map[string]any `json:"inherited"`
	// Profiles are the routing profiles the tenant can reference.
	Profiles []ExplainedProfile `json:"profiles"`
}

// ExplainedProfile is one routing profile a tenant can reference.
type ExplainedProfile struct {
	Name string `json:"name"`
	// Inherited is the merge with this profile and no _routing.
	Inherited map[string]any `json:"inherited"`
}

// RoutingExplainer is the part of the validator that explains a routing
// instead of judging a write: the generator's Gate. A nil answer: the tree at
// base cannot be read, or declares no such tenant.
type RoutingExplainer interface {
	ExplainRouting(ctx context.Context, base, tenant string) (*ExplainedRouting, error)
}

// ExplainRouting asks what tenant's routing is made of at HEAD. One is asked
// at a time, the others wait here: they never stand in the generator's queue
// ahead of a write.
func (w *Writer) ExplainRouting(ctx context.Context, tenant string) (*ExplainedRouting, error) {
	e, ok := w.validator.(RoutingExplainer)
	if !ok {
		return nil, ErrNoValidator
	}
	select {
	case w.explaining <- struct{}{}:
		defer func() { <-w.explaining }()
	case <-ctx.Done():
		// The explainer finds no time left and answers so (429, retry).
	}
	base, err := w.currentHEAD()
	if err != nil {
		return nil, fmt.Errorf("%w: %v", errValidatorBase, err)
	}
	return e.ExplainRouting(ctx, base, tenant)
}
