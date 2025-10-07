from __future__ import annotations

import math
from io import BytesIO
from pathlib import Path
from typing import Tuple, Optional, Literal, Dict

from PIL import Image
from PyPDF2 import PdfReader, PdfWriter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas


class SignatureEmbedError(Exception):
    """Raised when a signature cannot be embedded into the provided PDF."""


BLUE_PEN_RGB: Tuple[int, int, int] = (11, 87, 208)  # realistic ballpoint blue


def _as_blue_pen(img: Image.Image) -> Image.Image:
    """Return a copy of the RGBA image recolored to blue while preserving alpha.

    Many signature captures are black strokes on transparent background. We
    replace RGB with a solid blue and keep the original alpha for natural edges.
    """
    img = img.convert("RGBA")
    r, g, b, a = img.split()
    blue_layer = Image.new("RGBA", img.size, (*BLUE_PEN_RGB, 255))
    out = Image.new("RGBA", img.size, (0, 0, 0, 0))
    out.paste(blue_layer, (0, 0), mask=a)
    return out


def _scale_dimensions(
    page_width: float,
    page_height: float,
    image_width: int,
    image_height: int,
    max_width_ratio: float = 0.3,
    max_height_ratio: float = 0.2,
) -> Tuple[float, float]:
    """Compute scaled signature dimensions preserving aspect ratio within limits."""
    if image_width <= 0 or image_height <= 0:
        raise SignatureEmbedError("Signature image has invalid dimensions.")

    target_width = page_width * max_width_ratio
    target_height = page_height * max_height_ratio

    width_ratio = target_width / float(image_width)
    height_ratio = target_height / float(image_height)
    scale = min(width_ratio, height_ratio)

    scaled_width = float(image_width) * scale
    scaled_height = float(image_height) * scale

    return scaled_width, scaled_height


def embed_signature_in_pdf(
    pdf_bytes: bytes,
    signature_bytes: bytes,
    *,
    margin: float = 36.0,
    max_width_ratio: float = 0.3,
    max_height_ratio: float = 0.2,
) -> bytes:
    """Return a PDF with the signature image embedded on the final page."""
    if not pdf_bytes:
        raise SignatureEmbedError("No PDF content provided.")
    if not signature_bytes:
        raise SignatureEmbedError("No signature content provided.")

    try:
        reader = PdfReader(BytesIO(pdf_bytes))
    except Exception as exc:  # pragma: no cover - defensive for malformed PDFs
        raise SignatureEmbedError("Could not read the provided PDF document.") from exc

    if len(reader.pages) == 0:
        raise SignatureEmbedError("The PDF has no pages to sign.")

    try:
        signature_image = Image.open(BytesIO(signature_bytes))
        signature_image = signature_image.convert("RGBA")
    except Exception as exc:  # pragma: no cover - defensive for malformed images
        raise SignatureEmbedError("Could not decode the signature image.") from exc

    # Ensure blue pen color
    signature_image = _as_blue_pen(signature_image)

    last_page = reader.pages[-1]
    page_width = float(last_page.mediabox.width)
    page_height = float(last_page.mediabox.height)

    scaled_width, scaled_height = _scale_dimensions(
        page_width,
        page_height,
        signature_image.width,
        signature_image.height,
        max_width_ratio=max_width_ratio,
        max_height_ratio=max_height_ratio,
    )

    x_position = max(margin, page_width - scaled_width - margin)
    y_position = margin

    overlay_stream = BytesIO()
    signature_buffer = BytesIO()
    signature_image.save(signature_buffer, format="PNG")
    signature_buffer.seek(0)

    overlay_canvas = canvas.Canvas(overlay_stream, pagesize=(page_width, page_height))
    overlay_canvas.drawImage(
        ImageReader(signature_buffer),
        x_position,
        y_position,
        width=scaled_width,
        height=scaled_height,
        mask="auto",
    )
    overlay_canvas.save()
    overlay_stream.seek(0)

    overlay_reader = PdfReader(overlay_stream)
    overlay_page = overlay_reader.pages[0]

    writer = PdfWriter()
    total_pages = len(reader.pages)
    for index, page in enumerate(reader.pages):
        if index == total_pages - 1:
            page.merge_page(overlay_page)
        writer.add_page(page)

    output_stream = BytesIO()
    writer.write(output_stream)
    output_stream.seek(0)
    return output_stream.read()


