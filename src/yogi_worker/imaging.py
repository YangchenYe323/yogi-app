"""Derivatives encoded from the Mac-rendered JPEG master.

The pipeline loads the rendered JPEG once, derives the public AVIF/WebP ladder
and the social-card assets from that one RGB image, and then uploads the bytes
to R2. All sizes come from the rendered JPEG's pixel dimensions; the RAF is not
decoded in the normal path.
"""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from PIL import Image, ImageOps

from yogi_worker.config import (
    AVIF_QUALITY,
    AVIF_SPEED,
    LQIP_WIDTH,
    OG_SIZE,
    WEBP_QUALITY,
    WIDTHS,
)


@dataclass(frozen=True, slots=True)
class PublicUpload:
    """One immutable object that should be uploaded to the public R2 bucket.

    Attributes:
        key: R2 object key such as ``photos/<slug>/<hash>/1600.avif`` or
            ``photos/<slug>/<hash>/og.jpg``. It is also the key stored in
            ``photos.derivatives``.
        data: The encoded file bytes (AVIF, WebP, or JPEG).
        content_type: MIME type to send with the object:
            ``image/avif``, ``image/webp``, or ``image/jpeg``.
    """

    key: str
    data: bytes
    content_type: str


@dataclass(frozen=True, slots=True)
class SocialAssets:
    """Result of building the social-card assets for one photo.

    Attributes:
        og: Open Graph image descriptor stored under ``derivatives.og`` as
            ``{"width": 1200, "height": 630, "key": "<object key>"}``.
        lqip: Inline low-quality placeholder, a complete
            ``data:image/webp;base64,...`` data URI at about 24 px wide.
        dominant_color: Average colour as a CSS hex string, e.g. ``#7bdff2``.
        upload: The encoded 1200×630 JPEG that must be uploaded to public R2.
    """

    og: dict[str, Any]
    lqip: str
    dominant_color: str
    upload: PublicUpload


def load_render(path: Path) -> Image.Image:
    """Open and fully load the Mac-rendered JPEG that drives all derivatives.

    The file handle is closed before returning. EXIF orientation is applied,
    and images in modes other than RGB (for example CMYK JPEGs) are converted
    to RGB. The returned image is at the master's full pixel dimensions.

    Args:
        path: Local path to the rendered JPEG master.

    Returns:
        A loaded, oriented RGB :class:`PIL.Image.Image`. The caller owns it and
        should call ``close()`` when finished.

    Raises:
        OSError: If Pillow cannot open or decode the image (including
            ``PIL.UnidentifiedImageError``).
    """
    with Image.open(path) as opened:
        image = ImageOps.exif_transpose(opened)
        if image.mode != "RGB":
            image = image.convert("RGB")
        image.load()
    return image


def variant_widths(width: int) -> list[int]:
    """Return the ascending derivative widths for a master ``width`` pixels wide.

    The ladder is :data:`~yogi_worker.config.WIDTHS` (480, 960, 1600, 2400),
    dropping candidates at least as wide as the master. If the master is no
    wider than 2400 px, its own width is added as the largest variant (without
    upscaling); a sub-480 px master yields only its own width.

    Args:
        width: Master image width in pixels (must be positive).

    Returns:
        Sorted, unique width values in pixels. Examples:

        * ``variant_widths(6240)`` -> ``[480, 960, 1600, 2400]``
        * ``variant_widths(500)`` -> ``[480, 500]``
        * ``variant_widths(200)`` -> ``[200]``
    """
    widths = [candidate for candidate in WIDTHS if candidate < width]
    if width <= WIDTHS[-1] and width not in widths:
        widths.append(width)
    return sorted(set(widths)) or [width]


def _encode(image: Image.Image, fmt: str) -> bytes:
    """Encode an image in memory using the worker's recipe settings.

    Args:
        image: RGB Pillow image to encode. It is not modified or closed.
        fmt: Pillow format name: ``"AVIF"`` (quality 56), ``"WEBP"`` (quality
            82), or ``"JPEG"`` (Pillow defaults). An embedded ICC profile, if
            present, is preserved.

    Returns:
        The encoded file bytes.
    """
    buffer = io.BytesIO()
    icc = image.info.get("icc_profile")
    kwargs: dict[str, Any] = {}
    if fmt == "AVIF":
        kwargs = {"quality": AVIF_QUALITY, "speed": AVIF_SPEED}
    elif fmt == "WEBP":
        kwargs = {"quality": WEBP_QUALITY, "method": 4}
    if icc:
        kwargs["icc_profile"] = icc
    image.save(buffer, format=fmt, **kwargs)
    return buffer.getvalue()


