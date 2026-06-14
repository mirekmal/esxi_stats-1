"""ESXi Stats Integration."""
import asyncio
import logging
import os
from datetime import datetime, timedelta

from pyVmomi import vim  # pylint: disable=no-name-in-module
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.exceptions import ConfigEntryNotReady
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import Throttle

from homeassistant.const import (
    CONF_HOST,
    CONF_USERNAME,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_VERIFY_SSL,
    __version__ as HAVERSION,
)

from .esxi import (
    esx_connect,
    esx_disconnect,
    check_license,
    get_host_info,
    get_datastore_info,
    get_license_info,
    get_vm_info,
    host_pwr,
    host_pwr_policy,
    vm_pwr,
    vm_snap_take,
    vm_snap_remove,
    list_esxi_hosts,
    list_power_policies,
)

from .const import (
    AVAILABLE_CMND_VM_SNAP,
    AVAILABLE_CMND_VM_POWER,
    AVAILABLE_CMND_HOST_POWER,
    COMMAND,
    DEFAULT_OPTIONS,
    DOMAIN,
    DOMAIN_DATA,
    PLATFORMS,
    REQUIRED_FILES,
    SIGNAL_VM_INVENTORY_CHANGED,
    HOST,
    TARGET_HOST,
    VM,
    VM_MISSING_POLL_LIMIT,
    FORCE,
)
from .inventory import VMInventoryTracker
from .metrics import resource_overhead

_LOGGER = logging.getLogger(__name__)
MIN_TIME_BETWEEN_UPDATES = timedelta(seconds=45)

HOST_PWR_SCHEMA = vol.Schema(
    {
        vol.Required(HOST): cv.string,
        vol.Optional(TARGET_HOST): cv.string,
        vol.Required(COMMAND): cv.string,
        vol.Required(FORCE): cv.boolean,
    }
)
LIST_HOSTS_SCHEMA = vol.Schema(
    {
        vol.Required(HOST): cv.string,
    }
)
LIST_POWER_POLICIES_SCHEMA = vol.Schema(
    {
        vol.Required(HOST): cv.string,
        vol.Optional(TARGET_HOST): cv.string,
    }
)
HOST_PWR_POLICY_SCHEMA = vol.Schema(
    {
        vol.Required(HOST): cv.string,
        vol.Required(COMMAND): cv.string,
        vol.Optional(TARGET_HOST): cv.string,
    }
)
VM_PWR_SCHEMA = vol.Schema(
    {
        vol.Required(HOST): cv.string,
        vol.Required(VM): cv.string,
        vol.Required(COMMAND): cv.string,
    }
)
SNAP_CREATE_SCHEMA = vol.Schema(
    {vol.Required(HOST): cv.string, vol.Required(VM): cv.string}, extra=vol.ALLOW_EXTRA
)
SNAP_REMOVE_SCHEMA = vol.Schema(
    {
        vol.Required(HOST): cv.string,
        vol.Required(VM): cv.string,
        vol.Required(COMMAND): cv.string,
    }
)
CONFIG_SCHEMA = vol.Schema(
    {DOMAIN: vol.Schema({}, extra=vol.ALLOW_EXTRA)}, extra=vol.ALLOW_EXTRA
)