def build_signed_filename(original_name: str, suffix: str = "signed") -> str:
    """Return a descriptive filename for the signed PDF."""
    base = Path(original_name or "document").stem or "document"
    return f"{base}-{suffix}.pdf"


def build_signed_name(original_name: str, suffix: str = "signed", preferred_ext: Optional[str] = None) -> str:
    """Return a descriptive filename preserving extension when possible.

    If preferred_ext is provided, it will be used (including the dot), otherwise
    the original file's extension is preserved. Falls back to .bin.
    """
    p = Path(original_name or "document")
    base = p.stem or "document"
    if preferred_ext:
        ext = preferred_ext if preferred_ext.startswith(".") else f".{preferred_ext}"
    else:
        ext = p.suffix or ".bin"
    return f"{base}-{suffix}{ext}"


def embed_signature_in_image(
    image_bytes: bytes,
    signature_bytes: bytes,
    *,
    margin: int = 12,
    max_width_ratio: float = 0.3,
    max_height_ratio: float = 0.2,
    output_format: Optional[str] = None,
) -> bytes:
    """Overlay signature onto the bottom-right of an image and return bytes.

    - Preserves aspect ratio for the signature.
    - Places the signature inside the image bounds with a small margin.
    - If output_format is not provided, use the original image format (or PNG if unknown).
    """
    if not image_bytes:
        raise SignatureEmbedError("No image content provided.")
    if not signature_bytes:
        raise SignatureEmbedError("No signature content provided.")

    try:
        base_img = Image.open(BytesIO(image_bytes))
    except Exception as exc:
        raise SignatureEmbedError("Could not read the provided image document.") from exc

    try:
        sig_img = Image.open(BytesIO(signature_bytes)).convert("RGBA")
    except Exception as exc:
        raise SignatureEmbedError("Could not decode the signature image.") from exc

    # Ensure blue pen color
    sig_img = _as_blue_pen(sig_img)

    base_mode = base_img.mode
    base_format = (base_img.format or "").upper() or None
    base_img = base_img.convert("RGBA")

    page_w, page_h = float(base_img.width), float(base_img.height)
    scaled_w, scaled_h = _scale_dimensions(
        page_w, page_h, sig_img.width, sig_img.height,
        max_width_ratio=max_width_ratio, max_height_ratio=max_height_ratio,
    )

    # Resize signature maintaining aspect ratio
    sig_resized = sig_img.resize((int(max(1, scaled_w)), int(max(1, scaled_h))), Image.LANCZOS)

    x = max(margin, page_w - sig_resized.width - margin)
    y = max(margin, page_h - sig_resized.height - margin)

    composed = Image.new("RGBA", base_img.size)
    composed.paste(base_img, (0, 0))
    composed.paste(sig_resized, (int(x), int(y)), mask=sig_resized)

    # Convert back if original was not RGBA
    if base_mode != "RGBA":
        if base_mode in ("RGB", "L"):
            composed = composed.convert(base_mode)
        else:
            composed = composed.convert("RGB")
            base_format = base_format or "PNG"

    out = BytesIO()
    fmt = (output_format or base_format or "PNG").upper()
    if fmt == "JPG":
        fmt = "JPEG"
    composed.save(out, format=fmt)
    out.seek(0)
    return out.read()


SignaturePlacement = Literal["auto", "invoice", "job_card", "other"]


