import sys
import unittest
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from ata import parse_identify


ATA_SAMPLE = """
Commands/features:
    * SANITIZE feature set
    * BLOCK_ERASE_EXT command
    * CRYPTO_SCRAMBLE_EXT command
    * OVERWRITE_EXT command
Security:
        supported
        not enabled
        not locked
        not frozen
        not expired: security count
        supported: enhanced erase
"""


class ATATests(unittest.TestCase):

    def test_security_supported(self):
        self.assertTrue(
            parse_identify(ATA_SAMPLE).security_supported
        )

    def test_enhanced(self):
        self.assertTrue(
            parse_identify(ATA_SAMPLE).enhanced_erase
        )

    def test_sanitize(self):
        self.assertTrue(
            parse_identify(ATA_SAMPLE).sanitize_supported
        )

    def test_block_erase(self):
        self.assertTrue(
            parse_identify(ATA_SAMPLE).block_erase
        )

    def test_crypto(self):
        self.assertTrue(
            parse_identify(ATA_SAMPLE).crypto_scramble
        )

    def test_overwrite(self):
        self.assertTrue(
            parse_identify(ATA_SAMPLE).overwrite
        )

    def test_methods(self):
        self.assertEqual(
            len(parse_identify(ATA_SAMPLE).methods), 5
        )

    def test_unlocked(self):
        self.assertFalse(
            parse_identify(ATA_SAMPLE).locked
        )

    def test_unfrozen(self):
        self.assertFalse(
            parse_identify(ATA_SAMPLE).frozen
        )

    def test_locked(self):
        caps = parse_identify(
            ATA_SAMPLE.replace("not locked", "locked")
        )
        self.assertTrue(caps.locked)
        self.assertIn("Support verrouille", caps.blockers)

    def test_frozen(self):
        caps = parse_identify(
            ATA_SAMPLE.replace("not frozen", "frozen")
        )
        self.assertTrue(caps.frozen)
        self.assertIn("Support gele", caps.blockers)

    def test_enabled(self):
        caps = parse_identify(
            ATA_SAMPLE.replace("not enabled", "enabled")
        )
        self.assertTrue(caps.security_enabled)
        self.assertTrue(caps.blockers)

    def test_empty(self):
        caps = parse_identify("")
        self.assertFalse(caps.methods)
        self.assertTrue(caps.blockers)

    def test_unsupported(self):
        caps = parse_identify(
            "Security:\n        not supported\n"
        )
        self.assertFalse(caps.security_supported)
        self.assertFalse(caps.methods)

    def test_incomplete(self):
        caps = parse_identify(
            "Security:\n        supported\n"
        )
        self.assertFalse(caps.security_known)
        self.assertTrue(caps.blockers)

    def test_negative_sanitize(self):
        caps = parse_identify(
            "not supported: SANITIZE feature set"
        )
        self.assertFalse(caps.sanitize_supported)

    def test_valid_sample(self):
        caps = parse_identify(ATA_SAMPLE)
        self.assertTrue(caps.security_known)
        self.assertFalse(caps.blockers)

    def test_contradictory_state(self):
        caps = parse_identify(
            ATA_SAMPLE.replace(
                "not locked", "not locked\n        locked"
            )
        )
        self.assertFalse(caps.security_known)
        self.assertTrue(caps.blockers)


if __name__ == "__main__":
    unittest.main()