async def async_setup_entry(hass, config_entry):
    """Set up this integration using UI."""
    conf = hass.data.get(DOMAIN_DATA)
    if config_entry.source == config_entries.SOURCE_IMPORT:
        if conf is None:
            hass.async_create_task(
                hass.config_entries.async_remove(config_entry.entry_id)
            )
        # This is using YAML for configuration
        return False

    # check all required files
    file_check = await hass.async_add_executor_job(check_files, hass)
    if not file_check:
        return False

    config = {DOMAIN: config_entry.data}
    entry = config_entry.entry_id

    # create data dictionary
    if DOMAIN_DATA not in hass.data:
        hass.data[DOMAIN_DATA] = {}
    hass.data[DOMAIN_DATA][entry] = {}
    hass.data[DOMAIN_DATA][entry]["configuration"] = "config_flow"
    hass.data[DOMAIN_DATA][entry]["vmhost"] = {}
    hass.data[DOMAIN_DATA][entry]["datastore"] = {}
    hass.data[DOMAIN_DATA][entry]["license"] = {}
    hass.data[DOMAIN_DATA][entry]["vm"] = {}
    hass.data[DOMAIN_DATA][entry]["monitored_conditions"] = []

    if config_entry.data["vmhost"]:
        hass.data[DOMAIN_DATA][entry]["monitored_conditions"].append("vmhost")
    if config_entry.data["datastore"]:
        hass.data[DOMAIN_DATA][entry]["monitored_conditions"].append("datastore")
    if config_entry.data["license"]:
        hass.data[DOMAIN_DATA][entry]["monitored_conditions"].append("license")

    if config_entry.data["vm"]:
        hass.data[DOMAIN_DATA][entry]["monitored_conditions"].append("vm")

    if not config_entry.options:
        async_update_options(hass, config_entry)

    # get global config
    _LOGGER.debug("Setting up host %s", config[DOMAIN].get(CONF_HOST))
    hass.data[DOMAIN_DATA][entry]["client"] = EsxiStats(hass, config, config_entry)

    lic = await hass.async_add_executor_job(connect, hass, config, entry)

    # load platforms
    await hass.config_entries.async_forward_entry_setups(config_entry, PLATFORMS)

    async def async_refresh_inventory(_now):
        """Refresh inventory even when no polled entities currently exist."""
        await hass.async_add_executor_job(
            hass.data[DOMAIN_DATA][entry]["client"].update_data
        )

    config_entry.async_on_unload(
        async_track_time_interval(
            hass, async_refresh_inventory, MIN_TIME_BETWEEN_UPDATES
        )
    )

    # if lisense allows API write, register services
    if lic:
        async_add_services(hass, config_entry)
    else:
        _LOGGER.info(
            "Service calls are disabled - %s doesn't have a supported license",
            config[DOMAIN]["host"],
        )

    return True


def connect(hass, config, entry):
    """Connect."""
    conn = None
    try:
        conn_details = {
            "host": config[DOMAIN]["host"],
            "user": config[DOMAIN]["username"],
            "pwd": config[DOMAIN]["password"],
            "port": config[DOMAIN]["port"],
            "ssl": config[DOMAIN]["verify_ssl"],
        }

        conn = esx_connect(**conn_details)
        if conn:
            _LOGGER.debug("Product Line: %s", conn.content.about.productLineId)

            # get license type and objects
            lic = check_license(conn.RetrieveContent().licenseManager)
            hass.data[DOMAIN_DATA][entry]["client"].update_data()
        else:
            lic = "n/a"
    except Exception as exception:  # pylint: disable=broad-except
        _LOGGER.error(exception)
        raise ConfigEntryNotReady from exception
    finally:
        if conn:
            esx_disconnect(conn)

    return lic


