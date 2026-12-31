"""aioproxmox models for Proxmox Virtualisation Engine."""

from dataclasses import dataclass, field
from enum import StrEnum
import logging
import math
import re
from typing import Annotated, Any, Self

from mashumaro import DataClassDictMixin
from mashumaro.config import BaseConfig
from mashumaro.types import Discriminator

_LOGGER = logging.getLogger(__name__)

# Values already warned about; models are parsed again on every request
_LOGGED_UNKNOWN: set[tuple[str, str]] = set()


def _log_unknown(msg: str, value: Any) -> None:
    """Warn about an unknown value once."""
    if (key := (msg, repr(value))) in _LOGGED_UNKNOWN:
        return
    _LOGGED_UNKNOWN.add(key)
    _LOGGER.warning(msg, value)


@dataclass(slots=True)
class ProxmoxVEDataClass(DataClassDictMixin):
    """Base aioproxmox class."""

    class Config(BaseConfig):
        """DataClass configuration."""

        allow_unknown_fields = True

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Self:
        """Map raw data."""
        return cls.from_dict(data)

    @classmethod
    def list_from_api(cls, raw: list[dict[str, Any]]) -> list[Self]:
        """Map raw lists."""
        return [cls.from_dict(item) for item in raw or []]


class ResourceType(StrEnum):
    """Proxmox cluster resource types."""

    NODE = "node"
    QEMU = "qemu"
    LXC = "lxc"
    STORAGE = "storage"
    NETWORK = "network"
    POOL = "pool"
    SDN = "sdn"
    OPENVZ = "openvz"
    UNKNOWN = "unknown"

    @classmethod
    def _missing_(cls, value: Any) -> ResourceType:
        _log_unknown("Unknown Proxmox resource type encountered: %r", value)
        return cls.UNKNOWN


class OperationalStatus(StrEnum):
    """Operational status of resources."""

    ONLINE = "online"
    OFFLINE = "offline"
    RUNNING = "running"
    STOPPED = "stopped"
    AVAILABLE = "available"
    UNKNOWN = "unknown"
    OK = "ok"

    @classmethod
    def _missing_(cls, value: Any) -> OperationalStatus:
        _log_unknown("Unknown Proxmox resource status encountered: %r", value)
        return cls.UNKNOWN


class QemuAgentStatus(StrEnum):
    """Answer of the QEMU guest agent to a ping."""

    RESPONDING = "responding"
    NOT_RUNNING = "not_running"
    NOT_CONFIGURED = "not_configured"
    VM_NOT_RUNNING = "vm_not_running"


class AptArchType(StrEnum):
    """Architecture types from apt."""

    ARMHF = "armhf"
    ARM64 = "arm64"
    AMD64 = "amd64"
    PPC64EL = "ppc64el"
    RISC64 = "riscv64"
    S390X = "s390x"
    UNKNOWN = "unknown"
    ALL = "all"

    @classmethod
    def _missing_(cls, value: Any) -> AptArchType:
        _log_unknown("Unknown Proxmox apt architecture type encountered: %r", value)
        return cls.UNKNOWN


class QmpStatus(StrEnum):
    """QMP run state of a QEMU VM (`qmpstatus`).

    QEMU's own run states from `query-status` - `io-error` when its storage
    fails, `inmigrate` while it moves - plus `stopped`, which Proxmox
    reports for a VM without a QEMU process. `FROZEN` predates this list
    and isn't a value Proxmox sends; it stays for compatibility. A state not
    listed here - QEMU may add more - falls back to `UNKNOWN` instead of
    failing the whole status read.
    """

    RUNNING = "running"
    STOPPED = "stopped"
    FROZEN = "frozen"
    PAUSED = "paused"
    PRELAUNCH = "prelaunch"
    POSTMIGRATE = "postmigrate"
    DEBUG = "debug"
    INMIGRATE = "inmigrate"
    INTERNAL_ERROR = "internal-error"
    IO_ERROR = "io-error"
    FINISH_MIGRATE = "finish-migrate"
    RESTORE_VM = "restore-vm"
    SAVE_VM = "save-vm"
    SHUTDOWN = "shutdown"
    SUSPENDED = "suspended"
    WATCHDOG = "watchdog"
    GUEST_PANICKED = "guest-panicked"
    COLO = "colo"
    UNKNOWN = "unknown"

    @classmethod
    def _missing_(cls, value: Any) -> QmpStatus:
        _log_unknown("Unknown QEMU QMP status encountered: %r", value)
        return cls.UNKNOWN


class StoragePluginType(StrEnum):
    """Proxmox storage backend plugins."""

    BTRFS = "btrfs"
    CEPHFS = "cephfs"
    CIFS = "cifs"
    DIR = "dir"
    ESXI = "esxi"
    GLUSTERFS = "glusterfs"  # Removed in Proxmox VE 9
    ISCSI = "iscsi"
    ISCSIDIRECT = "iscsidirect"
    LVM = "lvm"
    LVMTHIN = "lvmthin"
    NFS = "nfs"
    PBS = "pbs"
    RBD = "rbd"
    ZFS = "zfs"
    ZFSPOOL = "zfspool"
    UNKNOWN = "unknown"

    @classmethod
    def _missing_(cls, value: Any) -> StoragePluginType:
        _log_unknown("Unknown Proxmox storage plugin type encountered: %r", value)
        return cls.UNKNOWN


def deserialize_tags(value: Any) -> list[str]:
    """Cleanly split Proxmox semicolon-separated tag strings for Home Assistant."""
    if isinstance(value, str):
        return [tag.strip() for tag in value.split(";") if tag.strip()]
    if isinstance(value, list):
        return [str(tag).strip() for tag in value if str(tag).strip()]
    return []


