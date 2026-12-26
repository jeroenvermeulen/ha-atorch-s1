"""Bluetooth connection to the socket.

Commands are only sent by the switch and the send_command action.
"""

from __future__ import annotations

import asyncio
from collections import deque
import logging
import time
from typing import Any

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CMD_TOGGLE,
    COMMAND_UUIDS,
    CONFIRM_TIMEOUT,
    DATA_TIMEOUT,
    DOMAIN,
    FRESH_TIMEOUT,
    MAX_BACKOFF,
    NOTIFY_UUID,
    OFF_ATTEMPTS,
)
from .protocol import (
    EnergyGuard,
    FrameAssembler,
    OutputTracker,
    Reading,
    build_command,
    checksum_ok,
    decode,
)

_LOGGER = logging.getLogger(__name__)

type AtorchConfigEntry = ConfigEntry[AtorchCoordinator]


class AtorchCoordinator(DataUpdateCoordinator[Reading]):
    """Keep a connection open and push each report to the sensors."""

    config_entry: AtorchConfigEntry

    def __init__(self, hass: HomeAssistant, entry: AtorchConfigEntry) -> None:
        """Initialise the coordinator."""
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN)
        self.address: str = entry.data[CONF_ADDRESS]
        self.device_info = DeviceInfo(
            identifiers={(DOMAIN, self.address)},
            connections={(CONNECTION_BLUETOOTH, self.address)},
            name="Atorch S1",
            manufacturer="Atorch",
            model=entry.title,
        )
        self.last_update_success = False
        self.services: list[dict[str, Any]] = []
        self.raw: deque[str] = deque(maxlen=60)
        self.frames: deque[dict[str, Any]] = deque(maxlen=30)
        self.commands: deque[dict[str, Any]] = deque(maxlen=30)
        self._assembler = FrameAssembler()
        self._energy_guard = EnergyGuard()
        self.output = OutputTracker()
        self._switching = False
        self._last_report = 0.0
        self._client: BleakClient | None = None
        self._command_lock = asyncio.Lock()
        self._received: list[str] | None = None
        self._new_reading = asyncio.Event()

    async def async_run(self) -> None:
        """Stay connected until the task is cancelled."""
        backoff = 5
        while True:
            started = time.monotonic()
            try:
                await self._async_session()
            except Exception as err:  # noqa: BLE001 - keep retrying
                _LOGGER.debug("%s: %s", self.address, err)
                self.async_set_update_error(UpdateFailed(str(err)))
            if self._last_report > started:
                backoff = 5
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, MAX_BACKOFF)

    async def _async_session(self) -> None:
        device = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if device is None:
            raise UpdateFailed("Socket not in Bluetooth range")
        lost = asyncio.Event()
        client = await establish_connection(
            BleakClientWithServiceCache,
            device,
            self.address,
            disconnected_callback=lambda _: lost.set(),
        )
        try:
            self._assembler = FrameAssembler()
            self.services = [
                {
                    "service": s.uuid,
                    "characteristic": c.uuid,
                    "properties": c.properties,
                }
                for s in client.services
                for c in s.characteristics
            ]
            notify = [
                c
                for s in client.services
                for c in s.characteristics
                if "notify" in c.properties
            ]
            # Normally FFE1; fall back to the others if this model differs.
            chars = [c for c in notify if c.uuid == NOTIFY_UUID] or notify
            if not chars:
                raise UpdateFailed("No notify characteristic found")
            for char in chars:
                await client.start_notify(char, self._on_notify)
            self._last_report = connected = time.monotonic()
            self._client = client
            while not lost.is_set():
                if time.monotonic() - self._last_report > DATA_TIMEOUT:
                    raise UpdateFailed("Connected, but no readable reports received")
                try:
                    await asyncio.wait_for(lost.wait(), 5)
                except TimeoutError:
                    pass
            if self._last_report == connected:
                self._last_report = 0.0
            raise UpdateFailed("Connection lost")
        finally:
            self._client = None
            await client.disconnect()

    async def _async_write(self, payload: bytes, characteristic: str = "ffe1") -> None:
        if (client := self._client) is None:
            raise HomeAssistantError("The Atorch S1 is not connected")
        char = client.services.get_characteristic(COMMAND_UUIDS[characteristic])
        if char is None:
            raise HomeAssistantError(f"The socket has no {characteristic}")
        try:
            await client.write_gatt_char(
                char, payload, response="write" in char.properties
            )
        except Exception as err:
            raise HomeAssistantError(f"Sending failed: {err}") from err

    async def _async_next_reading(self, seconds: float) -> Reading | None:
        """Wait for the next report; None if none arrives in time."""
        self._new_reading.clear()
        try:
            await asyncio.wait_for(self._new_reading.wait(), seconds)
        except TimeoutError:
            return None
        return self.data

    async def _async_confirm(self, on: bool) -> bool:
        """Return whether two reports in a row show the wanted state."""
        deadline = time.monotonic() + CONFIRM_TIMEOUT
        matches = reports = 0
        while (left := deadline - time.monotonic()) > 0:
            if (reading := await self._async_next_reading(left)) is None:
                break
            reports += 1
            matches = matches + 1 if reading.output_on is on else 0
            if matches == 2:
                return True
        if reports < 2:
            # Without reports, another toggle could undo the first one.
            self.output.state = None
            raise HomeAssistantError(
                "Command sent, but the Atorch S1 stopped reporting. Check the socket"
            )
        return False

    async def async_set_output(self, on: bool) -> None:
        """Switch the output. The socket only knows 'toggle', so check each step."""
        async with self._command_lock:
            # The socket stops reporting while its settings menu is open, and a
            # toggle there would change a setting. So insist on a new report.
            reading = await self._async_next_reading(FRESH_TIMEOUT)
            if reading is None:
                raise HomeAssistantError(
                    "The Atorch S1 is not reporting. Close its settings menu and retry"
                )
            state = self.output.state
            if state is on:
                return
            if state is None and not on:
                # No power: it may be off, or on without load. Toggling could switch
                # it on, so do nothing.
                raise HomeAssistantError(
                    "The Atorch S1 measures no power, so it may be off or on without "
                    "load. Not toggling, as that could switch it on. Check the socket"
                )
            self._switching = True
            try:
                if on:
                    await self._async_switch_on(was_off=state is False)
                else:
                    await self._async_switch_off(proven=reading.output_on)
            finally:
                self._switching = False
                self.async_update_listeners()

    async def _async_switch_on(self, was_off: bool) -> None:
        # Without load, "off" may be wrong and the output already live. So toggle
        # only once: repeating could switch it off or power-cycle it.
        await self._async_write(build_command(CMD_TOGGLE))
        if await self._async_confirm(True) or self.data.output_on:
            self.output.state = True
        elif was_off:
            # It was known to be off, so one toggle switched it on without load.
            self.output.state = True
        else:
            self.output.state = None
            raise HomeAssistantError(
                "Toggled the Atorch S1 once, but no power is measured, so its "
                "state is unknown. Check the socket: switching on again toggles "
                "it again"
            )

    async def _async_switch_off(self, proven: bool) -> None:
        if not proven:
            # Remembered to be on without load, so one toggle switches it off.
            await self._async_write(build_command(CMD_TOGGLE))
            if await self._async_confirm(False):
                self.output.state = False
                return
            # Power appeared: it was off after all and is now on, so continue,
            # but only toggle again while the power proves it.
        for _ in range(OFF_ATTEMPTS if self.data.output_on else 0):
            await self._async_write(build_command(CMD_TOGGLE))
            if await self._async_confirm(False):
                self.output.state = False
                return
            if not self.data.output_on:
                break  # no longer proven to be on, so do not toggle again
        self.output.state = True if self.data.output_on else None
        raise HomeAssistantError(
            "Could not confirm that the Atorch S1 is off. Check the socket"
        )

    async def async_send(self, payload: bytes, characteristic: str) -> dict[str, Any]:
        """Write raw bytes and return what the socket sends in the next 3 seconds."""
        async with self._command_lock:
            self._received = received = []
            try:
                await self._async_write(payload, characteristic)
                await asyncio.sleep(3)
            finally:
                self._received = None
                if self.data is None or not self.data.output_on:
                    # The command may have toggled the output unseen.
                    self.output.state = None
                    self.async_update_listeners()
            result = {
                "sent": payload.hex(),
                "characteristic": characteristic,
                "received": received,
            }
            self.commands.append(result)
            return result

    def _on_notify(self, _: BleakGATTCharacteristic, data: bytearray) -> None:
        self.raw.append(data.hex())
        if self._received is not None:
            self._received.append(data.hex())
        for frame in self._assembler.feed(bytes(data)):
            now = time.monotonic()
            reading = decode(frame)
            if reading and not self._energy_guard.accept(reading.energy, now):
                reading = None
            self.frames.append(
                {
                    "hex": frame.hex(),
                    "checksum_ok": checksum_ok(frame),
                    "accepted": reading is not None,
                }
            )
            if reading is not None:
                self._last_report = now
                self.output.update(reading, self._switching)
                self.async_set_updated_data(reading)
                self._new_reading.set()
