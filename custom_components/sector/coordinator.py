"""Sector Alarm coordinator."""

import copy
import logging
from datetime import datetime, timedelta
from typing import Any, override
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.recorder import get_instance
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from .api_model import (
    HouseCheck,
    Lock,
    LogRecords,
    PanelInfo,
    PanelStatus,
    SmartPlug,
    Temperature,
)
from .client import (
    ApiError,
    APIResponse,
    AuthenticationError,
    LoginError,
    SectorAlarmAPI,
)
from .const import CONF_PANEL_ID, RUNTIME_DATA
from .endpoints import DataEndpointType

_LOGGER = logging.getLogger(__name__)

# Make sure the SectorAlarmConfigEntry type is present
type SectorAlarmConfigEntry = ConfigEntry[
    dict[
        RUNTIME_DATA,
        Any,
    ]
]


class DeviceRegistry:
    def __init__(self) -> None:
        self._devices: dict[str, Any] = {}

    def register_device(self, device: dict[str, Any]):
        serial_no = device["serial_no"]
        new_entities = (
            self._devices.get(serial_no, {}).get("entities", {})
        ) | device.get("entities", {})
        new_device = copy.deepcopy(device)
        new_device["entities"] = new_entities
        self._devices[serial_no] = new_device

    def fetch_device(self, serial: str) -> dict[str, Any]:
        device = self._devices.get(serial)
        return copy.deepcopy(device) if device else {}

    def fetch_devices(self) -> dict[str, Any]:
        return copy.deepcopy(self._devices)

    def fetch_devices_by_coordinator(self, coordinator_name: str) -> dict[str, Any]:
        devices: dict[str, Any] = copy.deepcopy(self._devices)

        for device in devices.values():
            coordinator_entities = {}
            for entity_model, entity in device.get("entities", {}).items():
                if coordinator_name == entity.get("coordinator_name"):
                    coordinator_entities[entity_model] = entity
            device["entities"] = coordinator_entities

        return devices

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, DeviceRegistry):
            return NotImplemented
        return self._devices == other._devices

    def __repr__(self) -> str:
        return f"DeviceRegistry(devices={self._devices})"


class SectorBaseDataUpdateCoordinator(DataUpdateCoordinator):
    """Base class for Sector Alarm Data Update Coordinators."""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: SectorAlarmConfigEntry,
        sector_api: SectorAlarmAPI,
        name: str,
        update_interval: timedelta,
    ) -> None:
        self._hass = hass
        self.sector_api = sector_api
        self.panel_id = config_entry.data[CONF_PANEL_ID]
        self._update_error_counter: int = 0
        super().__init__(
            hass=hass,
            logger=_LOGGER,
            config_entry=config_entry,
            name=name,
            update_interval=update_interval,
        )

    def _increment_update_error_counter(self):
        self._update_error_counter += 1

    def _reset_update_error_counter(self):
        self._update_error_counter = 0

    def is_healthy(self) -> bool:
        """Determine if the coordinator is healthy based on error count."""
        return self._update_error_counter < 3


