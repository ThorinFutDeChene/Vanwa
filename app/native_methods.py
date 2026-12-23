"""Shared native method identifiers; no hardware dependencies."""

ATA_PRIORITY = (
    "ATA Sanitize Block Erase",
    "ATA Sanitize Crypto Scramble",
    "ATA Sanitize Overwrite",
    "ATA Enhanced Secure Erase",
    "ATA Secure Erase",
)

NVME_PRIORITY = (
    "NVMe Sanitize Block Erase",
    "NVMe Sanitize Crypto Erase",
    "NVMe Sanitize Overwrite",
    "NVMe Format User Data Erase",
    "NVMe Format Crypto Erase",
)