@dataclass(slots=True)
class ClusterNodeResource(ProxmoxVEDataClass):
    """Represents a physical Proxmox Node on Cluster Level."""

    id: str
    node: str
    status: OperationalStatus
    resource_type: ResourceType = field(metadata={"alias": "type"})
    # Capacity fields are NOT included when node
    # is offline/inactive
    cpu: float | None = None
    maxcpu: int | None = None
    mem: int | None = None
    maxmem: int | None = None
    disk: int | None = None
    maxdisk: int | None = None
    uptime: int | None = None

    class Config(BaseConfig):
        """Class configuration."""

        allow_unknown_fields = True  # Drops cgroup-mode


@dataclass(slots=True)
class ResourceMemoryStats(DataClassDictMixin):
    """Memory resources."""

    total: int
    used: int
    free: int
    available: int | None = None


@dataclass(slots=True)
class ResourceDiskStats(DataClassDictMixin):
    """Storage resources."""

    total: int
    used: int
    free: int
    avail: int | None = None


@dataclass(slots=True)
class NodeSwapStats(DataClassDictMixin):
    """Swap resources."""

    total: int
    free: int
    used: int


@dataclass(slots=True)
class NodeCpuInfo(DataClassDictMixin):
    """CPU resources."""

    cpus: int
    cores: int
    sockets: int
    model: str
    vendor: str
    mhz: str | None = None


@dataclass(slots=True)
class NodeStatus(DataClassDictMixin):
    """Represents the complete nested structure returned by /nodes/{node}/status."""

    uptime: int
    cpu: float
    idle: float
    memory: ResourceMemoryStats
    swap: NodeSwapStats
    rootfs: ResourceDiskStats
    cpuinfo: NodeCpuInfo
    pveversion: str
    loadavg: list[str] = field(default_factory=list)
    wait: float | None = None

    class Config(BaseConfig):
        """Class configuration."""

        allow_unknown_fields = (
            True  # Drops boot-info, kversion, and kernel metadata gracefully
        )


@dataclass(slots=True)
class NodeVersion(DataClassDictMixin):
    """Represents data returned by /nodes/{node}/version."""

    release: str
    repoid: str
    version: str


@dataclass(slots=True)
class NodeAptUpdateProperty(DataClassDictMixin):
    """Represents individual apt package update property status."""

    description: str = field(metadata={"alias": "Description"})
    arch: AptArchType = field(metadata={"alias": "Arch"})
    package: str = field(metadata={"alias": "Package"})
    priority: str = field(metadata={"alias": "Priority"})
    section: str = field(metadata={"alias": "Section"})
    title: str = field(metadata={"alias": "Title"})
    version: str = field(metadata={"alias": "Version"})
    origin: str = field(default="", metadata={"alias": "Origin"})

    notify_status: str = field(default="", metadata={"alias": "NotifyStatus"})
    old_version: str = field(default="", metadata={"alias": "OldVersion"})


@dataclass(slots=True)
class NodeAptUpdate(DataClassDictMixin):
    """Represents the all apt update status' returned by /nodes/{node}/apt/update."""

    items: list[NodeAptUpdateProperty]


# PVE drops these about 5 minutes after a node goes offline, see
# extract_vm_stats in pve-manager PVE/API2Tools.pm
_GUEST_STATS_KEYS = ("template", "maxcpu", "maxmem", "maxdisk")


class _ClusterGuestResource(ProxmoxVEDataClass):
    """Base for cluster-level guests that Proxmox may list without stats."""

    @classmethod
    def __pre_deserialize__(cls, d: dict[Any, Any]) -> dict[Any, Any]:
        """Default the values PVE omits once an offline node's stats expire."""
        return {
            **d,
            "name": d.get("name") or "",
            **{key: d.get(key) or 0 for key in _GUEST_STATS_KEYS},
        }


@dataclass(slots=True)
class ClusterQemuResource(_ClusterGuestResource):
    """Represents a QEMU Virtual Machine on Cluster Level."""

    id: str
    vmid: int
    name: str
    node: str
    status: OperationalStatus
    template: int
    maxcpu: int
    maxmem: int
    maxdisk: int
    resource_type: ResourceType = field(metadata={"alias": "type"})
    cpu: float = 0.0
    mem: int = 0
    memhost: int = 0
    disk: int = 0
    diskread: int = 0
    diskwrite: int = 0
    netin: int = 0
    netout: int = 0
    uptime: int = 0
    tags: list[str] = field(
        default_factory=list, metadata={"deserialize": deserialize_tags}
    )


@dataclass(slots=True)
class QemuResource(DataClassDictMixin):
    """Represents a QEMU Virtual Machine summary on a specific Node."""

    vmid: int
    name: str
    status: OperationalStatus
    cpus: int
    cpu: float = 0.0
    mem: int = 0
    maxmem: int = 0
    disk: int = 0
    maxdisk: int = 0
    memhost: int = 0
    netin: int = 0
    netout: int = 0
    uptime: int = 0
    pid: int | None = None
    template: int = 0


@dataclass(slots=True)
class QemuStatus(DataClassDictMixin):
    """Represents the real-time operational telemetry of a specific QEMU virtual machine."""

    vmid: int
    status: OperationalStatus
    qmpstatus: QmpStatus
    name: str
    cpus: int
    cpu: float
    mem: int
    maxmem: int
    disk: int
    maxdisk: int
    uptime: int
    netin: int
    netout: int
    agent: int | None = None

    class Config(BaseConfig):
        """Class configuration."""

        allow_unknown_fields = (
            True  # Drops the internal "ha" block and "clipboard" safely
        )


