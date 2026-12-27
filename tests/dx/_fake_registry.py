"""A scripted registry for the tests of release_publish.py and
scan_image_platforms.py: _lib_registry's transport seam, so no network. The
shapes are the ones measured against ghcr.io on 2026-11-13 (an image index
with `unknown/unknown` attestation entries)."""
from __future__ import annotations

import email.message
import hashlib
import json

SHA = "a" * 40
OCI_INDEX = "application/vnd.oci.image.index.v1+json"
OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
HOST = "ghcr.io"
CHALLENGE = f'Bearer realm="https://{HOST}/token",service="{HOST}",scope="repository:o/x:pull"'


def _headers(**fields) -> email.message.Message:
    msg = email.message.Message()
    for name, value in fields.items():
        msg[name.replace("_", "-")] = value
    return msg


def _digest(body: bytes) -> str:
    return "sha256:" + hashlib.sha256(body).hexdigest()


def _errors(*codes: str) -> bytes:
    return json.dumps({"errors": [{"code": c} for c in codes]}).encode()


class Registry:
    """A transport serving one repository from dicts; records every request."""

    def __init__(self, repo: str = "o/x"):
        self.repo = repo
        self.manifests: dict[str, tuple[str, bytes]] = {}
        self.blobs: dict[str, bytes] = {}
        self.asked: list[tuple[str, str, dict]] = []
        self.override: dict[str, tuple] = {}     # url suffix → (status, headers, body)

    def put_blob(self, body: bytes) -> dict:
        d = _digest(body)
        self.blobs[d] = body
        return {"digest": d, "size": len(body)}

    def put_manifest(self, doc: dict, media_type: str, tag: str | None = None) -> str:
        body = json.dumps(doc).encode()
        d = _digest(body)
        self.manifests[d] = (media_type, body)
        if tag:
            self.manifests[tag] = (media_type, body)
        return d

    def __call__(self, method, url, headers, timeout):
        self.asked.append((method, url, dict(headers)))
        for suffix, reply in self.override.items():
            if url.endswith(suffix):
                if isinstance(reply, BaseException):
                    raise reply
                return reply
        prefix = f"https://{HOST}/v2/{self.repo}/"
        assert url.startswith(prefix), url
        kind, _, ref = url[len(prefix):].partition("/")
        if kind == "manifests":
            if ref not in self.manifests:
                return 404, _headers(), _errors("MANIFEST_UNKNOWN")
            media_type, body = self.manifests[ref]
            return 200, _headers(Content_Type=media_type, Docker_Content_Digest=_digest(body)), body
        if kind == "blobs":
            if ref not in self.blobs:
                return 404, _headers(), _errors("BLOB_UNKNOWN")
            return 200, _headers(Content_Type="application/octet-stream"), self.blobs[ref]
        raise AssertionError(url)


def _image(reg: Registry, revision: str | None, labels_extra: dict | None = None) -> dict:
    labels = dict(labels_extra or {})
    if revision is not None:
        labels["org.opencontainers.image.revision"] = revision
    config = reg.put_blob(json.dumps({"architecture": "amd64", "os": "linux",
                                      "config": {"Labels": labels or None}}).encode())
    doc = {"schemaVersion": 2, "mediaType": OCI_MANIFEST,
           "config": {"mediaType": "application/vnd.oci.image.config.v1+json", **config},
           "layers": []}
    return {"mediaType": OCI_MANIFEST, "digest": reg.put_manifest(doc, OCI_MANIFEST), "size": 1}


def _index(reg: Registry, entries: list[tuple[dict, dict]], tag: str = "v1.0.0") -> str:
    manifests = [{**desc, "platform": platform} for desc, platform in entries]
    return reg.put_manifest({"schemaVersion": 2, "mediaType": OCI_INDEX, "manifests": manifests},
                            OCI_INDEX, tag)


AMD = {"os": "linux", "architecture": "amd64"}
ARM = {"os": "linux", "architecture": "arm64"}
ATTEST = {"os": "unknown", "architecture": "unknown"}
