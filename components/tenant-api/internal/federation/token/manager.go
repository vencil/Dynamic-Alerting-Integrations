// Package token implements federation-token issuance for ADR-020
// (Tenant Federation — Label-Injection Proxy over Self-Built Endpoint).
//
// A federation token is a short-lived (default 4h) RS256-signed JWT a
// tenant presents to the label-injection proxy (vmauth / prom-label-proxy)
// to pull its own metrics subset back to tenant-side infrastructure.
// tenant-api is the *signer only*: the proxy and API gateway verify the
// signature with the public half of the key and never call back here, so
// verification is fully stateless.
//
// Storage (ADR-020 §Token):
//   - Token Records are operational state — machine-written on every
//     issuance, high churn. The production store is a shared Kubernetes
//     ConfigMap (configmap_store.go) so tenant-api stays stateless and
//     can run multi-replica. The JSON-file store (store.go) is retained
//     only as the unit-test backend.
//   - DELETE is a real revocation: the token id is written to a revoked
//     set that the API gateway consults (sub-issue IV-2b). A revoked
//     token is rejected within the ConfigMap projected-volume sync
//     window (~1-2 min).
package token

import (
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"crypto/x509"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"errors"
	"fmt"
	"math/big"
	"os"
	"regexp"
	"time"

	"github.com/golang-jwt/jwt/v5"
	"github.com/vencil/tenant-api/internal/errkind"
)

// DefaultTTL is the federation-token lifetime when none is configured.
// ADR-020 §Token fixes 4h as the balance point between "short
// enough that the absence of a revocation list is acceptable" and
// "long enough that re-signing is not operationally painful".
const DefaultTTL = 4 * time.Hour

// issuer is the JWT `iss` claim — identifies tenant-api as the signer.
const issuer = "tenant-api"

// Capability selects which federation plane a token grants access to, and
// thereby its audience (the JWT `aud` claim). Binding every token to a
// single audience lets a verifier reject a token replayed against a
// DIFFERENT plane that happens to trust the same signing key — so a
// metrics-proxy token cannot be presented to the logs plane and vice
// versa (cross-plane replay). ADR-020 §Token / ADR-021 §Token.
type Capability string

const (
	// CapMetrics is the original metrics-federation plane (ADR-020). Its
	// audience is unchanged and it carries NO account_id, so existing
	// callers are entirely unaffected (full back-compat).
	CapMetrics Capability = "metrics"
	// CapLogs is the tenant log-federation plane (ADR-021). Its token
	// embeds the tenant's numeric account_id and binds to a distinct
	// audience so it is only ever accepted by the logs plane.
	CapLogs Capability = "logs"
)

// audienceMetrics is the `aud` of a metrics-plane token. UNCHANGED from
// ADR-020 — existing verifiers and callers keep working verbatim.
const audienceMetrics = "tenant-federation"

// audienceLogs is the `aud` of a logs-plane token (ADR-021). A distinct
// audience keeps a logs token from being replayed against the metrics
// proxy (and the reverse).
const audienceLogs = "tenant-federation-logs"

// audienceFor maps a capability to its JWT audience. An unknown/zero
// capability defaults to the metrics plane so a zero-value request stays
// back-compatible.
func audienceFor(c Capability) string {
	if c == CapLogs {
		return audienceLogs
	}
	return audienceMetrics
}

// clockSkewLeeway backdates the JWT `iat` claim. A signer clock a few
// seconds ahead of the verifier would otherwise place `iat` in the
// verifier's future and get a just-issued token rejected. The gateway verifier sets a matching leeway.
const clockSkewLeeway = time.Minute

// tokenIDPrefix namespaces the public token handle. The audit log
// (sub-issue IV-2f) records a token_id_prefix, so a recognisable
// prefix keeps those lines greppable.
const tokenIDPrefix = "ftk_"