class SectorPanelInfoDataUpdateCoordinator(SectorBaseDataUpdateCoordinator):
    def __init__(
        self,
        hass: HomeAssistant,
        entry: SectorAlarmConfigEntry,
        sector_api: SectorAlarmAPI,
    ) -> None:
        super().__init__(
            hass=hass,
            config_entry=entry,
            sector_api=sector_api,
            name="SectorPanelInfoDataUpdateCoordinator",
            update_interval=timedelta(minutes=5),
        )

    @override
    async def _async_setup(self):
        await self._fetch_data()

    @override
    async def _async_update_data(self) -> dict[str, Any]:
        return await self._fetch_data()

    async def _fetch_data(self) -> dict[str, Any]:
        try:
            response = await self.sector_api.get_panel_info()
            if not response.is_ok():
                raise UpdateFailed(
                    f"Failed to retrieve panel information for panel '{self.panel_id}' (HTTP {response.response_code} - {response.response_data})"
                )
            if not response.is_json():
                raise UpdateFailed(
                    f"Failed to retrieve panel information for panel '{self.panel_id}' (response data is not JSON '{response.response_data}')"
                )
            panel_info: PanelInfo = response.response_data
            if panel_info is None:
                raise UpdateFailed(
                    f"Failed to retrieve panel information for panel '{self.panel_id}' (no data returned from API)"
                )

            self._reset_update_error_counter()
            return {"panel_info": panel_info}

        except LoginError as error:
            self._increment_update_error_counter()
            raise ConfigEntryAuthFailed from error
        except AuthenticationError as error:
            self._increment_update_error_counter()
            raise UpdateFailed(str(error)) from error
        except ApiError as error:
            self._increment_update_error_counter()
            raise UpdateFailed(str(error)) from error


