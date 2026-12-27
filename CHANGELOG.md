# Changelog

## 0.1.0-dev5 — P08.1 (candidate, not yet published)

- Nonblocking public release checks at Manager startup, separate ISO/Manager versions.
- Verified USB-local downloads and versioned Manager activation; original payload and user data remain untouched.
- Native ISO update preparation and explicit Linux application with backup, bounded boot prefix, readback and data comparison.
- Combined Windows/Linux payload and real FAT32/physical update qualification pending.
- Live session stays open at completion; explicitly ignore logind idle actions, without disabling hardware safety protections.
- Low/critical battery reserve visibly warned and journaled even when AC is online.
- Live-only screen, system sleep and precise USB safeguards; targeted ATA standby/APM policy before HDD overwrite, with diagnostics.

## 0.1.0-dev4 — P07.8 (candidate, not yet published)

- Persistent per-support diagnostics, retained on incidents.
- Screen sleep, battery, legibility and simplified target confirmation.
- Host traceability for every disk: report v3, recap v2; historical documents remain readable.
- Atomic documentary publication preflight before physical operations.
- Generated boot menu idempotence; matched portable Manager.
- Dedicated ISO identity and verification of embedded source manifest.
- Hardware, Secure Boot, actual FAT/exFAT and physical erasure remain separately gated.

## 0.1.0-dev3 - P03.8c1

- Project renamed Vanwa.
- Initial public source repository.
- GPL-3.0-only source code license.
- ATA and NVMe capability parsers.
- Simulation engines and supervision.
- Multiple disk progress management.
- Cancellation management.
- Protected simulation reports.
- Versioned JSON report schema.
- Baseline: 237 automated tests.

Physical disk erasure remains disabled.
