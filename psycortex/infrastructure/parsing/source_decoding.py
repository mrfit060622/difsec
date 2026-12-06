"""PLANO-DIFSEC E3 — turns a file's bytes (as `git show` gives them) into text. LegacyApp mixes three
encodings in the same repository: UTF-16 LE with a BOM (scripts saved by SSMS), UTF-8 with or
without a BOM, and plain cp1252. The parsers only ever see the decoded text."""

from __future__ import annotations

import codecs


def decode_source(data: bytes) -> str:
    for bom, encoding in (
        (codecs.BOM_UTF8, "utf-8-sig"),
        (codecs.BOM_UTF16_LE, "utf-16"),
        (codecs.BOM_UTF16_BE, "utf-16"),
    ):
        if data.startswith(bom):
            return data.decode(encoding, errors="replace")
    # UTF-16 without a BOM: ASCII text with a zero byte after every character.
    sample = data[:2000]
    if len(sample) >= 4 and sample[1::2].count(0) > len(sample) // 4:
        return data.decode("utf-16-le", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def is_probably_binary(data: bytes) -> bool:
    """A zero byte that isn't explained by UTF-16 means the file isn't source text."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return False
    sample = data[:2000]
    if len(sample) >= 4 and sample[1::2].count(0) > len(sample) // 4:
        return False
    return b"\x00" in sample
