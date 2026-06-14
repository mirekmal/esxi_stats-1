"""Sensor platform for esxi_stats."""
import logging
from string import capwords
from datetime import timedelta
from homeassistant.core import callback
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import (
    DOMAIN,
    DOMAIN_DATA,
    DEFAULT_NAME,
    DEFAULT_OPTIONS,
    MAP_TO_MEASUREMENT,
    SIGNAL_VM_INVENTORY_CHANGED,
)

SCAN_INTERVAL = timedelta(seconds=15)

_LOGGER = logging.getLogger(__name__)


async def async_setup_platform(
    hass, config, async_add_entities, discovery_info=None
):  # pylint: disable=unused-argument
    """Set up sensor platform."""
    for cond in hass.data[DOMAIN_DATA]["monitored_conditions"]:
        for obj in hass.data[DOMAIN_DATA][cond]:
            async_add_entities([ESXiSensor(hass, discovery_info, cond, obj)], True)


async def async_setup_entry(hass, config_entry, async_add_devices):
    """Set up sensor platform."""
    config = config_entry.data
    entry_id = config_entry.entry_id
    sensors = []

    for cond in hass.data[DOMAIN_DATA][entry_id]["monitored_conditions"]:
        for obj in hass.data[DOMAIN_DATA][entry_id][cond]:
            if cond == "vm":
                sensors.extend(_create_vm_sensors(hass, config, obj, config_entry))
            elif cond == "datastore":
                sensors.append(ESXiSensor(hass, config, cond, obj, config_entry))
                datastore_data = hass.data[DOMAIN_DATA][entry_id][cond][obj]
                for attr_key in (
                    "free_space_gb",
                    "used_space_gb",
                    "host_overhead_gb",
                ):
                    if attr_key in datastore_data:
                        sensors.append(
                            ESXiSensor(
                                hass, config, cond, obj, config_entry, attr_key
                            )
                        )
            elif cond == "vmhost":
                # Create individual sensors for each host attribute
                host_data = hass.data[DOMAIN_DATA][entry_id][cond][obj]
                for attr_key, attr_value in host_data.items():
                    if attr_key not in ["original_name"]:  # Skip internal fields
                        sensors.append(ESXiSensor(hass, config, cond, obj, config_entry, attr_key))
            elif cond == "license":
                # License entities go to their respective host devices, except vCenter license
                if obj == "vcenter_license":
                    # vCenter license stays under ESXi Stats device
                    sensors.append(ESXiSensor(hass, config, cond, obj, config_entry))
                else:
                    # Host licenses go to their respective host devices
                    sensors.append(ESXiSensor(hass, config, cond, obj, config_entry))
            else:
                # Datastore and other entities stay under ESXi Stats device
                sensors.append(ESXiSensor(hass, config, cond, obj, config_entry))

    async_add_devices(sensors, True)

    known_vms = set(hass.data[DOMAIN_DATA][entry_id]["vm"])

    @callback
    def async_handle_vm_inventory(vm_names, removed_vm_names):
        """Apply VM inventory changes after platform setup."""
        known_vms.difference_update(removed_vm_names)
        new_vms = set(vm_names) - known_vms
        entities = []
        for vm_name in sorted(new_vms):
            entities.extend(_create_vm_sensors(hass, config, vm_name, config_entry))
        if entities:
            async_add_devices(entities, True)
            known_vms.update(new_vms)

    config_entry.async_on_unload(
        async_dispatcher_connect(
            hass,
            f"{SIGNAL_VM_INVENTORY_CHANGED}_{entry_id}",
            async_handle_vm_inventory,
        )
    )


def _create_vm_sensors(hass, config, vm_name, config_entry):
    """Create all native sensors for one VM."""
    vm_data = hass.data[DOMAIN_DATA][config_entry.entry_id]["vm"][vm_name]
    return [
        ESXiSensor(hass, config, "vm", vm_name, config_entry, attr_key)
        for attr_key in vm_data
        if attr_key not in {
            "uuid",
            "vm_name",
            "display_color",
            "_datastore_usage_gb",
        }
    ]