class EsxiStats:
    """This class handles communication, services, and stores the data."""

    def __init__(self, hass, config, config_entry=None):
        """Initialize the class."""
        self.hass = hass
        self.config = config[DOMAIN]
        self.host = config[DOMAIN].get(CONF_HOST)
        self.user = config[DOMAIN].get(CONF_USERNAME)
        self.passwd = config[DOMAIN].get(CONF_PASSWORD)
        self.port = config[DOMAIN].get(CONF_PORT)
        self.ssl = config[DOMAIN].get(CONF_VERIFY_SSL)
        self.entry = config_entry.entry_id
        device_registry = dr.async_get(hass)
        registered_vms = {
            identifier[1][3:]
            for device in dr.async_entries_for_config_entry(device_registry, self.entry)
            for identifier in device.identifiers
            if identifier[0] == DOMAIN and identifier[1].startswith("vm_")
        }
        self._vm_inventory = VMInventoryTracker(
            registered_vms, missing_limit=VM_MISSING_POLL_LIMIT
        )

    @Throttle(MIN_TIME_BETWEEN_UPDATES)
    def update_data(self):
        """Update data."""
        conn = None
        try:
            # connect and get data from host
            conn = esx_connect(self.host, self.user, self.passwd, self.port, self.ssl)
            content = conn.RetrieveContent()
        except Exception as error:  # pylint: disable=broad-except
            _LOGGER.debug("ESXi host is not reachable - skipping update - %s", error)
        else:
            # get host stats
            if self.config.get("vmhost") is True:
                # create/destroy view objects
                host_objview = content.viewManager.CreateContainerView(
                    content.rootFolder, [vim.HostSystem], True
                )
                esxi_hosts = host_objview.view
                host_objview.Destroy()

                # Look through object list and get data
                _LOGGER.debug("Found %s host(s)", len(esxi_hosts))
                for esxi_host in esxi_hosts:
                    host_name = esxi_host.summary.config.name.replace(" ", "_").lower()

                    _LOGGER.debug("Getting stats for vmhost: %s", host_name)
                    self.hass.data[DOMAIN_DATA][self.entry]["vmhost"][
                        host_name
                    ] = get_host_info(esxi_host)

            # get datastore stats
            if self.config.get("datastore") is True:
                # create/destroy view objects
                ds_objview = content.viewManager.CreateContainerView(
                    content.rootFolder, [vim.Datastore], True
                )
                ds_list = ds_objview.view
                ds_objview.Destroy()

                # Look through object list and get data
                _LOGGER.debug("Found %s datastore(s)", len(ds_list))
                for datastore in ds_list:
                    ds_name = datastore.summary.name.replace(" ", "_").lower()

                    _LOGGER.debug("Getting stats for datastore: %s", ds_name)
                    self.hass.data[DOMAIN_DATA][self.entry]["datastore"][
                        ds_name
                    ] = get_datastore_info(datastore)

            # get license stats
            if self.config.get("license") is True:
                lic_list = content.licenseManager

                # Get all hosts for better context
                host_objview = content.viewManager.CreateContainerView(
                    content.rootFolder, [vim.HostSystem], True
                )
                esxi_hosts = host_objview.view
                host_objview.Destroy()

                _LOGGER.debug("Found %s license(s) and %s host(s)", len(lic_list.licenses), len(esxi_hosts))

                # Collect host names for reference
                host_names = []
                for esxi_host in esxi_hosts:
                    host_names.append({
                        'name': esxi_host.summary.config.name.replace(" ", "_").lower(),
                        'original_name': esxi_host.summary.config.name
                    })

                # Process each license and assign meaningful names
                vcenter_license_count = 0
                esxi_license_count = 0
                other_license_count = 0
                processed_license_keys = set()  # Track processed license keys to avoid duplicates
                valid_licenses = []  # Collect valid licenses first (skip only clearly invalid products)

                # First pass: collect all valid licenses (skip only clearly invalid ones)
                for lic in lic_list.licenses:
                    product_name = None  # Start with None to detect missing ProductName
                    license_key = getattr(lic, 'licenseKey', None) or getattr(lic, 'name', None)
                    license_name = getattr(lic, 'name', '')

                    for key in lic.properties:
                        if key.key == "ProductName":
                            product_name = key.value
                            break

                    _LOGGER.debug("Checking license: name='%s', product='%s'", license_name, product_name)

                    # Skip licenses without a valid ProductName (will result in product='n/a' in entity)
                    if product_name is None or product_name == "n/a":
                        _LOGGER.warning("Filtering out invalid license: name='%s', product='%s'", license_name, product_name)
                        continue

                    valid_licenses.append(lic)

                # Second pass: process valid licenses
                for lic in valid_licenses:
                    # Determine product type for better naming
                    product_name = "unknown"
                    license_key = getattr(lic, 'licenseKey', None) or getattr(lic, 'name', None)
                    license_name = getattr(lic, 'name', '')

                    for key in lic.properties:
                        if key.key == "ProductName":
                            product_name = key.value
                            break

                    product_name_lower = product_name.lower()

                    # Skip if we've already processed this license key (same license used by multiple hosts)
                    if license_key and license_key in processed_license_keys:
                        continue

                    # Determine entity name based on product and environment
                    if "vcenter" in product_name_lower or "vpx" in product_name_lower or "virtualcenter" in product_name_lower:
                        # vCenter Server license - create one entity
                        entity_name = "vcenter_license"
                        associated_host = self.host  # vCenter server itself

                        # Mark this license key as processed
                        if license_key:
                            processed_license_keys.add(license_key)

                        _LOGGER.debug("Created vCenter license entity")
                        self.hass.data[DOMAIN_DATA][self.entry]["license"][
                            entity_name
                        ] = get_license_info(lic, associated_host)

                    elif ("esx" in product_name_lower or
                          "vmware_esx" in product_name_lower or
                          product_name_lower.startswith("vmware esx") or
                          "esxi" in product_name_lower):
                        # ESXi host license - create separate entities for each host, even with shared licenses
                        for host_info in host_names:
                            entity_name = f"{host_info['name']}_license"
                            associated_host = host_info['original_name']

                            self.hass.data[DOMAIN_DATA][self.entry]["license"][
                                entity_name
                            ] = get_license_info(lic, associated_host)

                        # Mark this license key as processed
                        if license_key:
                            processed_license_keys.add(license_key)
                        esxi_license_count += 1
                    else:
                        # Other/unknown license types
                        _LOGGER.warning("Unknown license product type: '%s' - please report this for better detection", product_name)
                        other_license_count += 1

                        # For unknown licenses, create entities for each host if we have hosts
                        if len(esxi_hosts) > 0:
                            _LOGGER.info("Treating unknown license as ESXi license for hosts: %s", ", ".join([host['original_name'] for host in host_names]))
                            for host_info in host_names:
                                entity_name = f"{host_info['name']}_unknown_license_{other_license_count}"
                                associated_host = host_info['original_name']

                                self.hass.data[DOMAIN_DATA][self.entry]["license"][
                                    entity_name
                                ] = get_license_info(lic, associated_host)
                        else:
                            # No hosts - create generic entity
                            clean_product = product_name_lower.replace(" ", "_").replace("-", "_")
                            if clean_product == "unknown":
                                entity_name = f"unknown_license_{other_license_count}"
                            else:
                                entity_name = f"{clean_product}_license"
                            associated_host = self.host

                            self.hass.data[DOMAIN_DATA][self.entry]["license"][
                                entity_name
                            ] = get_license_info(lic, associated_host)

                        # Mark this license key as processed
                        if license_key:
                            processed_license_keys.add(license_key)            # get vm stats
            if self.config.get("vm") is True:
                # create/destroy view objects
                vm_objview = content.viewManager.CreateContainerView(
                    content.rootFolder, [vim.VirtualMachine], True
                )
                vm_list = vm_objview.view
                vm_objview.Destroy()

                # Look through object list and get data
                _LOGGER.debug("Found %s VM(s)", len(vm_list))
                vm_data = {}
                for virtual_machine in vm_list:
                    vm_name = virtual_machine.summary.config.name.replace(
                        " ", "_"
                    ).lower()

                    _LOGGER.debug("Getting stats for vm: %s", vm_name)
                    vm_data[vm_name] = get_vm_info(virtual_machine)

                self._apply_resource_overhead(vm_data)
                self.hass.data[DOMAIN_DATA][self.entry]["vm"] = vm_data
                self._reconcile_vm_inventory(set(vm_data))
        finally:
            if conn is not None:
                esx_disconnect(conn)

    def _apply_resource_overhead(self, vm_data):
        """Add host and datastore consumption not attributed to individual VMs."""
        hosts = self.hass.data[DOMAIN_DATA][self.entry]["vmhost"]
        for host_data in hosts.values():
            host_vms = [
                vm
                for vm in vm_data.values()
                if vm.get("host_name") == host_data.get("original_name")
            ]
            host_data["cpu_overhead_ghz"] = resource_overhead(
                host_data.get("cpuusage_ghz"),
                (vm.get("cpu_usage_ghz") for vm in host_vms),
                precision=3,
            )
            host_data["memory_overhead_gb"] = resource_overhead(
                host_data.get("memusage_gb"),
                (vm.get("memory_usage_gb") for vm in host_vms),
                precision=3,
            )
            host_data["cpu_available_ghz"] = resource_overhead(
                host_data.get("cputotal_ghz"),
                [host_data.get("cpuusage_ghz")],
                precision=3,
            )
            host_data["memory_available_gb"] = resource_overhead(
                host_data.get("memtotal_gb"),
                [host_data.get("memusage_gb")],
                precision=3,
            )

        datastores = self.hass.data[DOMAIN_DATA][self.entry]["datastore"]
        for datastore_name, datastore_data in datastores.items():
            vm_usage = []
            for vm in vm_data.values():
                per_datastore = vm.get("_datastore_usage_gb", {})
                usage = per_datastore.get(datastore_name)
                if usage is None and len(datastores) == 1:
                    usage = vm.get("used_space_gb")
                vm_usage.append(usage)

            datastore_data["host_overhead_gb"] = resource_overhead(
                datastore_data.get("used_space_gb"), vm_usage
            )

    def _reconcile_vm_inventory(self, current_vms):
        """Schedule Home Assistant changes for a successful VM inventory poll."""
        changes = self._vm_inventory.reconcile(current_vms)
        if not changes.added and not changes.removed:
            return

        self.hass.add_job(self._async_handle_vm_inventory_changes, changes)

    @callback
    def _async_handle_vm_inventory_changes(self, changes):
        """Add new VM entities and remove confirmed stale VM devices."""
        if changes.added:
            _LOGGER.info("Discovered new VMs: %s", ", ".join(sorted(changes.added)))

        async_dispatcher_send(
            self.hass,
            f"{SIGNAL_VM_INVENTORY_CHANGED}_{self.entry}",
            changes.added,
            changes.removed,
        )

        if not changes.removed:
            return

        device_registry = dr.async_get(self.hass)
        entry_devices = dr.async_entries_for_config_entry(device_registry, self.entry)
        for vm_name in sorted(changes.removed):
            identifier = (DOMAIN, f"vm_{vm_name}")
            matching_devices = [
                device for device in entry_devices if identifier in device.identifiers
            ]
            for device in matching_devices:
                _LOGGER.info(
                    "Removing VM %s after %s missing inventory polls",
                    vm_name,
                    VM_MISSING_POLL_LIMIT,
                )
                device_registry.async_update_device(
                    device_id=device.id, remove_config_entry_id=self.entry
                )


