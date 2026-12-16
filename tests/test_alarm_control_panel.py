from collections.abc import Iterable
from typing import Any
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from homeassistant.components.alarm_control_panel.const import (
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers.entity import Entity
from pytest_homeassistant.common import MockConfigEntry

from custom_components.sector.alarm_control_panel import (
    SectorAlarmControlPanel,
    async_setup_entry,
)
from custom_components.sector.client import ApiError, AuthenticationError, LoginError
from custom_components.sector.const import CONF_IGNORE_QUICK_ARM, RUNTIME_DATA
from custom_components.sector.coordinator import DeviceRegistry

_DEVICE_COORDINATOR_NAME = "device-coordinator"


def _create_mock_coordinator(devices: dict[str, dict[str, Any]]) -> MagicMock:
    device_registry = DeviceRegistry()
    for device in devices.values():
        device_registry.register_device(device)

    coordinator = MagicMock()
    coordinator.data = {"device_registry": device_registry}
    coordinator.async_request_refresh = AsyncMock()
    coordinator.sector_api.arm_system = AsyncMock()
    coordinator.sector_api.disarm_system = AsyncMock()
    coordinator.name = _DEVICE_COORDINATOR_NAME
    return coordinator


def _create_config_entry(*, ignore_quick_arm: bool = False) -> MockConfigEntry:
    return MockConfigEntry(
        domain="sector",
        title="Test Panel",
        data={"panel_id": "1234", "username": "abc", "password": "xyz"},
        entry_id="test123",
        options={CONF_IGNORE_QUICK_ARM: ignore_quick_arm},
    )


def _create_device(data: dict[str, Any], serial: str = "PANEL123") -> dict[str, Any]:
    entity_data = {"coordinator_name": _DEVICE_COORDINATOR_NAME, **data}
    return {
        "name": entity_data["name"],
        "model": "Alarm panel",
        "serial_no": serial,
        "entities": {"Alarm panel": entity_data},
    }


def _create_panel(
    data: dict[str, Any] | None = None,
    *,
    ignore_quick_arm: bool = False,
) -> tuple[SectorAlarmControlPanel, MagicMock]:
    panel_data = {
        "name": "Home Alarm",
        "panel_code_length": 4,
        "panel_quick_arm": False,
        "panel_partial_arm": True,
        "sensors": {"online": True, "alarm_status": 1},
    }
    if data:
        panel_data.update(data)

    coordinator = _create_mock_coordinator({"PANEL123": _create_device(panel_data)})
    panel = SectorAlarmControlPanel(
        coordinator,
        _create_config_entry(ignore_quick_arm=ignore_quick_arm),
        "PANEL123",
        "Home Alarm",
        "Alarm panel",
        "Alarm panel",
    )
    panel_for_mocking: Any = panel
    panel_for_mocking.async_write_ha_state = Mock()
    return panel, coordinator


async def test_setup_creates_alarm_panel(hass: HomeAssistant) -> None:
    coordinator = _create_mock_coordinator(
        {
            "PANEL123": _create_device(
                {
                    "name": "Home Alarm",
                    "panel_partial_arm": True,
                    "sensors": {"online": True, "alarm_status": 1},
                }
            ),
            "OTHER123": {
                "name": "Other device",
                "model": "Smart Plug",
                "serial_no": "OTHER123",
                "entities": {"Smart Plug": {}},
            },
        }
    )
    entry = _create_config_entry()
    entry.runtime_data = {RUNTIME_DATA.DEVICE_COORDINATORS: [coordinator]}
    entities: list[Entity] = []

    def add_entities(
        new_entities: Iterable[Entity], update_before_add: bool = False
    ) -> None:
        entities.extend(new_entities)

    await async_setup_entry(hass, entry, add_entities)

    assert len(entities) == 1
    assert isinstance(entities[0], SectorAlarmControlPanel)
    panel = entities[0]
    assert panel.unique_id == "PANEL123_alarm_panel"
    assert panel.supported_features == (
        AlarmControlPanelEntityFeature.ARM_AWAY
        | AlarmControlPanelEntityFeature.ARM_HOME
    )


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (3, AlarmControlPanelState.ARMED_AWAY),
        (2, AlarmControlPanelState.ARMED_HOME),
        (1, AlarmControlPanelState.DISARMED),
        (0, None),
        (99, None),
    ],
)
async def test_alarm_state_maps_status(
    status: int, expected: AlarmControlPanelState | None
) -> None:
    panel, _ = _create_panel(data={"sensors": {"online": True, "alarm_status": status}})

    assert panel.alarm_state == expected