def _preset_positions(page_width: float, page_height: float, placement: SignaturePlacement) -> Dict[str, Tuple[float, float]]:
    """Return normalized positions (0..1 fractions) for customer/staff by placement preset.

    Positions are bottom-anchored areas on the last page. These are heuristics that
    work well for typical invoice and job card layouts. Defaults to bottom-right
    stacking when 'auto' or 'other'.
    """
    presets = {
        "invoice": {
            # Customer left box, Staff right box
            "customer": (0.18, 0.11),
            "staff": (0.83, 0.11),
        },
        "job_card": {
            # Job card footer areas tend to be slightly lower
            "customer": (0.23, 0.10),
            "staff": (0.82, 0.10),
        },
        "other": {
            # Safe bottom-right defaults (stacking-like positions)
            "customer": (0.70, 0.13),
            "staff": (0.86, 0.13),
        },
    }
    key = placement if placement in presets else "other"
    positions = presets[key]

    def to_abs(nx: float, ny: float) -> Tuple[float, float]:
        return (page_width * nx, page_height * ny)

    return {role: to_abs(*pt) for role, pt in positions.items()}


def embed_two_signatures_in_pdf(
    pdf_bytes: bytes,
    customer_signature_bytes: bytes,
    staff_signature_bytes: bytes,
    *,
    placement: SignaturePlacement = "auto",
    margin: float = 24.0,
    max_width_ratio: float = 0.22,
    max_height_ratio: float = 0.16,
) -> bytes:
    """Embed both customer and staff signatures onto the final page of a PDF.

    - placement selects preset anchor locations for known documents (invoice/job_card),
      otherwise defaults to bottom-right stacking.
    - Signatures are scaled proportionally within given ratios.
    """
    if not pdf_bytes:
        raise SignatureEmbedError("No PDF content provided.")
    if not customer_signature_bytes or not staff_signature_bytes:
        raise SignatureEmbedError("Both customer and staff signatures are required.")

    try:
        reader = PdfReader(BytesIO(pdf_bytes))
    except Exception as exc:
        raise SignatureEmbedError("Could not read the provided PDF document.") from exc

    if len(reader.pages) == 0:
        raise SignatureEmbedError("The PDF has no pages to sign.")

    try:
        cust_img = Image.open(BytesIO(customer_signature_bytes)).convert("RGBA")
        staff_img = Image.open(BytesIO(staff_signature_bytes)).convert("RGBA")
    except Exception as exc:
        raise SignatureEmbedError("Could not decode one of the signature images.") from exc

    # Ensure blue pen color for both signatures
    cust_img = _as_blue_pen(cust_img)
    staff_img = _as_blue_pen(staff_img)

    last_page = reader.pages[-1]
    page_width = float(last_page.mediabox.width)
    page_height = float(last_page.mediabox.height)

    c_w, c_h = _scale_dimensions(page_width, page_height, cust_img.width, cust_img.height,
                                 max_width_ratio=max_width_ratio, max_height_ratio=max_height_ratio)
    s_w, s_h = _scale_dimensions(page_width, page_height, staff_img.width, staff_img.height,
                                 max_width_ratio=max_width_ratio, max_height_ratio=max_height_ratio)

    pos = _preset_positions(page_width, page_height, placement)
    c_x, c_y = pos["customer"]
    s_x, s_y = pos["staff"]

    # Clamp positions within margins and center by width
    c_x = min(max(margin, c_x - c_w / 2.0), page_width - margin - c_w)
    s_x = min(max(margin, s_x - s_w / 2.0), page_width - margin - s_w)
    c_y = max(margin, c_y)
    s_y = max(margin, s_y)

    overlay_stream = BytesIO()
    overlay_canvas = canvas.Canvas(overlay_stream, pagesize=(page_width, page_height))

    def _draw(img: Image.Image, x: float, y: float, w: float, h: float):
        buf = BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        overlay_canvas.drawImage(ImageReader(buf), x, y, width=w, height=h, mask="auto")

    _draw(cust_img, c_x, c_y, c_w, c_h)
    _draw(staff_img, s_x, s_y, s_w, s_h)
    overlay_canvas.save()
    overlay_stream.seek(0)

    overlay_reader = PdfReader(overlay_stream)
    overlay_page = overlay_reader.pages[0]

    writer = PdfWriter()
    total_pages = len(reader.pages)
    for index, page in enumerate(reader.pages):
        if index == total_pages - 1:
            page.merge_page(overlay_page)
        writer.add_page(page)

    out = BytesIO()
    writer.write(out)
    out.seek(0)
    return out.read()