def check_files(hass):
    """Return bool that indicates if all files are present."""
    base = f"{hass.config.path()}/custom_components/{DOMAIN}/"
    missing = []
    for file in REQUIRED_FILES:
        fullpath = f"{base}{file}"
        if not os.path.exists(fullpath):
            missing.append(file)

    if missing:
        _LOGGER.critical("The following files are missing: %s", str(missing))
        returnvalue = False
    else:
        returnvalue = True

    return returnvalue


@callback
def async_add_services(hass, config_entry):
    """Add ESXi Stats services."""

    # Set notify here - but there has to be a better way
    if (
        "notify" in config_entry.options.keys()
        and config_entry.options["notify"] is not None  # noqa: W503
    ):
        notify = config_entry.options["notify"]
    else:
        notify = True
        _LOGGER.debug("Notify key is missing. Setting notification to true")

    # Check that a host exists in HomeAssistant and get its credentials
    @callback
    def async_get_conn_details(host):
        for _entry in hass.config_entries.async_entries(DOMAIN):
            if host == _entry.data.get("host"):
                return {
                    "host": _entry.data.get("host"),
                    "user": _entry.data.get("username"),
                    "pwd": _entry.data.get("password"),
                    "port": _entry.data.get("port"),
                    "ssl": _entry.data.get("verify_ssl"),
                }

        raise ValueError("Host is not configured in HomeAssistant")

    # Host shutdown service
    async def host_power(call):
        host = call.data["host"]
        target_host = call.data.get("target_host")  # Optional for vCenter multi-host
        cmnd = call.data["command"]
        forc = call.data["force"]

        if cmnd in AVAILABLE_CMND_HOST_POWER:
            try:
                conn_details = async_get_conn_details(host)
                await hass.async_add_executor_job(
                    host_pwr, hass, target_host, cmnd, conn_details, forc, notify
                )
            except Exception as error:  # pylint: disable=broad-except
                _LOGGER.error(str(error))
        else:
            _LOGGER.error("host_power: '%s' is not a supported command", cmnd)

    # List hosts service (useful for vCenter environments)
    async def list_hosts(call):
        host = call.data["host"]

        try:
            conn_details = async_get_conn_details(host)
            await hass.async_add_executor_job(
                list_esxi_hosts, hass, conn_details
            )
        except Exception as error:  # pylint: disable=broad-except
            _LOGGER.error(str(error))

    async def list_power_policies(call):
        host = call.data["host"]
        target_host = call.data.get("target_host")

        try:
            conn_details = async_get_conn_details(host)
            await hass.async_add_executor_job(
                list_power_policies, hass, target_host, conn_details
            )
        except Exception as error:  # pylint: disable=broad-except
            _LOGGER.error(str(error))

    @callback
    def async_get_vm_details(vm_name):
        for _entry in hass.data[DOMAIN_DATA]:
            if vm_name in hass.data[DOMAIN_DATA][_entry]["vm"]:
                return hass.data[DOMAIN_DATA][_entry]["vm"][vm_name]["uuid"]

        raise ValueError("VM UUID not found")

    # Host Power Policy service
    async def host_power_policy(call):
        host = call.data["host"]
        cmnd = call.data["command"]
        target_host = call.data.get("target_host")

        try:
            conn_details = async_get_conn_details(host)
            await hass.async_add_executor_job(host_pwr_policy, target_host, cmnd, conn_details)
        except Exception as error:  # pylint: disable=broad-except
            _LOGGER.error(str(error))

    # VM power service
    async def vm_power(call):
        host = call.data["host"]
        vm_name = call.data["vm"]
        vm_uuid = async_get_vm_details(vm_name)
        cmnd = call.data["command"]

        if cmnd in AVAILABLE_CMND_VM_POWER:
            try:
                conn_details = async_get_conn_details(host)
                await hass.async_add_executor_job(
                    vm_pwr, hass, host, vm_name, vm_uuid, cmnd, conn_details, notify
                )
            except Exception as error:  # pylint: disable=broad-except
                _LOGGER.error(str(error))
        else:
            _LOGGER.error("vm_power: '%s' is not a supported command", cmnd)

    # Snapshot create service
    async def snap_create(call):
        host = call.data["host"]
        vm_name = call.data["vm"]
        vm_uuid = async_get_vm_details(vm_name)
        memory = False
        quiesce = False
        now = datetime.now()
        name = f"snapshot_{now.strftime('%Y%m%d_%H%M%S')}"  # Default name
        desc = "Taken from HASS (" + HAVERSION + ") on " + now.strftime("%x %X")

        if "name" in call.data:
            name = call.data["name"]
        if "description" in call.data:
            desc = call.data["description"]
        if "memory" in call.data:
            memory = call.data["memory"]
        if "quiesce" in call.data:
            quiesce = call.data["quiesce"]

        try:
            conn_details = async_get_conn_details(host)
            hass.async_add_executor_job(
                vm_snap_take,
                hass,
                host,
                vm_name,
                vm_uuid,
                name,
                desc,
                memory,
                quiesce,
                conn_details,
                notify,
            )
        except Exception as error:  # pylint: disable=broad-except
            _LOGGER.error(str(error))

    # Snapshot remove service
    async def snap_remove(call):
        host = call.data["host"]
        vm_name = call.data["vm"]
        vm_uuid = async_get_vm_details(vm_name)
        cmnd = call.data["command"]

        if cmnd in AVAILABLE_CMND_VM_SNAP:
            try:
                conn_details = async_get_conn_details(host)
                hass.async_add_executor_job(
                    vm_snap_remove,
                    hass,
                    host,
                    vm_name,
                    vm_uuid,
                    cmnd,
                    conn_details,
                    notify,
                )
            except Exception as error:  # pylint: disable=broad-except
                _LOGGER.error(str(error))
        else:
            _LOGGER.error("snap_remove: '%s' is not a supported command", cmnd)

    hass.services.async_register(DOMAIN, "vm_power", vm_power, schema=VM_PWR_SCHEMA)
    hass.services.async_register(
        DOMAIN, "host_power", host_power, schema=HOST_PWR_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, "list_hosts", list_hosts, schema=LIST_HOSTS_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, "list_power_policies", list_power_policies, schema=LIST_POWER_POLICIES_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, "create_snapshot", snap_create, schema=SNAP_CREATE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, "remove_snapshot", snap_remove, schema=SNAP_REMOVE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        "host_power_policy",
        host_power_policy,
        schema=HOST_PWR_POLICY_SCHEMA,
    )


async def async_unload_entry(hass, config_entry):
    """Handle removal of an entry."""
    if hass.data.get(DOMAIN_DATA, {}).get("configuration") == "yaml":
        hass.async_create_task(
            hass.config_entries.flow.async_init(
                DOMAIN, context={"source": config_entries.SOURCE_IMPORT}, data={}
            )
        )
    else:
        await asyncio.gather(
            *[
                hass.config_entries.async_forward_entry_unload(config_entry, platform)
                for platform in PLATFORMS
            ]
        )
        _LOGGER.info("Successfully removed the ESXi Stats integration")

    return True


@callback
def async_update_options(hass, config_entry):
    """Update config entry options"""
    hass.config_entries.async_update_entry(config_entry, options=DEFAULT_OPTIONS)
