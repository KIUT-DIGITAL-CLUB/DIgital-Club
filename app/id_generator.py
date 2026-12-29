"""
Digital ID Card Generator

Builds the front and back of the KIUT Digital Club member card.
The design uses the club colours: dark green, green, soft green and blue.
Card size stays 1016x640 px, because the PDF bundle keeps this aspect ratio.
"""

import os

import qrcode
from PIL import Image, ImageDraw, ImageFont
from flask import current_app

DEFAULT_BASE_URL = "https://digitalclub.kiut.ac.tz"

CARD_WIDTH = 1016
CARD_HEIGHT = 640

GREEN_DARK = (9, 78, 44)
GREEN = (17, 134, 74)
GREEN_SOFT = (235, 246, 239)
GREEN_PALE = (208, 232, 217)
BLUE = (26, 115, 200)
INK = (24, 36, 29)
MUTED = (108, 124, 114)
LINE = (222, 232, 226)
WHITE = (255, 255, 255)

LOGO_FILE = "Clublogo-cropped.png"

FONT_FAMILIES = {
    'bold': ["arialbd.ttf", "LiberationSans-Bold.ttf", "DejaVuSans-Bold.ttf"],
    'regular': ["arial.ttf", "LiberationSans-Regular.ttf", "DejaVuSans.ttf"],
    'mono': ["consolab.ttf", "DejaVuSansMono-Bold.ttf", "courbd.ttf", "arialbd.ttf"],
}

_font_cache = {}
_logo_cache = {}


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def _pick_font(kind, size):
    """Load a font once and keep it in a cache."""
    key = (kind, size)
    if key in _font_cache:
        return _font_cache[key]

    for name in FONT_FAMILIES.get(kind, FONT_FAMILIES['regular']):
        try:
            font = ImageFont.truetype(name, size)
            _font_cache[key] = font
            return font
        except (OSError, IOError):
            continue

    font = ImageFont.load_default()
    _font_cache[key] = font
    return font


def load_fonts():
    """Kept for older callers: returns a dict of common fonts."""
    return {
        'title': _pick_font('bold', 34),
        'large': _pick_font('bold', 24),
        'medium': _pick_font('bold', 18),
        'small': _pick_font('regular', 15),
        'tiny': _pick_font('regular', 12),
        'micro': _pick_font('regular', 10),
    }


def _width(text, font):
    """Pixel width of a string."""
    return font.getlength(text)


def _tracked_width(text, font, tracking):
    total = 0.0
    for ch in text:
        total += font.getlength(ch) + tracking
    return max(0.0, total - tracking)


def _tracked(draw, x, y, text, font, fill, tracking=1.4):
    """Draw text with letter spacing. Returns the width that was used."""
    cx = float(x)
    for ch in text:
        draw.text((cx, y), ch, font=font, fill=fill)
        cx += font.getlength(ch) + tracking
    return cx - x - tracking


def _tracked_center(draw, center_x, y, text, font, fill, tracking=1.4):
    w = _tracked_width(text, font, tracking)
    _tracked(draw, center_x - w / 2, y, text, font, fill, tracking)


def _fit(draw, text, kind, size, max_width, min_size=10):
    """Return the largest font size that fits the text in max_width."""
    current = size
    while current > min_size:
        font = _pick_font(kind, current)
        if _width(text, font) <= max_width:
            return font
        current -= 1
    return _pick_font(kind, min_size)


def _ellipsize(draw, text, kind, size, max_width, min_size=12):
    """Shrink the font, then cut the text, so it always fits one line."""
    font = _fit(draw, text, kind, size, max_width, min_size)
    if _width(text, font) <= max_width:
        return text, font

    cut = str(text)
    while cut and _width(cut + "\u2026", font) > max_width:
        cut = cut[:-1]
    return (cut.rstrip() + "\u2026"), font


def _wrap(draw, text, font, max_width):
    """Split text into lines that fit max_width."""
    words = str(text).split()
    if not words:
        return [""]

    lines = []
    line = words[0]
    for word in words[1:]:
        trial = line + " " + word
        if _width(trial, font) <= max_width:
            line = trial
        else:
            lines.append(line)
            line = word
    lines.append(line)
    return lines