@dataclass(slots=True)
class ClusterContainerResource(_ClusterGuestResource):
    """Represents an LXC Container on Cluster Level."""

    id: str
    vmid: int
    name: str
    node: str
    status: OperationalStatus
    template: int
    maxcpu: int
    maxmem: int
    maxdisk: int
    resource_type: ResourceType = field(metadata={"alias": "type"})
    cpu: float = 0.0
    mem: int = 0
    memhost: int = 0
    disk: int = 0
    diskread: int = 0
    diskwrite: int = 0
    netin: int = 0
    netout: int = 0
    uptime: int = 0
    tags: list[str] = field(
        default_factory=list, metadata={"deserialize": deserialize_tags}
    )


@dataclass(slots=True)
class ContainerResource(DataClassDictMixin):
    """Represents a LXC Container summary on a specific Node."""

    vmid: int
    name: str
    status: OperationalStatus
    cpus: int
    cpu: float = 0.0
    mem: int = 0
    maxmem: int = 0
    disk: int = 0
    maxdisk: int = 0
    netin: int = 0
    netout: int = 0
    swap: int = 0
    maxswap: int = 0
    uptime: int = 0
    pid: int | None = None
    template: int = 0


@dataclass(slots=True)
class LXCStatus(DataClassDictMixin):
    """Represents the real-time operational telemetry of a specific LXC container."""

    vmid: int
    status: str
    name: str
    cpus: int
    cpu: float
    mem: int
    maxmem: int
    swap: int
    maxswap: int
    disk: int
    maxdisk: int
    diskread: int
    diskwrite: int
    netin: int
    netout: int
    uptime: int
    pid: int | None = None

    class Config(BaseConfig):
        """Class configuration."""

        allow_unknown_fields = True  # Safely ignores the PSI 'pressure' strings and 'ha' flags, also removes flags which are already in cluster resources


@dataclass(slots=True)
class ClusterStorageResource(ProxmoxVEDataClass):
    """Represents a defined Cluster Storage pool."""

    id: str
    storage: str
    node: str
    status: OperationalStatus
    plugintype: StoragePluginType
    shared: int
    content: str
    resource_type: ResourceType = field(metadata={"alias": "type"})
    disk: int = 0
    maxdisk: int = 0


@dataclass(slots=True)
class NodeStorageResource(ProxmoxVEDataClass):
    """Represents a defined Node Storage pool."""

    enabled: bool
    shared: bool
    active: bool
    storage: str
    resource_type: StoragePluginType = field(metadata={"alias": "type"})
    # Capacity fields are NOT included when the node or storage
    # is offline/inactive
    total: int | None = None
    avail: int | None = None
    used: int | None = None
    used_fraction: float | None = None


@dataclass(slots=True)
class NodeStorageResources(ProxmoxVEDataClass):
    """List of storage on node."""

    storages: list[NodeStorageResource]


class DiskType(StrEnum):
    """What kind of disk `disks/list` reports (`type`).

    Proxmox sets it from the kernel: a disk that doesn't rotate is `ssd`,
    or `nvme` for an NVMe namespace; one that rotates is `hdd` when its
    speed is known, and otherwise `usb` on USB and `unknown` elsewhere. So
    a USB SSD is `ssd`. A value not listed here falls back to `UNKNOWN` and
    is logged once.
    """

    HDD = "hdd"
    SSD = "ssd"
    NVME = "nvme"
    USB = "usb"
    UNKNOWN = "unknown"

    @classmethod
    def _missing_(cls, value: Any) -> DiskType:
        _log_unknown("Unknown disk type encountered: %r", value)
        return cls.UNKNOWN


def _disk_number(value: Any) -> int | None:
    """Read a whole number Proxmox sends as an int or a string."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdecimal():
        return int(value)
    return None


def _disk_wearout(value: Any) -> float | None:
    """Read wearout as a number; None for `N/A`, which means there is none.

    For NVMe and SAS Proxmox sends `100 - <Percentage Used>`, which it
    reads with decimals, so it can be a float, and below 0 for a disk past
    its rated life.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        # NaN or infinity, which Python's JSON reader accepts, is no reading
        return value if math.isfinite(value) else None
    return _disk_number(value)


def _disk_rpm(value: Any) -> int | None:
    """Read rpm; Proxmox sends -1 when it doesn't know the speed."""
    rpm = _disk_number(value)
    return None if rpm is None or rpm < 0 else rpm


# What smartctl says for a disk whose SMART check passed: ATA and NVMe
# print PASSED, SAS prints OK
_DISK_HEALTHY = frozenset({"PASSED", "OK"})
# What Proxmox says when it has no verdict: it couldn't read SMART, or
# SMART is off on the disk
_DISK_HEALTH_UNREAD = frozenset({"UNKNOWN", "SMART Disabled"})


def _disk_healthy(health: str | None) -> bool | None:
    """Read SMART's verdict: True passed, False failed, None for no verdict."""
    if health is None or health in _DISK_HEALTH_UNREAD:
        return None
    return health in _DISK_HEALTHY


def _disk_text(value: Any) -> str | None:
    """Read a text field, trimmed; None when it is empty or not text."""
    if isinstance(value, str) and (text := value.strip()):
        return text
    return None


