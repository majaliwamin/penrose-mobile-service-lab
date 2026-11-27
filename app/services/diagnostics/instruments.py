"""External instrument interfaces. No simulated instrument readings are produced."""

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from importlib.util import find_spec

from .models import Evidence, evidence_ref, unavailable, utc_now


@dataclass
class InstrumentInfo:
    instrument_id: str
    kind: str
    capability: str
    driver: str
    connected: bool
    identity: str | None
    status: str
    reason: str | None = None
    metadata: dict = field(default_factory=dict)

    def to_dict(self):
        return asdict(self)


@dataclass
class InstrumentReading:
    instrument_id: str
    metric: str
    value: object | None
    unit: str
    status: str
    timestamp: str = field(default_factory=utc_now)
    confidence: str = "low"
    reason: str | None = None
    evidence_ref: str | None = None

    def to_dict(self):
        return asdict(self)

    def to_evidence(self, name=None):
        if self.status == "instrument" and self.value is not None:
            return Evidence(
                name=name or self.metric,
                value=self.value,
                status="instrument",
                source=f"external_instrument:{self.instrument_id}",
                timestamp=self.timestamp,
                confidence=self.confidence,
                evidence_ref=self.evidence_ref or evidence_ref(self.instrument_id, self.value),
            )
        return unavailable(name or self.metric, f"external_instrument:{self.instrument_id}",
                           self.reason or "No instrument reading was available.", status=self.status)


class InstrumentAdapter(ABC):
    """Interface for a real instrument driver or an explicitly labelled test double."""

    kind = "generic"
    capability = "unknown"
    driver = "none"
    id_prefix = "instrument"

    def driver_available(self):
        return bool(find_spec(self.driver))

    @abstractmethod
    def discover(self):
        """Return a list of InstrumentInfo objects for identified hardware only."""

    @abstractmethod
    def connect(self, instrument_id):
        """Connect to an identified instrument and return InstrumentInfo."""

    @abstractmethod
    def read(self, instrument_id, metric):
        """Return an InstrumentReading. Never synthesise values."""

    def disconnect(self, instrument_id):
        return None


class SerialInstrumentAdapter(InstrumentAdapter):
    """USB serial discovery using PySerial when it is installed."""

    kind = "usb_serial"
    capability = "serial_telemetry"
    driver = "serial"
    id_prefix = "serial"

    def discover(self):
        if not self.driver_available():
            return [InstrumentInfo("serial-driver", self.kind, self.capability, self.driver, False,
                                   None, "unsupported", "PySerial is not installed.")]
        from serial.tools import list_ports

        return [
            InstrumentInfo(
                instrument_id=f"serial:{port.device}",
                kind=self.kind, capability=self.capability, driver=self.driver,
                connected=False, identity=port.hwid or port.device, status="detected",
                metadata={"device": port.device, "description": port.description or ""},
            )
            for port in list_ports.comports()
        ]

    def connect(self, instrument_id):
        if not instrument_id.startswith("serial:"):
            raise ValueError("unsupported instrument id")
        if not self.driver_available():
            return InstrumentInfo(instrument_id, self.kind, self.capability, self.driver, False,
                                  None, "unsupported", "PySerial is not installed.")
        import serial

        path = instrument_id.split(":", 1)[1]
        handle = serial.Serial(path, timeout=1)
        handle.close()
        return InstrumentInfo(instrument_id, self.kind, self.capability, self.driver, True,
                              path, "detected", "Serial port opened and closed for identification.")

    def read(self, instrument_id, metric):
        return InstrumentReading(instrument_id, metric, None, "", "unsupported",
                                 reason="No protocol implementation is configured for this serial instrument.")


class USBInstrumentAdapter(InstrumentAdapter):
    """USB device discovery using PyUSB when installed. No data is read."""

    kind = "usb"
    capability = "usb_device_metadata"
    driver = "usb"
    id_prefix = "usb"

    def discover(self):
        if not self.driver_available():
            return [InstrumentInfo("usb-driver", self.kind, self.capability, self.driver, False,
                                   None, "unsupported", "PyUSB is not installed.")]
        import usb.core

        found = []
        for device in usb.core.find(find_all=True):
            identity = f"vid:{device.idVendor:04x} pid:{device.idProduct:04x} bus:{device.bus} addr:{device.address}"
            found.append(InstrumentInfo(
                instrument_id="usb:" + identity, kind=self.kind, capability=self.capability,
                driver=self.driver, connected=False, identity=identity, status="detected",
                metadata={"vendor_id": device.idVendor, "product_id": device.idProduct},
            ))
        return found

    def connect(self, instrument_id):
        return InstrumentInfo(instrument_id, self.kind, self.capability, self.driver, False, None,
                              "unsupported", "Protocol binding for this USB instrument is not configured.")

    def read(self, instrument_id, metric):
        return InstrumentReading(instrument_id, metric, None, "", "unsupported",
                                 reason="No validated USB instrument protocol is configured.")


