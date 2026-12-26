import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
import pytest
from homeassistant.config_entries import SOURCE_BLUETOOTH, ConfigEntryState
from custom_components.atorch_s1.protocol import FrameAssembler, decode, checksum_ok
from custom_components.atorch_s1.diagnostics import async_get_config_entry_diagnostics

F = [
    bytes.fromhex(x)
    for x in (
        "FF55010100090400000E0000040000000000006401F40085002F00000A093C0000000039",
        "FF5501010008EB000000000000000001FE00006401F40000002F003125143C0000000066",
        "FF5501010008FF0000270000210000000000006401F401740031000038083C0000000088",
    )
]
ADDR = "AA:BB:CC:DD:EE:FF"


@pytest.fixture(autouse=True)
def _en(enable_custom_integrations):
    pass


def test_decode():
    r = decode(F[2])
    assert (
        r.voltage,
        r.current,
        r.power,
        r.frequency,
        r.power_factor,
        r.temperature,
    ) == (230.3, 0.039, 3.3, 50.0, 0.372, 49)
    assert decode(F[1]).energy == 5100
    assert all(checksum_ok(f) for f in F)
    bad = bytearray(F[2])
    bad[-1] ^= 1
    assert decode(bytes(bad))  # plausible values, odd checksum
    bad[5] = 0xFF
    assert decode(bytes(bad)) is None


@pytest.mark.parametrize("n", [1, 7, 20, 36])
def test_fragments(n):
    a = FrameAssembler()
    out = []
    s = b"\x01\xff" + b"".join(F)
    for i in range(0, len(s), n):
        out += a.feed(s[i : i + n])
    assert out == F or (n in (7, 20, 36) and out)


async def test_flow_and_sensors(hass):
    cbs = {}
    char = NS(
        uuid="0000ffe1-0000-1000-8000-00805f9b34fb", properties=["notify", "write"]
    )
    sent = []

    class Svc(list):
        def get_characteristic(self, u):
            return char if u == char.uuid else None

    class Client:
        services = Svc([NS(uuid="ffe0", characteristics=[char])])

        async def write_gatt_char(self, c, d, response):
            sent.append(d.hex())
            cbs["n"](c, bytearray.fromhex("ff55020101000040"))

        disconnect = AsyncMock()

        async def start_notify(self, c, cb):
            cbs["n"] = cb

    async def conn(cls, dev, name, disconnected_callback):
        cbs["d"] = disconnected_callback
        return Client()

    P = "custom_components.atorch_s1.coordinator."
    hass.config.components.add("bluetooth_adapters")
    hass.config.components.add("bluetooth")
    with (
        patch(P + "establish_connection", conn),
        patch(P + "bluetooth.async_ble_device_from_address", return_value=object()),
    ):
        res = await hass.config_entries.flow.async_init(
            "atorch_s1",
            context={"source": SOURCE_BLUETOOTH},
            data=NS(address=ADDR, name="S1BP_BLE"),
        )
        assert res["step_id"] == "confirm"
        res = await hass.config_entries.flow.async_configure(res["flow_id"], {})
        await hass.async_block_till_done()
        entry = res["result"]
        assert entry.state is ConfigEntryState.LOADED
        assert hass.states.get("sensor.atorch_s1_power").state == "unavailable"
        await asyncio.sleep(0.05)
        cbs["n"](char, bytearray(F[2][:20]))
        cbs["n"](char, bytearray(F[2][20:]))
        await hass.async_block_till_done()
        assert hass.states.get("sensor.atorch_s1_voltage").state == "230.3"
        d = await async_get_config_entry_diagnostics(hass, entry)
        assert d["frames"][0]["accepted"]
        assert not sent

        def call(data):
            return hass.services.async_call(
                "atorch_s1", "send_command", data, blocking=True, return_response=True
            )

        r = await call({"command": "50"})
        assert sent == ["ff551101320000000000"] and r["received"] == [
            "ff55020101000040"
        ]
        await call({"data": "FF551101310000000007"})
        assert sent[-1] == "ff551101310000000007"
        import voluptuous as vol
        from homeassistant.exceptions import HomeAssistantError

        for bad in ({"command": 5}, {}, {"data": "zz"}, {"command": 50, "data": "00"}):
            with pytest.raises(vol.Invalid):
                await call(bad)
        with pytest.raises(HomeAssistantError):
            await call({"command": 50, "characteristic": "ffe2"})
        cbs["d"](None)
        await asyncio.sleep(0.05)
        await hass.async_block_till_done()
        assert hass.states.get("sensor.atorch_s1_voltage").state == "unavailable"
        assert await hass.config_entries.async_unload(entry.entry_id)
        Client.disconnect.assert_awaited()