// tokenIDPattern is the wire contract for a token id as it appears on a
// line of the derived revoked.txt (#1235 / TRK-349).
//
// revoked.txt is read by two independently-implemented consumers — the
// gateway Lua filter and the ADR-028 reconciler — which previously used
// different line/whitespace semantics and could therefore derive different
// token sets from the same file. All three sides now hold the same
// pattern; this constant is the writer's copy, and it is what keeps a
// non-conforming id from being written in the first place.
//
// Length is deliberately NOT pinned even though newTokenID emits exactly
// 16 hex characters: pinning it would reject every short fixture id in the
// test suite and buys no security, because the property that matters is
// "the byte set is unambiguous to both readers", not "the id is 16 long".
//
// Peers that must stay equivalent:
//   - helm/federation-gateway/values.yaml   `revokedSet.tokenIdPattern`
//   - scripts/tools/ops/_federation_revocation_reconciler.py
//     `TOKEN_ID_PATTERN`
//
// Four guards, none of which substitutes for another:
//   - tests/ops/test_revoked_set_contract.py asserts the three LITERALS
//     agree — that catches a hand-copied pattern drifting, nothing else.
//   - federation-e2e S11 (positive equivalence) catches PATTERN-DIALECT
//     drift: one literal meaning different things to three engines.
//   - federation-e2e S10 (negative) catches READER-SEMANTICS drift — two
//     readers disagreeing about what a line IS. ⚠️ S11 has NO resistance
//     to that class: both the old and the current reader pass S11.
//   - the conformance matrix in tests/ops/test_revoked_set_contract.py
//     covers the byte space, mechanically enumerated.
const tokenIDPattern = "^" + tokenIDPrefix + "[0-9a-f]+$"

var tokenIDRe = regexp.MustCompile(tokenIDPattern)

// ErrInvalidTokenID reports a token id that violates tokenIDPattern.
var ErrInvalidTokenID = errors.New("federation: token_id violates the revoked-set line contract")

// validTokenID reports whether id may be written into the revoked set.
//
// Dialect note: in Go's regexp `$` means end-of-TEXT (\z semantics) unless
// the `m` flag is set, matching Lua's `$` — so the anchored pattern really
// does mean "the whole string". Python's bare `$` does not, which is why
// the reconciler uses fullmatch rather than match.
func validTokenID(id string) bool {
	return tokenIDRe.MatchString(id)
}

// minRSAKeyBits is the smallest RSA modulus accepted for the signing
// key. Below 2048 bits a forged signature becomes computationally
// feasible, so a weak key is a silent vulnerability — it is rejected
// at load time rather than allowed to sign tokens.
const minRSAKeyBits = 2048

// maxTokensPerTenant caps the live federation tokens one tenant may
// hold. A tenant with this many live 4h tokens is almost certainly
// misbehaving (an issuance loop, or never letting old tokens expire).
// The cap is enforced inside the store's write transaction (see the
// RecordStore.put implementations), so it holds even under concurrent
// issuance across replicas — not as a best-effort check in the caller.
const maxTokensPerTenant = 16

// ErrTokenLimitReached is returned by Issue when the tenant already
// holds maxTokensPerTenant live tokens.
var ErrTokenLimitReached = errors.New("federation: tenant federation-token limit reached")

// ErrMintRateLimited is what Issue's *MintRateLimitedError is (errors.Is):
// a tenant mints tokens faster than the per-tenant rate limit allows.
var ErrMintRateLimited = errors.New("federation: token mint rate limit exceeded")

// MintRateLimitedError is Issue's refusal of a mint past the per-tenant rate
// limit. Wait is how long until the limiter admits the tenant's next mint
// (the oldest mint in the window ages out); the handler sends it as
// Retry-After (#3226). Its text is ErrMintRateLimited's.
type MintRateLimitedError struct {
	Wait time.Duration
}

func (e *MintRateLimitedError) Error() string { return ErrMintRateLimited.Error() }

// Is makes a MintRateLimitedError ErrMintRateLimited.
func (e *MintRateLimitedError) Is(target error) bool { return target == ErrMintRateLimited }

