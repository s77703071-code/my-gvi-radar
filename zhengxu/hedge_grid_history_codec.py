"""Lossless bounded representation of daily rows in hedge-grid research archives."""

from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from math import isinf, isnan
from struct import Struct
import zlib


ROW = Struct(">8d")
CODEC_VERSION = "binary64-deflate-1"
LEGACY_ARCHIVE_LIMIT = 300_000
PACKED_ARCHIVE_LIMIT = 1_300_000


def hedge_archive_byte_limit(archive):
    """Keep headroom below the database limits for JSONB serialization."""
    if archive.get("kind") == "hedge_grid":
        inputs = archive.get("input")
        versions = inputs.get("versions") if isinstance(inputs, dict) else None
        if isinstance(versions, dict) and versions.get("history_codec") == CODEC_VERSION:
            return PACKED_ARCHIVE_LIMIT
    return LEGACY_ARCHIVE_LIMIT


def encode_history_rows(rows):
    raw = b"".join(ROW.pack(*(float.fromhex(value) if value is not None else float("nan")
                              for value in row)) for row in rows)
    return b64encode(zlib.compress(raw)).decode("ascii")


def decode_history_rows(encoded, count):
    size = count * ROW.size
    if not isinstance(encoded, str) or len(encoded) > 4 * ((size + 130) // 3):
        raise ValueError("壓縮日線資料大小不符。")
    try:
        compressed = b64decode(encoded, validate=True)
        decompressor = zlib.decompressobj()
        raw = decompressor.decompress(compressed, size + 1)
    except (Base64Error, ValueError, zlib.error) as error:
        raise ValueError("無法解讀壓縮日線資料。") from error
    if len(raw) != size or not decompressor.eof or decompressor.unused_data:
        raise ValueError("壓縮日線的列數或資料邊界不符。")
    rows = []
    for row in ROW.iter_unpack(raw):
        if any(isinf(value) for value in row):
            raise ValueError("壓縮日線含無效的價格或成交量。")
        rows.append([None if isnan(value) else value.hex() for value in row])
    return rows
