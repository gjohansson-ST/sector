from typing import Any
from unittest.mock import Mock

import pytest
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import PERCENTAGE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from custom_components.sector.alarm_control_panel import SectorAlarmControlPanel
from custom_components.sector.const import CONF_IGNORE_QUICK_ARM, RUNTIME_DATA
from custom_components.sector.coordinator import DeviceRegistry
from custom_components.sector.sensor import (
    SectorAlarmChangedByChannelSensor,
    SectorAlarmChangedBySensor,
    SectorAlarmSensor,
    async_setup_entry,
)

_DEVICE_COORDINATOR_NAME = "device-coordinator"

@pytest.fixture
def coordinator():
    devices: dict[str, Any] = {
        "serial_no": "SERIAL1",
        "name": "Smoke Detector Entrance",
        "model": "Smoke Detector",
        "entities": {
            "Humidity Sensor": {
                "name": "My Humidity Sensor A",
                "model": "Humidity Sensor",
                "coordinator_name": _DEVICE_COORDINATOR_NAME,
                "sensors": {
                    "humidity": 45,
                },
            },
            "Temperature Sensor": {
                "name": "My Temperature Sensor A",
                "model": "Temperature Sensor",
                "coordinator_name": _DEVICE_COORDINATOR_NAME,
                "sensors": {
                    "temperature": 25,
                },
            },
        },
    }

    device_registry = DeviceRegistry()
    device_registry.register_device(devices)
    coordinator = Mock(spec=DataUpdateCoordinator)
    coordinator.data = {"device_registry": device_registry}
    coordinator.name = _DEVICE_COORDINATOR_NAME
    return coordinator


@pytest.fixture
def entry(coordinator):
    entry = Mock()
    entry.runtime_data = {RUNTIME_DATA.DEVICE_COORDINATORS: [coordinator]}
    return entry


async def test_async_setup_entry_adds_sensors(hass: HomeAssistant, entry, coordinator):
    entities = []

    def async_add_entities(new_entities, update_before_add=False):
        entities.extend(new_entities)

    await async_setup_entry(hass, entry, async_add_entities)

    assert len(entities) == 2

    temp: SectorAlarmSensor = next(
        e for e in entities if e.entity_description.key == "temperature"
    )
    hum: SectorAlarmSensor = next(
        e for e in entities if e.entity_description.key == "humidity"
    )

    assert temp.entity_description.device_class == SensorDeviceClass.TEMPERATURE
    assert (
        temp.entity_description.native_unit_of_measurement == UnitOfTemperature.CELSIUS
    )
    assert temp.unique_id == "SERIAL1_temperature"
    assert temp.native_value == 25

    assert hum.entity_description.device_class == SensorDeviceClass.HUMIDITY
    assert hum.entity_description.native_unit_of_measurement == PERCENTAGE
    assert hum.unique_id == "SERIAL1_humidity"
    assert hum.native_value == 45


def test_native_value_none_when_missing(coordinator):
    device_registry: DeviceRegistry = coordinator.data["device_registry"]
    device = device_registry.fetch_device("SERIAL1")
    device["entities"]["Temperature Sensor"]["sensors"].pop("temperature")
    device_registry.register_device(device)

    entity = SectorAlarmSensor(
        coordinator=coordinator,
        serial_no="SERIAL1",
        entity_description=Mock(key="temperature"),
        device_name="Smoke Detector Entrance",
        device_model="Smoke Detector",
        entity_model="Temperature Sensor",
    )

    assert entity.native_value is None


async def test_async_setup_entry_no_entities(hass: HomeAssistant):
    device_registry = DeviceRegistry()
    coordinator = Mock(spec=DataUpdateCoordinator)
    coordinator.data = {"device_registry": device_registry}
    coordinator.name = _DEVICE_COORDINATOR_NAME

    entry = Mock()
    entry.runtime_data = {RUNTIME_DATA.DEVICE_COORDINATORS: [coordinator]}

    add = Mock()

    await async_setup_entry(hass, entry, add)

    add.assert_not_called()