@dataclass(slots=True)
class NodeDisk:
    """A disk of a node, as `nodes/{node}/disks/list` reports it.

    Field names follow the API. Proxmox's API viewer leaves out `type`,
    `wearout`, `rpm` and `by_id_link`, but PVE 9 sends them.

    Two disks can share `wwn` and `by_id_link`: cheap SSDs of one model
    report the same WWN, and the by-id link can be built from it. `serial`,
    when there is one, tells such disks apart; `devpath` can change at a
    reboot.
    """

    # Such as /dev/sda or /dev/nvme0n1
    devpath: str
    type: DiskType = DiskType.UNKNOWN
    # Bytes
    size: int = 0
    # SMART's verdict as smartctl prints it: PASSED (ATA, NVMe) or OK (SAS)
    # when the check passed, its own text otherwise (FAILED! for ATA, a
    # reason for SAS). Proxmox sends UNKNOWN when it couldn't read SMART
    # and `SMART Disabled` when SMART is off. See `healthy`
    health: str | None = None
    # Percent of the rated life left (100 is new), from SMART; can be a
    # float, and below 0 past the rated life. None where SMART reports
    # none, such as `N/A` for a hard disk
    wearout: float | None = None
    model: str | None = None
    serial: str | None = None
    # Space-padded or `unknown` as sent; trimmed here
    vendor: str | None = None
    wwn: str | None = None
    by_id_link: str | None = None
    # sata, sas, usb, nvme, ...
    transport: str | None = None
    # What Proxmox found on it, free text: ext4, LVM, BIOS boot, ZFS, ...
    # None when it is unused
    used: str | None = None
    # Rotations per minute; 0 for a disk that doesn't spin, None when the
    # speed isn't known (Proxmox sends -1). Proxmox sends it as a string for
    # some hard disks
    rpm: int | None = None
    gpt: bool = False

    @property
    def healthy(self) -> bool | None:
        """Whether the disk passed its SMART check.

        True for PASSED or OK, False for any other verdict, and None when
        there is none (UNKNOWN, `SMART Disabled` or no health at all).
        """
        return _disk_healthy(self.health)

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> Self:
        """Read one entry, taking each field as Proxmox sends it."""
        devpath = raw.get("devpath")
        if not isinstance(devpath, str) or not devpath:
            raise ValueError("disk without a devpath")
        return cls(
            devpath=devpath,
            type=DiskType(raw["type"]) if raw.get("type") else DiskType.UNKNOWN,
            size=_disk_number(raw.get("size")) or 0,
            health=_disk_text(raw.get("health")),
            wearout=_disk_wearout(raw.get("wearout")),
            model=_disk_text(raw.get("model")),
            serial=_disk_text(raw.get("serial")),
            vendor=_disk_text(raw.get("vendor")),
            wwn=_disk_text(raw.get("wwn")),
            by_id_link=_disk_text(raw.get("by_id_link")),
            transport=_disk_text(raw.get("transport")),
            used=_disk_text(raw.get("used")),
            rpm=_disk_rpm(raw.get("rpm")),
            gpt=bool(raw.get("gpt")),
        )


@dataclass(slots=True)
class NodeDisks:
    """`nodes/{node}/disks/list`: the node's disks, partitions left out."""

    disks: list[NodeDisk] = field(default_factory=list)

    @classmethod
    def from_api(cls, raw: Any, node: str) -> Self:
        """Read every disk, leaving out (and logging once) what can't be read."""
        disks: list[NodeDisk] = []
        for entry in raw if isinstance(raw, list) else []:
            if not isinstance(entry, dict):
                _log_unknown(
                    "Skipping disk entry of node %s that is not an object", node
                )
                continue
            try:
                disks.append(NodeDisk.from_api(entry))
            except Exception:
                # Once per disk, not on every poll
                _log_unknown(
                    "Failed to parse disk %r", f"{node} {entry.get('devpath')}"
                )
                _LOGGER.debug("Unparsable disk entry", exc_info=True)
        return cls(disks=disks)


class SmartFormat(StrEnum):
    """How `disks/smart` hands over a disk's SMART data (`type`).

    `ata` is smartctl's attribute table, read into `attributes`; `text` is
    smartctl's own text for NVMe and SAS disks, kept as `text`. A value not
    listed here falls back to `UNKNOWN` and is logged once.
    """

    ATA = "ata"
    TEXT = "text"
    UNKNOWN = "unknown"

    @classmethod
    def _missing_(cls, value: Any) -> SmartFormat:
        _log_unknown("Unknown SMART data format encountered: %r", value)
        return cls.UNKNOWN


@dataclass(slots=True)
class SmartAttribute:
    """One row of an ATA disk's SMART attribute table, as smartctl prints it.

    `normalized`, `worst` and `threshold` are the vendor's scale (usually
    100 or 200 down to 1, lower is worse); `raw` is the vendor's own value
    as text, which can carry more than a number (`40 (Min/Max 20/55)`).
    """

    id: int
    # Such as Reallocated_Sector_Ct; Unknown_Attribute where smartctl has
    # no name for the vendor's ID
    name: str
    # smartctl's brief flags, such as -O--CK
    flags: str | None = None
    normalized: int | None = None
    worst: int | None = None
    # Proxmox sends 0 where smartctl prints ---
    threshold: int | None = None
    # - when the attribute never failed, FAILING_NOW or In_the_past otherwise
    fail: str | None = None
    raw: str | None = None

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> Self:
        """Read one row; the ID comes space-padded, as smartctl prints it."""
        name = _disk_text(raw.get("name"))
        if name is None:
            raise ValueError("SMART attribute without a name")
        return cls(
            id=int(str(raw.get("id")).strip()),
            name=name,
            flags=_disk_text(raw.get("flags")),
            normalized=_disk_number(raw.get("normalized", raw.get("value"))),
            worst=_disk_number(raw.get("worst")),
            threshold=_disk_number(raw.get("threshold")),
            fail=_disk_text(raw.get("fail")),
            raw=_disk_text(raw.get("raw")),
        )