// ErrorKind is errkind.FederationMintRateLimited.
func (e *MintRateLimitedError) ErrorKind() errkind.Kind { return errkind.FederationMintRateLimited }

// RetryAfter is Wait: when the next mint is admitted.
func (e *MintRateLimitedError) RetryAfter() time.Duration { return e.Wait }

// Claims is the JWT payload of a federation token.
//
// TenantID and TokenID are the cross-component contract fixed by
// ADR-020 §Token: the proxy reads TenantID to inject
// {tenant_id="<X>"} into every selector, and the API gateway reads
// TokenID as the per-token rate-limit key.
//
// AccountID is the ADR-021 addition: the tenant's numeric log-partition
// id, embedded ONLY in a logs-plane token (Capability == CapLogs). It is
// `omitempty` so a metrics-plane token serialises byte-identically to the
// pre-ADR-021 shape — a metrics verifier never sees the field. The logs
// gateway reads it as the VictoriaLogs AccountID header.
type Claims struct {
	TenantID  string `json:"tenant_id"`
	TokenID   string `json:"token_id"`
	AccountID uint32 `json:"account_id,omitempty"`
	jwt.RegisteredClaims
}

// Record is the bookkeeping metadata for one issued token. The signed
// JWT itself is never stored — only what GET needs to list issued
// tokens and DELETE needs to identify one. TokenID is the public handle.
//
// Capability and AccountID (ADR-021) are both `omitempty`: a metrics-plane
// record serialises exactly as before, so records written by an older
// binary round-trip unchanged. Capability defaults to metrics on read when
// absent; AccountID is meaningful only on a logs-plane record.
type Record struct {
	TokenID     string     `json:"token_id"`
	TenantID    string     `json:"tenant_id"`
	IssuedBy    string     `json:"issued_by"`
	Description string     `json:"description,omitempty"`
	Capability  Capability `json:"capability,omitempty"`
	AccountID   uint32     `json:"account_id,omitempty"`
	IssuedAt    time.Time  `json:"issued_at"`
	ExpiresAt   time.Time  `json:"expires_at"`
}

// expired reports whether the record is past its expiry as of now.
func (r Record) expired(now time.Time) bool { return now.After(r.ExpiresAt) }

// RecordStore is the persistence backend for token Records. Two
// implementations exist: the production ConfigMap-backed store
// (configmap_store.go) and the JSON-file store (store.go, unit tests
// only). Every method may touch a network-backed store, so all may
// fail. The interface methods are unexported — it is implemented only
// within this package.
// ⛔ PRECONDITION ON revoke (#1235 / TRK-349), declared HERE on purpose.
// `revoke` accepts only a tokenID satisfying validTokenID; anything else
// MUST be refused with ErrInvalidTokenID and MUST NOT reach the store.
// Until this was written down, the production implementation enforced a
// precondition the interface never stated — which makes an implementation
// that does not enforce it look compliant, and is how two implementations
// of one interface drift apart. Both implementations are covered by the
// same table-driven conformance test (revoked_contract_test.go); a third
// must be added to it, not merely written.
//
// Expired-record reporting (the token history, #4828) is NOT part of this
// interface: only the ConfigMap store implements it (expiredObservable), and
// Manager.SetExpiredObserver reports whether the store took the observer. The
// JSON-file store does not support it — it is the unit-test backend, and its
// prune is not a committed write anyone else could observe.
type RecordStore interface {
	put(r Record) error
	get(tokenID string) (Record, bool, error)
	list(tenantID string, now time.Time) ([]Record, error)
	listAll(now time.Time) ([]Record, error)
	revoke(tokenID string, expiresAt time.Time) (bool, error)
}

// Manager signs federation tokens and tracks issued-token Records.
// It is safe for concurrent use: the signing key is immutable after
// construction and the store guards its own state.
type Manager struct {
	key   *rsa.PrivateKey
	kid   string // RFC 7638 thumbprint of the public key; the JWT `kid`.
	ttl   time.Duration
	store RecordStore
	mints *mintLimiter
}

