"""CSV and .pssession file export for measurement results.

Provides two exporter classes:

- ``CSVExporter``: writes one CSV file per channel with metadata headers
  and technique-appropriate column ordering.
- ``PsSessionExporter``: writes a single UTF-16 encoded JSON file in
  PalmSens .pssession format for compatibility with CMU.49.011
  analysis pipelines.

Both exporters create timestamped output directories under the project
``exports/`` folder following the ``YYYYMMDD_HHMMSS_technique`` naming
convention.
"""

from __future__ import annotations

import csv
import logging
import math
import os
from datetime import datetime
from typing import Any

from src.data.models import ChannelData, MeasurementResult

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Technique-to-column ordering
# ---------------------------------------------------------------------------

# Preferred column order per technique family.  Variables not listed
# here are appended alphabetically after the preferred columns.
_VOLTAMMETRY_COLS = [
    "set_potential",
    "potential",
    "current",
]
_AMPEROMETRY_COLS = [
    "current",
    "set_potential",
    "potential",
]
_POTENTIOMETRY_COLS = [
    "potential",
    "current",
]
_EIS_COLS = [
    "set_frequency",
    "impedance",
    "zreal",
    "zimag",
    "phase",
]

_TECHNIQUE_COLUMN_MAP: dict[str, list[str]] = {
    "lsv": _VOLTAMMETRY_COLS,
    "dpv": _VOLTAMMETRY_COLS,
    "swv": _VOLTAMMETRY_COLS,
    "npv": _VOLTAMMETRY_COLS,
    "acv": _VOLTAMMETRY_COLS,
    "cv": _VOLTAMMETRY_COLS,
    "fcv": _VOLTAMMETRY_COLS,
    "lsp": _VOLTAMMETRY_COLS,
    "pad": _VOLTAMMETRY_COLS,
    "ca": _AMPEROMETRY_COLS,
    "fca": _AMPEROMETRY_COLS,
    "ca_alt_mux": _AMPEROMETRY_COLS,
    "cp": _POTENTIOMETRY_COLS,
    "cp_alt_mux": _POTENTIOMETRY_COLS,
    "ocp": _POTENTIOMETRY_COLS,
    "ocp_alt_mux": _POTENTIOMETRY_COLS,
    "eis": _EIS_COLS,
    "geis": _EIS_COLS,
}


def _ordered_columns(
    technique: str, available: set[str]
) -> list[str]:
    """Return column names in preferred order for the technique.

    Columns listed in the technique preference that exist in
    *available* appear first (in preference order), followed by any
    remaining columns sorted alphabetically.

    Args:
        technique: Lowercase technique identifier.
        available: Set of variable names present in the data.

    Returns:
        Ordered list of column names.
    """
    preferred = _TECHNIQUE_COLUMN_MAP.get(technique, [])
    ordered: list[str] = [c for c in preferred if c in available]
    remaining = sorted(available - set(ordered))
    return ordered + remaining


# ---------------------------------------------------------------------------
# CSVExporter
# ---------------------------------------------------------------------------


