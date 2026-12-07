"""`_lib_validation.configmap_key_problem`: the one Python transcription of
Kubernetes `IsConfigMapKey` (#1796). `init_project`'s kustomize base and
`shown_file` judge names by it; da-guard's Go side uses apimachinery's own
rule (pkg/confdmount). The predicate is a copy of someone else's
definition, so it is pinned against that definition's edges, not examples.
(#4477: moved here from the retired assembler's tests.)"""
from __future__ import annotations

import pytest

import _lib_validation
from _lib_validation import configmap_key_problem


@pytest.mark.parametrize("name", ["db-a.yaml", "_defaults.yml", "A-1_2.3", "a" * 253])
def test_a_legal_key_has_no_problem(name):
    assert configmap_key_problem(name) is None


@pytest.mark.parametrize("name", ["..", ".", "..hidden.yaml", "a/b.yaml", "db b.yaml", "a" * 254, ""])
def test_an_illegal_key_is_named(name):
    assert configmap_key_problem(name) is not None


def test_the_bound_is_bytes_not_characters():
    """Go's `len()` counts bytes: a name the API server refuses at 257 bytes
    is only 131 characters long. Every ASCII row above agrees on both."""
    multibyte = "å" * 126 + ".yaml"
    assert len(multibyte) == 131 and len(multibyte.encode("utf-8")) == 257
    why = configmap_key_problem(multibyte)
    assert why is not None and "bytes" in why, why


def test_the_end_anchor_is_end_of_text_not_end_of_line():
    """Python's `$` also matches just BEFORE a trailing newline; Go's does
    not. `db-a.yaml\\n` is no key."""
    assert configmap_key_problem("db-a.yaml\n") is not None


def test_a_name_utf8_cannot_encode_is_counted_not_raised():
    """A POSIX name is bytes: a lone surrogate (os.fsdecode of invalid UTF-8)
    must be judged, not end the caller in a UnicodeEncodeError."""
    name = "db-\udcff.yaml"
    assert len(_lib_validation._name_bytes(name)) == len(b"db-\xff.yaml")
    assert configmap_key_problem(name) is not None