// NewManager loads the RS256 signing key from keyPath (a PEM file,
// PKCS#1 or PKCS#8) and builds a Manager around the given RecordStore.
// A non-positive ttl falls back to DefaultTTL. The caller constructs
// the store — NewConfigMapStore in production.
//
// When keyPath is empty NewManager returns (nil, nil): the federation
// feature is then disabled and the caller leaves the /federation
// routes unregistered — the same optional-dependency pattern main.go
// uses for the PR tracker.
func NewManager(keyPath string, store RecordStore, ttl time.Duration) (*Manager, error) {
	if keyPath == "" {
		return nil, nil
	}
	key, err := loadPrivateKey(keyPath)
	if err != nil {
		return nil, fmt.Errorf("federation: load signing key: %w", err)
	}
	if ttl <= 0 {
		ttl = DefaultTTL
	}
	return &Manager{key: key, kid: keyID(&key.PublicKey), ttl: ttl, store: store, mints: newMintLimiter()}, nil
}

// NewManagerForTest builds a Manager around an in-memory signing key,
// skipping PEM file loading. The Record store is created at storePath;
// a non-positive ttl falls back to DefaultTTL. Intended for unit tests
// of this package and of the HTTP handlers that depend on it.
func NewManagerForTest(key *rsa.PrivateKey, storePath string, ttl time.Duration) (*Manager, error) {
	if ttl <= 0 {
		ttl = DefaultTTL
	}
	st, err := newStore(storePath)
	if err != nil {
		return nil, err
	}
	return &Manager{key: key, kid: keyID(&key.PublicKey), ttl: ttl, store: st, mints: newMintLimiter()}, nil
}

// TTL returns the configured token lifetime.
func (m *Manager) TTL() time.Duration { return m.ttl }

// Issue mints a signed metrics-plane federation JWT for tenantID and
// persists its Record (ADR-020). issuedBy is the operator email (audit
// trail); description is an optional free-text label. The returned token
// string is the compact-serialised JWT — tenant-api does not store it and
// cannot re-display it, so the caller must surface it to the operator
// once.
//
// This is the unchanged ADR-020 entry point: metrics audience, no
// account_id. Logs-plane issuance goes through IssueLogs.
func (m *Manager) Issue(tenantID, issuedBy, description string) (string, Record, error) {
	return m.issue(tenantID, issuedBy, description, CapMetrics, 0)
}

// IssueLogs mints a signed LOGS-plane federation JWT for tenantID (ADR-021)
// with the tenant's numeric accountID embedded as the `account_id` claim
// and the logs audience. The caller (the handler) resolves accountID via
// the account.Allocator BEFORE calling this — keeping AccountID allocation
// (a Git-committed side effect) out of the signing path, which stays pure.
func (m *Manager) IssueLogs(tenantID, issuedBy, description string, accountID uint32) (string, Record, error) {
	return m.issue(tenantID, issuedBy, description, CapLogs, accountID)
}

