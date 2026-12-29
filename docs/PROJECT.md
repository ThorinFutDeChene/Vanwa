# Vanwa

Publisher: Thorinux Systems
Version candidate Manager + ISO : 0.1.0-dev13 (non publiée)
Checkpoint : P08.18, préparation recette P08.19
Dernier ISO public vérifié : 0.1.0-dev11 (P08.7)
DEV12 Manager/helper : candidat non publié, qualification Lenovo Ubuntu 26.04
exacte acquise (preuves séparées). Le helper hôte reste en version indépendante
0.1.0~dev12, code et protocole inchangés.

Le candidat DEV13 intègre DEV12 et les lots P08.8 à P08.18. Les moteurs HDD,
ATA et NVMe existants ont des gardes renforcées ; les nouvelles familles
TCG/SAS/USB/SD/eMMC/UFS restent des diagnostics candidats non activés pour
l'effacement. Pas de garantie PURGE universelle. Voir ERASURE_PROTOCOL_MATRIX.md
et chaque document de lot. Pas de nouvelle ISO compilée ici, ni tag/release.
Les recettes natives, physiques et la publication indépendante restent à
qualifier. STABLE inchangée.

## Architecture

Vanwa Eraser:
- Bootable Linux environment.
- Hardware detection.
- Disk operation supervision.
- Technical report generation.

Vanwa Manager:
- Windows and Linux.
- Technical report consultation.
- Company configuration.
- PDF generation and printing.

## Compatibility

Historical Thorinux Disk Eraser identifiers
are temporarily retained in the source code
and technical report schema.

They must remain readable after migration.

## Roadmap — reprise 5f89e8a

The P04 HDD physical integration and P06/P07 Manager/PyInstaller commits
exist; physical HDD qualification on actual hardware remains separate.
P03.8i (JSON v2) and P03.8j (optional handwritten signature) retain their
previous requirements; implementation in the tree does not imply acceptance.

P03.8k — Manager portability (cross-cutting; before final P03.8h / P03.9):
- P03.8k1: one Python source, relative paths, Linux launcher and Windows runtime
  assembly, no mandatory DEB or frozen Manager EXE.
- P03.8k2: Windows 10/11 qualification without installed Python, standard user,
  offline, removable FAT32/exFAT media, Tk GUI, JSON/PDF, branding and signatures.
  Review Windows reparse-point handling, secure reads/writes, and deferred signing.
- P03.8k3: integrate Manager payload into the USB data partition without replacing
  existing certificates or company configuration; qualify relocation and updates.
- Linux: system Python/Tk, temporary environment for missing Python packages;
  offline wheelhouse or explicitly authorized network bootstrap. Qualify on Ubuntu.
- Respect application-control and removable-media policies; no circumvention.

Final P03.8h qualification and P03.9 ISO remain gated by these items and
physical engine qualification. SATA SSD and NVMe physical engines are not
qualified by the Manager distribution work.

P03.8k3b: fresh Manager installation on a prepared FAT32/exFAT USB data
partition, with exclusive file creation, SHA-256 readback and collision refusal.
P03.8k3c: explicit update and recovery on the prepared USB partition. Stage the
combined payload, verify SHA-256 manifests, preserve the previous version until
commit, and restore on failure. User directories are outside the transaction.
Identical content is a no-op; version ordering is not implemented. Interrupted
transactions require explicit recovery; filesystem corruption is not recoverable
by this mechanism.
Physical USB qualification remains required.

P03.8k3d: bundle Linux x86-64 wheels for CPython 3.10–3.14 in the combined
Windows payload. Offline installation on a clean CPython 3.14 environment was
qualified locally; other Python versions still need execution qualification.
P03.8k3e: combined ISO/Manager data-partition preparation via the optional third
argument to prepare-data.sh. Validate the combined payload and offline wheels
before copying, preserve user directories, refuse different ISO or existing
Manager, allow an identical ISO on retry, and avoid global sync. The bootable
ISO remains a separate image; the Manager is placed on the writable partition.
Physical USB and Windows desktop acceptance remain required.

P05.1a: read-only native ATA and NVMe capability discovery.
Device identity is checked before and after native interrogation.
Automated tests mock native commands.
Physical SSD erasure remains disabled.

P05.1b1: separate read-only SSD probe authorization from physical
execution authorization. Native qualification blockers can be bypassed
only for read-only capability discovery. All other protection blockers
remain effective. Physical SSD erasure remains disabled.

