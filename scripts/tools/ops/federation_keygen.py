#!/usr/bin/env python3
"""federation_keygen.py — federation JWT 簽章金鑰的生成 / 輪替工具。

ADR-404 §Token。產生 tenant-api 簽 federation token 用的 RS256 keypair,
並輸出兩個下游消費端要的 artifact:

  - 私鑰  → 直接吐成 Kubernetes Secret manifest 到 stdout。私鑰**不落地、
            不進剪貼簿**:`da-tools fed-key | kubectl apply -f -`,記憶體
            →pipe→etcd。
  - 公鑰  → 寫成 JWKS 檔(--jwks-out)。公鑰非機密,可正常處理 —— 把它
            填進 federation-gateway chart 的 jwt.jwks value。

每把公鑰的 `kid` 是它的 RFC 7638 JWK thumbprint(公鑰的確定性指紋)。
tenant-api 簽 token 時對自己載入的金鑰算同一個 thumbprint 當 `kid`
header,故兩邊天然一致 —— gateway 的 jwt_authn 可用 `kid` O(1) 選鑰、
不必遍歷 JWKS 試每一把(輪替期的 RSA-CPU 放大攻擊面因此關閉)。

用法:
  # 首次 bootstrap:產一把新金鑰
  da-tools fed-key | kubectl apply -f -
  #   → Secret manifest 進 stdout;JWKS 寫到 ./federation-jwks.json

  # 輪替:產新金鑰,並把新公鑰併進現有 JWKS(舊+新並存,kid 區分)
  da-tools fed-key --rotate --existing-jwks federation-jwks.json | kubectl apply -f -
  #   → 新私鑰 Secret 進 stdout;合併後的 JWKS 覆寫 --jwks-out
  #   輪替順序見 docs/internal/federation-key-rotation-runbook.md
"""

import base64
import hashlib
import json
import os
import subprocess
import sys

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
import _lib_io  # noqa: E402
from _lib_exitcodes import EXIT_OK, die_caller_error, json_file_text  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_i18n import i18n_text  # noqa: E402
from _lib_io import exit_on_output_write_error, output_write  # noqa: E402  (#1789)
import _lib_input  # noqa: E402  (#3445: --existing-jwks is read by the lib)
from _lib_label import printable_stderr  # noqa: E402  (#4626)

#: --existing-jwks: a JWKS, a JSON object. Read before the keypair is made
#: (#3445: content that was not UTF-8, or a top level that is no object, was
#: an "unexpected internal error").
JWKS_DOCUMENT = _lib_input.Document("json", dict)


def _b64u(raw: bytes) -> str:
    """base64url, no padding (the JOSE encoding for JWK members)."""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _rfc7638_kid(n_b64u: str, e_b64u: str) -> str:
    """RFC 7638 JWK thumbprint of an RSA public key, used as the `kid`.

    SHA-256 of the canonical JWK — the required RSA members {e, kty, n},
    lexicographically ordered, no whitespace — then base64url. tenant-api
    computes the identical value in Go, so the kid matches by construction.
    """
    canonical = json.dumps(
        {"e": e_b64u, "kty": "RSA", "n": n_b64u},
        separators=(",", ":"),
        sort_keys=True,
    )
    return _b64u(hashlib.sha256(canonical.encode("utf-8")).digest())


