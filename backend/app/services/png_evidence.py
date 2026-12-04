"""Bounded standard-library validation of browser RGB/RGBA PNG evidence."""
import base64
import binascii
import json
import struct
import zlib

MAX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_DECODED_BYTES = 32 * 1024 * 1024
SIGNATURE = b"\x89PNG\r\n\x1a\n"
METADATA_KEY = b"TradingDashboardSnapshot"


def invalid_json_constant(value):
    raise ValueError("Non-finite metadata is not valid JSON")


class ImageInvalid(ValueError):
    def __init__(self, message, http_status=422):
        self.http_status = http_status
        super().__init__(message)


def validate_png(data_url):
    if not isinstance(data_url, str) or not data_url.startswith("data:image/png;base64,"):
        raise ImageInvalid("Capture a PNG image from the frozen workstation chart")
    encoded = data_url[len("data:image/png;base64,"):]
    if len(encoded) > 4 * ((MAX_IMAGE_BYTES + 2) // 3):
        raise ImageInvalid("Chart PNG exceeds the 2 MiB limit", 413)
    try:
        image = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise ImageInvalid("PNG data must be valid base64") from None
    if len(image) > MAX_IMAGE_BYTES:
        raise ImageInvalid("Chart PNG exceeds the 2 MiB limit", 413)
    if not image.startswith(SIGNATURE):
        raise ImageInvalid("Image is not a PNG")
    position, header, chunks, metadata, ended = 8, None, [], None, False
    saw_idat, ended_idat = False, False
    while position < len(image):
        if position + 12 > len(image):
            raise ImageInvalid("PNG has a truncated chunk")
        size = struct.unpack_from(">I", image, position)[0]
        kind = image[position + 4:position + 8]
        if any(not (65 <= byte <= 90 or 97 <= byte <= 122) for byte in kind) or kind[2] & 32:
            raise ImageInvalid("PNG chunk type is invalid")
        stop = position + 12 + size
        if stop > len(image):
            raise ImageInvalid("PNG has a truncated chunk")
        value = image[position + 8:position + 8 + size]
        crc = struct.unpack_from(">I", image, position + 8 + size)[0]
        if zlib.crc32(kind + value) & 0xffffffff != crc:
            raise ImageInvalid("PNG checksum is invalid")
        if header is None and kind != b"IHDR":
            raise ImageInvalid("PNG header must be first")
        if kind == b"IHDR":
            if header is not None or size != 13:
                raise ImageInvalid("PNG header is invalid")
            width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", value)
            if not 1 <= width <= 4096 or not 1 <= height <= 4096:
                raise ImageInvalid("PNG dimensions must be 1–4096 pixels", 413)
            if depth != 8 or color not in (2, 6) or compression or filtering or interlace:
                raise ImageInvalid("Use a non-interlaced 8-bit RGB or RGBA browser PNG")
            stride = width * (3 if color == 2 else 4) + 1
            expected = stride * height
            if expected > MAX_DECODED_BYTES:
                raise ImageInvalid("Decoded PNG exceeds the pixel limit", 413)
            header = {"width": width, "height": height}
        elif kind == b"IDAT":
            if ended_idat:
                raise ImageInvalid("PNG image chunks must be consecutive")
            saw_idat = True
            chunks.append(value)
        elif kind == b"IEND":
            if size != 0 or not saw_idat or stop != len(image):
                raise ImageInvalid("PNG ending is invalid")
            ended = True
            position = stop
            break
        elif kind == b"tEXt" and value.startswith(METADATA_KEY + b"\0"):
            if metadata is not None or len(value) > 4096:
                raise ImageInvalid("PNG snapshot metadata is invalid")
            try:
                metadata = json.loads(value[len(METADATA_KEY) + 1:].decode("utf-8"),
                                      parse_constant=invalid_json_constant)
            except (UnicodeDecodeError, ValueError, RecursionError):
                raise ImageInvalid("PNG snapshot metadata is unreadable") from None
        elif kind[0] & 32 == 0 and kind not in (b"PLTE",):
            raise ImageInvalid("Unsupported critical PNG chunk")
        if saw_idat and kind != b"IDAT":
            ended_idat = True
        position = stop
    if not ended or header is None or not isinstance(metadata, dict):
        raise ImageInvalid("PNG must include the frozen snapshot metadata; recapture the chart")
    try:
        decoder = zlib.decompressobj()
        pixels = decoder.decompress(b"".join(chunks), expected + 1)
        if len(pixels) != expected or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise ValueError
        if any(pixels[row * stride] > 4 for row in range(header["height"])):
            raise ValueError
    except (zlib.error, ValueError):
        raise ImageInvalid("PNG image pixels cannot be decoded safely") from None
    return image, metadata, header
