"""Data models for measurement sequences.

A MeasurementSequence is an ordered list of SequenceStep objects. Each step is
either a measurement (technique + params + channels + repeats) or a timed wait.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class SequenceStep:
    """One step in a measurement sequence.

    Attributes:
        step_type: ``"measurement"`` or ``"wait"``.
        label: Optional human-readable label shown in the step list.
        technique: Technique key (measurement steps only, e.g. ``"ca"``).
        params: Parameter dict (measurement steps only).
        channels: 1-indexed MUX channel list (measurement steps only).
        repeats: How many times to run this measurement step.
        wait_seconds: Duration in seconds (wait steps only).
    """

    step_type: str  # "measurement" | "wait"
    label: str = ""
    technique: str = ""
    params: dict = field(default_factory=dict)
    channels: list[int] = field(default_factory=list)
    repeats: int = 1
    wait_seconds: float = 0.0

    def summary(self) -> str:
        """Return a short human-readable description for the step list."""
        if self.step_type == "wait":
            return f"\u23f1 Wait {self.wait_seconds:.1f} s"
        name = self.label or self.technique.upper()
        ch_str = _channel_range_str(self.channels)
        rep_str = f" \u00d7{self.repeats}" if self.repeats > 1 else ""
        return f"[{name}] {ch_str}{rep_str}"


@dataclass
class MeasurementSequence:
    """An ordered list of measurement steps.

    Attributes:
        steps: The list of ``SequenceStep`` objects to execute in order.
        name: Display name shown in the UI.
    """

    steps: list[SequenceStep] = field(default_factory=list)
    name: str = "Untitled Sequence"
    loop_count: int = 1  # how many times to repeat the full sequence


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _channel_range_str(channels: list[int]) -> str:
    """Format a channel list as a compact string.

    Examples:
        [1] → "CH1"
        [1, 2, 3, 4] → "CH1-4"
        [1, 3, 5] → "CH1, CH3, CH5"
        [1..8] → "CH1-8"
    """
    if not channels:
        return "(no channels)"
    if len(channels) == 1:
        return f"CH{channels[0]}"
    # Contiguous range
    if channels == list(range(channels[0], channels[-1] + 1)):
        return f"CH{channels[0]}-{channels[-1]}"
    if len(channels) <= 4:
        return ", ".join(f"CH{c}" for c in channels)
    return f"CH{channels[0]}..CH{channels[-1]} ({len(channels)})"
