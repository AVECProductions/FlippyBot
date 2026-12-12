"""
Image sniffing for listing photos sent to Gemini.

Facebook's photo list can include non-images (a listing video's first entry is an
MP4). Labelling those image/jpeg makes Gemini reject the whole call with
"400 Unable to process input image", so we detect the real type from the bytes
and drop anything Gemini can't read.
"""
from typing import Optional


def image_mime(data: bytes) -> Optional[str]:
    """Return the MIME type for JPEG/PNG/WebP/GIF bytes, or None if it isn't one of those."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None