class ESXiSensor(Entity):
    """ESXi_stats Sensor class."""

    def __init__(self, hass, config, cond, obj, config_entry=None, attribute_key=None):
        """Init."""
        self.hass = hass
        self._attr = {}
        self._data = {}
        self._measurement = ""
        self._config_entry = config_entry
        self._state = None
        self.config = config
        self._attribute_key = attribute_key  # For individual attribute sensors

        # If configured via yaml, set options to defaults
        # This is likely a temporary fix because yaml config will likely be removed
        if config_entry is not None:
            self._entry_id = config_entry.entry_id
            self._options = config_entry.options
        else:
            self._entry_id = None
            self._options = DEFAULT_OPTIONS
        self._cond = cond
        self._obj = obj

    def update(self):
        """Update the sensor."""
        self.hass.data[DOMAIN_DATA][self._entry_id]["client"].update_data()
        self._data = self.hass.data[DOMAIN_DATA][self._entry_id][self._cond].get(
            self._obj, {}
        )

        if not self._data:
            self._state = None
            self._measurement = (
                measure_format(self._attribute_key) if self._attribute_key else ""
            )
            self._attr = {}
            return

        if self._attribute_key:
            # For individual attribute sensors, state is the attribute value
            self._state = self._data.get(self._attribute_key, "Unknown")
            self._measurement = measure_format(self._attribute_key)
            if self._cond == "vm":
                self._attr = {
                    "vm_name": self._data.get("vm_name", self._obj),
                    "display_color": self._data.get("display_color"),
                }
            else:
                self._attr = {}
        else:
            # For legacy sensors (datastore, vCenter license), use configured state
            if self._options[self._cond] not in self._data.keys():
                self._state = "Error"
                self._measurement = ""
                _LOGGER.error(
                    "State is set to incorrect key. Check Options in Integration UI"
                )
            else:
                self._state = self._data[self._options[self._cond]]
                self._measurement = measure_format(self._options[self._cond])

            # Set attributes for legacy sensors
            for key, value in self._data.items():
                if key != "uuid":
                    self._attr[key] = value

    @property
    def unique_id(self):
        """Return a unique ID to use for this sensor."""
        if self._attribute_key:
            return "{}_{}_{}_{}_{}_{}".format(
                self.config["host"].replace(".", "_"), self._entry_id, self._cond, self._obj, "attr", self._attribute_key
            )
        else:
            return "{}_{}_{}_{}".format(
                self.config["host"].replace(".", "_"), self._entry_id, self._cond, self._obj
            )

    @property
    def should_poll(self):
        """Return the name of the sensor."""
        return True

    @property
    def name(self):
        """Return the name of the sensor."""
        if self._attribute_key:
            # For individual attribute sensors, use cleaner names
            if self._cond == "vm":
                vm_name = self._data.get("vm_name", self._obj)
                return f"{vm_name} {capwords(self._attribute_key.replace('_', ' '))}"
            elif self._cond == "vmhost":
                return f"{self._obj.replace('_', ' ').title()} {capwords(self._attribute_key.replace('_', ' '))}"
            else:
                return f"{self._obj} {capwords(self._attribute_key.replace('_', ' '))}"
        else:
            # Legacy naming for datastore and vCenter license - make more user-friendly
            if self._cond == "datastore":
                return f"{DEFAULT_NAME} Datastore {self._obj.replace('_', ' ').title()}"
            elif self._cond == "license":
                if self._obj == "vcenter_license":
                    return f"{DEFAULT_NAME} vCenter License"
                else:
                    return f"{DEFAULT_NAME} License {self._obj.replace('_license', '').replace('_', ' ').title()}"
            else:
                return f"{DEFAULT_NAME} {self._cond.title()} {self._obj.replace('_', ' ').title()}"

    @property
    def state(self):
        """Return the state of the sensor."""
        return self._state

    @property
    def available(self):
        """Return whether the source object is in the latest inventory."""
        return bool(self._data)

    @property
    def unit_of_measurement(self):
        """Return the unit the value is expressed in."""
        return self._measurement

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        return self._attr

    @property
    def device_info(self):
        """Return device info for this sensor."""
        if self._config_entry is None:
            identifier = {(DOMAIN, self.config["host"].replace(".", "_"))}
            device_name = "ESXi Stats"
            manufacturer = "VMware, Inc."
        else:
            if self._cond == "vm":
                # VM sensors go to VM device
                vm_data = self._data
                vm_name = vm_data.get("vm_name", self._obj)
                identifier = {(DOMAIN, f"vm_{self._obj}")}
                device_name = f"VM: {vm_name}"
                manufacturer = "VMware Virtual Machine"
            elif self._cond == "vmhost":
                # Host sensors go to host device
                host_data = self._data
                host_name = host_data.get("original_name", self._obj)
                identifier = {(DOMAIN, f"host_{self._obj}")}
                device_name = f"ESXi Host: {host_name}"
                manufacturer = "VMware ESXi"
            elif self._cond == "license" and self._obj != "vcenter_license":
                # Host license sensors go to their respective host device
                # Extract host name from license entity name
                host_name = self._obj.replace("_license", "").replace("_", " ").title()
                identifier = {(DOMAIN, f"host_{self._obj.replace('_license', '')}")}
                device_name = f"ESXi Host: {host_name}"
                manufacturer = "VMware ESXi"
            else:
                # Everything else stays under ESXi Stats device
                identifier = {(DOMAIN, self._config_entry.entry_id)}
                device_name = "ESXi Stats"
                manufacturer = "VMware, Inc."

        return {
            "identifiers": identifier,
            "name": device_name,
            "manufacturer": manufacturer,
        }


def measure_format(input):
    """Return measurement in readable form."""
    if input in MAP_TO_MEASUREMENT.keys():
        return MAP_TO_MEASUREMENT[input]
    else:
        return capwords(input.replace("_", " "))