// issue is the shared minting path. capability selects the audience;
// accountID is embedded only for the logs plane (it is zero, and thus
// omitted, for metrics).
func (m *Manager) issue(tenantID, issuedBy, description string, capability Capability, accountID uint32) (string, Record, error) {
	// Fail LOUD: a logs token with account_id 0 would be omitempty'd out of
	// the JWT, and the gateway maps an absent account_id to the platform
	// default partition (AccountID 0) — silently merging this tenant's logs
	// into the unattributed default stream. No live caller reaches here with
	// 0 (the handler always allocates >= FirstTenantAccountID first), but
	// IssueLogs is exported, so guard the invariant rather than emit a token
	// that reads the wrong partition.
	if capability == CapLogs && accountID == 0 {
		return "", Record{}, fmt.Errorf("federation: logs token requires a non-zero account_id")
	}
	now := time.Now()
	if ok, wait := m.mints.admit(tenantID, now); !ok {
		return "", Record{}, &MintRateLimitedError{Wait: wait}
	}
	tokenID, err := newTokenID()
	if err != nil {
		return "", Record{}, err
	}
	claims := Claims{
		TenantID: tenantID,
		TokenID:  tokenID,
		RegisteredClaims: jwt.RegisteredClaims{
			Issuer:    issuer,
			Subject:   tenantID,
			Audience:  jwt.ClaimStrings{audienceFor(capability)},
			IssuedAt:  jwt.NewNumericDate(now.Add(-clockSkewLeeway)),
			ExpiresAt: jwt.NewNumericDate(now.Add(m.ttl)),
		},
	}
	// account_id is logs-plane only — omitempty keeps a metrics token's
	// serialised payload byte-identical to the pre-ADR-021 shape.
	if capability == CapLogs {
		claims.AccountID = accountID
	}
	tok := jwt.NewWithClaims(jwt.SigningMethodRS256, claims)
	// Stamp the key id so the gateway verifier selects the right JWKS key
	// by `kid` rather than trying every key (ADR-020 §Token).
	tok.Header["kid"] = m.kid
	signed, err := tok.SignedString(m.key)
	if err != nil {
		return "", Record{}, fmt.Errorf("federation: sign token: %w", err)
	}
	rec := Record{
		TokenID:     tokenID,
		TenantID:    tenantID,
		IssuedBy:    issuedBy,
		Description: description,
		Capability:  capability,
		IssuedAt:    now,
		ExpiresAt:   now.Add(m.ttl),
	}
	if capability == CapLogs {
		rec.AccountID = accountID
	}
	// store.put enforces maxTokensPerTenant inside its write transaction
	// — the authoritative, race-free check. A list()-then-put() here
	// would be a multi-replica TOCTOU: concurrent issuance could each
	// observe < cap and each append.
	if err := m.store.put(rec); err != nil {
		if errors.Is(err, ErrTokenLimitReached) {
			return "", Record{}, ErrTokenLimitReached
		}
		return "", Record{}, fmt.Errorf("federation: persist token record: %w", err)
	}
	return signed, rec, nil
}

// List returns the non-expired Records for tenantID, oldest first.
func (m *Manager) List(tenantID string) ([]Record, error) {
	return m.store.list(tenantID, time.Now())
}

// ListAllRecords returns every non-expired token Record across all
// tenants. Used by the OrphanDetector (#521) to spot tokens whose
// tenant has left conf.d; GET /federation/tokens uses per-tenant List.
func (m *Manager) ListAllRecords() ([]Record, error) {
	return m.store.listAll(time.Now())
}

// Get returns the Record for tokenID, or false if no such record
// exists. An expired-but-not-yet-pruned record is still returned —
// callers that care about liveness check ExpiresAt themselves.
func (m *Manager) Get(tokenID string) (Record, bool, error) {
	return m.store.get(tokenID)
}

// Delete revokes a token: it removes the bookkeeping Record and adds
// the token id to the revoked set (ADR-020 §Token). expiresAt is
// the token's JWT expiry — the revoked entry self-prunes once past it.
// Reports whether a record was present.
func (m *Manager) Delete(tokenID string, expiresAt time.Time) (bool, error) {
	return m.store.revoke(tokenID, expiresAt)
}

// expiredObservable is a RecordStore that can report the records its
// committed writes pruned as expired (configMapStore).
type expiredObservable interface {
	SetExpiredObserver(fn func([]Record))
}

// SetExpiredObserver makes the store report, after each committed write, the
// records that write pruned because they expired unrevoked. fn runs after the
// write (and after a revocation's event); a panic in it is recovered by the
// store. Reports whether the store supports it (the JSON-file store does not).
// Call it before the server serves.
func (m *Manager) SetExpiredObserver(fn func([]Record)) bool {
	o, ok := m.store.(expiredObservable)
	if !ok {
		return false
	}
	o.SetExpiredObserver(fn)
	return true
}

// newTokenID returns a fresh public token handle: tokenIDPrefix plus
// 16 hex characters (8 random bytes).
func newTokenID() (string, error) {
	b := make([]byte, 8)
	if _, err := rand.Read(b); err != nil {
		return "", fmt.Errorf("federation: generate token id: %w", err)
	}
	return tokenIDPrefix + hex.EncodeToString(b), nil
}

