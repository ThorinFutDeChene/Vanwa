"""Pure, shared ATA IDENTIFY word decoder. No device I/O."""
import re


def read_words(output, target):
    """Parse hdparm --Istdout only (32 lines of eight 16-bit words)."""
    if not isinstance(output, str) or len(output) > 4096:
        raise PermissionError("ATA IDENTIFY data unknown")
    lines = [line for line in output.splitlines() if line.strip()]
    if lines and lines[0].strip() == target + ":":
        lines.pop(0)
    if len(lines) != 32 or any(not re.fullmatch(r"\s*(?:[0-9a-fA-F]{4}\s+){7}[0-9a-fA-F]{4}\s*", l) for l in lines):
        raise PermissionError("ATA IDENTIFY data incomplete")
    words = tuple(int(w, 16) for line in lines for w in line.split())
    if words[255] & 0xff == 0xa5:
        if sum((w & 0xff) + (w >> 8) for w in words) % 256:
            raise PermissionError("ATA IDENTIFY checksum invalid")
    return words


def ascii_field(words, start, end):
    try:
        value = bytes(b for w in words[start:end] for b in (w >> 8, w & 0xff)).decode("ascii").strip(" \x00")
    except UnicodeDecodeError:
        raise PermissionError("ATA identification field invalid") from None
    if not value or any(not 32 <= ord(ch) <= 126 for ch in value):
        raise PermissionError("ATA identification field unknown")
    return " ".join(value.split())


