"""Incremental CSV writer for auto-saving during measurement.

Writes all channel data into a single ``results.csv`` file incrementally
at each MUX loop boundary, ensuring data is preserved even if the
application crashes or the user aborts mid-experiment.  Every row
includes ``run_name`` and ``channel`` columns so the file is fully
self-describing.  File format is compatible with the combined output of
:class:`CSVExporter`.
"""

from __future__ import annotations

import csv
import io
import logging
import os
import threading
from datetime import datetime
from typing import Any, Optional

from src.data.exporters import _ordered_columns
from src.data.models import DataPoint

logger = logging.getLogger(__name__)


class IncrementalCSVWriter:
    """Writes CSV data incrementally into a single file during measurement.

    Lifecycle::

        writer = IncrementalCSVWriter()
        writer.start(technique, params, device_info, channels, output_dir,
                     run_name="My run")
        # ... at each MUX loop boundary:
        writer.flush_points(new_points)
        # ... on completion or abort:
        paths = writer.finish()

    Thread safety: :meth:`flush_points` is called from the engine
    QThread while :meth:`finish` may be called from the GUI thread
    during abort.  A lock guards both methods.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._handle: Optional[io.TextIOWrapper] = None
        self._writer: Optional[csv.writer] = None
        self._columns: list[str] = []
        self._header_written: bool = False
        self._output_dir: str = ""
        self._filepath: str = ""
        self._technique: str = ""
        self._params: dict[str, Any] = {}
        self._device_info: dict[str, str] = {}
        self._start_time: Optional[datetime] = None
        self._run_name: str = ""
        self._started = False

    def start(
        self,
        technique: str,
        params: dict[str, Any],
        device_info: dict[str, str],
        channels: list[int],
        output_dir: str,
        run_name: str = "",
    ) -> str:
        """Initialise the writer and create output directory.

        Args:
            technique: Lowercase technique identifier.
            params: Technique parameter dict.
            device_info: Device metadata (serial, firmware).
            channels: List of channels that will produce data.
            output_dir: Base directory; a timestamped subdirectory
                is created automatically.
            run_name: Optional label for this run (appears in every row).

        Returns:
            Absolute path to the created output directory.
        """
        self._technique = technique
        self._params = params
        self._device_info = device_info
        self._start_time = datetime.now()
        self._run_name = run_name

        timestamp = self._start_time.strftime("%Y%m%d_%H%M%S")
        dirname = f"{timestamp}_{technique}_autosave"
        self._output_dir = os.path.join(output_dir, dirname)
        os.makedirs(self._output_dir, exist_ok=True)

        self._filepath = os.path.join(self._output_dir, "results.csv")
        self._started = True
        logger.info(
            "Incremental writer started: %s", self._output_dir
        )
        return os.path.abspath(self._output_dir)

    def flush_points(self, points: list[DataPoint]) -> int:
        """Append new data points to the results CSV file.

        Headers are written on first call.  The file is flushed and
        synced to disk for crash safety after each batch.

        Args:
            points: New data points since the last flush.

        Returns:
            Number of points written.
        """
        if not self._started or not points:
            return 0

        with self._lock:
            if not self._header_written:
                self._write_header(points)

            for dp in points:
                row: list[Any] = [
                    self._run_name, dp.channel, dp.timestamp
                ]
                for col in self._columns:
                    row.append(dp.variables.get(col, ""))
                self._writer.writerow(row)  # type: ignore[union-attr]

            assert self._handle is not None
            self._handle.flush()
            os.fsync(self._handle.fileno())

        return len(points)

    def finish(self) -> list[str]:
        """Close the file handle and return the written file path.

        Safe to call multiple times; subsequent calls return an
        empty list.

        Returns:
            List containing the absolute path of the results file,
            or an empty list if nothing was written.
        """
        with self._lock:
            if not self._started:
                return []

            paths: list[str] = []
            if self._handle is not None:
                try:
                    self._handle.flush()
                    os.fsync(self._handle.fileno())
                    paths.append(os.path.abspath(self._handle.name))
                    self._handle.close()
                except OSError:
                    logger.warning("Error closing incremental CSV file")

            self._handle = None
            self._writer = None
            self._columns = []
            self._header_written = False
            self._started = False

            logger.info(
                "Incremental writer finished: %d file(s)", len(paths)
            )
            return paths

    # -- Internal -----------------------------------------------------------

    def _write_header(self, points: list[DataPoint]) -> None:
        """Open the file and write the metadata + column header row.

        Determines column order from the first batch of data points.

        Args:
            points: First batch of data points (used to derive columns).
        """
        all_vars: set[str] = set()
        for dp in points:
            all_vars.update(dp.variables.keys())
        self._columns = _ordered_columns(self._technique, all_vars)

        self._handle = open(  # noqa: SIM115
            self._filepath, "w", newline="", encoding="utf-8"
        )
        self._writer = csv.writer(self._handle)

        # Metadata header (matches CSVExporter format)
        self._handle.write(f"# Technique: {self._technique}\n")
        if self._start_time is not None:
            self._handle.write(
                f"# Timestamp: {self._start_time.isoformat()}\n"
            )
        serial = self._device_info.get("serial", "")
        firmware = self._device_info.get("firmware", "")
        if serial:
            self._handle.write(f"# Device Serial: {serial}\n")
        if firmware:
            self._handle.write(f"# Firmware Version: {firmware}\n")
        if self._params:
            params_str = ", ".join(
                f"{k}={v}" for k, v in self._params.items()
            )
            self._handle.write(f"# Parameters: {params_str}\n")
        self._handle.write("#\n")

        # Column header row
        self._writer.writerow(
            ["run_name", "channel", "timestamp"] + self._columns
        )
        self._header_written = True

    @property
    def output_dir(self) -> str:
        """Return the output directory path."""
        return self._output_dir

    @property
    def is_active(self) -> bool:
        """Return whether the writer is currently active."""
        return self._started
