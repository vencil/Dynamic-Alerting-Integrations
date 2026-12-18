#!/usr/bin/env bash
# gen_tenant_api_docs.sh — write tenant-api's OpenAPI document,
# components/tenant-api/docs/swagger.json and swagger.yaml (TRK-221).
#
# The one copy of the steps: `make api-docs` (through dx-run) and CI's api-docs
# drift check both run this script, and the swag version is pinned here only
# (#1158: a swag bump could silently drift the spec, which also feeds the
# schemathesis contract test). `go run …@version` builds swag apart from
# tenant-api's go.mod, which does not carry it.
#
# Edit the @Router / @Success / @Failure annotations in handler/* — never the
# generated files. What swag alone does not write is added after it:
#   - #4802 / #4821: the request — query parameters, body, consumes,
#     X-DA-Base-Hash. The routes declare those (handler.WithQuery,
#     handler.JSONBody / RawBody, WithBaseHash) and the cmd/server test that
#     walks the router writes them (internal/apidoc). Its first run writes an
#     anchor file into each body type's package so swag writes the type's
#     schema; the anchors are removed once swag has run, and on any exit.
#   - #3272: the ErrorResponse Extra fields (internal/errcode extra.go):
#     gen-error-contract adds them.
set -euo pipefail

SWAG_VERSION=v1.16.6
ANCHOR=zz_apidoc_body_anchor.go

cd "$(dirname "${BASH_SOURCE[0]}")/../../components/tenant-api"

remove_anchors() { find internal cmd -name "$ANCHOR" -delete; }
trap remove_anchors EXIT

TENANT_API_WRITE_API_DOCS=anchors go test ./cmd/server -run '^TestAPIDocsRequests$' -count=1
go run "github.com/swaggo/swag/cmd/swag@${SWAG_VERSION}" init \
    -g cmd/server/main.go -o ./docs --outputTypes json,yaml --parseInternal --parseDependency
remove_anchors
go run ./cmd/gen-error-contract
TENANT_API_WRITE_API_DOCS=1 go test ./cmd/server -run '^TestAPIDocsRequests$' -count=1