def dominant_color(image: Image.Image) -> str:
    """Return the average colour of an image as a lowercase CSS hex string.

    The image is downsampled to one pixel with Pillow's box filter; this is an
    average colour for the loading swatch, not the most frequent exact colour.

    Args:
        image: RGB Pillow image. It is not modified or closed.

    Returns:
        A string like ``"#7bdff2"``.
    """
    pixel = image.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))
    red, green, blue = cast(tuple[int, int, int], pixel)
    return f"#{red:02x}{green:02x}{blue:02x}"


def build_variants(
    image: Image.Image, slug: str, content_hash: str
) -> tuple[dict[str, list[dict[str, Any]]], list[PublicUpload]]:
    """Encode the AVIF + WebP responsive ladder from one loaded master.

    For each width in :func:`variant_widths`, the master is resized with
    LANCZOS to a proportional height, then encoded once as AVIF and once as
    WebP. The master itself is reused for its own width when it is the largest
    ladder step; resized copies are closed before returning.

    Args:
        image: Loaded RGB master returned by :func:`load_render`. It is not
            modified or closed by this function.
        slug: Photo slug used in each public R2 key, e.g. ``"paulus-hook"``.
        content_hash: The job's content/recipe hash. All variants share it and
            it keeps changing recipes from overwriting existing CDN objects.

    Returns:
        A two-item tuple ``(records, uploads)``:

        * ``records`` has the shape::

              {
                  "avif": [
                      {"width": 480, "height": 320,
                       "key": "photos/paulus-hook/<hash>/480.avif"},
                      # ... more widths
                  ],
                  "webp": [
                      {"width": 480, "height": 320,
                       "key": "photos/paulus-hook/<hash>/480.webp"},
                      # ... more widths
                  ],
              }

          and is suitable for ``photos.derivatives``.
        * ``uploads`` is a flat, width-then-format-ordered list of
          :class:`PublicUpload` objects (AVIF then WebP per width).

    The caller uploads each ``PublicUpload`` to public R2 with its
    ``key``, ``data``, and ``content_type``.
    """
    records: dict[str, list[dict[str, Any]]] = {"avif": [], "webp": []}
    uploads: list[PublicUpload] = []
    for width in variant_widths(image.width):
        height = max(1, round(width * image.height / image.width))
        resized = (
            image
            if (width, height) == image.size
            else image.resize((width, height), Image.Resampling.LANCZOS)
        )
        for key, fmt, content_type, extension in (
            ("avif", "AVIF", "image/avif", "avif"),
            ("webp", "WEBP", "image/webp", "webp"),
        ):
            object_key = f"photos/{slug}/{content_hash}/{width}.{extension}"
            uploads.append(PublicUpload(object_key, _encode(resized, fmt), content_type))
            records[key].append({"width": width, "height": height, "key": object_key})
        if resized is not image:
            resized.close()
    return records, uploads


def build_social(image: Image.Image, slug: str, content_hash: str) -> SocialAssets:
    """Build the social-card JPEG, inline LQIP, and dominant colour.

    The Open Graph image is a 1200×630 centre crop (``ImageOps.fit``). The LQIP
    is a separate, tiny WebP thumbnail encoded inline as a data URI; it is not
    uploaded separately. The master image is not modified or closed.

    Args:
        image: Loaded RGB master returned by :func:`load_render`.
        slug: Photo slug used in the public R2 keys.
        content_hash: The job's content/recipe hash; it is the same hash used
            for the responsive variants.

    Returns:
        A :class:`SocialAssets` value. For example::

            SocialAssets(
                og={"width": 1200, "height": 630,
                    "key": "photos/paulus-hook/<hash>/og.jpg"},
                lqip="data:image/webp;base64,...",
                dominant_color="#7bdff2",
                upload=PublicUpload(
                    key="photos/paulus-hook/<hash>/og.jpg",
                    data=b"...",
                    content_type="image/jpeg",
                ),
            )

        The caller stores ``og``, ``lqip``, and ``dominant_color`` on the photo
        and uploads ``upload`` to public R2.
    """
    og = ImageOps.fit(image, OG_SIZE, method=Image.Resampling.LANCZOS)
    og_bytes = _encode(og, "JPEG")
    og.close()
    og_key = f"photos/{slug}/{content_hash}/og.jpg"

    lqip_source = image.copy()
    lqip_source.thumbnail((LQIP_WIDTH, 10000), Image.Resampling.LANCZOS)
    lqip_bytes = _encode(lqip_source, "WEBP")
    lqip_source.close()
    lqip = "data:image/webp;base64," + base64.b64encode(lqip_bytes).decode("ascii")

    return SocialAssets(
        og={"width": OG_SIZE[0], "height": OG_SIZE[1], "key": og_key},
        lqip=lqip,
        dominant_color=dominant_color(image),
        upload=PublicUpload(og_key, og_bytes, "image/jpeg"),
    )
