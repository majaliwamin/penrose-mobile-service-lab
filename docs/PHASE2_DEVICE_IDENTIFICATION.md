# Phase 2 — Advanced device detection and identification

## Objective

Move beyond connection-state detection by adding evidence-based identification
for Windows USB observations and Android devices already visible to ADB. The
implementation deliberately distinguishes an observed USB vendor from a proven
handset model and a chipset hint from verified silicon identity.

## Implemented

- Extract USB VID/PID from Windows Plug-and-Play instance IDs while never
  returning the serial portion of the instance ID.
- Map known USB vendor IDs to Samsung, Google, Xiaomi, Huawei, OPPO, vivo,
  OnePlus, Motorola, MediaTek, Qualcomm, Sony, Lenovo, ASUS, LG, HTC, Apple,
  ZTE and Transsion.
- Classify explicitly advertised interfaces/modes: ADB interface, MTP,
  Fastboot, MediaTek preloader and Qualcomm EDL (9008). Unrecognised modes
  remain `usb_device`; vendor ID alone is not treated as proof of a boot mode.
- Identify a small, explicit Samsung model-code catalogue including the
  Galaxy M13 family. Unknown model codes remain unmapped rather than guessed.
- Infer chipset family only from explicit Android read-only platform properties
  such as `ro.board.platform`, `ro.soc.model` or `ro.hardware`.
- Include provenance, confidence and limitations in the API response and
  Connectivity USB detection panel.
- Add read-only Android identity fields (brand, board platform, SoC, hardware
  and CPU ABI) to the existing device-health report.

## Safety and privacy

- USB instance IDs are masked; only public VID/PID values are exposed.
- No serial, IMEI, phone number, account identifier or pairing code is added.
- No drivers are installed, changed or removed.
- No ADB pairing, connection, reboot, flashing, unlocking or partition write
  is performed by identification.
- EDL and preloader are identification labels only; the application does not
  enter or operate those modes.
- Chipset family is a software-property hint, not a verified silicon result.
- Unknown vendors, model families, chipsets and modes remain unknown.

## Supported identification boundaries

- Android ADB: model/manufacturer, model family when mapped, and chipset-family
  hints when exposed by the device's read-only build properties.
- Windows USB: vendor VID/PID and a conservative interface/mode classification.
- Apple: Apple USB vendor recognition only in this increment. Detailed iPhone
  model, iOS version and recovery/DFU state require a dedicated read-only
  Apple device provider and cannot be inferred from the USB vendor ID alone.
- Tecno, Infinix, OPPO, vivo and other brands are vendor-recognised where
  identifiers are available; unknown model families are not fabricated.

## Validation

Automated tests cover USB VID/PID parsing, serial exclusion, Samsung ADB
interface recognition, Qualcomm EDL, MediaTek preloader, Samsung Galaxy M13
model matching, chipset-property hints and conservative unknown handling.

Physical validation is still required on the Windows workstation and actual
handsets. In particular, confirm the M13 identification against Settings →
About phone and Software information. USB vendor and mode results depend on
the Windows driver and PnP interface descriptors visible to the local machine.
