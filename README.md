# Vanwa

**Open-source disk erasure and reporting software.**

Developed by Thorinux Systems.

Vanwa is inspired by the Quenya word meaning
lost, gone or departed.

## Components

- Vanwa Eraser: standalone bootable disk erasure environment.
- Vanwa Manager: planned Windows and Linux report manager.

## Project status

Version: 0.1.0-dev3

Development checkpoint: P03.8c1

WARNING: Development version.
Physical HDD integration is present; hardware qualification remains required.
SATA SSD and NVMe physical erasure are not qualified.
Simulation reports are not valid erasure certificates.

## Planned features

- BIOS Legacy and UEFI boot.
- Secure Boot compatibility.
- HDD, SATA SSD and NVMe support.
- Automatic hardware detection.
- Protection of the boot USB device.
- Multiple disk operations.
- Technical JSON reports.
- PDF certificates with company branding.
- Offline operation.

## Development

Run the Ubuntu test suite:

    bash scripts/test-ubuntu.sh

## License

GNU General Public License v3.0 only.

See LICENSE and NOTICE.

## Publisher

Thorinux Systems

## Portable Manager (development)

Build a source-only Linux payload with `python3 scripts/build-manager.py`.
On Windows with full CPython 3.12 (including Tcl/Tk), build the combined
payload with `python scripts/build-manager.py --windows`. The Windows build
requires network access to acquire dependencies; the resulting runtime does not.
For a first installation on an already prepared, mounted VANWA_DATA or TDE_DATA
USB partition, use `python3 scripts/install-manager.py /path/to/combined-payload /path/to/mount`.
The installer verifies copied files and refuses existing Manager files; it never
formats the partition or copies `certificat` or `configuration` from the payload.
Updates of existing installations are not yet supported.
Run `Vanwa-Manager-Windows.cmd` or `sh Vanwa-Manager-Linux.sh`.
Linux requires system Python/Tk; if Python packages are missing, provide compatible
wheels in `Runtime/Linux/wheels` or explicitly set `VANWA_ALLOW_NETWORK=1`.
Windows runtime and actual USB operation still require target-system qualification.