def _gradient(size, start, end, horizontal=True):
    """Make a smooth linear gradient image (RGBA)."""
    width, height = size
    grad = Image.new('RGBA', size)
    draw = ImageDraw.Draw(grad)

    if horizontal:
        for x in range(width):
            t = x / max(1, width - 1)
            colour = (
                int(start[0] + (end[0] - start[0]) * t),
                int(start[1] + (end[1] - start[1]) * t),
                int(start[2] + (end[2] - start[2]) * t),
                255,
            )
            draw.line([(x, 0), (x, height)], fill=colour)
    else:
        for y in range(height):
            t = y / max(1, height - 1)
            colour = (
                int(start[0] + (end[0] - start[0]) * t),
                int(start[1] + (end[1] - start[1]) * t),
                int(start[2] + (end[2] - start[2]) * t),
                255,
            )
            draw.line([(0, y), (width, y)], fill=colour)

    return grad


def load_logo():
    """Load the official club logo, with the empty border cropped away."""
    if 'logo' in _logo_cache:
        return _logo_cache['logo']

    logo = None
    try:
        path = os.path.join(current_app.root_path, 'static', LOGO_FILE)
        if os.path.exists(path):
            image = Image.open(path).convert('RGBA')
            box = image.getbbox()
            if box:
                image = image.crop(box)
            logo = image
    except Exception as exc:  # noqa: BLE001 - never break card generation
        print(f"Logo loading error: {exc}")
        logo = None

    _logo_cache['logo'] = logo
    return logo


def _initials(full_name):
    parts = [p for p in str(full_name or "").replace('.', ' ').split() if p]
    if not parts:
        return "DC"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def _status_label(status):
    value = (status or 'student').strip().lower()
    return "Alumni" if value == 'alumni' else "Student"


def _member_photo(member, size):
    """Return a square photo of the member, or None."""
    if not getattr(member, 'profile_image', None):
        return None

    try:
        path = os.path.join(current_app.config['UPLOAD_FOLDER'], 'profiles', member.profile_image)
        if not os.path.exists(path):
            return None
        photo = Image.open(path).convert('RGB')
        return photo.resize((size, size), Image.Resampling.LANCZOS)
    except Exception:  # noqa: BLE001
        return None


