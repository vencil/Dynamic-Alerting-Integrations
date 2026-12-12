"""CRD YAML serialization helper for operator tooling.

Extracted in v2.10.0 (da-tools ROI round 5, Wave 2) from the byte-identical
``write_yaml_crd`` that was duplicated verbatim in ``ops/operator_generate.py``
and ``ops/migrate_to_operator.py``.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import yaml

from _lib_io import write_operator_output


def write_yaml_crd(
    output_path: Path,
    crd: dict,
    gitops: bool = False,
    *,
    flag: Optional[str] = None,
) -> None:
    """Write CRD to YAML file.

    Args:
        output_path: Output file path
        crd: CRD dict to serialize
        gitops: If True, use sorted keys and exclude timestamps
        flag: The CLI flag *output_path* came from (``"--output-dir"``),
              named in the error when the write fails (#1641)

    Raises:
        _lib_io.OutputWriteError: when *output_path* cannot be written. A
            tool calling this on its CLI path catches it once in ``main()``
            and exits ``EXIT_CALLER_ERROR`` (#1641).
    """
    yaml_str = yaml.dump(
        crd,
        default_flow_style=False,
        sort_keys=gitops,
        allow_unicode=True,
    )
    write_operator_output(str(output_path), yaml_str, flag=flag)