# The attributes Proxmox reads an SSD's wearout from in `disks/list`, in
# its order: the first that matches wins, and its normalized value is the
# wearout (pve-storage `Diskmanage.pm`, `get_wear_leveling_info`)
_WEAROUT_ATTRIBUTES = (
    "Media_Wearout_Indicator",
    "SSD_Life_Left",
    "Wear_Leveling_Count",
    "Perc_Write/Erase_Ct_BC",
    "Perc_Rated_Life_Remain",
    "Remaining_Lifetime_Perc",
    "Percent_Lifetime_Remain",
    "Lifetime_Left",
    "PCT_Life_Remaining",
    "Lifetime_Remaining",
    "Percent_Life_Remaining",
    "Percent_Lifetime_Used",
    "Perc_Rated_Life_Used",
)


def _attribute_wearout(attributes: list[SmartAttribute]) -> int | None:
    """Return the wearout Proxmox reads from an ATA SSD's attributes."""
    for register in _WEAROUT_ATTRIBUTES:
        # Proxmox matches the name anywhere, not only as a whole, takes the
        # first attribute that matches, and moves on to the next name when
        # that one has no value
        match = next((a for a in attributes if register in a.name), None)
        if match is not None and match.normalized is not None:
            return match.normalized
    return None


@dataclass(slots=True)
class NodeDiskSmart:
    """`nodes/{node}/disks/smart`: the SMART data of one disk.

    `health` and `healthy` mean what they do for `NodeDisk`. Proxmox sends
    UNKNOWN when smartctl fails, rather than an error.
    """

    # The disk asked for, such as /dev/sda
    devpath: str
    health: str | None = None
    # None for a health-only read, or when smartctl printed no data section
    type: SmartFormat | None = None
    # The attribute table of an ATA disk; empty for NVMe and SAS
    attributes: list[SmartAttribute] = field(default_factory=list)
    # smartctl's text for an NVMe or SAS disk, as Proxmox sends it
    text: str | None = None
    # Percent of the rated life left, the number `disks/list` gives for an
    # SSD or NVMe disk: for NVMe and SAS `100 - Percentage Used` as Proxmox
    # sends it, for ATA read from the attributes as Proxmox does. None when
    # there is none, and for a health-only read. Proxmox's list gives none
    # for a hard disk; this may still find one there, if the vendor names
    # an attribute that way
    wearout: float | None = None

    @property
    def healthy(self) -> bool | None:
        """Whether the disk passed its SMART check, as `NodeDisk.healthy`."""
        return _disk_healthy(self.health)

    @classmethod
    def from_api(cls, raw: dict[str, Any], devpath: str) -> Self:
        """Read the answer, leaving out (and logging once) rows it can't read."""
        attributes: list[SmartAttribute] = []
        rows = raw.get("attributes")
        for row in rows if isinstance(rows, list) else []:
            try:
                attributes.append(SmartAttribute.from_api(row))
            except Exception:
                # Once per disk and attribute, not on every poll
                _log_unknown(
                    "Failed to parse SMART attribute %r",
                    f"{devpath} {row.get('id') if isinstance(row, dict) else row}",
                )
                _LOGGER.debug("Unparsable SMART attribute", exc_info=True)
        smart_type = SmartFormat(raw["type"]) if raw.get("type") else None
        wearout = _disk_wearout(raw.get("wearout"))
        if wearout is None and smart_type is SmartFormat.ATA:
            wearout = _attribute_wearout(attributes)
        text = raw.get("text")
        return cls(
            devpath=devpath,
            health=_disk_text(raw.get("health")),
            type=smart_type,
            attributes=attributes,
            text=text if isinstance(text, str) and text.strip() else None,
            wearout=wearout,
        )


class RRDTimeframe(StrEnum):
    """How far back `rrddata` reaches (`timeframe`)."""

    HOUR = "hour"
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    YEAR = "year"
    DECADE = "decade"


class RRDConsolidation(StrEnum):
    """How `rrddata` sums up each row's interval (`cf`)."""

    AVERAGE = "AVERAGE"
    MAX = "MAX"