def _rounded_paste(img, source, x, y, size, radius):
    mask = Image.new('L', (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    img.paste(source, (x, y), mask)


def _verify_url(member, base_url=None):
    root = (base_url or DEFAULT_BASE_URL).rstrip('/')
    return f"{root}/verify-id/{member.member_id_number}"


def _qr_image(member, base_url, size):
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=10,
        border=1,
    )
    qr.add_data(_verify_url(member, base_url))
    qr.make(fit=True)
    image = qr.make_image(fill_color=INK, back_color=WHITE).convert('RGB')
    return image.resize((size, size), Image.Resampling.LANCZOS)


# --------------------------------------------------------------------------
# Shared parts
# --------------------------------------------------------------------------

def _header(img, member, height):
    """Green header band with the official logo on a white plate."""
    band = _gradient((CARD_WIDTH, height), GREEN_DARK, GREEN, horizontal=True)
    img.alpha_composite(band, (0, 0))

    draw = ImageDraw.Draw(img, 'RGBA')

    plate_w = 200 if height > 120 else 150
    plate_h = height - 44
    plate_x, plate_y = 44, 22
    draw.rounded_rectangle(
        [plate_x, plate_y, plate_x + plate_w, plate_y + plate_h],
        radius=12,
        fill=WHITE,
    )

    logo = load_logo()
    if logo is not None:
        pad = 14 if height > 120 else 10
        logo_w, logo_h = logo.size
        scale = min((plate_w - 2 * pad) / logo_w, (plate_h - 2 * pad) / logo_h)
        new_w = max(1, int(logo_w * scale))
        new_h = max(1, int(logo_h * scale))
        logo = logo.resize((new_w, new_h), Image.Resampling.LANCZOS)
        img.alpha_composite(
            logo,
            (plate_x + (plate_w - new_w) // 2, plate_y + (plate_h - new_h) // 2),
        )

    tag_font = _pick_font('bold', 12)
    id_font = _pick_font('mono', 24 if height > 120 else 20)
    right = CARD_WIDTH - 44

    tag = "MEMBER IDENTITY CARD"
    tag_w = _tracked_width(tag, tag_font, 1.6)
    _tracked(draw, right - tag_w, plate_y + 14, tag, tag_font, (216, 240, 226), 1.6)

    member_id = member.member_id_number or ""
    id_w = _width(member_id, id_font)
    draw.text((right - id_w, plate_y + 34), member_id, font=id_font, fill=WHITE)


def _footer(img, member):
    """Light green footer band, then a green to blue accent line."""
    draw = ImageDraw.Draw(img, 'RGBA')
    top = 548
    draw.rectangle([0, top, CARD_WIDTH, CARD_HEIGHT - 8], fill=GREEN_SOFT)
    draw.line([(0, top), (CARD_WIDTH, top)], fill=GREEN_PALE, width=1)

    label_font = _pick_font('bold', 10)
    value_font = _pick_font('bold', 16)
    text_y = top + 20

    since = member.created_at.strftime('%B %Y') if member.created_at else "—"
    _tracked(draw, 44, text_y, "MEMBER SINCE", label_font, MUTED, 1.2)
    draw.text((44, text_y + 20), since, font=value_font, fill=INK)

    _tracked(draw, 380, text_y, "CLUB", label_font, MUTED, 1.2)
    draw.text((380, text_y + 20), "KIUT Digital Club", font=value_font, fill=INK)

    site = "www.digitalclub.kiut.ac.tz"
    site_font = _pick_font('bold', 14)
    site_w = _width(site, site_font)
    label_w = _tracked_width("WEBSITE", label_font, 1.2)
    _tracked(draw, CARD_WIDTH - 44 - label_w, text_y, "WEBSITE", label_font, MUTED, 1.2)
    draw.text((CARD_WIDTH - 44 - site_w, text_y + 20), site, font=site_font, fill=INK)

    accent = _gradient((CARD_WIDTH, 8), GREEN, BLUE, horizontal=True)
    img.alpha_composite(accent, (0, CARD_HEIGHT - 8))


# --------------------------------------------------------------------------
# Front side
# --------------------------------------------------------------------------

def generate_digital_id_front(member, base_url=None):
    """Build the front side of the member card."""
    header_h = 148
    img = Image.new('RGBA', (CARD_WIDTH, CARD_HEIGHT), WHITE + (255,))
    _header(img, member, header_h)
    draw = ImageDraw.Draw(img, 'RGBA')

    # ---- Photo block
    photo_size = 196
    photo_x, photo_y = 44, header_h + 44

    draw.rounded_rectangle(
        [photo_x - 4, photo_y - 4, photo_x + photo_size + 4, photo_y + photo_size + 4],
        radius=22,
        fill=GREEN_SOFT,
        outline=LINE,
        width=2,
    )

    photo = _member_photo(member, photo_size)
    if photo:
        _rounded_paste(img, photo, photo_x, photo_y, photo_size, 18)
        draw.rounded_rectangle(
            [photo_x, photo_y, photo_x + photo_size, photo_y + photo_size],
            radius=18,
            outline=GREEN_PALE,
            width=2,
        )
    else:
        draw.rounded_rectangle(
            [photo_x, photo_y, photo_x + photo_size, photo_y + photo_size],
            radius=18,
            fill=GREEN_SOFT,
        )
        initial_font = _pick_font('bold', 62)
        draw.text(
            (photo_x + photo_size / 2, photo_y + photo_size / 2),
            _initials(member.full_name),
            font=initial_font,
            fill=GREEN,
            anchor="mm",
        )

    note_font = _pick_font('regular', 12)
    note_lines = _wrap(
        draw,
        "This card is the property of KIUT Digital Club and must be returned on request.",
        note_font,
        photo_size + 8,
    )
    note_y = photo_y + photo_size + 22
    for line in note_lines:
        draw.text((photo_x, note_y), line, font=note_font, fill=MUTED)
        note_y += 17

    # ---- Name and status
    col_x = 280
    col_right = 748
    max_width = col_right - col_x

    name = (member.full_name or "MEMBER").upper()
    name_font = _fit(draw, name, 'bold', 34, max_width, 18)
    name_lines = _wrap(draw, name, name_font, max_width)[:2]

    name_y = header_h + 48
    line_height = int(name_font.size * 1.22) if hasattr(name_font, 'size') else 40
    for line in name_lines:
        draw.text((col_x, name_y), line, font=name_font, fill=INK)
        name_y += line_height

    pill_font = _pick_font('bold', 13)
    status_text = _status_label(member.status)
    pill_w = _width(status_text, pill_font) + 40
    pill_y = name_y + 6
    draw.rounded_rectangle(
        [col_x, pill_y, col_x + pill_w, pill_y + 30],
        radius=15,
        fill=GREEN_SOFT,
        outline=GREEN_PALE,
        width=1,
    )
    draw.ellipse([col_x + 14, pill_y + 12, col_x + 20, pill_y + 18], fill=GREEN)
    draw.text((col_x + 28, pill_y + 8), status_text, font=pill_font, fill=GREEN_DARK)

    # ---- Information grid
    status_value = f"{status_text} member"
    if status_text == "Student" and member.year:
        status_value = f"Active {status_text.lower()}"

    rows = [
        ("COURSE", member.course or "Not set"),
        ("ACADEMIC YEAR", member.year or "Not set"),
        ("STATUS", status_value),
    ]

    label_font = _pick_font('bold', 10)
    col_w = 216
    full_w = col_w * 2 + 36
    grid_top = 356
    col2_x = col_x + col_w + 36

    grid = [
        ("COURSE", member.course or "Not set", col_x, full_w, 0),
        ("ACADEMIC YEAR", member.year or "Not set", col_x, col_w, 1),
        ("STATUS", status_value, col2_x, col_w, 1),
    ]

    for label, value, x, width, row in grid:
        y = grid_top + row * 68
        _tracked(draw, x, y, label, label_font, MUTED, 1.2)
        value_text, value_font = _ellipsize(draw, value, 'bold', 18, width, 12)
        draw.text((x, y + 20), value_text, font=value_font, fill=INK)
        draw.line([(x, y + 50), (x + width, y + 50)], fill=LINE, width=1)

    # ---- QR panel
    panel = 196
    qr_x, qr_y = CARD_WIDTH - 44 - panel, header_h + 44
    draw.rounded_rectangle(
        [qr_x, qr_y, qr_x + panel, qr_y + panel],
        radius=16,
        fill=WHITE,
        outline=LINE,
        width=2,
    )

    qr_image = _qr_image(member, base_url, 140)
    img.alpha_composite(qr_image.convert('RGBA'), (qr_x + 28, qr_y + 20))

    scan_font = _pick_font('bold', 10)
    _tracked_center(draw, qr_x + panel / 2, qr_y + 172, "SCAN TO VERIFY", scan_font, MUTED, 1.6)

    site_font = _pick_font('regular', 11)
    site = "digitalclub.kiut.ac.tz"
    site_w = _width(site, site_font)
    draw.text((qr_x + (panel - site_w) / 2, qr_y + panel + 16), site, font=site_font, fill=MUTED)

    # ---- Footer
    _footer(img, member)

    return img.convert('RGB')


# --------------------------------------------------------------------------
# Back side
# --------------------------------------------------------------------------

def _panel(draw, x, y, width, height, title, lines, bullet=False, title_font=None,
           text_font=None):
    """Draw one rounded information panel."""
    draw.rounded_rectangle(
        [x, y, x + width, y + height],
        radius=14,
        fill=(249, 252, 250),
        outline=LINE,
        width=1,
    )

    if title_font is None:
        title_font = _pick_font('bold', 11)
    if text_font is None:
        text_font = _pick_font('regular', 15)

    _tracked(draw, x + 22, y + 18, title, title_font, GREEN, 1.6)

    text_y = y + 48
    if bullet:
        for line in lines:
            draw.rectangle([x + 22, text_y + 6, x + 27, text_y + 11], fill=GREEN)
            draw.text((x + 38, text_y), line, font=text_font, fill=MUTED)
            text_y += 24
    else:
        for line in lines:
            draw.text((x + 22, text_y), line, font=text_font, fill=MUTED)
            text_y += 23


def generate_digital_id_back(member, base_url=None):
    """Build the back side of the member card."""
    header_h = 112
    img = Image.new('RGBA', (CARD_WIDTH, CARD_HEIGHT), WHITE + (255,))
    _header(img, member, header_h)
    draw = ImageDraw.Draw(img, 'RGBA')

    margin = 44
    gap = 24
    panel_w = (CARD_WIDTH - 2 * margin - gap) // 2
    panel_h = 178
    left_x = margin
    right_x = margin + panel_w + gap
    row1 = 140
    row2 = row1 + panel_h + 20

    body_font = _pick_font('regular', 15)
    text_w = panel_w - 44

    about = []
    for line in _wrap(
        draw,
        "A community of tech enthusiasts, developers and innovators at "
        "Kampala International University in Tanzania. We run workshops, "
        "hackathons and projects that build real skills.",
        body_font,
        text_w,
    ):
        about.append(line)

    _panel(draw, left_x, row1, panel_w, panel_h, "ABOUT THE CLUB", about)

    contact = [
        "info@digitalclub.kiut.ac.tz",
        "www.digitalclub.kiut.ac.tz",
        "KIUT, Dar es Salaam, Tanzania",
        "Office hours: Mon to Fri, 9:00 to 17:00",
    ]
    _panel(draw, left_x, row2, panel_w, panel_h, "CONTACT", contact)

    terms = [
        "This card is not transferable.",
        "Valid for registered members only.",
        "Show it at all club events.",
        "Report a lost card to the club.",
        "Expires on graduation.",
    ]
    _panel(draw, right_x, row1, panel_w, panel_h, "TERMS OF USE", terms, bullet=True)

    security = [
        "QR code verification",
        "Unique member number",
        "Club issued and owned",
        "Card number on record",
    ]
    _panel(draw, right_x, row2, panel_w, panel_h, "CARD SECURITY", security, bullet=True)

    # ---- Signature and card number
    label_font = _pick_font('bold', 10)
    value_font = _pick_font('mono', 16)

    draw.line([(margin, 574), (margin + 240, 574)], fill=LINE, width=1)
    _tracked(draw, margin, 552, "AUTHORISED SIGNATURE", label_font, MUTED, 1.2)

    right = CARD_WIDTH - margin
    card_number = member.member_id_number or ""
    number_w = _width(card_number, value_font)
    label_w = _tracked_width("CARD NUMBER", label_font, 1.2)
    _tracked(draw, right - label_w, 552, "CARD NUMBER", label_font, MUTED, 1.2)
    draw.text((right - number_w, 568), card_number, font=value_font, fill=INK)

    # ---- Copyright and accent line
    year = member.created_at.year if member.created_at else "2026"
    footer_font = _pick_font('regular', 10)
    footer = f"© {year} KIUT Digital Club. All rights reserved."
    footer_w = _width(footer, footer_font)
    draw.text(((CARD_WIDTH - footer_w) / 2, 606), footer, font=footer_font, fill=MUTED)

    accent = _gradient((CARD_WIDTH, 8), GREEN, BLUE, horizontal=True)
    img.alpha_composite(accent, (0, CARD_HEIGHT - 8))

    return img.convert('RGB')


# --------------------------------------------------------------------------
# Public functions
# --------------------------------------------------------------------------

def generate_digital_id(member, base_url=None):
    """
    Generate both sides of the card and save them.

    Returns:
        tuple: (front_filename, back_filename)
    """
    if not member.member_id_number:
        member.generate_member_id()

    front_img = generate_digital_id_front(member, base_url)
    back_img = generate_digital_id_back(member, base_url)

    front_filename = f"{member.member_id_number}_front.png"
    back_filename = f"{member.member_id_number}_back.png"

    output_dir = os.path.join(current_app.config['UPLOAD_FOLDER'], 'digital_ids')
    os.makedirs(output_dir, exist_ok=True)

    front_img.save(os.path.join(output_dir, front_filename), 'PNG')
    back_img.save(os.path.join(output_dir, back_filename), 'PNG')

    member.digital_id_path = front_filename
    return front_filename, back_filename


def delete_digital_id(member):
    """Delete both card files of a member."""
    if not member.digital_id_path:
        return

    try:
        folder = os.path.join(current_app.config['UPLOAD_FOLDER'], 'digital_ids')

        front_path = os.path.join(folder, member.digital_id_path)
        if os.path.exists(front_path):
            os.remove(front_path)

        back_filename = member.digital_id_path.replace('_front.png', '_back.png')
        if not back_filename.endswith('_back.png'):
            back_filename = member.digital_id_path.replace('.png', '_back.png')

        back_path = os.path.join(folder, back_filename)
        if os.path.exists(back_path):
            os.remove(back_path)
    except Exception as exc:  # noqa: BLE001
        print(f"Error deleting digital ID: {exc}")
