"""Background measurement thread for the EmStat Pico MUX16.

Orchestrates electrochemical measurements in a QThread, keeping all
serial I/O off the GUI thread.  The engine builds a MethodSCRIPT from
the requested technique, parameters, and MUX channels, sends it to the
device, then reads the streaming response line-by-line, decoding data
packets in real time.  Decoded data points are emitted as Qt signals
for live plotting, and buffered into a MeasurementResult for post-run
export.

Supports two execution modes:

* **Single measurement** -- ``start_measurement(connection, config)``
  runs one technique and emits ``measurement_finished``.
* **Sequence** -- ``start_sequence(connection, sequence)`` runs an
  ordered list of measurement steps and wait delays, emitting
  ``sequence_step_started`` per step and ``sequence_finished`` when
  the whole sequence completes.

Abort, halt, and resume commands are forwarded to the device via the
thread-safe PicoConnection write methods and can be called from any
thread (typically the GUI thread).

Typical usage from the GUI layer::

    engine = MeasurementEngine()
    engine.data_point_ready.connect(plot_widget.on_data_point)
    engine.measurement_finished.connect(on_done)
    engine.start_measurement(connection, config)
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Optional

from PyQt6.QtCore import QThread, pyqtSignal

from src.comms.protocol import LoopMarker, PacketParser, ParsedPacket
from src.comms.serial_connection import (
    MEASUREMENT_TIMEOUT,
    PicoConnection,
    PicoConnectionError,
)
from src.data.incremental_writer import IncrementalCSVWriter
from src.data.models import DataPoint, MeasurementResult, TechniqueConfig
from src.data.sequence import MeasurementSequence
from src.techniques.scripts import generate

logger = logging.getLogger(__name__)

# Response line prefixes that signal the end of a measurement
_END_MARKERS = frozenset({"*", "+"})

# Device error line prefix (MethodSCRIPT errors start with '!')
_ERROR_PREFIX = "!"

# Empty-line sentinel returned when the device has nothing more to send
_EMPTY_LINE = ""


class MeasurementEngine(QThread):
    """Background QThread that executes electrochemical measurements.

    Accepts a ``PicoConnection`` and either a ``TechniqueConfig``
    (single measurement) or a ``MeasurementSequence`` (ordered list of
    steps), then runs the full lifecycle: script generation, transmission,
    real-time response parsing, and result buffering.  Data flows to the
    GUI exclusively through Qt signals.

    Signals:
        data_point_ready(DataPoint): Emitted for every decoded data
            packet.
        measurement_started(str): Emitted once the script is sent to the
            device for each measurement (single or per sequence step).
        measurement_finished(MeasurementResult): Emitted on normal
            completion of each single measurement or sequence step.
        measurement_error(str): Emitted when a fatal error occurs
            (serial disconnect, device error code, script error, abort).
        channel_changed(int): Emitted when the MUX switches to a new
            channel (1-indexed).
        auto_save_completed(str): Emitted when auto-save writes files.
        sequence_step_started(int, int): Emitted at the start of each
            sequence step. Payload: (step_idx, total_steps).
        sequence_finished(list): Emitted when a full sequence completes.
            Payload: list of MeasurementResult objects, one per
            measurement step that ran.

    Attributes:
        result: The most recent ``MeasurementResult`` built during a run.
    """

    # ---- Qt signals -------------------------------------------------------
    data_point_ready = pyqtSignal(object)       # DataPoint
    measurement_started = pyqtSignal(str)       # technique name
    measurement_finished = pyqtSignal(object)   # MeasurementResult
    measurement_error = pyqtSignal(str)         # error message
    channel_changed = pyqtSignal(int)           # 1-indexed channel
    auto_save_completed = pyqtSignal(str)       # output dir path
    sequence_step_started = pyqtSignal(int, int)  # (step_idx, total)
    sequence_finished = pyqtSignal(object)      # list[MeasurementResult]

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._connection: Optional[PicoConnection] = None
        self._config: Optional[TechniqueConfig] = None
        self._sequence: Optional[MeasurementSequence] = None
        self._abort_requested: bool = False
        self._halted: bool = False
        self.result: Optional[MeasurementResult] = None
        self._writer: Optional[IncrementalCSVWriter] = None
        self._last_flush_index: int = 0

    # ---- Public API (called from GUI thread) ------------------------------

    def start_measurement(
        self,
        connection: PicoConnection,
        config: TechniqueConfig,
    ) -> None:
        """Configure and launch a single measurement.

        Args:
            connection: An already-connected ``PicoConnection``.
            config: Technique configuration (technique name, parameters,
                and channel list).

        Raises:
            RuntimeError: If the engine is already running.
        """
        if self.isRunning():
            raise RuntimeError(
                "MeasurementEngine is already running. "
                "Abort or wait for completion before starting again."
            )
        self._connection = connection
        self._config = config
        self._sequence = None
        self._abort_requested = False
        self._halted = False
        self.result = None
        self.start()

    def start_sequence(
        self,
        connection: PicoConnection,
        sequence: MeasurementSequence,
    ) -> None:
        """Configure and launch a measurement sequence.

        Args:
            connection: An already-connected ``PicoConnection``.
            sequence: Ordered list of steps to execute.

        Raises:
            RuntimeError: If the engine is already running.
        """
        if self.isRunning():
            raise RuntimeError(
                "MeasurementEngine is already running. "
                "Abort or wait for completion before starting again."
            )
        self._connection = connection
        self._sequence = sequence
        self._config = None
        self._abort_requested = False
        self._halted = False
        self.result = None
        self.start()

    def abort(self) -> None:
        """Request measurement abort.

        Sends the 'Z' command to the device via the thread-safe
        ``PicoConnection.abort()`` method.

        Safe to call from any thread.
        """
        self._abort_requested = True
        if self._connection is not None and self._connection.is_connected:
            try:
                self._connection.abort()
                logger.info("Abort requested by user.")
            except PicoConnectionError as exc:
                logger.warning("Error sending abort: %s", exc)

    def halt(self) -> None:
        """Pause the running measurement.

        Sends the 'h' command.

        Safe to call from any thread.
        """
        self._halted = True
        if self._connection is not None and self._connection.is_connected:
            try:
                self._connection.halt()
                logger.info("Halt requested by user.")
            except PicoConnectionError as exc:
                logger.warning("Error sending halt: %s", exc)

    def resume(self) -> None:
        """Resume a halted measurement.

        Sends the 'H' command.

        Safe to call from any thread.
        """
        self._halted = False
        if self._connection is not None and self._connection.is_connected:
            try:
                self._connection.resume()
                logger.info("Resume requested by user.")
            except PicoConnectionError as exc:
                logger.warning("Error sending resume: %s", exc)

    # ---- QThread entry point (runs in background thread) ------------------

    def run(self) -> None:
        """Dispatch to single measurement or sequence execution.

        Invoked by ``QThread.start()`` — do not call directly.
        """
        try:
            if self._sequence is not None:
                self._run_sequence_mode()
            else:
                self._run_measurement_mode()
        except PicoConnectionError as exc:
            msg = f"Serial communication error: {exc}"
            logger.error(msg)
            self.measurement_error.emit(msg)
        except Exception as exc:
            msg = f"Unexpected error: {exc}"
            logger.error(msg, exc_info=True)
            self.measurement_error.emit(msg)

    # ---- Single measurement mode -----------------------------------------

    def _run_measurement_mode(self) -> None:
        """Validate inputs and execute a single TechniqueConfig."""
        connection = self._connection
        config = self._config

        if connection is None or not connection.is_connected:
            self.measurement_error.emit(
                "No active connection. Connect to the device first."
            )
            return

        if config is None:
            self.measurement_error.emit(
                "No technique configuration provided."
            )
            return

        if not config.channels:
            self.measurement_error.emit(
                "No channels selected. Select at least one channel."
            )
            return

        for ch in config.channels:
            if not isinstance(ch, int) or ch < 1 or ch > 16:
                self.measurement_error.emit(
                    f"Invalid channel number: {ch}. "
                    "Channels must be integers between 1 and 16."
                )
                return

        result = self._execute_one_config(config)
        if result is None and self._abort_requested:
            self.measurement_error.emit("Measurement aborted by user.")

    # ---- Sequence mode ---------------------------------------------------

    def _run_sequence_mode(self) -> None:
        """Execute every step in the sequence in order."""
        connection = self._connection
        sequence = self._sequence

        if connection is None or not connection.is_connected:
            self.measurement_error.emit(
                "No active connection. Connect to the device first."
            )
            return

        steps = sequence.steps
        total = len(steps)
        loop_count = max(1, sequence.loop_count)
        results: list[MeasurementResult] = []

        for loop_idx in range(loop_count):
            if self._abort_requested:
                break

            if loop_count > 1:
                logger.info(
                    "Sequence loop %d/%d", loop_idx + 1, loop_count
                )

            for step_idx, step in enumerate(steps):
                if self._abort_requested:
                    break

                global_step = loop_idx * total + step_idx
                global_total = loop_count * total
                self.sequence_step_started.emit(global_step, global_total)
                logger.info(
                    "Sequence loop %d/%d step %d/%d: %s",
                    loop_idx + 1,
                    loop_count,
                    step_idx + 1,
                    total,
                    step.summary(),
                )

                if step.step_type == "wait":
                    self._wait_interruptible(step.wait_seconds)
                    continue

                # Measurement step — validate channel list before running
                channels = step.channels
                if not channels:
                    self.measurement_error.emit(
                        f"Sequence step {step_idx + 1}: "
                        "no channels selected."
                    )
                    return
                for ch in channels:
                    if not isinstance(ch, int) or ch < 1 or ch > 16:
                        self.measurement_error.emit(
                            f"Sequence step {step_idx + 1}: "
                            f"invalid channel {ch}."
                        )
                        return

                run_name = (
                    step.label
                    or f"{step.technique.upper()} step {step_idx + 1}"
                )
                config = TechniqueConfig(
                    technique=step.technique,
                    params=step.params,
                    channels=channels,
                    auto_save=None,
                    continuous=False,
                    run_name=run_name,
                )

                for repeat in range(step.repeats):
                    if self._abort_requested:
                        break
                    logger.info(
                        "  repeat %d/%d", repeat + 1, step.repeats
                    )
                    step_result = self._execute_one_config(config)
                    if step_result is not None:
                        results.append(step_result)
                    elif not self._abort_requested:
                        # Device/serial error; already emitted.
                        self.sequence_finished.emit(results)
                        return

        if self._abort_requested:
            self.measurement_error.emit("Sequence aborted by user.")
        else:
            logger.info(
                "Sequence complete: %d measurement(s) finished.",
                len(results),
            )
            self.sequence_finished.emit(results)

    # ---- Core measurement executor ---------------------------------------

    def _execute_one_config(
        self, config: TechniqueConfig
    ) -> Optional[MeasurementResult]:
        """Run a single technique config and return the result.

        Emits ``measurement_started``, ``data_point_ready``,
        ``channel_changed``, and (on success) ``measurement_finished``.
        On device/serial error, emits ``measurement_error`` and returns
        ``None``.  On user abort, returns ``None`` without emitting
        (the caller handles the abort signal).

        Args:
            config: Fully populated technique configuration.

        Returns:
            The completed ``MeasurementResult``, or ``None`` on failure
            or abort.
        """
        connection = self._connection
        technique = config.technique
        params = config.params
        channels = config.channels

        # -- Generate MethodSCRIPT ----------------------------------------
        try:
            script_lines = generate(technique, params, channels)
        except (ValueError, Exception) as exc:
            self.measurement_error.emit(
                f"Script generation failed: {exc}"
            )
            return None

        logger.info(
            "Generated %d-line MethodSCRIPT for %s on channels %s.",
            len(script_lines),
            technique,
            channels,
        )

        # -- Initialise result buffer -------------------------------------
        self.result = MeasurementResult(
            technique=technique,
            start_time=datetime.now(),
            device_info={
                "firmware": connection.firmware_version or "",
                "serial": connection.serial_number or "",
            },
            params=dict(params),
            channels=list(channels),
            run_name=config.run_name,
        )

        # -- Initialise auto-save writer if enabled -----------------------
        self._writer = None
        self._last_flush_index = 0
        if (
            config.auto_save is not None
            and config.auto_save.enabled
            and config.auto_save.output_dir
        ):
            self._writer = IncrementalCSVWriter()
            auto_dir = self._writer.start(
                technique=technique,
                params=params,
                device_info=self.result.device_info,
                channels=channels,
                output_dir=config.auto_save.output_dir,
                run_name=config.run_name,
            )
            logger.info("Auto-save enabled: %s", auto_dir)

        # -- Run measurement (single or continuous) -----------------------
        continuous = config.continuous
        t_run = float(params.get("t_run", 0.0))
        measurement_start_time = time.monotonic()
        parser = PacketParser()
        n_scans = int(params.get("n_scans", 1))
        round_num = 0

        while not self._abort_requested:
            # Send script to device
            try:
                connection.send_script(script_lines)
            except (PicoConnectionError, ValueError) as exc:
                self._finish_writer()
                self.measurement_error.emit(
                    f"Failed to send script: {exc}"
                )
                return None

            if round_num == 0:
                self.measurement_started.emit(technique)
                logger.info("Measurement started: %s", technique)

            # Track channels for this round
            current_channel_idx = 0
            current_channel = channels[current_channel_idx]
            self.channel_changed.emit(current_channel)
            channel_start_time = time.monotonic()
            parser.reset()

            scan_counter = 0
            loops_this_round = 0
            if technique == "ca_alt_mux":
                n_rounds = int(params["_n_rounds"])
                loops_expected = n_rounds * len(channels)
            else:
                loops_expected = n_scans * len(channels)
            consecutive_empty = 0

            # Read one round of responses
            while not self._abort_requested:
                try:
                    line = connection.read_response(
                        timeout=MEASUREMENT_TIMEOUT
                    )
                except PicoConnectionError as exc:
                    self.measurement_error.emit(
                        f"Serial read error: {exc}"
                    )
                    return None

                if line == _EMPTY_LINE:
                    consecutive_empty += 1
                    if consecutive_empty >= 3:
                        break
                    continue
                consecutive_empty = 0

                if line.startswith(_ERROR_PREFIX):
                    error_msg = f"Device error: {line}"
                    logger.error(error_msg)
                    self.measurement_error.emit(error_msg)
                    return None

                parsed = parser.parse_line(line)

                if parsed is None:
                    logger.debug("Skipping unrecognised line: %r", line)
                    continue

                if isinstance(parsed, ParsedPacket):
                    if continuous or technique == "ca_alt_mux":
                        elapsed = (
                            time.monotonic() - measurement_start_time
                        )
                    else:
                        elapsed = (
                            time.monotonic() - channel_start_time
                        )
                    data_point = DataPoint(
                        timestamp=elapsed,
                        channel=current_channel,
                        variables=dict(parsed.values),
                    )
                    self.result.add_point(data_point)
                    self.data_point_ready.emit(data_point)

                elif isinstance(parsed, LoopMarker):
                    if parsed == LoopMarker.SUB_BEGIN:
                        pass

                    elif parsed == LoopMarker.END_LOOP:
                        scan_counter += 1
                        loops_this_round += 1
                        self._flush_auto_save()
                        if scan_counter >= n_scans:
                            scan_counter = 0
                            if current_channel_idx + 1 < len(channels):
                                current_channel_idx += 1
                            else:
                                current_channel_idx = 0
                            current_channel = channels[
                                current_channel_idx
                            ]
                            if not continuous:
                                channel_start_time = time.monotonic()
                            self.channel_changed.emit(current_channel)
                        if loops_this_round >= loops_expected:
                            break

                    elif parsed == LoopMarker.END_MEAS:
                        logger.info(
                            "End-of-measurement marker received."
                        )
                        break

                    elif parsed == LoopMarker.BEGIN:
                        pass

            round_num += 1
            logger.info(
                "Round %d complete: %d points total.",
                round_num,
                self.result.num_points,
            )

            if not continuous:
                break

            elapsed = time.monotonic() - measurement_start_time
            if t_run > 0 and elapsed >= t_run:
                logger.info(
                    "t_run reached (%.1fs). Stopping.", t_run
                )
                break

            time.sleep(0.5)

        # -- Cleanup -------------------------------------------------------
        self._flush_auto_save()
        self._finish_writer()

        if self._abort_requested:
            logger.info("Measurement aborted.")
            return None  # caller emits the appropriate error signal

        logger.info(
            "Measurement complete: %d data points collected.",
            self.result.num_points,
        )
        self.measurement_finished.emit(self.result)
        return self.result

    # ---- Wait helper -----------------------------------------------------

    def _wait_interruptible(self, seconds: float) -> None:
        """Sleep for *seconds*, waking every 100 ms to check for abort.

        Args:
            seconds: Total sleep duration.
        """
        end = time.monotonic() + seconds
        while not self._abort_requested and time.monotonic() < end:
            time.sleep(0.1)

    # ---- Auto-save helpers -----------------------------------------------

    def _flush_auto_save(self) -> None:
        """Flush new data points to the incremental writer."""
        if self._writer is None or self.result is None:
            return
        new_points = self.result.data_points[self._last_flush_index :]
        if new_points:
            count = self._writer.flush_points(new_points)
            self._last_flush_index = len(self.result.data_points)
            logger.debug(
                "Auto-saved %d points at loop boundary.", count
            )

    def _finish_writer(self) -> None:
        """Close the incremental writer and emit completion signal."""
        if self._writer is not None and self._writer.is_active:
            paths = self._writer.finish()
            if paths:
                self.auto_save_completed.emit(self._writer.output_dir)
            self._writer = None
