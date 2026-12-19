"""Generate the project's simple recording icon using only the standard library."""
import math
import struct
import zlib
from pathlib import Path


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)


def image(size):
    pixels = bytearray()
    for y in range(size):
        pixels.append(0)
        for x in range(size):
            a, b = (x + .5) / size, (y + .5) / size
            edge = math.hypot(max(abs(a - .5) - .30, 0), max(abs(b - .5) - .30, 0))
            if edge > .18:
                pixels.extend((0, 0, 0, 0))
            elif math.hypot(a - .5, b - .5) < .22:
                pixels.extend((255, 77, 91, 255))
            else:
                pixels.extend((27, 49 + int(22 * (1 - b)), 83 + int(24 * (1 - b)), 255))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(pixels), 9)) + chunk(b"IEND", b""))


if __name__ == "__main__":
    sizes = (16, 32, 48, 64, 256)
    images = [image(size) for size in sizes]
    offset = 6 + 16 * len(sizes)
    entries = bytearray()
    for size, data in zip(sizes, images):
        entries.extend(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset))
        offset += len(data)
    with (Path(__file__).parent / "app.ico").open("xb") as target:
        target.write(struct.pack("<HHH", 0, 1, len(sizes)) + entries + b"".join(images))