class SectorDeviceDataUpdateCoordinator(SectorBaseDataUpdateCoordinator):
    def __init__(
        self,
        hass: HomeAssistant,
        entry: SectorAlarmConfigEntry,
        sector_api: SectorAlarmAPI,
        panel_info_coordinator: SectorPanelInfoDataUpdateCoordinator,
        device_registry: DeviceRegistry,
        coordinator_name: str,
        optional_endpoints: set[DataEndpointType] = set(),
        mandatory_endpoints: set[DataEndpointType] = set(),
        update_interval: timedelta = timedelta(seconds=60),
    ) -> None:
        super().__init__(
            hass=hass,
            sector_api=sector_api,
            config_entry=entry,
            name=coordinator_name,
            update_interval=update_interval,
        )
        self._panel_info_coordinator = panel_info_coordinator
        self._panel_info_coordinator.async_add_listener(self._handle_parent_update)
        self._data_endpoints: set[DataEndpointType] = set()
        self._event_logs: dict[str, Any] = {}
        self._optional_endpoints = optional_endpoints.copy()
        self._mandatory_endpoints = mandatory_endpoints.copy()
        self._device_registry = device_registry
        self._device_proccessor = _DeviceProcessor(self._hass, self.panel_id, self.name)

    @callback
    def _handle_parent_update(self):
        # currently does nothing
        pass

    @override
    async def _async_setup(self):
        try:
            panel_info: PanelInfo = self._panel_info_coordinator.data["panel_info"]
            if panel_info is None:
                raise UpdateFailed(
                    f"Failed to retrieve panel information for panel '{self.panel_id}' (no data returned from coordinator)"
                )

            is_legacy: bool = "UseLegacyHomeScreen" in panel_info.get(
                "Capabilities", []
            )

            locks: list[Lock] = panel_info.get("Locks", {})
            plugs: list[SmartPlug] = panel_info.get("Smartplugs", {})
            temperatures_legacy: list[Temperature] = panel_info.get("Temperatures", {})

            discard_list: list[DataEndpointType] = []
            if len(locks) == 0:
                discard_list.append(DataEndpointType.LOCK_STATUS)
            if len(plugs) == 0:
                discard_list.append(DataEndpointType.SMART_PLUG_STATUS)
            if not is_legacy or len(temperatures_legacy) == 0:
                discard_list.append(DataEndpointType.TEMPERATURE_LEGACY)

            # Legacy do not support HouseCheck devices
            if is_legacy:
                discard_list.extend(
                    endpoint
                    for endpoint in self._optional_endpoints
                    if endpoint._is_house_check_endpoint
                )

            for unsupported in discard_list:
                self._optional_endpoints.discard(unsupported)

            # Scan and build supported endpoints from non-panel-info endpoints
            api_data: dict[
                DataEndpointType, APIResponse
            ] = await self.sector_api.retrieve_all_data(self._optional_endpoints)
            for endpoint_type, response in api_data.items():
                if not endpoint_type.is_house_check_endpoint:
                    continue
                if response.response_code in (404, 400):
                    discard_list.append(endpoint_type)
                    if response.response_code == 400:
                        _LOGGER.error(
                            f"API Request for {endpoint_type} failed with HTTP BAD_REQUEST(400): data={str(response.response_data)}"
                        )
                elif not response.is_ok() or not response.is_json():
                    raise UpdateFailed(
                        f"Failed to fetch data from {endpoint_type}: data={str(response.response_data)}"
                    )

            for unsupported in discard_list:
                self._optional_endpoints.discard(unsupported)
                api_data.pop(unsupported, None)

            self._data_endpoints = self._mandatory_endpoints | self._optional_endpoints
            _LOGGER.debug("Supported endpoint types: %s", self._data_endpoints)

            # Extraire les logs dès le démarrage initial pour populer changed_by et changed_by_channel
            if DataEndpointType.LOGS in api_data:
                self._event_logs = await self._device_proccessor.process_event_logs(
                    api_data, self._device_registry.fetch_devices()
                )

            # Process devices
            devices = self._device_proccessor.process_devices(
                panel_info, api_data, self._device_registry.fetch_devices()
            )
            for device in devices.values():
                self._device_registry.register_device(device)

            self.data = {"device_registry": self._device_registry, "logs": self._event_logs}
        except LoginError as error:
            raise ConfigEntryAuthFailed from error
        except AuthenticationError as error:
            raise UpdateFailed(str(error)) from error
        except ApiError as error:
            raise UpdateFailed(str(error)) from error

    @override
    async def _async_update_data(self) -> dict[str, Any]:
        try:
            registered_devices: dict[str, Any] = self._device_registry.fetch_devices()
            panel_info: PanelInfo = self._panel_info_coordinator.data["panel_info"]
            if panel_info is None:
                raise UpdateFailed(
                    f"Failed to retrieve panel information for panel '{self.panel_id}' (no data returned from coordinator)"
                )

            api_data: dict[
                DataEndpointType, APIResponse
            ] = await self.sector_api.retrieve_all_data(self._data_endpoints)
            _LOGGER.debug("API ALL DATA: %s", str(api_data))

            # Process logs for event handling first to update changed_by and changed_by_channel
            self._event_logs = await self._device_proccessor.process_event_logs(
                api_data, registered_devices
            )

            # Process devices
            devices = self._device_proccessor.process_devices(
                panel_info, api_data, registered_devices
            )

            self._reset_update_error_counter()
            for device in devices.values():
                self._device_registry.register_device(device)
            return {
                "device_registry": self._device_registry,
                "logs": self._event_logs,
            }

        except LoginError as error:
            self._increment_update_error_counter()
            raise ConfigEntryAuthFailed from error
        except AuthenticationError as error:
            self._increment_update_error_counter()
            raise UpdateFailed(str(error)) from error
        except ApiError as error:
            self._increment_update_error_counter()
            raise UpdateFailed(str(error)) from error

    def get_device_info(self, serial):
        """Fetch device information by serial number."""
        return self.data["devices"].get(
            serial, {"name": "Unknown Device", "model": "Unknown Model"}
        )

    async def get_last_event_timestamp(self, device_name):
        """Get last event timestamp for a device."""
        from homeassistant.components.recorder import history

        entity_id = f"event.{device_name}_event_log"
        end_time = datetime.now(dt_util.UTC)
        start_time = end_time - timedelta(days=1)

        history_data = await get_instance(self.hass).async_add_executor_job(
            history.state_changes_during_period,
            self.hass,
            start_time,
            end_time,
            entity_id,
        )

        if history_data.get(entity_id):
            latest_state = history_data[entity_id][-1]
            _LOGGER.debug("SECTOR_EVENT: Latest known state: %s", latest_state)
            return datetime.fromisoformat(latest_state.last_changed.isoformat())

        return None

    def get_processed_events(self) -> dict:
        """Return processed event logs grouped by device."""
        return self._event_logs


