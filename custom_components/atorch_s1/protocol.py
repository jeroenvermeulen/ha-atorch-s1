"""Decoder for Atorch AC meter reports (no Home Assistant imports)."""

from __future__ import annotations

from dataclasses import dataclass

MAGIC = b"\xff\x55"
# Sources disagree: working ESPHome code uses 10 Wh, older notes say 0.01 Wh.
# Compare the energy sensor with the socket's display before relying on it.
ENERGY_WH_PER_COUNT = 10
FRAME_LENGTHS = {0x01: 36, 0x02: 8}  # report, reply
MAX_POWER = 8000  # W, above what the socket can carry
ENERGY_CONFIRMATIONS = 3  # reports in a row before an unexpected energy is believed


@dataclass(frozen=True)
class Reading:
    """One AC meter report."""

    voltage: float
    current: float
    power: float
    energy: float
    frequency: float
    power_factor: float
    temperature: int
    runtime: int

    @property
    def output_on(self) -> bool:
        """Return whether anything draws power, which proves the output is on.

        False does not prove it is off: a live output without load reads the same.
        """
        return self.current > 0 or self.power > 0

    @property
    def plausible(self) -> bool:
        """Return whether the values make sense for a mains socket."""
        return (
            80 <= self.voltage <= 300
            and 45 <= self.frequency <= 65
            and self.current <= 30
            and self.power <= MAX_POWER
            and self.power_factor <= 1.0
        )


def checksum_ok(frame: bytes) -> bool:
    """Check the trailing checksum."""
    return (sum(frame[2:-1]) & 0xFF) ^ 0x44 == frame[-1]


def build_command(command: int, value: int = 0) -> bytes:
    """Build a documented Atorch command for an AC meter."""
    frame = b"\xff\x55\x11\x01" + bytes([command]) + value.to_bytes(4, "big")
    return frame + bytes([(sum(frame[2:]) & 0xFF) ^ 0x44])


def decode(frame: bytes) -> Reading | None:
    """Decode a frame; None if it is not a trustworthy AC report."""
    if len(frame) != 36 or frame[:4] != b"\xff\x55\x01\x01":
        return None

    def num(start: int, size: int) -> int:
        return int.from_bytes(frame[start : start + size], "big")

    reading = Reading(
        voltage=num(0x04, 3) / 10,
        current=num(0x07, 3) / 1000,
        power=num(0x0A, 3) / 10,
        energy=num(0x0D, 4) * ENERGY_WH_PER_COUNT,
        frequency=num(0x14, 2) / 10,
        power_factor=num(0x16, 2) / 1000,
        temperature=num(0x18, 2),
        runtime=num(0x1A, 2) * 3600 + frame[0x1C] * 60 + frame[0x1D],
    )
    # Some Atorch models send a non-standard checksum, so a frame that fails
    # it is still accepted when every value is plausible.
    return reading if checksum_ok(frame) or reading.plausible else None


class EnergyGuard:
    """Hold back energy values that do not follow from the previous report.

    The checksum cannot be relied on, and one wrong value would permanently
    distort the energy statistics. A real change, such as a counter reset, is
    accepted once several reports in a row agree. So is the first value.
    """

    def __init__(self) -> None:
        """Initialise without a known value."""
        self._accepted: tuple[float, float] | None = None
        self._candidate: tuple[float, float] | None = None
        self._count = 0

    @staticmethod
    def _follows(
        previous: tuple[float, float] | None, energy: float, now: float
    ) -> bool:
        """Return whether the counter can have moved from previous to energy."""
        if previous is None:
            return False
        old, when = previous
        # Two counts of slack, for rounding and for reports arriving in bursts.
        limit = MAX_POWER * (now - when) / 3600 + 2 * ENERGY_WH_PER_COUNT
        return 0 <= energy - old <= limit

    def accept(self, energy: float, now: float) -> bool:
        """Return whether to trust this energy (Wh) received at now (seconds)."""
        if not self._follows(self._accepted, energy, now):
            follows = self._follows(self._candidate, energy, now)
            self._count = self._count + 1 if follows else 1
            self._candidate = (energy, now)
            if self._count < ENERGY_CONFIRMATIONS:
                return False
        self._accepted = (energy, now)
        self._candidate = None
        self._count = 0
        return True


class OutputTracker:
    """Remember the state of the output, which the socket does not report.

    Measured power proves that the output is on. Without power the output can be
    off or on without load, so those states are only known from toggles that the
    coordinator sent itself, and it sets them in `state`. None means unknown.
    """

    def __init__(self) -> None:
        """Initialise with an unknown state."""
        self.state: bool | None = None
        self._last: Reading | None = None

    def update(self, reading: Reading, switching: bool = False) -> None:
        """Follow a new report; switching is True while the coordinator toggles."""
        last, self._last = self._last, reading
        if reading.output_on:
            self.state = True
        elif last is None:
            return
        elif reading.runtime < last.runtime:
            # The socket restarted or its counter was reset: the relay may differ.
            self.state = None
        elif last.output_on and not switching:
            # The load stopped, or the button or a timer switched the output off.
            self.state = None


class FrameAssembler:
    """Rebuild frames from Bluetooth notification fragments."""

    def __init__(self) -> None:
        """Initialise an empty buffer."""
        self._buffer = bytearray()

    def feed(self, data: bytes) -> list[bytes]:
        """Add a fragment and return the frames it completed."""
        # A notification that starts with the header always starts a new frame.
        if data[:2] == MAGIC:
            self._buffer.clear()
        self._buffer += data
        frames: list[bytes] = []
        while True:
            start = self._buffer.find(MAGIC)
            if start < 0:
                del self._buffer[: -1 if self._buffer[-1:] == b"\xff" else None]
                break
            del self._buffer[:start]
            if len(self._buffer) < 3:
                break
            length = FRAME_LENGTHS.get(self._buffer[2])
            if length is None:
                del self._buffer[:2]
                continue
            if len(self._buffer) < length:
                break
            frames.append(bytes(self._buffer[:length]))
            del self._buffer[:length]
        return frames