// loadPrivateKey reads an RSA private key from a PEM file, accepting
// both PKCS#8 (BEGIN PRIVATE KEY) and PKCS#1 (BEGIN RSA PRIVATE KEY)
// encodings. A key smaller than minRSAKeyBits is rejected.
func loadPrivateKey(path string) (*rsa.PrivateKey, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	block, _ := pem.Decode(data)
	if block == nil {
		return nil, errors.New("no PEM block found in key file")
	}
	key, err := parseRSAPrivateKey(block.Bytes)
	if err != nil {
		return nil, err
	}
	if bits := key.N.BitLen(); bits < minRSAKeyBits {
		return nil, fmt.Errorf("RSA signing key is %d-bit, want at least %d-bit", bits, minRSAKeyBits)
	}
	return key, nil
}

// parseRSAPrivateKey decodes DER bytes as an RSA private key, trying
// PKCS#8 first then PKCS#1.
func parseRSAPrivateKey(der []byte) (*rsa.PrivateKey, error) {
	if k, err := x509.ParsePKCS8PrivateKey(der); err == nil {
		rk, ok := k.(*rsa.PrivateKey)
		if !ok {
			return nil, fmt.Errorf("key is %T, want an RSA private key", k)
		}
		return rk, nil
	}
	rk, err := x509.ParsePKCS1PrivateKey(der)
	if err != nil {
		return nil, fmt.Errorf("parse RSA private key: %w", err)
	}
	return rk, nil
}

// keyID returns the RFC 7638 JWK thumbprint of an RSA public key: the
// SHA-256 of the canonical JWK — the required members {e, kty, n} in
// lexicographic order, no whitespace — base64url-encoded. It is stamped
// on every issued token as the `kid` header so the gateway verifier
// selects the matching JWKS key by id. Without it a JWKS holding more
// than one key (as during a rotation) forces the verifier to try each
// key, multiplying the RSA cost of a bad-signature flood. The
// `da-tools fed-key` tool computes the identical thumbprint for the
// JWKS, so signer and verifier agree on the kid by construction.
func keyID(pub *rsa.PublicKey) string {
	// RFC 7638's canonical JWK is the required RSA members {e, kty, n}
	// only, lexicographically ordered, no whitespace. A struct (rather
	// than a map) pins that member set explicitly and lays the fields out
	// in the required order, so the JSON shape is visible at a glance
	// instead of resting on json.Marshal's map-key sorting. Adding a
	// member would change the thumbprint — TestKeyID_RFC7638Vector is the
	// regression guard that pins the output to the spec's example.
	canonical, _ := json.Marshal(struct {
		E   string `json:"e"`
		Kty string `json:"kty"`
		N   string `json:"n"`
	}{
		E:   base64.RawURLEncoding.EncodeToString(big.NewInt(int64(pub.E)).Bytes()),
		Kty: "RSA",
		N:   base64.RawURLEncoding.EncodeToString(pub.N.Bytes()),
	})
	sum := sha256.Sum256(canonical)
	return base64.RawURLEncoding.EncodeToString(sum[:])
}

// LiveLogsAccounts returns the tenant and account_id of every non-expired
// logs-plane record in s (#2884): the ids handed out that a token still
// vouches for. A record is kept only until its token expires, so an id
// whose tokens have all expired is not among them.
func LiveLogsAccounts(s RecordStore, now time.Time) ([]Record, error) {
	recs, err := s.listAll(now)
	if err != nil {
		return nil, err
	}
	var out []Record
	for _, r := range recs {
		if r.Capability == CapLogs && r.AccountID != 0 && !r.expired(now) {
			out = append(out, r)
		}
	}
	return out, nil
}

// LiveLogsAccounts is the package-level LiveLogsAccounts over m's store.
func (m *Manager) LiveLogsAccounts() ([]Record, error) {
	return LiveLogsAccounts(m.store, time.Now())
}