def _rrd_number(value: Any) -> float | None:
    """Read a value Proxmox sends as an int in one row and a float in the next.

    NaN and infinity become None like a missing value: Python's JSON
    reader accepts them, and they are no reading to show.
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


@dataclass(slots=True)
class NodeRRDRow:  # pylint: disable=too-many-instance-attributes
    """One row of `nodes/{node}/rrddata`: the node over one interval.

    Proxmox's API viewer documents no fields for this answer; these are
    the ones PVE 9 sends, named as it does. A field Proxmox has no value
    for in a row is missing from it, not zero: the row of the minute a
    node started has no `netin` or `netout`. Such a field is None here.
    """

    # Unix time the interval starts
    time: int
    # Fraction of all CPUs, 0 to 1
    cpu: float | None = None
    # The CPU count, read as a float like every value here: rows are an
    # interval's average or peak, as RRD sums them up
    maxcpu: float | None = None
    # Fraction of time waiting for I/O, 0 to 1
    iowait: float | None = None
    loadavg: float | None = None
    # Bytes
    memused: float | None = None
    memtotal: float | None = None
    memavailable: float | None = None
    arcsize: float | None = None
    swapused: float | None = None
    swaptotal: float | None = None
    rootused: float | None = None
    roottotal: float | None = None
    # Bytes per second over the interval, summed over the node's physical
    # interfaces (pvestatd skips bridges, bonds, VLANs, taps and veths, so
    # traffic between guests on a bridge isn't in it); a rate, not a counter
    netin: float | None = None
    netout: float | None = None
    # Pressure stall information: percent of time stalled, 10 s average
    pressurecpusome: float | None = None
    pressureiosome: float | None = None
    pressureiofull: float | None = None
    pressurememorysome: float | None = None
    pressurememoryfull: float | None = None

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> Self:
        """Read one row; a field missing or not a number becomes None."""
        time = raw.get("time")
        if isinstance(time, bool) or not isinstance(time, int):
            raise TypeError("rrddata row without a time")
        values = {
            name: _rrd_number(raw.get(name))
            for name in cls.__dataclass_fields__
            if name != "time"
        }
        return cls(time=time, **values)


@dataclass(slots=True)
class NodeRRDData:
    """`nodes/{node}/rrddata`: the node's statistics, oldest row first.

    One row per minute for `hour` (60 rows) and, on PVE 9, for `day` too;
    longer time frames have fewer rows per hour.
    """

    rows: list[NodeRRDRow] = field(default_factory=list)

    @property
    def latest(self) -> NodeRRDRow | None:
        """The newest row, or None when there is none.

        Proxmox keeps a newest row that has only some of its values, so a
        field can be None here while the row before has it; read back
        through `rows` for the last value there is.
        """
        return self.rows[-1] if self.rows else None

    @classmethod
    def from_api(cls, raw: Any, node: str) -> Self:
        """Read every row, leaving out (and logging once) what can't be read."""
        rows: list[NodeRRDRow] = []
        for entry in raw if isinstance(raw, list) else []:
            if not isinstance(entry, dict):
                _log_unknown(
                    "Skipping rrddata row of node %s that is not an object", node
                )
                continue
            try:
                rows.append(NodeRRDRow.from_api(entry))
            except TypeError:
                _log_unknown("Skipping rrddata row of node %s without a time", node)
        rows.sort(key=lambda row: row.time)
        return cls(rows=rows)


@dataclass(slots=True)
class ClusterStatusCluster(ProxmoxVEDataClass):
    """The `cluster` entry of `cluster/status`; a standalone node has none."""

    id: str
    name: str
    # Nodes in the corosync configuration, offline ones included
    nodes: int = 0
    quorate: bool = False
    # Version of the corosync configuration file
    version: int = 0
    cluster_id: str | None = field(default=None, metadata={"alias": "cluster-id"})


@dataclass(slots=True)
class ClusterStatusNode(ProxmoxVEDataClass):
    """A `node` entry of `cluster/status`."""

    id: str
    name: str
    # IP of the resolved node name; in a cluster, the corosync address
    # (docs/failover.md)
    ip: str | None = None
    # Subscription level; empty without a subscription
    level: str | None = None
    # Whether this is the node that answered
    local: bool = False
    # 0 on a standalone node
    nodeid: int = 0
    online: bool = False
    # Only on a standalone node, which reports its own identifier here
    cluster_id: str | None = field(default=None, metadata={"alias": "cluster-id"})


@dataclass(slots=True)
class ClusterStatus:
    """`cluster/status`: the cluster, if there is one, and its nodes."""

    cluster: ClusterStatusCluster | None = None
    nodes: list[ClusterStatusNode] = field(default_factory=list)

    @property
    def local(self) -> ClusterStatusNode | None:
        """The node that answered, or None when no entry says it is."""
        return next((node for node in self.nodes if node.local), None)

    @classmethod
    def from_api(cls, raw: Any) -> Self:
        """Sort the entries by their `type`, skipping what isn't one."""
        status = cls()
        for entry in raw if isinstance(raw, list) else []:
            if not isinstance(entry, dict):
                _log_unknown(
                    "Skipping cluster/status entry that is not an object: %r", entry
                )
                continue
            kind = entry.get("type")
            try:
                match kind:
                    case "cluster":
                        status.cluster = ClusterStatusCluster.from_dict(entry)
                    case "node":
                        status.nodes.append(ClusterStatusNode.from_dict(entry))
                    case _:
                        _log_unknown("Skipping unknown cluster/status type: %r", kind)
            except Exception:
                # Once per entry, not on every poll
                _log_unknown("Failed to parse cluster/status entry %r", entry.get("id"))
                _LOGGER.debug("Unparsable cluster/status entry", exc_info=True)
        return status


_GUEST_NET_KEY = re.compile(r"net(\d+)")
_MAC = re.compile(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}")
# NIC models a VM's netN accepts, as qemu-server's Network.pm lists them;
# each is also the key that carries the address: `virtio=BC:24:11:..`.
# Not an enum with UNKNOWN: a model added after this release keeps its name
QEMU_NIC_MODELS = frozenset(
    {
        "e1000",
        "e1000-82540em",
        "e1000-82544gc",
        "e1000-82545em",
        "e1000e",
        "i82551",
        "i82557b",
        "i82559er",
        "ne2k_isa",
        "ne2k_pci",
        "pcnet",
        "rtl8139",
        "virtio",
        "vmxnet3",
    }
)


# netN options that are not a NIC model's name; the fallback for a model
# newer than this list skips them
_QEMU_NET_OPTIONS = frozenset(
    {
        "bridge",
        "firewall",
        "host-tunnel",
        "link_down",
        "macaddr",
        "model",
        "mtu",
        "queues",
        "rate",
        "tag",
        "trunks",
    }
)