async def test_pending_state_takes_precedence() -> None:
    panel, _ = _create_panel()
    panel._pending_state = AlarmControlPanelState.ARMING

    assert panel.alarm_state == AlarmControlPanelState.ARMING


async def test_quick_arm_configuration() -> None:
    panel, _ = _create_panel(data={"panel_quick_arm": True})
    assert panel.code_arm_required is False
    assert panel._is_valid_arm_code(None)

    ignored_panel, _ = _create_panel(
        data={"panel_quick_arm": True}, ignore_quick_arm=True
    )
    assert ignored_panel.code_arm_required is True
    assert not ignored_panel._is_valid_arm_code(None)


@pytest.mark.parametrize(
    ("method", "api_method", "api_args", "pending"),
    [
        (
            "async_alarm_arm_away",
            "arm_system",
            ("full",),
            AlarmControlPanelState.ARMING,
        ),
        (
            "async_alarm_arm_home",
            "arm_system",
            ("partial",),
            AlarmControlPanelState.ARMING,
        ),
        (
            "async_alarm_disarm",
            "disarm_system",
            (),
            AlarmControlPanelState.DISARMING,
        ),
    ],
)
async def test_alarm_command_success(
    method: str,
    api_method: str,
    api_args: tuple[str, ...],
    pending: AlarmControlPanelState,
) -> None:
    panel, coordinator = _create_panel()

    await getattr(panel, method)("1234")

    getattr(coordinator.sector_api, api_method).assert_awaited_once_with(
        *api_args, code="1234"
    )
    coordinator.async_request_refresh.assert_awaited_once()
    assert panel._pending_state == pending


@pytest.mark.parametrize("method", ["async_alarm_arm_away", "async_alarm_arm_home"])
async def test_arm_rejects_invalid_code(method: str) -> None:
    panel, coordinator = _create_panel()

    with pytest.raises(ServiceValidationError):
        await getattr(panel, method)("123")

    coordinator.sector_api.arm_system.assert_not_awaited()
    assert panel._pending_state is None


async def test_disarm_rejects_invalid_code() -> None:
    panel, coordinator = _create_panel()

    with pytest.raises(ServiceValidationError):
        await panel.async_alarm_disarm("123")

    coordinator.sector_api.disarm_system.assert_not_awaited()
    assert panel._pending_state is None


@pytest.mark.parametrize(
    ("error", "expected_error"),
    [
        (LoginError("login failed"), ConfigEntryAuthFailed),
        (AuthenticationError("bad token"), HomeAssistantError),
        (ApiError("api failed"), HomeAssistantError),
        (RuntimeError("unexpected"), HomeAssistantError),
    ],
)
async def test_arm_error_clears_pending_state(
    error: Exception, expected_error: type[Exception]
) -> None:
    panel, coordinator = _create_panel()
    coordinator.sector_api.arm_system.side_effect = error

    with pytest.raises(expected_error):
        await panel.async_alarm_arm_away("1234")

    assert panel._pending_state is None


async def test_coordinator_update_clears_pending_state() -> None:
    panel, _ = _create_panel()
    panel._pending_state = AlarmControlPanelState.ARMING

    panel._handle_coordinator_update()

    assert panel._pending_state is None
    panel_for_mocking: Any = panel
    panel_for_mocking.async_write_ha_state.assert_called_once()
