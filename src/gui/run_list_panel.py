"""PSTrace-style run list panel — one row per channel curve.

Each row shows a colour swatch, a show/hide checkbox, and an editable
name field.  Rows are keyed by ``(run_id, channel)`` so every individual
channel curve has its own entry and can be toggled independently.

This panel acts as the plot legend — no legend is shown on the plot itself.
"""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


class _RunRow(QWidget):
    """One row: [checkbox] [colour swatch] [editable name]."""

    visibility_changed = pyqtSignal(int, int, bool)  # run_id, channel, visible
    name_changed = pyqtSignal(int, int, str)          # run_id, channel, name

    def __init__(
        self,
        run_id: int,
        channel: int,
        name: str,
        color: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._run_id = run_id
        self._channel = channel

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 6, 2)
        layout.setSpacing(6)

        self._check = QCheckBox()
        self._check.setChecked(True)
        self._check.setToolTip("Show / hide this curve on the plot")
        self._check.toggled.connect(
            lambda checked: self.visibility_changed.emit(
                self._run_id, self._channel, checked
            )
        )
        layout.addWidget(self._check)

        swatch = QLabel()
        swatch.setFixedSize(12, 12)
        swatch.setStyleSheet(
            f"background-color: {color}; "
            "border: none; border-radius: 6px;"
        )
        layout.addWidget(swatch)

        self._name_edit = QLineEdit(name)
        self._name_edit.setFrame(False)
        self._name_edit.setToolTip("Click to rename")
        self._name_edit.setStyleSheet(
            "QLineEdit { background: transparent; border: none; "
            "font-size: 12px; color: #1d1d1f; }"
            "QLineEdit:focus { background: #f2f2f7; border-radius: 4px; }"
        )
        self._name_edit.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self._name_edit.editingFinished.connect(self._on_name_changed)
        layout.addWidget(self._name_edit, 1)

    def set_name(self, name: str) -> None:
        self._name_edit.blockSignals(True)
        self._name_edit.setText(name)
        self._name_edit.blockSignals(False)

    def _on_name_changed(self) -> None:
        text = self._name_edit.text().strip()
        if not text:
            text = f"CH{self._channel}"
        self.name_changed.emit(self._run_id, self._channel, text)


class RunListPanel(QGroupBox):
    """Scrollable list with one row per channel curve.

    Replaces the plot legend — each row shows the channel colour swatch,
    a visibility checkbox, and an editable label.

    Signals:
        visibility_changed(int, int, bool): ``(run_id, channel, visible)``
        name_changed(int, int, str): ``(run_id, channel, new_name)``
        clear_requested(): User clicked "Clear All".
    """

    visibility_changed = pyqtSignal(int, int, bool)
    name_changed = pyqtSignal(int, int, str)
    clear_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Runs", parent)
        # keyed by (run_id, channel)
        self._rows: dict[tuple[int, int], _RunRow] = {}
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 12, 6, 6)
        layout.setSpacing(6)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        self._container = QWidget()
        self._inner = QVBoxLayout(self._container)
        self._inner.setContentsMargins(0, 0, 0, 0)
        self._inner.setSpacing(2)
        self._inner.addStretch()

        scroll.setWidget(self._container)
        layout.addWidget(scroll, 1)

        self._clear_btn = QPushButton("Clear All")
        self._clear_btn.setToolTip("Remove all entries and clear the plot")
        self._clear_btn.clicked.connect(self._on_clear)
        layout.addWidget(self._clear_btn)

    # ---- Public API -------------------------------------------------------

    def add_curve(
        self, run_id: int, channel: int, name: str, color: str
    ) -> None:
        """Add a row for one channel curve.

        Args:
            run_id: Run identifier.
            channel: 1-indexed MUX channel number.
            name: Initial label (e.g. ``'Run 1 CH3'``).
            color: CSS colour string matching the plot curve.
        """
        key = (run_id, channel)
        if key in self._rows:
            return  # already added (e.g. duplicate signal)
        row = _RunRow(run_id, channel, name, color, parent=self._container)
        row.visibility_changed.connect(self.visibility_changed)
        row.name_changed.connect(self.name_changed)
        self._rows[key] = row
        self._inner.insertWidget(self._inner.count() - 1, row)

    def set_curve_name(
        self, run_id: int, channel: int, name: str
    ) -> None:
        """Programmatically update the label for a curve row.

        Args:
            run_id: Run identifier.
            channel: Channel number.
            name: New display name.
        """
        row = self._rows.get((run_id, channel))
        if row is not None:
            row.set_name(name)

    def update_run_name(self, run_id: int, name: str) -> None:
        """Update the label for every row belonging to a run.

        Used when the engine assigns a step label after measurement
        completion.  Each row is renamed to ``"<name> CH<n>"``.

        Args:
            run_id: Run whose rows should be renamed.
            name: New base name (channel suffix is appended automatically).
        """
        for (rid, ch), row in self._rows.items():
            if rid == run_id:
                row.set_name(f"{name} CH{ch}")

    def clear(self) -> None:
        """Remove all rows."""
        for row in list(self._rows.values()):
            self._inner.removeWidget(row)
            row.deleteLater()
        self._rows.clear()

    def _on_clear(self) -> None:
        self.clear()
        self.clear_requested.emit()