def _newer_nic_model(
    options: dict[str, str], address: str | None
) -> tuple[str | None, str | None]:
    """Find a NIC model added after QEMU_NIC_MODELS, and the address it carries.

    Proxmox writes a model as `<model>=<address>`, or on its own when no
    address is set; a part without a value can only be the model, its
    default key. Failing both, the first other part is taken, so an
    address that can't be read is still reported instead of the NIC
    losing its model too.
    """
    unknown = [
        (option, value)
        for option, value in options.items()
        if option not in _QEMU_NET_OPTIONS
    ]
    for option, value in unknown:
        if _MAC.fullmatch(value.lower()):
            return option, value
    for option, value in unknown:
        if not value:
            return option, address
    if unknown:
        option, value = unknown[0]
        return option, address or value
    return None, address


def _option_string(raw: str) -> dict[str, str]:
    """Split a Proxmox `key=value,key=value` property string.

    A part without `=` is kept with an empty value: a VM's NIC model may
    be spelled without the address Proxmox normally adds to it.
    """
    options: dict[str, str] = {}
    for part in raw.split(","):
        key, _, value = part.partition("=")
        if key := key.strip():
            options.setdefault(key, value.strip())
    return options


def _device_mac(mac: str) -> bool:
    """Return whether an address can name one device on the network.

    The all-zero address names none, and a multicast address (bit 0 of
    the first byte set, broadcast included) names a group.
    """
    return mac != "00:00:00:00:00:00" and not int(mac[:2], 16) & 1


def _mac(value: str | None, vmid: int, key: str) -> str | None:
    """Return the address in lower case, or None when it is not one."""
    if not value:
        return None
    mac = value.lower()
    if _MAC.fullmatch(mac):
        return mac
    _log_unknown("Skipping unreadable address of guest %s", f"{vmid} {key}")
    return None


def _net_entries(raw: Any, vmid: int) -> list[tuple[str, dict[str, str]]]:
    """Return the netN entries of a config, split and in netN order."""
    entries: list[tuple[int, str, dict[str, str]]] = []
    for key, value in raw.items() if isinstance(raw, dict) else ():
        if not isinstance(key, str) or not (match := _GUEST_NET_KEY.fullmatch(key)):
            continue
        if not isinstance(value, str):
            _log_unknown(
                "Skipping network entry of guest %s that is not text", f"{vmid} {key}"
            )
            continue
        entries.append((int(match.group(1)), key, _option_string(value)))
    return [(key, options) for _, key, options in sorted(entries)]


@dataclass(slots=True)
class QemuNetwork:
    """A `netN` entry of a VM's config: one NIC Proxmox gives it."""

    # The config key, such as net0
    key: str
    # One of QEMU_NIC_MODELS, or a newer one as Proxmox spells it
    model: str | None = None
    # Lower case; Proxmox writes it in upper case
    macaddr: str | None = None
    bridge: str | None = None


@dataclass(slots=True)
class LXCNetwork:
    """A `netN` entry of a container's config: one interface Proxmox gives it."""

    # The config key, such as net0
    key: str
    # The interface name inside the container, such as eth0
    name: str | None = None
    # Lower case; Proxmox writes it in upper case
    hwaddr: str | None = None
    bridge: str | None = None


@dataclass(slots=True)
class QemuConfig:
    """What `nodes/{node}/qemu/{vmid}/config` says about a VM's NICs.

    Only the network devices are read; the config holds much more. It is
    the stored configuration, so it answers for a stopped VM too and
    lists only the NICs Proxmox gives the VM, never interfaces the guest
    makes itself.
    """

    networks: list[QemuNetwork] = field(default_factory=list)

    @property
    def all_macs(self) -> list[str]:
        """The addresses of the NICs, each once, in netN order.

        Every address that could be read, including the all-zero,
        broadcast and multicast ones that `macs` leaves out.
        """
        return list(dict.fromkeys(net.macaddr for net in self.networks if net.macaddr))

    @property
    def macs(self) -> list[str]:
        """The addresses that name this guest, each once, in netN order.

        Leaves out `00:00:00:00:00:00` and multicast addresses (bit 0 of
        the first byte set, so `ff:ff:ff:ff:ff:ff` too), which can't
        identify one device. Use this to link the guest to a device that a
        router or scanner sees.
        """
        return [mac for mac in self.all_macs if _device_mac(mac)]

    @classmethod
    def from_api(cls, raw: Any, vmid: int) -> Self:
        """Read the netN entries, in any order of their keys.

        Proxmox writes `<model>=<address>,bridge=..`, but a hand-edited
        config is served as written, also as `model=..,macaddr=..`.
        """
        networks: list[QemuNetwork] = []
        for key, options in _net_entries(raw, vmid):
            model = options.get("model")
            address = options.get("macaddr")
            for option, value in options.items():
                if option in QEMU_NIC_MODELS:
                    model = model or option
                    address = address or value
                    break
            else:
                if not model:
                    model, address = _newer_nic_model(options, address)
            if model and model not in QEMU_NIC_MODELS:
                _log_unknown("Unknown QEMU NIC model encountered: %r", model)
            networks.append(
                QemuNetwork(
                    key=key,
                    model=model,
                    macaddr=_mac(address, vmid, key),
                    bridge=options.get("bridge") or None,
                )
            )
        return cls(networks=networks)


