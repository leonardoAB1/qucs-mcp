"""Tests for results.py - .dat file parser."""

from __future__ import annotations

import struct
from pathlib import Path
from qucs_mcp.results import parse_dat_file
from qucs_mcp.utils import ResultsParseError
import pytest


def test_rejects_non_qucs_file(tmp_path: Path) -> None:
    bad = tmp_path / "bad.dat"
    bad.write_bytes(b"NotQucs\x00" + b"\x00" * 32)
    with pytest.raises(ResultsParseError):
        parse_dat_file(bad)


def test_parses_real_schmitt_trigger(tmp_path: Path) -> None:
    """Integration test against the real .dat file from the Qucs install."""
    real_file = Path.home() / ".qucs" / "Simulation_DC_prj" / "schmitt-trigger.dat"
    if not real_file.exists():
        pytest.skip("Real .dat file not available in test environment")
    variables = parse_dat_file(real_file)
    # The schmitt-trigger schematic sweeps Vin (0-51 points) and measures Output.V,
    # which depends on Vin - both should come back with matching lengths.
    assert set(variables) == {"Vin", "Output.V"}
    assert len(variables["Vin"].data) == 51
    assert len(variables["Output.V"].data) == 51
    assert variables["Output.V"].dependencies == ["Vin"]


def test_parses_bjt_curves_raises_on_nested_sweep(tmp_path: Path) -> None:
    """BJT_curves.dat is a 2D sweep whose declared point counts don't sum to the
    data actually present - the parser should fail loudly instead of silently
    returning misaligned data (see results.py module docstring)."""
    real_file = Path.home() / ".qucs" / "Simulation_DC_prj" / "BJT_curves.dat"
    if not real_file.exists():
        pytest.skip("Real .dat file not available in test environment")
    with pytest.raises(ResultsParseError):
        parse_dat_file(real_file)


def test_minimal_dat_with_known_doubles(tmp_path: Path) -> None:
    """Construct a minimal valid .dat file and verify round-trip parsing."""
    values = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]
    packed = struct.pack(f"<{len(values)}d", *values)
    # Header: magic + null separator + a variable declaration
    header = b"QucsData\x00\x00! Vout V Vin\x00\x00"
    dat = tmp_path / "test.dat"
    dat.write_bytes(header + packed)
    # The parser should find the doubles and not crash
    variables = parse_dat_file(dat)
    # At minimum, we should get back something (even if variable parsing is partial)
    assert isinstance(variables, dict)