async def test_changed_by_and_channel_sensors(hass: HomeAssistant):
    device_registry = DeviceRegistry()
    device_registry.register_device(
        {
            "serial_no": "PANEL1",
            "name": "Alarm Panel",
            "model": "Alarm panel",
            "entities": {
                "Alarm panel": {
                    "name": "Alarm Control Panel",
                    "model": "Alarm panel",
                    "coordinator_name": _DEVICE_COORDINATOR_NAME,
                    "changed_by": "John Doe",
                    "changed_by_channel": "",
                    "sensors": {},
                }
            },
        }
    )
    coordinator = Mock(spec=DataUpdateCoordinator)
    coordinator.data = {"device_registry": device_registry}
    coordinator.name = _DEVICE_COORDINATOR_NAME

    entry = Mock()
    entry.runtime_data = {RUNTIME_DATA.DEVICE_COORDINATORS: [coordinator]}

    entities = []

    def async_add_entities(new_entities, update_before_add=False):
        entities.extend(new_entities)

    await async_setup_entry(hass, entry, async_add_entities)

    assert len(entities) == 2

    changed_by = next(e for e in entities if isinstance(e, SectorAlarmChangedBySensor))
    assert changed_by.native_value == "John Doe"
    assert changed_by.extra_state_attributes == {
        "serial_number": "PANEL1",
        "channel": "",
    }

    channel = next(
        e for e in entities if isinstance(e, SectorAlarmChangedByChannelSensor)
    )
    assert channel.native_value == "keypad"


@pytest.mark.parametrize(
    ("raw_channel", "expected"),
    [
        ("App", "app"),
        ("KEYTAG_CHANNEL", "keytag_channel"),
        ("keypad", "keypad"),
        ("", "keypad"),
        (None, None),
        ("unknown_source", None),
    ],
)
def test_changed_by_channel_sensor_normalization(raw_channel, expected):
    device_registry = DeviceRegistry()
    device_registry.register_device(
        {
            "serial_no": "PANEL1",
            "name": "Alarm Panel",
            "model": "Alarm panel",
            "entities": {
                "Alarm panel": {
                    "name": "Alarm Control Panel",
                    "model": "Alarm panel",
                    "coordinator_name": _DEVICE_COORDINATOR_NAME,
                    "changed_by": "John Doe",
                    "changed_by_channel": raw_channel,
                    "sensors": {},
                }
            },
        }
    )
    coordinator = Mock(spec=DataUpdateCoordinator)
    coordinator.data = {"device_registry": device_registry}

    sensor = SectorAlarmChangedByChannelSensor(
        coordinator, "PANEL1", "Alarm Panel", "Alarm panel", "Alarm panel"
    )
    assert sensor.native_value == expected


def test_alarm_control_panel_changed_by_and_extra_state_attributes():
    device_registry = DeviceRegistry()
    device_registry.register_device(
        {
            "serial_no": "PANEL1",
            "name": "Alarm Panel",
            "model": "Alarm panel",
            "entities": {
                "Alarm panel": {
                    "name": "Alarm Control Panel",
                    "model": "Alarm panel",
                    "coordinator_name": _DEVICE_COORDINATOR_NAME,
                    "changed_by": "Jane Doe",
                    "changed_by_channel": "App",
                    "panel_quick_arm": False,
                    "panel_partial_arm": True,
                    "sensors": {"online": True, "alarm_status": 1},
                }
            },
        }
    )
    coordinator = Mock(spec=DataUpdateCoordinator)
    coordinator.data = {"device_registry": device_registry}

    entry = Mock()
    entry.options = {CONF_IGNORE_QUICK_ARM: False}

    panel = SectorAlarmControlPanel(
        coordinator, entry, "PANEL1", "Alarm Panel", "Alarm panel", "Alarm panel"
    )
    assert panel.changed_by == "Jane Doe"
    assert panel.extra_state_attributes == {
        "serial_number": "PANEL1",
        "changed_by_channel": "App",
    }
