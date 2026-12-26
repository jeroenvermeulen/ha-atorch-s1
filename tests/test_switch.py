import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
import pytest
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry
import custom_components.atorch_s1.coordinator  # noqa: F401 - patched by name below

P = "custom_components.atorch_s1.coordinator."
ON = bytes.fromhex(
    "ff5501010008b4000027000030000004b300000101f4022500170000251e0a000000005b"
)
OFF = bytes.fromhex(
    "ff5501010008b2000000000000000004b300000101f4000000170000251e0a00000000cb"
)
E_ = "switch.atorch_s1"


@pytest.fixture(autouse=True)
def _en(enable_custom_integrations):
    pass


@pytest.fixture
async def sim(hass):
    s = NS(
        on=True, sent=[], drop=0, report=True, load=True, silent_after=False, auto=False
    )
    char = NS(
        uuid="0000ffe1-0000-1000-8000-00805f9b34fb", properties=["notify", "write"]
    )

    class Svc(list):
        def get_characteristic(self, u):
            return char if u == char.uuid else None

    class Client:
        services = Svc([NS(uuid="ffe0", characteristics=[char])])
        disconnect = AsyncMock()

        async def start_notify(self, c, cb):
            s.cb = cb

        async def write_gatt_char(self, c, d, response):
            s.sent.append(d.hex())
            if s.silent_after:
                s.report = False
            if s.drop:
                s.drop -= 1
                return
            hass.loop.call_later(
                0.03, lambda: setattr(s, "on", not s.on)
            )  # applies after one stale report

    async def conn(*a, **k):
        return Client()

    async def reports():
        while True:
            await asyncio.sleep(0.02)
            if s.report:
                s.cb(char, bytearray(ON if s.on and s.load else OFF))

    for c in ("bluetooth_adapters", "bluetooth"):
        hass.config.components.add(c)
    with (
        patch(P + "establish_connection", conn),
        patch(P + "bluetooth.async_ble_device_from_address", return_value=object()),
        patch(P + "CONFIRM_TIMEOUT", 0.3),
        patch(P + "FRESH_TIMEOUT", 0.1),
    ):
        e = MockConfigEntry(
            domain="atorch_s1", title="S1BP_BLE", data={"address": "AA:BB:CC:DD:EE:FF"}
        )
        e.add_to_hass(hass)
        assert await hass.config_entries.async_setup(e.entry_id)
        await asyncio.sleep(0.05)
        t = asyncio.create_task(reports())
        await asyncio.sleep(0.15)
        s.do = lambda w: hass.services.async_call(
            "switch", "turn_" + w, {"entity_id": E_}, blocking=True
        )
        yield s
        t.cancel()
        await hass.config_entries.async_unload(e.entry_id)


async def test_normal(hass, sim):
    assert hass.states.get(E_).state == "on"
    await sim.do("on")
    assert not sim.sent  # already on: nothing sent
    await sim.do("off")
    assert not sim.on and sim.sent == ["ff551101330000000001"]
    assert hass.states.get(E_).state == "off"
    await sim.do("off")
    assert len(sim.sent) == 1
    await sim.do("on")
    assert sim.on and len(sim.sent) == 2
    assert hass.states.get(E_).state == "on"


async def test_physical_button(hass, sim):
    sim.on = False
    await asyncio.sleep(0.05)
    assert hass.states.get(E_).state == "unknown"  # or did the load stop?
    await sim.do("on")
    assert sim.on and len(sim.sent) == 1


async def test_lost_command_retried(hass, sim):
    sim.drop = 1
    await sim.do("off")
    assert not sim.on and len(sim.sent) == 2


async def test_menu_open_sends_nothing(hass, sim):
    sim.report = False
    with pytest.raises(HomeAssistantError, match="settings menu"):
        await sim.do("off")
    assert not sim.sent


async def test_silence_after_toggle_not_retried(hass, sim):
    sim.silent_after = True
    with pytest.raises(HomeAssistantError, match="stopped reporting"):
        await sim.do("off")
    assert len(sim.sent) == 1


async def test_no_load(hass, sim):
    sim.load = False
    sim.on = False
    await asyncio.sleep(0.05)
    with pytest.raises(HomeAssistantError, match="state is unknown"):
        await sim.do("on")
    assert len(sim.sent) == 1 and sim.on


async def test_slow_starting_load_not_cycled(hass, sim):
    sim.on = sim.load = False
    await asyncio.sleep(0.05)
    hass.loop.call_later(0.4, lambda: setattr(sim, "load", True))
    with pytest.raises(HomeAssistantError, match="state is unknown"):
        await sim.do("on")
    await asyncio.sleep(0.2)
    assert len(sim.sent) == 1 and sim.on
    assert hass.states.get(E_).state == "on"


async def test_off_gives_up_while_power_is_drawn(hass, sim):
    sim.drop = 99
    with pytest.raises(HomeAssistantError, match="is off"):
        await sim.do("off")
    assert len(sim.sent) == 3


async def test_off_when_unknown_sends_nothing(hass, sim):
    sim.load = False
    await asyncio.sleep(0.05)
    assert hass.states.get(E_).state == "unknown"
    with pytest.raises(HomeAssistantError, match="no power"):
        await sim.do("off")
    assert not sim.sent and sim.on


async def _off_then_unload(hass, sim):
    """Switch off with power as proof, then take the load away."""
    await sim.do("off")
    sim.load = False
    await asyncio.sleep(0.05)
    assert hass.states.get(E_).state == "off"


async def test_remembered_without_load(hass, sim):
    await _off_then_unload(hass, sim)
    await sim.do("on")
    assert sim.on and len(sim.sent) == 2
    assert hass.states.get(E_).state == "on"  # live, though nothing draws power
    await sim.do("on")
    await sim.do("off")
    assert not sim.on and len(sim.sent) == 3
    assert hass.states.get(E_).state == "off"


async def test_remembered_on_but_was_off(hass, sim):
    await _off_then_unload(hass, sim)
    await sim.do("on")
    sim.on = False  # pressed on the socket, unseen without load
    sim.load = True
    await sim.do("off")  # its toggle brings power, so it toggles again
    assert not sim.on and len(sim.sent) == 4
    assert hass.states.get(E_).state == "off"


async def test_send_command_forgets_state(hass, sim):
    await _off_then_unload(hass, sim)
    await hass.services.async_call(
        "atorch_s1", "send_command", {"data": "ff551101330000000001"}, blocking=True
    )
    assert sim.on and hass.states.get(E_).state == "unknown"


async def test_parallel(hass, sim):
    await asyncio.gather(sim.do("off"), sim.do("off"))
    assert not sim.on and len(sim.sent) == 1