def _generate_keypair(bits: int):
    """Generate an RSA keypair via openssl. Returns (private_pem, jwk).

    openssl is shelled out to deliberately — it keeps this tool free of a
    third-party crypto dependency. `openssl genpkey` is the modern key
    generator (`genrsa` is deprecated as of OpenSSL 3.0); its RSA default
    public exponent is 65537 (AQAB), so e is fixed for keys we generate.
    `genpkey` emits a PKCS#8 PEM, which tenant-api's loader accepts.
    """
    # timeout: openssl key generation is sub-second even for 4096-bit keys;
    # 60s is a generous ceiling that still guarantees no hang (S#74).
    try:
        priv_pem = subprocess.run(
            ["openssl", "genpkey", "-algorithm", "RSA",
             "-pkeyopt", f"rsa_keygen_bits:{bits}"],
            capture_output=True, check=True, timeout=60,
        ).stdout.decode("ascii")
        modulus = subprocess.run(
            ["openssl", "rsa", "-noout", "-modulus"],
            input=priv_pem.encode("ascii"), capture_output=True, check=True,
            timeout=60,
        ).stdout.decode("ascii").strip()
    except FileNotFoundError:
        die_caller_error("error: `openssl` not found on PATH — required to generate the keypair")
    except subprocess.TimeoutExpired:
        die_caller_error(f"error: openssl timed out generating a {bits}-bit key")
    except subprocess.CalledProcessError as exc:
        die_caller_error(f"error: openssl failed: {printable_stderr(exc.stderr)}")

    # `openssl rsa -modulus` prints `Modulus=<HEX>` (it reads the PKCS#8
    # key on stdin fine; only `genrsa` is deprecated, not `rsa`).
    mod_hex = modulus.split("=", 1)[1]
    n_b64u = _b64u(bytes.fromhex(mod_hex))
    e_b64u = "AQAB"  # 65537 — openssl genpkey's default RSA public exponent
    jwk = {
        "kty": "RSA",
        "alg": "RS256",
        "use": "sig",
        "kid": _rfc7638_kid(n_b64u, e_b64u),
        "n": n_b64u,
        "e": e_b64u,
    }
    return priv_pem, jwk


def _secret_manifest(pem: str, name: str, namespace: str, key: str) -> str:
    """Render a Kubernetes Secret manifest carrying the private key.

    stringData (not data) — kubectl base64-encodes it on apply; the tool
    stays base64-free. The private key reaches etcd straight off the pipe.
    """
    indented = "".join(f"    {line}\n" for line in pem.splitlines())
    return (
        "apiVersion: v1\n"
        "kind: Secret\n"
        "metadata:\n"
        f"  name: {name}\n"
        f"  namespace: {namespace}\n"
        "  labels:\n"
        "    app.kubernetes.io/part-of: dynamic-alerting\n"
        "    app.kubernetes.io/component: federation-signing-key\n"
        "type: Opaque\n"
        "stringData:\n"
        f"  {key}: |\n"
        + indented
    )


def _merge_jwks(doc: dict, new_jwk: dict, *, existing_path: str) -> dict:
    """Append new_jwk to the JWKS *doc* (the parsed --existing-jwks, at
    *existing_path*; dedupe by kid).

    Rotation overlap: both the old and new public keys live in the JWKS so
    tokens signed before the cutover keep verifying until they expire.
    """
    keys = doc.get("keys")
    if not isinstance(keys, list):
        die_caller_error(f"error: {existing_path} is not a JWKS document (missing `keys` array)")
    if any(k.get("kid") == new_jwk["kid"] for k in keys):
        die_caller_error(f"error: a key with kid {new_jwk['kid']} is already in the JWKS "
                         "(the same keypair was generated twice?)")
    return {"keys": keys + [new_jwk]}