P05.1b2: conservative NVMe namespace scope validation.
Require a single identified namespace, matching active and allocated
namespace inventories, controller serial and selected namespace identity.
Namespace ID is not inferred from the Linux device name.
This checkpoint validates supplied evidence only; native evidence
collection and physical execution remain separate.

P05.1b3: collect native NVMe controller identity, kernel NSID,
active and allocated namespace inventories. Require two consistent
observations and repeat protected-device checks.
Native commands are mocked in automated tests.
Evidence collection does not constitute exclusive locking or
physical erasure authorization.

P05.1b4: exclusive read-only SSD preflight restricted to root
in Vanwa Live. Verify block device identity, path, capacity,
sector geometry, native capabilities and NVMe scope.
An exclusive namespace descriptor does not lock the entire
NVMe controller or subsystem. Native physical erasure remains
disabled and requires additional execution-time safeguards.

P05.2a: ATA physical operation planning and result validation.
Select a supported native method from SSD preflight evidence.
Distinguish command acceptance, running, confirmed completion,
failure and unknown state. Unmeasured erased bytes remain unknown.
Native destructive execution is not enabled by this checkpoint.

P05.2b: ATA Sanitize status interpretation and supervision.
Distinguish native acceptance, running, failure, stale success
and confirmed firmware completion. Unknown completion cannot
produce a successful result. Monitoring interruption does not
imply that the firmware stopped. Never retry automatically.
The native execution backend remains disabled.

P05.2 native ATA backend:
- Sanitize Block Erase, Crypto Scramble and Overwrite.
- Secure Erase and Enhanced Secure Erase supervision.
- Native commands bound to an inherited exclusive descriptor.
- Persistent password recovery storage required before ATA Security
  activation.
- No automatic destructive retry.
- No invented erased-byte measurements.
- Native command tests use mocked subprocesses.
- GUI and privileged worker integration remain disabled.
- Persistent recovery-store implementation and physical acceptance
  remain required.

P05.3 native NVMe backend:
- Sanitize Block Erase, Crypto Erase and Overwrite.
- Format User Data Erase and Crypto Erase.
- Local PCIe single-controller, single-namespace policy.
- Controller and namespace identity revalidation.
- Preserve LBA format and protection information.
- Decode Sanitize status and reject stale completion evidence.
- No automatic destructive retry.
- Unknown erased-byte measurements remain unknown.
- Native execution mocked during automated qualification.
- Physical qualification and privileged worker integration pending.

P05.4-P05.6 integration foundation:
- Common HDD, ATA SSD and NVMe physical result contract.
- Unified physical engine dispatch.
- Validate native operation identity and completion evidence.
- Preserve unavailable firmware measurements as null.
- Distinguish measured erasure percentage from firmware progress.
- Root and Live environment required.
- Existing GUI and privileged worker restrictions preserved.
- Native report-schema integration and worker registration pending.
- Persistent ATA recovery storage and physical acceptance pending.

P05 integration: persistent ATA recovery records.
Recovery credentials are isolated from certificate exports.
Require exclusive record creation, restrictive permissions,
storage identity checks, file and directory synchronization,
and successful readback before security activation.
Reject native results with unexpected methods or operation plans.
Filesystems unable to enforce private recovery storage are refused.
Recovery records are not automatically reused for destructive commands.
Physical acceptance and operator recovery workflow remain pending.

P05 Live SSD integration:
- Dedicated privileged SSD worker and unprivileged client.
- Explicit two-stage preparation and operation confirmation.
- Revalidate confirmed plan before native execution.
- Persistent ATA recovery store supplied by protected storage.
- Validate physical results and indeterminate progress.
- Existing HDD worker remains unchanged.
- Worker is not yet registered in sudoers or enabled in the GUI.
- Automated protocol qualification uses mocked native engines.

P05 native GUI and report integration:
- Live admission for SATA SSD and NVMe devices.
- Explicit confirmation of the native method.
- Separate privileged SSD worker authorization.
- Native SSD results integrated into JSON schema v2.
- Unknown native measurements remain unavailable.
- Indeterminate results cannot establish successful erasure.
- Portable Manager includes native report validation.
- Documentary validation remains independent of Linux hardware engines.
- Native engine imports are deferred to physical execution conversion.
- Historical HDD and simulation report compatibility preserved.
- Hardware acceptance remains mandatory.

