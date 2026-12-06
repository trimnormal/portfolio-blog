"""Load a family photo upload for the household manager.

The browser already re-encodes photos to JPEG through a canvas (which drops EXIF, including GPS),
but nothing forces a client to do that, so loads are checked here too: JPEG only, size-capped,
and APP1 (EXIF/XMP) segments stripped before the bytes go anywhere else.
"""

from __future__ import annotations

import os
from functools import cache

MAX_BYTES = 4 * 1024 * 1024


class PhotoError(ValueError):
    pass


def strip_app1(jpeg: bytes) -> bytes:
    """Remove APP1 segments (EXIF/XMP: camera, time, GPS) from a baseline/progressive JPEG."""
    if jpeg[:2] != b"\xff\xd8":
        raise PhotoError("not a JPEG")
    out = bytearray(b"\xff\xd8")
    i = 2
    while i + 4 <= len(jpeg):
        if jpeg[i] != 0xFF:
            raise PhotoError("corrupt JPEG")
        marker = jpeg[i + 1]
        if marker == 0xDA:  # start of scan: the rest is image data
            out += jpeg[i:]
            return bytes(out)
        length = int.from_bytes(jpeg[i + 2 : i + 4], "big")
        segment = jpeg[i : i + 2 + length]
        if len(segment) < 2 + length:
            raise PhotoError("corrupt JPEG")
        if marker != 0xE1:
            out += segment
        i += 2 + length
    raise PhotoError("corrupt JPEG")


@cache
def _s3():
    import boto3

    return boto3.client("s3")


def load(key: str, bucket: str | None = None) -> bytes:
    obj = _s3().get_object(Bucket=bucket or os.environ["UPLOADS_BUCKET"], Key=key)
    if obj.get("ContentLength", 0) > MAX_BYTES:
        raise PhotoError("photo is too large")
    return strip_app1(obj["Body"].read(MAX_BYTES + 1))
