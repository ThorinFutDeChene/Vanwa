# P08.7 — SATA logical CLEAR (DEV11)

This lot implements the deliberately separate method
`ATA SSD logical overwrite and full readback (CLEAR)`. Native ATA/NVMe
selection and DEV8 read-only ATA recheck are unchanged. No native command
is inferred to be usable just because ATA Security is frozen. There is
no automatic thaw, restart, hotplug, reset, password, PSID or erase
fallback. The operator must explicitly select and separately confirm
CLEAR after the native-preflight refusal. A support with an admissible
native method cannot be silently downgraded.

## Current eligibility and proof

- Vanwa Live, root-only worker, explicit SATA SSD, not USB/boot/data,
  current full-disk identity, unique serial and available WWID, geometry,
  topology, no mounts/holders, kernel writable state, exclusive block
  descriptor and the original protected-media controls.
- Preflight uses a read-only exclusive descriptor and fixed interrogation
  commands (hdparm IDENTIFY text and hexadecimal IDENTIFY data; native
  maximum if HPA/AMAC is advertised; DCO IDENTIFY if DCO is advertised).
  There is no destructive command at discovery. The 256-word raw response
  must be complete, checksummed if the optional integrity signature is
  present, and corroborate serial/model, capacity, logical sector size
  and security state. Support absence is derived from valid identify
  feature fields, not from a failed ATA command. Contradictions or an
  unsupported/failed inquiry when the feature is announced refuse CLEAR.
- Valid legacy HPA support and extended accessible-maximum (AMAC) support
  are distinguished. Any present maximum restriction or differing
  capacity is refused; DCO's real capacity, where supported, must agree.
  Current supported logical sectors are 512 or 4096 bytes. Nonmodern,
  incomplete/invalid ATA identify, unconfirmed sector geometry, unknown
  solid-state designation, or missing advanced capacity evidence are
  conservative exclusions rather than guessed capabilities.
- Security status must be known, not enabled, not locked, and count
  explicitly not expired. Only Security Frozen or absence of all native
  methods qualifies. Any advertised/ambiguous Sanitize capability
  (including raw high feature bits) is refused in this first logical lot.
  Sanitize Freeze and Security Freeze are distinct; independent native
  Sanitize execution while Security Frozen is not asserted or enabled.
- Existing native recovery records are checked without opening a record
  or reading its password; any unresolved record blocks CLEAR, including
  potentially changed capacity. The current key's persistent diagnostics
  are scanned read-only and bounded: a native command/engine start without
  a matching proof of completed native command, report and terminal success
  is unresolved. A canonical pre-start refusal is not native execution.
  Known shutdown audit and a proven independent CLEAR-only execution are
  not confused with native attempts. Invalid/unknown target history,
  damaged or unsafe storage, excess bounds or ambiguity are refusals.
  Never delete history as a way to unblock the tool. A missing or replaced
  previous key cannot prove another environment's command history.
- The CLEAR plan retains path, major:minor, serial, capacity and method;
  logical sector size and a SHA-256 digest of stable identity/topology,
  capacity and capability facts are added only for CLEAR. Exact plan
  confirmation is mandatory. The same evidence is obtained again on a
  writable exclusive descriptor and must match the confirmed plan before
  the first write. The existing native 5-field plan stays unchanged.
- Geometry/path/protected media/holders/serial/topology are also checked
  before and periodically during the loop, between write/flush/read and
  after readback. A final full preflight must agree before confirmation of
  completion. Another unresolved native operation cannot be superseded.

## I/O proof and limitations

The HDD descriptor algorithm supplies one full zero pass, aligned write
counts, fsync, kernel block buffer flush/invalidation, and full exact
readback. CLEAR reuses it without HDD standby or APM commands. Zero write
and full verified read counts are measured; short aligned writes are
completed, invalid/unaligned writes and short/mismatched reads fail.
Cancellation, failed synchronization, lost target/identity, missing
final evidence or a partial operation cannot be successful. A completed
result requires written=verified=capacity, native return code absent and
verification method "Full logical addressable readback after sync".

This is CLEAR over **addressable logical LBAs only**. It is not PURGE,
not cryptographic erasure, not proof of inaccessible/remapped/reserved
flash cells, not a certification of the software to any standard.
No physical hardware test is claimed. Field results on the Samsung and
other device combinations remain open. The actual presence of all
required ATA responses on this specific firmware must be established
during authorized field preflight, without any unlock or firmware action.

The HDD algorithm was factored into one internal descriptor loop;
historical HDD preflight and power management remain in their own caller,
and its prior test behavior is retained. NVMe and native ATA priority,
worker selection and execution paths have not changed.

## Qualification sources

- Debian trixie hdparm manual (hdparm 9.65): read-only IDENTIFY/-N/DCO
  inquiry and hexadecimal output; the -N setter is never used.
  https://manpages.debian.org/trixie/hdparm/hdparm.8.en.html
- Debian source hdparm 9.60 (parser and native-maximum command selection):
  https://sources.debian.org/src/hdparm/9.60%2Bds-1/identify.c
  https://sources.debian.org/src/hdparm/9.60%2Bds-1/hdparm.c
- Linux ATA identify helpers: word validity, LBA48 and logical sector
  geometry. https://github.com/torvalds/linux/blob/master/include/linux/ata.h

Tests use anonymized IDENTIFY/lsblk/sysfs fixtures, temporary regular
images and doubles for block-device calls/flush/worker authorization.
They cover exact confirmation, frozen/no-method eligibility, unsafe
states, HPA/DCO contradictions, native recovery/uncertain historical
attempt, duplicate identities/holders, partial and failing write/sync/read,
cancellation and final identity failure. The exact dispatch measurement
is checked separately from the independently integrated report validator.
No actual disk, USB, power state, firmware, password or privileged
operation is exercised in these tests.