P05.7 documentary qualification:
- Native SATA and NVMe results included in multisupport recaps.
- Preserve historical recap schema and counters.
- Indeterminate operations are unsuccessful, not confirmed erasures.
- Physical report details reflect actual simulation and verification flags.
- Recheck cancellation after explicit native confirmation.
- Recheck cancellation before temporary ATA security activation.
- No physical erasure performed during automated qualification.

## P07 — diagnostic, ergonomie et qualification

P07.1/P07.2/P07.2a : journal persistant, diagnostic structuré IA et correction de
compatibilité ; P07.3 : information batterie, veille Live et contrastes. Base locale
Lenovo qualifiée 1 440 tests. P07.4/P07.5/P07.6/P07.7 : voir
[P07.4-P07.7-reprise.md](P07.4-P07.7-reprise.md) pour le candidat intégrant une
confirmation globale, la traçabilité hôte de tous les supports, le précontrôle de
publication documentaire et le hook de démarrage idempotent. Qualification
logicielle indépendante du matériel. Le Manager doit accompagner le nouvel Eraser
(report v3, recap v2, lecture historique conservée). P07.8 : recette Lenovo, nouvelle
version DEV distincte, reconstruction ISO et publication après qualification ;
P07.9 : essais physiques encadrés, dont montage réel, boot, énergie et persistance
sur la clé. Aucun succès d'effacement réel n'est déduit des tests logiciels.


### P08.1 — Contrôle des mises à jour du support natif

DEV5 publiée le 27 décembre 2026 (préversion) : voir `docs/P08.1-mises-a-jour.md`. Contrôle non bloquant,
ISO et Manager indépendants, téléchargement vérifié, activation d'un Manager
versionné, application native Linux séparée avec sauvegarde. Recette Windows,
FAT32 et mise à jour matérielle réelle restent à réaliser.


### P08.2 — Reprise DEV6 après retour terrain HP

Base exacte publiée `v0.1.0-dev5` (5e86ac2dbe8cbf6d46ce5f92f645eba8a32ee296).
Le démarrage UEFI et le journal transféré sont observés. SSD ATA gelé,
précontrôle interrompu avant écriture ; pas de certificat de réussite.
Voir docs/P08.2-ATA-preflight.md et docs/P08.2-reprise.md.
Les corrections et les tests non destructifs ne valent pas recette matérielle.
Conserver la clé fonctionnelle et les rapports ; tester la mise à niveau DEV5
vers la prochaine DEV sans formatage et sans modifier de tag publié.

### P08.3 — Mise à jour ISO sans dépendance au presse-papiers

Manager uniquement : la DEV6 reste la dernière ISO qualifiée. Copie relue avec retour explicite, script personnel sauvegardable hors clé, instructions accessibles après téléchargement. L’outil natif de mise à jour et ses protections restent inchangés.

### P08.4 — Contrôle guidé du gel ATA

Vérification en lecture seule sur SSD sélectionné, protocole worker sans jeton, identité et topologie recontrôlées avant/après, journal conservé. Pas de dégel automatique qualifié, aucun changement de sécurité/antiveille. Rapport et confirmation d’effacement restent indépendants. Manager distingue ces nouveaux journaux de diagnostic (aucun effacement). Voir docs/P08.4-ATA-recheck.md.

### P08.5 — Progression et résultat persistant de la mise à jour ISO

Manager uniquement ; ISO DEV8 inchangée. Phases et mesures réelles depuis le PC hôte, journal technique et résultat durable, fermeture sans interrompre une écriture et consultation ultérieure. Les sauvegardes et contrôles natifs restent obligatoires. Voir [P08.5-native-update-progress.md](P08.5-native-update-progress.md). Recettes matérielles restant indépendantes de la CI.

## P08.6 — Actions système manuelles du Live

Retour utilisateur HP 28/12/2026 : sur l'inventaire et le dialogue de contrôle SSD ATA, il manque les commandes de redémarrage et extinction. Le Live propose les deux boutons, également après intervention. Aucune action automatique, aucun contournement du firmware. Confirmation explicite, synchronisation des données, revalidation de l'environnement Live, `systemctl poweroff` ou `systemctl reboot` sans force. Blocage pendant un traitement ou contrôle ATA ; alerte si un firmware antérieur demeure indéterminé ou des exports restent en attente. Le journal de demande conservé distingue redémarrage et arrêt ; il ne certifie pas l'extinction réelle. Manager P08.5 reste compatible et son suivi d'ISO est conservé.