@exit_on_output_write_error
def main() -> int:
    try_utf8_stdout()
    parser = ToolArgumentParser(
        prog="da-tools fed-key",
        description=i18n_text(
            "產生或輪替聯邦查詢的簽章金鑰",
            "Create or rotate the signing key for tenant federation"),
    )
    parser.add_argument("--rotate", action="store_true",
                        help=i18n_text("輪替：把新的公鑰加進 --existing-jwks 的內容",
                                       "Rotate: add the new public key to the contents of --existing-jwks"))
    _lib_input.add_input(parser, "--existing-jwks", decode=JWKS_DOCUMENT, metavar="PATH",
                         help=i18n_text("現有的公鑰檔（JWKS），--rotate 時必填",
                                       "The current public key file (JWKS); required with --rotate"))
    parser.add_argument("--jwks-out", metavar="PATH", default="federation-jwks.json",
                        help=i18n_text("公鑰檔要寫到哪裡（預設：federation-jwks.json）",
                                       "Where to write the public key file (default: federation-jwks.json)"))
    parser.add_argument("--namespace", default="tenant-api", metavar="NS",
                        help=i18n_text("Secret 的 namespace，必須是 tenant-api 所在的那個（預設：tenant-api）",
                                       "Namespace of the Secret; must be the one tenant-api runs in (default: tenant-api)"))
    parser.add_argument("--secret-name", default="tenant-federation-signing-key",
                        metavar="NAME",
                        help=i18n_text("Secret 的名稱（預設：tenant-federation-signing-key）",
                                       "Name of the Secret (default: tenant-federation-signing-key)"))
    parser.add_argument("--secret-key", default="federation-signing-key.pem",
                        metavar="KEY",
                        help=i18n_text("Secret 裡的鍵名（預設：federation-signing-key.pem）",
                                       "Key inside the Secret (default: federation-signing-key.pem)"))
    parser.add_argument("--key-bits", type=int, default=2048, metavar="N",
                        help=i18n_text("RSA 金鑰的位元數，至少 2048（預設：2048）",
                                       "RSA key size in bits, at least 2048 (default: 2048)"))
    args = parser.parse_args()

    if args.rotate and args.existing_jwks is None:  # '' is given: refused, named (#3797)
        parser.error("--rotate requires --existing-jwks")
    if args.key_bits < 2048:
        parser.error("--key-bits must be >= 2048 (tenant-api rejects weaker signing keys)")
    # #3445: missing, unreadable, not JSON, not an object — rc 2, named,
    # before a keypair is made.
    existing = _lib_input.document(args, "existing_jwks", lang="en") if args.rotate else None

    # TTY guard: the private-key Secret manifest goes to stdout for a pipe.
    # If stdout is an interactive terminal the operator forgot the `| kubectl`
    # — refuse, rather than printing the private key into their terminal
    # scrollback buffer where it lingers (a real leak the no-disk design is
    # meant to avoid). A pipe or `> file` redirect is not a tty, so the
    # documented invocations are unaffected.
    if sys.stdout.isatty():
        die_caller_error(
            "error: refusing to write the private-key Secret manifest to a terminal.\n"
            "Pipe it straight to kubectl:  da-tools fed-key | kubectl apply -f -\n"
            "(to stage it for a rotation, see the key-rotation runbook — it saves\n"
            " the manifest under a restrictive umask so the key file is not world-readable)."
        )

    priv_pem, jwk = _generate_keypair(args.key_bits)

    if args.rotate:
        jwks = _merge_jwks(existing, jwk, existing_path=args.existing_jwks)
    else:
        jwks = {"keys": [jwk]}

    # The JWKS is world-readable (0o644): producing a usable JWKS includes
    # its mode, unlike a secure writer's 0o600 (#1789). Its text is the one
    # format, the bytes `--json` would print (#4206).
    # #3107 v2: stdout carries the Secret manifest, so `--jwks-out -` (or the
    # file stdout is redirected to) is refused rather than mixed into it.
    _lib_io.claim_stdout("the Secret manifest")
    _lib_io.write_operator_output_or_die(
        args.jwks_out, json_file_text(jwks, flag="--jwks-out"),
        flag="--jwks-out", mode=0o644)

    # stdout: ONLY the Secret manifest, so `| kubectl apply -f -` is clean.
    sys.stdout.write(_secret_manifest(
        priv_pem, args.secret_name, args.namespace, args.secret_key))

    # stderr: operator guidance — never mixed into the piped manifest.
    print(f"\n[fed-key] new signing key, kid={jwk['kid']}", file=sys.stderr)
    print(f"[fed-key] private key  -> stdout as a Secret manifest "
          f"(namespace {args.namespace}) — pipe it to `kubectl apply -f -`",
          file=sys.stderr)
    print(f"[fed-key] public JWKS  -> {args.jwks_out} "
          f"({len(jwks['keys'])} key(s)) — set it as federation-gateway jwt.jwks",
          file=sys.stderr)
    if args.rotate:
        print("[fed-key] ROTATION: apply the JWKS to the gateway and wait for reload "
              "BEFORE applying this Secret to tenant-api — see the key-rotation runbook.",
              file=sys.stderr)
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
