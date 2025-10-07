SignaturePlacement = Literal["auto", "invoice", "job_card", "other"]


def _preset_positions(page_width: float, page_height: float, placement: SignaturePlacement) -> Dict[str, Tuple[float, float]]:
    """Return normalized positions (0..1 fractions) for customer/staff by placement preset.

    Positions are bottom-anchored areas on the last page. These are heuristics that
    work well for typical invoice and job card layouts. Defaults to bottom-right
    stacking when 'auto' or 'other'.
    """
    presets = {
        "invoice": {
            "customer": (0.20, 0.14),
            "staff": (0.72, 0.14),
        },
        "job_card": {
            "customer": (0.22, 0.12),
            "staff": (0.76, 0.12),
        },
        "other": {
            "customer": (0.68, 0.14),
            "staff": (0.84, 0.14),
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