class HIDInstrumentAdapter(InstrumentAdapter):
    """HID enumeration using hidapi when installed. No readings are simulated."""

    kind = "hid"
    capability = "hid_device_metadata"
    driver = "hid"
    id_prefix = "hid"

    def discover(self):
        if not self.driver_available():
            return [InstrumentInfo("hid-driver", self.kind, self.capability, self.driver, False,
                                   None, "unsupported", "hidapi is not installed.")]
        import hid

        found = []
        for device in hid.enumerate():
            identity = f"vid:{device.get('vendor_id'):04x} pid:{device.get('product_id'):04x}" if device.get("vendor_id") else None
            found.append(InstrumentInfo(
                instrument_id="hid:" + (identity or str(device.get("path"))),
                kind=self.kind, capability=self.capability, driver=self.driver,
                connected=False, identity=identity or str(device.get("product_string") or "unidentified"),
                status="detected", metadata={"path": str(device.get("path") or "")},
            ))
        return found

    def connect(self, instrument_id):
        return InstrumentInfo(instrument_id, self.kind, self.capability, self.driver, False, None,
                              "unsupported", "HID report protocol is not configured.")

    def read(self, instrument_id, metric):
        return InstrumentReading(instrument_id, metric, None, "", "unsupported",
                                 reason="No validated HID report protocol is configured.")


class VISAInstrumentAdapter(InstrumentAdapter):
    """Bench instruments via PyVISA when installed. No readings are simulated."""

    kind = "visa"
    capability = "bench_instrument"
    driver = "pyvisa"
    id_prefix = "visa"

    def discover(self):
        if not self.driver_available():
            return [InstrumentInfo("visa-driver", self.kind, self.capability, self.driver, False,
                                   None, "unsupported", "PyVISA is not installed.")]
        import pyvisa

        resources = pyvisa.ResourceManager().list_resources()
        return [
            InstrumentInfo(instrument_id="visa:" + resource, kind=self.kind, capability=self.capability,
                           driver=self.driver, connected=False, identity=resource, status="detected")
            for resource in resources
        ]

    def connect(self, instrument_id):
        return InstrumentInfo(instrument_id, self.kind, self.capability, self.driver, False, None,
                              "unsupported", "VISA query protocol is not configured.")

    def read(self, instrument_id, metric):
        return InstrumentReading(instrument_id, metric, None, "", "unsupported",
                                 reason="No validated VISA query protocol is configured.")


class InstrumentManager:
    """Discovers instruments and exposes only real, identified connections."""

    def __init__(self, adapters=None):
        self.adapters = adapters or [
            SerialInstrumentAdapter(), USBInstrumentAdapter(), HIDInstrumentAdapter(), VISAInstrumentAdapter()
        ]

    def discover(self):
        states = []
        for adapter in self.adapters:
            try:
                states.extend(adapter.discover())
            except Exception as exc:  # noqa: BLE001 - driver failures must be reported, not hidden
                states.append(InstrumentInfo(
                    "driver:" + adapter.driver, adapter.kind, adapter.capability, adapter.driver,
                    False, None, "error", f"{type(exc).__name__}: {exc}"
                ))
        return states

    def connect(self, instrument_id):
        for adapter in self.adapters:
            if instrument_id.startswith(adapter.id_prefix + ":"):
                return adapter.connect(instrument_id)
        return InstrumentInfo(instrument_id, "unknown", "unknown", "none", False, None,
                              "unsupported", "No adapter handles this instrument id.")

    def read(self, instrument_id, metric):
        for adapter in self.adapters:
            if instrument_id.startswith(adapter.id_prefix + ":"):
                return adapter.read(instrument_id, metric)
        return InstrumentReading(instrument_id, metric, None, "", "unsupported",
                                 reason="No adapter handles this instrument id.")


__all__ = [
    "HIDInstrumentAdapter",
    "InstrumentAdapter",
    "InstrumentInfo",
    "InstrumentManager",
    "InstrumentReading",
    "SerialInstrumentAdapter",
    "USBInstrumentAdapter",
    "VISAInstrumentAdapter",
]
