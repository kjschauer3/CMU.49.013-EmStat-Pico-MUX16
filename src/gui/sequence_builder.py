"""Sequence builder panel and step-editor dialog.

Provides:

- ``SequenceBuilderPanel`` -- dock widget that lets users compose an ordered
  list of measurement steps (different techniques, repeats, wait delays) and
  run the whole sequence with a single button click.
- ``StepEditDialog`` -- modal dialog for creating or editing a single step.
"""

from __future__ import annotations

import logging
from typing import Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from src.data.presets import PresetManager
from src.data.sequence import MeasurementSequence, SequenceStep
from src.gui.controls import ChannelPanel, TechniquePanel

logger = logging.getLogger(__name__)


# ==========================================================================
# Step editor dialog
# ==========================================================================


class StepEditDialog(QDialog):
    """Modal dialog for creating or editing a single sequence step.

    Embeds a ``TechniquePanel`` and ``ChannelPanel`` for measurement steps,
    and a simple duration spin box for wait steps.

    Args:
        initial_type: ``"measurement"`` or ``"wait"`` — which tab to show.
        step: Existing step to pre-populate (optional).
        parent: Parent widget.
    """

    def __init__(
        self,
        initial_type: str = "measurement",
        step: Optional[SequenceStep] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit Sequence Step")
        self.setModal(True)
        self._preset_mgr = PresetManager()
        self._setup_ui(initial_type, step)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _setup_ui(
        self,
        initial_type: str,
        step: Optional[SequenceStep],
    ) -> None:
        outer = QVBoxLayout(self)
        outer.setSpacing(6)

        # -- Type selector (radio buttons) ---------------------------------
        type_group = QGroupBox("Step type")
        type_row = QHBoxLayout(type_group)
        self._meas_radio = QRadioButton("Measurement")
        self._wait_radio = QRadioButton("Wait")
        type_row.addWidget(self._meas_radio)
        type_row.addWidget(self._wait_radio)
        outer.addWidget(type_group)

        # -- Stacked content -----------------------------------------------
        self._stack = QStackedWidget()

        # Page 0: measurement
        meas_page = QWidget()
        meas_layout = QVBoxLayout(meas_page)
        meas_layout.setContentsMargins(0, 0, 0, 0)

        self._tech_panel = TechniquePanel()
        self._tech_panel.preset_selected.connect(self._on_preset_selected)
        meas_layout.addWidget(self._tech_panel)

        self._chan_panel = ChannelPanel()
        meas_layout.addWidget(self._chan_panel)

        rep_row = QHBoxLayout()
        rep_row.addWidget(QLabel("Repeats:"))
        self._repeats_spin = QSpinBox()
        self._repeats_spin.setRange(1, 9999)
        self._repeats_spin.setValue(1)
        rep_row.addWidget(self._repeats_spin)
        rep_row.addStretch()
        meas_layout.addLayout(rep_row)
        meas_layout.addStretch()

        # Wrap in a scroll area so it fits on smaller screens
        meas_scroll = QScrollArea()
        meas_scroll.setWidgetResizable(True)
        meas_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        meas_scroll.setWidget(meas_page)
        self._stack.addWidget(meas_scroll)  # index 0

        # Page 1: wait
        wait_page = QWidget()
        wait_layout = QVBoxLayout(wait_page)
        wait_row = QHBoxLayout()
        wait_row.addWidget(QLabel("Duration (s):"))
        self._wait_spin = QDoubleSpinBox()
        self._wait_spin.setRange(0.1, 86400.0)
        self._wait_spin.setDecimals(1)
        self._wait_spin.setSingleStep(1.0)
        self._wait_spin.setValue(5.0)
        wait_row.addWidget(self._wait_spin)
        wait_row.addStretch()
        wait_layout.addLayout(wait_row)
        wait_layout.addStretch()
        self._stack.addWidget(wait_page)  # index 1

        outer.addWidget(self._stack)

        # -- Dialog buttons ------------------------------------------------
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setFrameShadow(QFrame.Shadow.Sunken)
        outer.addWidget(sep)

        btn_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        btn_box.accepted.connect(self._on_accept)
        btn_box.rejected.connect(self.reject)
        outer.addWidget(btn_box)

        # -- Wire radio buttons --------------------------------------------
        self._meas_radio.toggled.connect(self._on_type_toggled)

        # -- Set initial state ---------------------------------------------
        if initial_type == "wait":
            self._wait_radio.setChecked(True)
            self._stack.setCurrentIndex(1)
        else:
            self._meas_radio.setChecked(True)
            self._stack.setCurrentIndex(0)

        # Pre-populate from existing step
        if step is not None:
            self._load_step(step)

        self.setMinimumSize(480, 560)
        self.resize(520, 640)

    # ------------------------------------------------------------------
    # Internal slots
    # ------------------------------------------------------------------

    def _on_type_toggled(self, checked: bool) -> None:
        self._stack.setCurrentIndex(0 if checked else 1)

    def _on_preset_selected(self, key: str) -> None:
        preset = self._preset_mgr.get_preset(key)
        if preset is None:
            return
        self._tech_panel.set_technique(preset.technique)
        self._tech_panel.set_params(preset.params)
        self._chan_panel.set_channels(preset.channels)

    def _on_accept(self) -> None:
        """Validate before accepting."""
        if self._meas_radio.isChecked():
            channels = self._chan_panel.selected_channels()
            if not channels:
                QMessageBox.warning(
                    self,
                    "No Channels",
                    "Select at least one channel for this step.",
                )
                return
        self.accept()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def _load_step(self, step: SequenceStep) -> None:
        if step.step_type == "wait":
            self._wait_radio.setChecked(True)
            self._wait_spin.setValue(step.wait_seconds)
        else:
            self._meas_radio.setChecked(True)
            self._tech_panel.set_technique(step.technique)
            self._tech_panel.set_params(step.params)
            self._chan_panel.set_channels(step.channels)
            self._repeats_spin.setValue(step.repeats)

    def get_step(self) -> SequenceStep:
        """Return a ``SequenceStep`` reflecting the current dialog state."""
        if self._wait_radio.isChecked():
            return SequenceStep(
                step_type="wait",
                wait_seconds=self._wait_spin.value(),
            )
        return SequenceStep(
            step_type="measurement",
            technique=self._tech_panel.selected_technique(),
            params=self._tech_panel.get_params(),
            channels=self._chan_panel.selected_channels(),
            repeats=self._repeats_spin.value(),
        )


# ==========================================================================
# Sequence builder panel
# ==========================================================================


class SequenceBuilderPanel(QGroupBox):
    """Panel for composing and running a sequence of measurement steps.

    Displays an ordered list of steps. Users can add measurement steps
    (with technique, params, channels, and repeat count) or wait steps,
    reorder them, edit them, and launch the full sequence.

    Signals:
        run_sequence_requested(MeasurementSequence): Emitted when the user
            clicks "Run Sequence". The main window wires this to the engine.
        stop_requested(): Emitted when the user clicks "Stop".
    """

    run_sequence_requested = pyqtSignal(object)  # MeasurementSequence
    stop_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__("Sequence Builder", parent)
        self._steps: list[SequenceStep] = []
        self._setup_ui()
        self.set_disconnected()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(6)
        layout.setContentsMargins(8, 12, 8, 8)

        # -- Step list -----------------------------------------------------
        self._step_list = QListWidget()
        self._step_list.setMinimumHeight(140)
        self._step_list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self._step_list.itemDoubleClicked.connect(self._on_edit)
        layout.addWidget(self._step_list)

        # -- Add / Edit / Remove -------------------------------------------
        row1 = QHBoxLayout()
        self._add_meas_btn = QPushButton("+ Measurement")
        self._add_meas_btn.setToolTip("Add a measurement step")
        self._add_meas_btn.clicked.connect(self._on_add_measurement)
        row1.addWidget(self._add_meas_btn)

        self._add_wait_btn = QPushButton("+ Wait")
        self._add_wait_btn.setToolTip("Add a timed wait between steps")
        self._add_wait_btn.clicked.connect(self._on_add_wait)
        row1.addWidget(self._add_wait_btn)
        layout.addLayout(row1)

        row2 = QHBoxLayout()
        self._edit_btn = QPushButton("Edit")
        self._edit_btn.setToolTip("Edit the selected step")
        self._edit_btn.clicked.connect(self._on_edit)
        row2.addWidget(self._edit_btn)

        self._remove_btn = QPushButton("Remove")
        self._remove_btn.setToolTip("Remove the selected step")
        self._remove_btn.clicked.connect(self._on_remove)
        row2.addWidget(self._remove_btn)

        self._up_btn = QPushButton("\u2191")
        self._up_btn.setToolTip("Move selected step up")
        self._up_btn.setMaximumWidth(32)
        self._up_btn.clicked.connect(self._on_move_up)
        row2.addWidget(self._up_btn)

        self._down_btn = QPushButton("\u2193")
        self._down_btn.setToolTip("Move selected step down")
        self._down_btn.setMaximumWidth(32)
        self._down_btn.clicked.connect(self._on_move_down)
        row2.addWidget(self._down_btn)
        layout.addLayout(row2)

        # -- Sequence repeat -----------------------------------------------
        sep0 = QFrame()
        sep0.setFrameShape(QFrame.Shape.HLine)
        sep0.setFrameShadow(QFrame.Shadow.Sunken)
        layout.addWidget(sep0)

        repeat_row = QHBoxLayout()
        repeat_row.addWidget(QLabel("Repeat sequence:"))
        self._loop_spin = QSpinBox()
        self._loop_spin.setRange(1, 9999)
        self._loop_spin.setValue(1)
        self._loop_spin.setToolTip(
            "How many times to run the full sequence from top to bottom"
        )
        repeat_row.addWidget(self._loop_spin)
        repeat_row.addWidget(QLabel("×"))
        repeat_row.addStretch()
        layout.addLayout(repeat_row)

        # -- Run / Stop ----------------------------------------------------
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setFrameShadow(QFrame.Shadow.Sunken)
        layout.addWidget(sep)

        run_row = QHBoxLayout()
        run_row.setSpacing(6)
        self._run_btn = QPushButton("▶  Run Sequence")
        self._run_btn.setObjectName("run_btn")
        self._run_btn.clicked.connect(self._on_run)
        run_row.addWidget(self._run_btn)

        self._stop_btn = QPushButton("■  Stop")
        self._stop_btn.setObjectName("seq_stop_btn")
        self._stop_btn.clicked.connect(self.stop_requested.emit)
        run_row.addWidget(self._stop_btn)
        layout.addLayout(run_row)

    # ------------------------------------------------------------------
    # Public state management
    # ------------------------------------------------------------------

    def set_idle(self) -> None:
        """Enable editing controls; show Run, hide Stop."""
        self._run_btn.setEnabled(True)
        self._stop_btn.setEnabled(False)
        self._add_meas_btn.setEnabled(True)
        self._add_wait_btn.setEnabled(True)
        self._edit_btn.setEnabled(True)
        self._remove_btn.setEnabled(True)
        self._up_btn.setEnabled(True)
        self._down_btn.setEnabled(True)
        self._loop_spin.setEnabled(True)
        self._step_list.clearSelection()

    def set_running(self) -> None:
        """Lock editing; show Stop."""
        self._run_btn.setEnabled(False)
        self._stop_btn.setEnabled(True)
        self._add_meas_btn.setEnabled(False)
        self._add_wait_btn.setEnabled(False)
        self._edit_btn.setEnabled(False)
        self._remove_btn.setEnabled(False)
        self._up_btn.setEnabled(False)
        self._down_btn.setEnabled(False)
        self._loop_spin.setEnabled(False)

    def set_disconnected(self) -> None:
        """Allow editing steps but disable Run/Stop (no device connected)."""
        self._run_btn.setEnabled(False)
        self._stop_btn.setEnabled(False)
        self._add_meas_btn.setEnabled(True)
        self._add_wait_btn.setEnabled(True)
        self._edit_btn.setEnabled(True)
        self._remove_btn.setEnabled(True)
        self._up_btn.setEnabled(True)
        self._down_btn.setEnabled(True)
        self._loop_spin.setEnabled(True)

    def highlight_step(self, idx: int) -> None:
        """Highlight the currently executing step.

        Args:
            idx: 0-based index into the step list.
        """
        if 0 <= idx < self._step_list.count():
            self._step_list.setCurrentRow(idx)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _refresh_list(self) -> None:
        """Rebuild the QListWidget from ``self._steps``."""
        current = self._step_list.currentRow()
        self._step_list.clear()
        for step in self._steps:
            item = QListWidgetItem(step.summary())
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self._step_list.addItem(item)
        # Restore selection
        if 0 <= current < self._step_list.count():
            self._step_list.setCurrentRow(current)

    # ------------------------------------------------------------------
    # Button handlers
    # ------------------------------------------------------------------

    def _on_add_measurement(self) -> None:
        dlg = StepEditDialog("measurement", parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._steps.append(dlg.get_step())
            self._refresh_list()
            self._step_list.setCurrentRow(len(self._steps) - 1)

    def _on_add_wait(self) -> None:
        dlg = StepEditDialog("wait", parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._steps.append(dlg.get_step())
            self._refresh_list()
            self._step_list.setCurrentRow(len(self._steps) - 1)

    def _on_edit(self, _item: Optional[QListWidgetItem] = None) -> None:
        idx = self._step_list.currentRow()
        if idx < 0 or idx >= len(self._steps):
            return
        step = self._steps[idx]
        dlg = StepEditDialog(step.step_type, step=step, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._steps[idx] = dlg.get_step()
            self._refresh_list()
            self._step_list.setCurrentRow(idx)

    def _on_remove(self) -> None:
        idx = self._step_list.currentRow()
        if idx < 0 or idx >= len(self._steps):
            return
        self._steps.pop(idx)
        self._refresh_list()
        # Select the item that slid into position
        new_idx = min(idx, len(self._steps) - 1)
        if new_idx >= 0:
            self._step_list.setCurrentRow(new_idx)

    def _on_move_up(self) -> None:
        idx = self._step_list.currentRow()
        if idx <= 0 or idx >= len(self._steps):
            return
        self._steps[idx], self._steps[idx - 1] = (
            self._steps[idx - 1],
            self._steps[idx],
        )
        self._refresh_list()
        self._step_list.setCurrentRow(idx - 1)

    def _on_move_down(self) -> None:
        idx = self._step_list.currentRow()
        if idx < 0 or idx >= len(self._steps) - 1:
            return
        self._steps[idx], self._steps[idx + 1] = (
            self._steps[idx + 1],
            self._steps[idx],
        )
        self._refresh_list()
        self._step_list.setCurrentRow(idx + 1)

    def _on_run(self) -> None:
        if not self._steps:
            QMessageBox.warning(
                self,
                "Empty Sequence",
                "Add at least one step before running the sequence.",
            )
            return
        seq = MeasurementSequence(
            steps=list(self._steps),
            loop_count=self._loop_spin.value(),
        )
        self.run_sequence_requested.emit(seq)
