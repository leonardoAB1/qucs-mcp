"""
Binary .dat file parser for Qucs simulation results.

File format (reverse-engineered from real files):

  Bytes 0-7:   ASCII magic "QucsData"
  Bytes 8-9:   0x00 0x00 (padding)
  Byte  10:    format version (0x01 = v1, 0x02 = v2)
  Byte  11:    flags (0x03)
  Bytes 12-15: int32 little-endian = total descriptor block length (N)
  Bytes 16 .. 16+N-1: descriptor block (variable metadata)
  Bytes 16+N .. end:  IEEE 754 doubles, little-endian, 8 bytes each

Descriptor block layout:

  Version 1 (format byte = 0x01):
    For each variable:
      [int32 type] [int32 n_points] [name\0] [dep_names\0 if type != 5]
    type 5 = independent axis (no dependency string). Any other type (3, 7, ...
    observed so far) carries a dependency string: one or more space-separated
    variable names this variable depends on.

  Version 2 (format byte = 0x02):
    For each variable:
      [byte type] [byte data_type] [2 bytes misc] [int32 n_points] [name\0] [dep_names\0 if type != 5]
    Same type/dependency rule as v1.

Data block: each variable's doubles are stored sequentially in descriptor order,
using that variable's own declared n_points - NOT an even split across variables.
2D/nested sweeps are not currently supported: if the descriptor's declared point
counts don't sum to the number of doubles actually present, parsing fails with
ResultsParseError rather than silently returning misaligned data.
"""

from __future__ import annotations

import logging
import struct
from dataclasses import dataclass, field
from pathlib import Path

from qucs_mcp.utils import ResultsParseError

logger = logging.getLogger(__name__)

_MAGIC = b"QucsData"

# The only type code observed for an independent axis (no dependency string).
# Every other observed type code (3, 7) carries a dependency string.
_TYPE_INDEPENDENT = 5


@dataclass
class DataVariable:
    name: str
    data: list[float] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    is_complex: bool = False


@dataclass
class _Descriptor:
    name: str
    n_points: int
    dependencies: list[str]


def parse_dat_file(path: Path) -> dict[str, DataVariable]:
    """
    Parse a Qucs .dat file and return a mapping of variable name -> DataVariable.

    Raises ResultsParseError if the magic header is missing, the descriptor block
    is malformed, or the descriptor's declared point counts don't match the data
    actually present (the latter currently happens for nested/2D sweeps, which
    aren't supported yet - this fails loudly instead of returning wrong data).
    Returns an empty dict if no variables are found.
    """
    raw = path.read_bytes()

    if not raw.startswith(_MAGIC):
        raise ResultsParseError(
            f"{path.name} does not appear to be a Qucs .dat file "
            f"(expected magic 'QucsData', got {raw[:8]!r})"
        )

    if len(raw) < 16:
        return {}

    # Header fields
    fmt_version = raw[10]
    desc_len = struct.unpack_from("<I", raw, 12)[0]
    data_start = 16 + desc_len

    if data_start > len(raw):
        logger.warning("%s: descriptor block length %d exceeds file size", path.name, desc_len)
        return {}

    desc_block = raw[16:data_start]
    try:
        descriptors = _parse_descriptors(desc_block, fmt_version)
    except (struct.error, ValueError) as exc:
        raise ResultsParseError(f"{path.name}: malformed descriptor block: {exc}") from exc

    if not descriptors:
        logger.warning("%s: no variables found in descriptor block", path.name)
        return {}

    # Read all doubles from the data region
    data_bytes = raw[data_start:]
    n_doubles = len(data_bytes) // 8

    declared_total = sum(d.n_points for d in descriptors)
    if declared_total != n_doubles:
        raise ResultsParseError(
            f"{path.name}: descriptor declares {declared_total} total points across "
            f"{len(descriptors)} variables, but the data block contains {n_doubles} "
            "doubles. This usually means a nested/2D sweep layout, which isn't "
            "supported yet."
        )

    values = list(struct.unpack_from(f"<{n_doubles}d", data_bytes)) if n_doubles else []

    variables: dict[str, DataVariable] = {}
    offset = 0
    for d in descriptors:
        variables[d.name] = DataVariable(
            name=d.name,
            data=values[offset : offset + d.n_points],
            dependencies=d.dependencies,
        )
        offset += d.n_points

    logger.info(
        "Parsed %s (fmt v%d): %d variables, %d total points",
        path.name, fmt_version, len(descriptors), n_doubles,
    )
    return variables


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _parse_descriptors(desc: bytes, fmt_version: int) -> list[_Descriptor]:
    """Parse the descriptor block into one _Descriptor per variable, in order."""
    entries: list[_Descriptor] = []
    i = 0
    length = len(desc)

    while i < length:
        if fmt_version == 1:
            var_type = struct.unpack_from("<i", desc, i)[0]
            n_points = struct.unpack_from("<i", desc, i + 4)[0]
        else:
            var_type = desc[i]
            n_points = struct.unpack_from("<i", desc, i + 4)[0]
        i += 8

        name, i = _read_cstring(desc, i)

        dependencies: list[str] = []
        if var_type != _TYPE_INDEPENDENT:
            dep_str, i = _read_cstring(desc, i)
            dependencies = dep_str.split()

        entries.append(_Descriptor(name=name, n_points=n_points, dependencies=dependencies))

    return entries


def _read_cstring(desc: bytes, start: int) -> tuple[str, int]:
    """Read a null-terminated ASCII string starting at *start*; return (text, index after \\0)."""
    end = desc.index(0, start)
    return desc[start:end].decode("ascii"), end + 1