@dataclass(slots=True)
class LXCConfig:
    """What `nodes/{node}/lxc/{vmid}/config` says about a container's interfaces.

    Only the network devices are read, see QemuConfig.
    """

    networks: list[LXCNetwork] = field(default_factory=list)

    @property
    def all_macs(self) -> list[str]:
        """The addresses of the interfaces, each once, in netN order.

        Every address that could be read, including the all-zero,
        broadcast and multicast ones that `macs` leaves out.
        """
        return list(dict.fromkeys(net.hwaddr for net in self.networks if net.hwaddr))

    @property
    def macs(self) -> list[str]:
        """The addresses that name this guest, each once, in netN order.

        Leaves out `00:00:00:00:00:00` and multicast addresses (bit 0 of
        the first byte set, so `ff:ff:ff:ff:ff:ff` too), which can't
        identify one device. Use this to link the guest to a device that a
        router or scanner sees.
        """
        return [mac for mac in self.all_macs if _device_mac(mac)]

    @classmethod
    def from_api(cls, raw: Any, vmid: int) -> Self:
        """Read the netN entries."""
        return cls(
            networks=[
                LXCNetwork(
                    key=key,
                    name=options.get("name") or None,
                    hwaddr=_mac(options.get("hwaddr"), vmid, key),
                    bridge=options.get("bridge") or None,
                )
                for key, options in _net_entries(raw, vmid)
            ]
        )


@dataclass(slots=True)
class NodeTask(ProxmoxVEDataClass):
    """Single task status."""

    id: str
    node: str
    pid: int
    pstart: int
    starttime: int
    task_type: str = field(metadata={"alias": "type"})
    upid: str
    user: str

    endtime: int | None = None
    status: str | None = None


@dataclass(slots=True)
class NodeTasks(ProxmoxVEDataClass):
    """List of task nodes."""

    tasks: list[NodeTask]


@dataclass(slots=True)
class ClusterNetworkResource(ProxmoxVEDataClass):
    """Represents a SDN or physical cluster network interface definition."""

    id: str
    node: str
    resource_type: ResourceType = field(metadata={"alias": "type"})
    status: str = "unknown"

    class Config(BaseConfig):
        """Class configuration."""

        allow_unknown_fields = True


def route_pve_resource(data: Any) -> type:
    """Map the raw API type attribute directly to the correct parsing target."""
    if isinstance(data, dict) and (kind := data.get("type")):
        match kind:
            case ResourceType.NODE | "node":
                return ClusterNodeResource
            case ResourceType.QEMU | "qemu":
                return ClusterQemuResource
            case ResourceType.LXC | "lxc":
                return ClusterContainerResource
            case ResourceType.STORAGE | "storage":
                return ClusterStorageResource
            case ResourceType.NETWORK | "network":
                return ClusterNetworkResource
    raise ValueError(f"Unsupported or missing Proxmox resource type tag: {data}")


ProxmoxResource = Annotated[
    ClusterNodeResource
    | ClusterQemuResource
    | ClusterContainerResource
    | ClusterStorageResource
    | ClusterNetworkResource,
    Discriminator(
        variant_tagger_fn=route_pve_resource,
        include_subtypes=True,  # Satisfies the internal Mashumaro safety guardrail
    ),
]


def deserialize_resource_list(value: Any) -> list[Any]:
    """Manually route each raw dictionary item to its corresponding dataclass."""
    if not isinstance(value, list):
        return []

    parsed_items: list[Any] = []
    for item in value:
        if not isinstance(item, dict):
            continue

        kind = item.get("type")
        try:
            match kind:
                case "node":
                    parsed_items.append(ClusterNodeResource.from_dict(item))
                case "qemu":
                    parsed_items.append(ClusterQemuResource.from_dict(item))
                case "lxc":
                    parsed_items.append(ClusterContainerResource.from_dict(item))
                case "storage":
                    parsed_items.append(ClusterStorageResource.from_dict(item))
                case "network":
                    parsed_items.append(ClusterNetworkResource.from_dict(item))
                case "pool" | "sdn" | "openvz":
                    continue
                case _:
                    _log_unknown("Skipping unknown Proxmox resource type: %r", kind)
        except Exception:
            _LOGGER.exception("Failed to parse resource item %r", item.get("id"))

    return parsed_items


@dataclass(slots=True)
class ClusterResourcesCollection(ProxmoxVEDataClass):
    """Container mapping to deserialize raw /cluster/resources payloads securely."""

    resources: list[
        ClusterNodeResource
        | ClusterQemuResource
        | ClusterContainerResource
        | ClusterStorageResource
        | ClusterNetworkResource
    ] = field(
        default_factory=list,
        metadata={"deserialize": deserialize_resource_list},
    )

    def __iter__(self) -> Any:
        """Provide iteration."""
        return iter(self.resources)

    @property
    def nodes(self) -> list[ClusterNodeResource]:
        """Return the node resources."""
        return [r for r in self.resources if isinstance(r, ClusterNodeResource)]

    @property
    def qemu(self) -> list[ClusterQemuResource]:
        """Return the QEMU virtual machine resources."""
        return [r for r in self.resources if isinstance(r, ClusterQemuResource)]

    @property
    def lxc(self) -> list[ClusterContainerResource]:
        """Return the LXC container resources."""
        return [r for r in self.resources if isinstance(r, ClusterContainerResource)]

    @property
    def storage(self) -> list[ClusterStorageResource]:
        """Return the storage resources."""
        return [r for r in self.resources if isinstance(r, ClusterStorageResource)]


@dataclass(slots=True)
class ClusterCache:
    """Centralized, indexed state hub storing real-time telemetry metrics."""

    nodes: dict[str, ClusterNodeResource] = field(default_factory=dict)
    qemu: dict[int, ClusterQemuResource] = field(default_factory=dict)
    lxc: dict[int, ClusterContainerResource] = field(default_factory=dict)
    storage: dict[str, ClusterStorageResource] = field(default_factory=dict)
