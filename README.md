# Vanwa

**Open-source disk erasure and reporting software.**

Developed by Thorinux Systems.

Vanwa is inspired by the Quenya word meaning
lost, gone or departed.

## Components

- Vanwa Eraser: standalone bootable disk erasure environment.
- Vanwa Manager: portable Windows and Linux report manager (development).

## Project status

Manager: 0.1.0-dev10 (development candidate)

Eraser ISO candidate: 0.1.0-dev10 (previous published ISO DEV8)

Development checkpoint: P08.6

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
For an existing complete installation, close both Managers and use
`python3 scripts/install-manager.py --update /path/to/combined-payload /path/to/mount`.
The installer stages and verifies the new payload, retains the previous files until
commit, and verifies restoration on failure. An identical payload is a no-op;
select the intended release explicitly (no automatic version ordering).
If interrupted, do not launch the Manager or start another installation. Remount
and run `python3 scripts/install-manager.py --recover /path/to/mount`.
If recovery reports inconsistent data, preserve the transaction for inspection.
Do not run simultaneous installers or remove the USB during installation/update.
FAT/exFAT is not journaled; recovery cannot guarantee survival of filesystem corruption.
Run `Vanwa-Manager-Windows.cmd` or `sh Vanwa-Manager-Linux.sh`.
Linux requires system Python/Tk; if Python packages are missing, provide compatible
wheels in `Runtime/Linux/wheels` or explicitly set `VANWA_ALLOW_NETWORK=1`.
Windows runtime and actual USB operation still require target-system qualification.

To prepare a fresh data partition with both the bootable ISO and the Manager,
extract the combined `Vanwa-Portable-windows-latest` workflow artifact locally,
then run:

    bash scripts/prepare-data.sh /path/to/Vanwa.iso /path/to/mount /path/to/combined-payload

This mode requires the Windows runtime and Linux wheels for CPython 3.10–3.14
(x86-64). It verifies the ISO and copies only the Manager's owned components;
existing user data is preserved. An identical existing ISO can be reused after a
failed Manager install; a different ISO or existing Manager is refused. Use the
explicit Manager update/recovery commands above for an existing installation.
The two-argument ISO-only command remains available. The partition must already
be mounted and provisioned with the boot manager; no formatting is performed.

## DEV8 ISO construction

From the exact clean v0.1.0-dev8 tag (not the Manager-only DEV9 checkout), `bash scripts/build-iso.sh` builds a hybrid
image in a new `dist/Vanwa-v0.1.0-dev8-build.*` directory. The SHA-256,
embedded-source verification and El Torito report are retained with the ISO.
No device is prepared or erased by this build. Actual BIOS/UEFI/Secure Boot
and FAT/exFAT acceptance remain separate. See `docs/P07.8-dev4.md`.


## Mises à jour de la clé native

Le Manager contrôle automatiquement les nouvelles versions de l'ISO et du
Manager, sans bloquer la consultation hors connexion. Après décision de
l'utilisateur, le téléchargement est vérifié et stocké sur VANWA_DATA.
La mise à jour native se fait depuis Linux avec confirmation, sauvegarde externe
et contrôle binaire ; aucun formatage automatique. Voir
`docs/P08.1-mises-a-jour.md`. La recette sur stockage réel reste obligatoire.

P08.5 : suivi sur le PC hôte, résultat durable et journal privé, sans rejouer
automatiquement une migration. Voir `docs/P08.5-native-update-progress.md`.