class _DeviceProcessor:
    def __init__(
        self,
        hass: HomeAssistant,
        panel_id: str,
        coordinator_name: str,
    ) -> None:
        self._hass = hass
        self._panel_id = panel_id
        self._coordinator_name = coordinator_name
        self._last_disarmed_by: str | None = getattr(self, "_last_disarmed_by", None)
        self._last_disarmed_channel: str | None = getattr(self, "_last_disarmed_channel", None)

    def _count_failed_entity(
        self, endpoint_type: DataEndpointType, devices: dict[str, Any]
    ):
        """Increment the failed_update_count counter for devices of a specific type."""
        for device in devices.values():
            for entity_model, entity in device.get("entities", {}).items():
                if entity_model == endpoint_type.value:
                    fail_count: int = entity.get("failed_update_count", 0)
                    entity["failed_update_count"] = fail_count + 1

    def process_devices(
        self,
        panel_info: PanelInfo,
        api_data: dict[DataEndpointType, APIResponse],
        devices: dict[str, Any],
    ) -> dict[str, Any]:
        """Process device data from the API, including humidity, closed, and alarm sensors."""
        proccess_time = datetime.now(tz=dt_util.UTC)
        for endpoint_type, endpoint_data in api_data.items():
            # Skip logs processing here
            if endpoint_type in [DataEndpointType.LOGS]:
                continue

            _LOGGER.debug("Processing category: %s", endpoint_type)

            if not endpoint_data.is_ok():
                _LOGGER.warning(
                    f"Unable to process data for category '{endpoint_type}' due to API error: data={endpoint_data!s}"
                )
                self._count_failed_entity(endpoint_type, devices)
                continue

            if not endpoint_data.is_json():
                _LOGGER.warning(
                    f"Unable to process data for category '{endpoint_type}' due to unexpected response type: data={endpoint_data!s}"
                )
                self._count_failed_entity(endpoint_type, devices)
                continue

            response_data = endpoint_data.response_data
            if endpoint_type == DataEndpointType.PANEL_STATUS:
                self.process_alarm_panel(
                    endpoint_type, panel_info, response_data, proccess_time, devices
                )
            elif endpoint_type == DataEndpointType.LOCK_STATUS:
                self.process_locks(
                    endpoint_type, panel_info, response_data, proccess_time, devices
                )
            elif endpoint_type == DataEndpointType.SMART_PLUG_STATUS:
                self.process_smart_plugs(
                    endpoint_type, response_data, proccess_time, devices
                )
            elif endpoint_type == DataEndpointType.TEMPERATURE_LEGACY:
                self.process_legacy_temperatures(
                    endpoint_type, response_data, proccess_time, devices
                )
            else:
                self.process_housecheck_devices(
                    endpoint_type, response_data, proccess_time, devices
                )

        return devices

    def process_alarm_panel(
        self,
        endpoint_type: DataEndpointType,
        panel_info: PanelInfo,
        panel_status_data: PanelStatus,
        proccess_time: datetime,
        devices: dict,
    ) -> None:
        """Process alarm panel status data and add to devices registry."""
        serial_no = self._panel_id

        existing_device = devices.get(serial_no, {})
        existing_entity = existing_device.get("entities", {}).get(endpoint_type.value, {})

        changed_by = (
            self._last_disarmed_by 
            if self._last_disarmed_by is not None 
            else existing_entity.get("changed_by")
        )
        changed_by_channel = (
            self._last_disarmed_channel 
            if self._last_disarmed_channel is not None 
            else existing_entity.get("changed_by_channel")
        )

        entity = {
            "name": "Alarm Control Panel",
            "sensors": {
                "online": panel_status_data.get("IsOnline"),
                "alarm_status": panel_status_data.get("Status"),
            },
            "changed_by": changed_by,
            "changed_by_channel": changed_by_channel,
            "panel_code_length": panel_info.get("PanelCodeLength", 0),
            "panel_quick_arm": panel_info.get("QuickArmEnabled", False),
            "panel_partial_arm": panel_info.get("CanPartialArm", False),
            "model": f"{endpoint_type.value}",
            "coordinator_name": self._coordinator_name,
            "last_updated": proccess_time.isoformat(),
        }

        devices[serial_no] = {
            "name": "Alarm Control Panel",
            "serial_no": serial_no,
            "model": f"{endpoint_type.value}",
            "entities": {endpoint_type.value: entity},
        }
        _LOGGER.debug(
            "Processed alarm panel with Serial %s: %s",
            serial_no,
            entity,
        )

    def process_legacy_temperatures(
        self,
        endpoint_type: DataEndpointType,
        temps_data: list[Temperature],
        proccess_time: datetime,
        devices: dict,
    ) -> None:
        """Process legacy temperatures"""
        for temp in temps_data:
            serial_no = temp.get("SerialNo") or temp.get("Serial")
            if not serial_no:
                _LOGGER.warning("Temperature sensor is missing Serial: %s", temp)
                continue

            entity = {
                "name": temp.get("Label"),
                "sensors": {
                    "temperature": temp.get("Temperature"),
                },
                "model": f"{endpoint_type.value}",
                "coordinator_name": self._coordinator_name,
                "last_updated": proccess_time.isoformat(),
            }

            existing_device = devices.get(serial_no)
            if not existing_device or endpoint_type._is_device:
                existing_entities = (
                    existing_device["entities"] if existing_device else {}
                )
                existing_entities[endpoint_type.value] = entity
                devices[serial_no] = {
                    "name": temp.get("Label"),
                    "serial_no": serial_no,
                    "model": f"{endpoint_type.value}",
                    "entities": existing_entities,
                }
            else:
                existing_device["entities"][endpoint_type.value] = entity
                devices[serial_no] = existing_device

            _LOGGER.debug(
                "Processed temperature sensor with serial_no %s: %s",
                serial_no,
                entity,
            )

    def process_smart_plugs(
        self,
        endpoint_type: DataEndpointType,
        smart_plug_data: list[SmartPlug],
        proccess_time: datetime,
        devices: dict,
    ) -> None:
        """Process smart plugs data and add to devices dictionary."""
        for smart_plug in smart_plug_data:
            serial_no = smart_plug.get("SerialNo") or smart_plug.get("Serial")
            plug_id = smart_plug.get("Id")
            if not serial_no or not plug_id:
                _LOGGER.warning("Smart Plug is missing SerialNo or ID: %s", smart_plug)
                continue

            entity = {
                "name": smart_plug.get("Label"),
                "id": plug_id,
                "sensors": {"plug_status": smart_plug.get("Status")},
                "model": f"{endpoint_type.value}",
                "coordinator_name": self._coordinator_name,
                "last_updated": proccess_time.isoformat(),
            }

            existing_device = devices.get(serial_no)
            if not existing_device or endpoint_type._is_device:
                existing_entities = (
                    existing_device["entities"] if existing_device else {}
                )
                existing_entities[endpoint_type.value] = entity
                devices[serial_no] = {
                    "name": smart_plug.get("Label"),
                    "serial_no": serial_no,
                    "model": f"{endpoint_type.value}",
                    "entities": existing_entities,
                }
            else:
                existing_device["entities"][endpoint_type.value] = entity
                devices[serial_no] = existing_device

            _LOGGER.debug("Processed smart plug with Serial %s: %s", serial_no, entity)

    def process_locks(
        self,
        endpoint_type: DataEndpointType,
        panel_info: PanelInfo,
        locks_data: list[Lock],
        proccess_time: datetime,
        devices: dict,
    ) -> None:
        """Process lock data and add to devices dictionary."""
        for lock in locks_data:
            serial_no = lock.get("SerialNo") or lock.get("Serial")
            if not serial_no:
                _LOGGER.warning("Lock is missing Serial: %s", lock)
                continue

            name = lock.get("Label")
            lock_status = lock.get("Status")
            low_battery = lock.get("BatteryLow")

            entity = {
                "name": name,
                "sensors": {
                    "lock_status": lock_status,
                    **({"low_battery": low_battery} if low_battery is not None else {}),
                },
                "panel_code_length": panel_info.get("PanelCodeLength", 0),
                "model": f"{endpoint_type.value}",
                "coordinator_name": self._coordinator_name,
                "last_updated": proccess_time.isoformat(),
            }

            existing_device = devices.get(serial_no)
            if not existing_device or endpoint_type._is_device:
                existing_entities = (
                    existing_device["entities"] if existing_device else {}
                )
                existing_entities[endpoint_type.value] = entity
                devices[serial_no] = {
                    "name": name,
                    "serial_no": serial_no,
                    "model": f"{endpoint_type.value}",
                    "entities": existing_entities,
                }
            else:
                existing_device["entities"][endpoint_type.value] = entity
                devices[serial_no] = existing_device

            _LOGGER.debug("Processed lock with serial_no %s: %s", serial_no, entity)

    def process_housecheck_devices(
        self,
        endpoint_type: DataEndpointType,
        category_data: HouseCheck,
        proccess_time: datetime,
        devices: dict,
    ) -> None:
        """Process devices within a specific category and add them to devices dictionary."""
        if "Floors" in category_data:
            for floor in category_data.get("Floors", []):
                for room in floor.get("Rooms", []):
                    for device in room.get("Devices", []):
                        self._process_housecheck_device(
                            endpoint_type,
                            device, # type: ignore
                            proccess_time,
                            devices,
                        )
        # Components are the device entity (children)
        elif "Sections" in category_data:
            for section in category_data.get("Sections", []):
                for place in section.get("Places", []):
                    for component in place.get("Components", []):
                        self._process_housecheck_device(
                            endpoint_type,
                            component, # type: ignore
                            proccess_time,
                            devices,
                        )
        else:
            _LOGGER.debug("Category %s does not contain Sections", endpoint_type)

    def _process_housecheck_device(
        self,
        endpoint_type: DataEndpointType,
        device_data: dict[Any, Any],
        proccess_time: datetime,
        devices: dict,
    ):
        serial_no = (
            device_data.get("SerialNo")
            or device_data.get("SerialString")
            or device_data.get("Serial")
        )

        if serial_no is None:
            _LOGGER.warning("Device data missing SerialNo/Serial: %s", device_data)
            return

        sensors = {}
        closed = device_data.get("Closed")
        if closed is not None:
            sensors["closed"] = closed

        low_battery = device_data.get("LowBattery")
        if low_battery is not None:
            sensors["low_battery"] = low_battery

        battery_low = device_data.get("BatteryLow")
        if battery_low is not None:
            sensors["low_battery"] = battery_low

        alarm = device_data.get("Alarm")
        if alarm is not None:
            sensors["alarm"] = alarm

        temperature = device_data.get("Temperature")
        if temperature is not None:
            sensors["temperature"] = temperature

        humidity = device_data.get("Humidity")
        if humidity is not None:
            sensors["humidity"] = humidity

        if sensors.__len__() == 0:
            _LOGGER.debug(
                "No sensors were found in device data for category '%s'",
                endpoint_type,
            )
            return

        entity = {
            "name": device_data.get("Label") or device_data.get("Name"),
            "sensors": sensors,
            "type": device_data.get("Type", ""),
            "model": f"{endpoint_type.value}",
            "coordinator_name": self._coordinator_name,
            "last_updated": proccess_time.isoformat(),
        }

        # Initialize or update device entry with sensors
        existing_device = devices.get(serial_no)
        existing_device = (
            self._create_synthetic_device_if_applicable(
                endpoint_type, serial_no, device_data
            )
            if not existing_device
            else existing_device
        )

        if not existing_device or endpoint_type._is_device:
            existing_entities = existing_device["entities"] if existing_device else {}
            existing_entities[endpoint_type.value] = entity
            devices[serial_no] = {
                "name": device_data.get("Label") or device_data.get("Name"),
                "serial_no": serial_no,
                "model": f"{endpoint_type.value}",
                "entities": existing_entities,
            }
        else:
            existing_device["entities"][endpoint_type.value] = entity
            devices[serial_no] = existing_device

        _LOGGER.debug(
            "Processed HouseCheck entity: category: %s, entity: %s",
            endpoint_type,
            entity,
        )

    def _create_synthetic_device_if_applicable(
        self,
        endpoint_type: DataEndpointType,
        serial_no: str,
        device_data: dict[Any, Any],
    ) -> dict[str, Any] | None:
        if endpoint_type.is_device:
            return None

        device: dict[str, Any] = {
            "name": device_data.get("Label") or device_data.get("Name"),
            "serial_no": serial_no,
            "entities": {},
        }
        dev_type: str = device_data.get("Type", "").upper()
        if dev_type == "KEYPAD":
            device["model"] = "Keypad"
            return device
        elif dev_type == "SMARTSIREN":
            device["model"] = "Siren"
            return device
        elif dev_type == "CAMERAPIR":
            device["model"] = "Camera"
            return device
        elif endpoint_type in (
            DataEndpointType.HUMIDITY,
            DataEndpointType.TEMPERATURE,
            DataEndpointType.TEMPERATURE_LEGACY,
        ):
            device["model"] = "Climate"
            return device
        return None

    async def process_event_logs(
        self,
        api_data: dict[DataEndpointType, APIResponse],
        devices: dict[str, Any],
    ) -> dict[str, Any]:
        """Process event logs, associating them with the correct lock devices using LockName."""

        endpoint_type = DataEndpointType.LOGS
        if endpoint_type not in api_data:
            return {}

        api_response = api_data[endpoint_type]
        if not api_response.is_ok():
            _LOGGER.warning(
                f"Unable to process data for category '{endpoint_type}' due to API error: data={api_response!s}"
            )
            return {}

        if not api_response.is_json():
            _LOGGER.warning(
                f"Unable to process data for category '{endpoint_type}' due to unexpected response type: data={api_response!s}"
            )
            return {}

        grouped_events = {}
        logs: LogRecords = api_response.response_data

        # Get the user's configured timezone from Home Assistant
        user_time_zone = self._hass.config.time_zone or "UTC"
        try:
            tz: ZoneInfo = ZoneInfo(user_time_zone)
        except Exception:
            _LOGGER.debug("Invalid timezone '%s', defaulting to UTC.", user_time_zone)
            tz: ZoneInfo = ZoneInfo("UTC")

        records = list(reversed(logs.get("Records", [])))
        _LOGGER.debug("Processing %d log records", len(records))

        lock_names = {
            device["name"]: serial_no
            for serial_no, device in devices.items()
            for entity_model in device["entities"]
            if entity_model == DataEndpointType.LOCK_STATUS.value
        }

        for log_entry in records:
            if not isinstance(log_entry, dict):
                _LOGGER.error("Skipping invalid log entry: %s", log_entry)
                continue

            event_type = str(log_entry.get("EventType") or "").lower()
            user = log_entry.get("User")
            channel = log_entry.get("Channel")

            # 1. Capture immédiate du désarmement (indépendamment de lock_name)
            if event_type == "disarmed" and user:
                self._last_disarmed_by = str(user).strip()
                self._last_disarmed_channel = str(channel).strip() if channel else ""
                _LOGGER.debug(
                    "Captured disarm event: user=%s, channel=%s",
                    self._last_disarmed_by,
                    self._last_disarmed_channel,
                )

            # 2. On filtre ensuite pour la suite du traitement propre aux serrures
            lock_name = log_entry.get("LockName")
            timestamp = log_entry.get("Time")

            if not lock_name or not timestamp:
                continue

            try:
                utc_time = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                local_time = utc_time.astimezone(tz)
                timestamp = local_time.isoformat()
            except ValueError:
                _LOGGER.error("Invalid timestamp in log entry: %s", log_entry)
                continue

            serial_no = lock_names.get(lock_name)
            if not serial_no:
                _LOGGER.debug(
                    "Unknown lock name '%s', skipping log entry: %s",
                    lock_name,
                    log_entry,
                )
                continue

            # Check against the latest event from Home Assistant
            latest_log = self._get_latest_log(event_type, lock_name)
            if latest_log:
                try:
                    latest_time = latest_log["time"]
                    if datetime.fromisoformat(timestamp) <= latest_time:
                        _LOGGER.debug(
                            "Skipping event for lock '%s' (serial %s): event is not newer than %s.",
                            lock_name,
                            serial_no,
                            latest_time,
                        )
                        continue
                except Exception as err:
                    _LOGGER.error(
                        "Error comparing timestamps for event: %s. Skipping event.",
                        err,
                    )
                    continue

            formatted_event = f"{lock_name} {event_type.replace('_', ' ')} by {user or 'unknown'} via {channel or 'unknown'}"

            # Group valid events
            grouped_events.setdefault(serial_no, {}).setdefault(event_type, []).append(
                {
                    "time": timestamp,
                    "user": user,
                    "channel": channel,
                    "formatted_event": formatted_event,
                    "model": endpoint_type,
                }
            )

            _LOGGER.debug(
                "Processed event for lock '%s' (serial %s) with type '%s' at %s by %s via %s",
                lock_name,
                serial_no,
                event_type,
                timestamp,
                user or "unknown user",
                channel or "unknown channel",
            )

        _LOGGER.debug("Grouped events by lock: %s", grouped_events)
        return grouped_events

    def _get_latest_log(self, event_type: str, lock_name: str):
        """Retrieve the latest log for a specific event type, optionally by LockName."""
        if not lock_name:
            _LOGGER.debug("Lock name not provided. Unable to fetch latest log.")
            return None

        # Normalize lock_name for consistent naming
        normalized_name = slugify(lock_name)
        entity_id = f"event.{normalized_name}_{normalized_name}_event_log"  # Adjusted format for entity IDs

        # Log the generated entity ID
        _LOGGER.debug("Generated entity ID for lock '%s': %s", lock_name, entity_id)

        state = self._hass.states.get(entity_id)

        if not state or not state.attributes:
            _LOGGER.debug("No state or attributes found for entity '%s'.", entity_id)
            return None

        _LOGGER.debug("Fetched state for entity '%s': %s", entity_id, state)

        # Extract the latest log matching the event type
        latest_event_type = state.state
        latest_time = state.attributes.get("timestamp")

        # Log the latest event type and timestamp
        _LOGGER.debug(
            "Latest event for entity '%s': type=%s, time=%s, attributes=%s",
            entity_id,
            latest_event_type,
            latest_time,
            state.attributes,
        )

        if latest_event_type == event_type and latest_time:
            try:
                parsed_time = datetime.fromisoformat(latest_time)
                _LOGGER.debug(
                    "Parsed latest event time for entity '%s': %s",
                    entity_id,
                    parsed_time,
                )
                return {
                    "event_type": latest_event_type,
                    "time": datetime.fromisoformat(latest_time),
                }
            except ValueError as err:
                _LOGGER.warning(
                    "Invalid timestamp format in entity '%s': %s (%s)",
                    entity_id,
                    latest_time,
                    err,
                )
                return None

        _LOGGER.debug(
            "No matching event found for type '%s' in entity '%s'.",
            event_type,
            entity_id,
        )
        return None