def embed_two_signatures_in_image(
    image_bytes: bytes,
    customer_signature_bytes: bytes,
    staff_signature_bytes: bytes,
    *,
    placement: SignaturePlacement = "auto",
    margin: int = 12,
    max_width_ratio: float = 0.22,
    max_height_ratio: float = 0.16,
    output_format: Optional[str] = None,
) -> bytes:
    """Overlay two signatures onto an image using placement presets.

    The placement logic mirrors embed_two_signatures_in_pdf.
    """
    if not image_bytes:
        raise SignatureEmbedError("No image content provided.")
    if not customer_signature_bytes or not staff_signature_bytes:
        raise SignatureEmbedError("Both customer and staff signatures are required.")

    try:
        base_img = Image.open(BytesIO(image_bytes))
    except Exception as exc:
        raise SignatureEmbedError("Could not read the provided image document.") from exc

    try:
        cust_img = Image.open(BytesIO(customer_signature_bytes)).convert("RGBA")
        staff_img = Image.open(BytesIO(staff_signature_bytes)).convert("RGBA")
    except Exception as exc:
        raise SignatureEmbedError("Could not decode one of the signature images.") from exc

    # Ensure blue pen color for both signatures
    cust_img = _as_blue_pen(cust_img)
    staff_img = _as_blue_pen(staff_img)

    base_mode = base_img.mode
    base_format = (base_img.format or "").upper() or None
    base_img = base_img.convert("RGBA")

    page_w, page_h = float(base_img.width), float(base_img.height)

    c_w, c_h = _scale_dimensions(page_w, page_h, cust_img.width, cust_img.height,
                                 max_width_ratio=max_width_ratio, max_height_ratio=max_height_ratio)
    s_w, s_h = _scale_dimensions(page_w, page_h, staff_img.width, staff_img.height,
                                 max_width_ratio=max_width_ratio, max_height_ratio=max_height_ratio)

    pos = _preset_positions(page_w, page_h, placement)
    c_x, c_y = pos["customer"]
    s_x, s_y = pos["staff"]

    def clamp_x(x: float, w: float) -> float:
        return min(max(margin, x - w / 2.0), page_w - margin - w)

    c_x = clamp_x(c_x, c_w)
    s_x = clamp_x(s_x, s_w)
    c_y = max(margin, c_y)
    s_y = max(margin, s_y)

    composed = Image.new("RGBA", base_img.size)
    composed.paste(base_img, (0, 0))

    def _paste(img: Image.Image, x: int, y: int, w: int, h: int):
        resized = img.resize((int(max(1, w)), int(max(1, h))), Image.LANCZOS)
        composed.paste(resized, (int(x), int(y)), mask=resized)

    _paste(cust_img, c_x, c_y, c_w, c_h)
    _paste(staff_img, s_x, s_y, s_w, s_h)

    if base_mode != "RGBA":
        if base_mode in ("RGB", "L"):
            composed = composed.convert(base_mode)
        else:
            composed = composed.convert("RGB")
            base_format = base_format or "PNG"

    out = BytesIO()
    fmt = (output_format or base_format or "PNG").upper()
    if fmt == "JPG":
        fmt = "JPEG"
    composed.save(out, format=fmt)
    out.seek(0)
    return out.read()