class CSVExporter:
    """Exports measurement results to a single combined CSV file.

    All channels and all runs (for sequences) are written into one
    ``results.csv`` file with ``run_name`` and ``channel`` columns so
    every row is fully self-describing.

    Example usage::

        exporter = CSVExporter()
        paths = exporter.export_csv(result, "exports/20260315_120000_cv")
        paths = exporter.export_combined(results, "exports/20260315_120000_seq")
    """

    def export_csv(
        self,
        result: MeasurementResult,
        output_dir: str,
    ) -> list[str]:
        """Write a single combined CSV for one measurement result.

        Creates *output_dir* if it does not exist.  A single
        ``results.csv`` is written containing all channels, with
        ``run_name`` and ``channel`` columns on every row.

        Args:
            result: The measurement result to export.
            output_dir: Directory to write the CSV file into.

        Returns:
            List containing the absolute path of the written file.
        """
        return self.export_combined([result], output_dir)

    def export_combined(
        self,
        results: list[MeasurementResult],
        output_dir: str,
    ) -> list[str]:
        """Write a single combined CSV for multiple measurement results.

        All results (e.g. sequence steps) are written into one file so
        downstream analysis can compare runs without merging files.

        Args:
            results: List of measurement results to combine.
            output_dir: Directory to write the CSV file into.

        Returns:
            List containing the absolute path of the written file.
        """
        os.makedirs(output_dir, exist_ok=True)
        filepath = os.path.join(output_dir, "results.csv")
        self._write_combined_csv(results, filepath)
        logger.info("Wrote combined CSV: %s", filepath)
        return [os.path.abspath(filepath)]

    # Alias used by main_window._write_csv_files
    def export(
        self,
        result: MeasurementResult,
        output_dir: str,
    ) -> list[str]:
        """Alias for :meth:`export_csv` (GUI compatibility).

        Args:
            result: The measurement result to export.
            output_dir: Directory to write CSV files into.

        Returns:
            List of absolute file paths written.
        """
        return self.export_csv(result, output_dir)

    # -- Internal -----------------------------------------------------------

    @staticmethod
    def _write_combined_csv(
        results: list[MeasurementResult],
        filepath: str,
    ) -> None:
        """Write all results into a single CSV file.

        Columns: ``run_name``, ``channel``, ``timestamp``, then all
        variable columns ordered by technique preference.

        Args:
            results: Results to write (one or more).
            filepath: Destination file path.
        """
        if not results:
            return

        # Collect all variable names across all results and channels
        all_vars: set[str] = set()
        for result in results:
            for dp in result.data_points:
                all_vars.update(dp.variables.keys())

        # Compute derived EIS columns if raw components are present
        is_eis = "zreal" in all_vars and "zimag" in all_vars
        if is_eis:
            all_vars.add("impedance")
            all_vars.add("phase")

        technique = results[0].technique if results else ""
        columns = _ordered_columns(technique, all_vars)

        with open(filepath, "w", newline="", encoding="utf-8") as f:
            # Metadata header from the first result
            first = results[0]
            f.write(f"# Technique: {first.technique}\n")
            if first.start_time is not None:
                f.write(
                    f"# Timestamp: {first.start_time.isoformat()}\n"
                )
            serial = first.device_info.get("serial", "")
            firmware = first.device_info.get("firmware", "")
            if serial:
                f.write(f"# Device Serial: {serial}\n")
            if firmware:
                f.write(f"# Firmware Version: {firmware}\n")
            f.write("#\n")

            writer = csv.writer(f)
            writer.writerow(
                ["run_name", "channel", "timestamp"] + columns
            )

            for result in results:
                run_name = result.run_name
                for dp in result.data_points:
                    vars_with_derived = dict(dp.variables)
                    if is_eis:
                        zr = dp.variables.get("zreal", 0.0)
                        zi = dp.variables.get("zimag", 0.0)
                        vars_with_derived["impedance"] = math.sqrt(
                            zr * zr + zi * zi
                        )
                        vars_with_derived["phase"] = math.degrees(
                            math.atan2(zi, zr)
                        )
                    row: list[Any] = [
                        run_name, dp.channel, dp.timestamp
                    ]
                    for col in columns:
                        row.append(vars_with_derived.get(col, ""))
                    writer.writerow(row)


# ---------------------------------------------------------------------------
# PsSessionExporter (delegated to pssession_exporter module)
# ---------------------------------------------------------------------------

from src.data.pssession_exporter import PsSessionExporter  # noqa: F401, E402


# ---------------------------------------------------------------------------
# Convenience: create timestamped output directory
# ---------------------------------------------------------------------------


def make_export_dir(
    base_dir: str, technique: str
) -> str:
    """Create a timestamped export directory.

    The directory name follows the ``YYYYMMDD_HHMMSS_technique``
    convention.

    Args:
        base_dir: Parent directory (e.g., ``exports/``).
        technique: Technique identifier for the directory name.

    Returns:
        Absolute path to the created directory.
    """
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dirname = f"{timestamp}_{technique}"
    path = os.path.join(base_dir, dirname)
    os.makedirs(path, exist_ok=True)
    return os.path.abspath(path)
