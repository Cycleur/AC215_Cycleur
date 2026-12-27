"""Tiles of one chunk stored as a single object: one write instead of thousands.

A pack is the WebP files laid end to end. cells.parquet says where each tile is: tile_path is the pack,
tile_offset and tile_length the bytes inside it.
"""
import io
import threading

from PIL import Image

QUALITY = 95                    # the same WebP the Model Service and training read (webp.py)


def to_webp(img):
    buf = io.BytesIO()
    Image.fromarray(img).save(buf, "WEBP", quality=QUALITY)
    return buf.getvalue()


class Pack:
    """Collects one chunk's tiles in memory, keyed by the path the collector would have written each one to."""

    def __init__(self, needs_pixels):
        self.tiles, self.pixels, self.lock = {}, {}, threading.Lock()
        self.needs_pixels = needs_pixels          # tiles the seam patching reads back keep their exact pixels

    def write(self, rel, img):
        data = to_webp(img)
        with self.lock:
            self.tiles[rel] = data
            if self.needs_pixels(img):
                self.pixels[rel] = img

    def read(self, rel):
        return self.pixels[rel]

    def join(self, paths):
        """(bytes of the pack, offsets, lengths) for the tiles at paths, in that order; None gets no bytes."""
        parts, offsets, lengths, at = [], [], [], 0
        for rel in paths:
            data = self.tiles[rel] if isinstance(rel, str) else b""
            parts.append(data)
            offsets.append(at)
            lengths.append(len(data))
            at += len(data)
        return b"".join(parts), offsets, lengths


def cut(data, offsets, lengths):
    """The tiles of a pack, in the order asked for."""
    return [data[o:o + n] for o, n in zip(offsets, lengths)]
