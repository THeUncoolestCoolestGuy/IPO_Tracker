"""
High-DPI Mobile Card Renderer for Indian Mainboard IPO Tracker.
Generates crisp, IPO Ji app-inspired Retina PNG images featuring:
  - Clean rounded white cards with soft shadows & monogram company badges
  - Live / Upcoming status pills & dynamic countdown labels (Closes tomorrow, etc.)
  - 6-metric 3x2 grid (Offer Price, Lot Size, Subs, Issue Size, Min. Amount, Est. Listing)
  - High-contrast BOLD Unofficial GMP highlight banner on every card
"""

import os
import re
import logging
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Optional, Tuple
from PIL import Image, ImageDraw, ImageFont

from config import Config

logger = logging.getLogger("ipo_tracker.ui_renderer")

# Soft pastel palette for company monogram badges
_AVATAR_PALETTES = [
    ("#EEF2FF", "#4338CA", "#C7D2FE"),  # Indigo
    ("#ECFDF5", "#047857", "#A7F3D0"),  # Emerald
    ("#FFF7ED", "#C2410C", "#FED7AA"),  # Amber/Orange
    ("#F0F9FF", "#0369A1", "#BAE6FD"),  # Sky
    ("#FDF2F8", "#BE185D", "#FBCFE8"),  # Pink
    ("#F5F3FF", "#6D28D9", "#DDD6FE"),  # Violet
]


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    """Load crisp sans-serif TrueType font supporting INR (₹) across Windows & Linux CI."""
    if bold:
        candidates = [
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        ]
    else:
        candidates = [
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        ]

    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue

    return ImageFont.load_default()


def _format_short_date_range(ipo: Dict) -> str:
    """Format date range compactly like '17–21 Dec' when months match, else '28 Nov–2 Dec'."""
    s = (ipo.get("start_date") or "").strip()
    e = (ipo.get("last_filing_date") or "").strip()
    if s and e and s.upper() != "TBA" and e.upper() != "TBA":
        sm = re.match(r"^(\d+)\s+([A-Za-z]+)", s)
        em = re.match(r"^(\d+)\s+([A-Za-z]+)", e)
        if sm and em:
            if sm.group(2).lower()[:3] == em.group(2).lower()[:3]:
                if sm.group(1) == em.group(1):
                    return f"{sm.group(1)} {sm.group(2)[:3]}"
                return f"{sm.group(1)}–{em.group(1)} {em.group(2)[:3]}"
            return f"{sm.group(1)} {sm.group(2)[:3]} – {em.group(1)} {em.group(2)[:3]}"
        return f"{s} – {e}"
    return ipo.get("date_range") or "TBA"


def _clean_offer_price(price_band: str) -> str:
    """Normalize '₹774 - ₹819' -> '₹774–819', '₹0' -> 'TBA'."""
    if not price_band or price_band.strip() in ("₹0", "-", ""):
        return "TBA"
    nums = re.findall(r"(\d+(?:,\d+)*(?:\.\d+)?)", price_band)
    if len(nums) >= 2:
        return f"₹{nums[0]}–{nums[-1]}"
    if len(nums) == 1:
        val = float(nums[0].replace(",", ""))
        return "TBA" if val <= 0 else f"₹{nums[0]}"
    return price_band.strip()


def _initials(name: str) -> str:
    words = [w for w in re.split(r"\s+", re.sub(r"[^A-Za-z0-9\s]", "", name)) if w]
    if len(words) >= 2:
        return (words[0][0] + words[1][0]).upper()
    if words:
        return words[0][:2].upper()
    return "IP"


def _truncate_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_w: int) -> str:
    if draw.textlength(text, font=font) <= max_w:
        return text
    while len(text) > 3 and draw.textlength(text + "...", font=font) > max_w:
        text = text[:-1]
    return text.rstrip() + "..."


def _plain_countdown(ipo: Dict) -> Tuple[str, str]:
    """Return (countdown_label, hex_color) matching IPO Ji urgency styling."""
    from scraper import parse_date_str_to_date

    today = datetime.now().date()
    start_dt = parse_date_str_to_date(ipo.get("start_date", ""))
    last_dt = parse_date_str_to_date(ipo.get("last_filing_date", ""))
    start_d = start_dt.date() if start_dt else None
    last_d = last_dt.date() if last_dt else None

    if ipo.get("closing_today") or (last_d is not None and last_d == today):
        return "Closes today!", "#DC2626"

    status = ipo.get("status", "").lower()
    if last_d is not None and (status == "open" or (start_d is not None and start_d <= today < last_d)):
        days_left = (last_d - today).days
        if days_left == 1:
            return "Closes tomorrow", "#B45309"
        if days_left > 1:
            return f"Closes in {days_left} days", "#92400E"

    if start_d is not None and start_d > today:
        days_to_open = (start_d - today).days
        if days_to_open == 1:
            return "Opens tomorrow", "#4338CA"
        if days_to_open > 1:
            return f"Opens in {days_to_open} days", "#475569"

    return "", "#64748B"


def _gmp_banner_style(gmp_rs: float, gmp_pct: float) -> Tuple[str, str, str, str]:
    """Return (bg_hex, border_hex, text_hex, badge_tag) for the bold GMP highlight strip."""
    if gmp_pct >= 15.0:
        return "#DCFCE7", "#86EFAC", "#14532D", "STRONG CONVICTION"
    if gmp_pct >= 10.0:
        return "#FEF3C7", "#FCD34D", "#78350F", "MODERATE GMP"
    if gmp_pct > 0.0 or gmp_rs > 0.0:
        return "#DBEAFE", "#93C5FD", "#1E3A8A", "LOW GMP"
    if gmp_pct < 0.0 or gmp_rs < 0.0:
        return "#FEE2E2", "#FCA5A5", "#7F1D1D", "NEGATIVE GMP"
    return "#F1F5F9", "#CBD5E1", "#334155", "FLAT / NO GMP"


def render_ipo_cards_images(
    ipos: List[Dict],
    title: str = "Mainboard IPOs",
    subtitle: Optional[str] = None,
    badge_text: Optional[str] = None,
    output_dir: Optional[Path] = None,
    filename_prefix: str = "ipo_cards",
    cards_per_page: int = 4,
    is_admin_only: bool = False,
) -> List[Path]:
    """
    Render a list of Mainboard IPO dicts into crisp 1080px-wide PNG card pages.
    Returns list of generated PNG Paths (usually 1 page, or paginated by cards_per_page).
    """
    if not ipos:
        return []

    out_dir = output_dir or (Config.DATA_DIR / "cards")
    out_dir.mkdir(parents=True, exist_ok=True)

    today_str = datetime.now().strftime("%d %b %Y")
    sub_line = subtitle or f"NSE / BSE Mainboard  •  {today_str}"

    # Fonts
    f_eyebrow = _load_font(24, bold=False)
    f_header = _load_font(42, bold=True)
    f_pill = _load_font(22, bold=True)
    f_avatar = _load_font(28, bold=True)
    f_title = _load_font(33, bold=True)
    f_meta = _load_font(23, bold=False)
    f_meta_b = _load_font(23, bold=True)
    f_lbl = _load_font(22, bold=False)
    f_val = _load_font(29, bold=True)
    f_sub_lbl = _load_font(19, bold=False)
    f_sub_val = _load_font(20, bold=True)
    f_gmp = _load_font(27, bold=True)
    f_gmp_tag = _load_font(20, bold=True)
    f_footer = _load_font(20, bold=False)

    W = 1080
    PAD_X = 34
    CARD_W = W - 2 * PAD_X
    CARD_H = 420
    CARD_GAP = 24
    HDR_H = 148
    FTR_H = 68

    pages = [ipos[i : i + cards_per_page] for i in range(0, len(ipos), cards_per_page)]
    total_pages = len(pages)
    generated_paths: List[Path] = []

    for page_idx, page_items in enumerate(pages, 1):
        H = HDR_H + len(page_items) * CARD_H + (len(page_items) - 1) * CARD_GAP + FTR_H + 24
        img = Image.new("RGB", (W, H), "#F4F5FA")
        draw = ImageDraw.Draw(img)

        # --- Top App Header Bar ---
        hdr_bg = "#1E1B4B" if is_admin_only else "#FFFFFF"
        hdr_title_col = "#FFFFFF" if is_admin_only else "#0F172A"
        hdr_sub_col = "#C7D2FE" if is_admin_only else "#64748B"

        draw.rectangle([(0, 0), (W, HDR_H - 16)], fill=hdr_bg)
        if not is_admin_only:
            draw.line([(0, HDR_H - 16), (W, HDR_H - 16)], fill="#E2E8F0", width=2)

        draw.text((PAD_X, 24), sub_line, font=f_eyebrow, fill=hdr_sub_col)
        draw.text((PAD_X, 58), title, font=f_header, fill=hdr_title_col)

        # Top-right badge pill
        count_label = badge_text or f"{len(ipos)} Mainboard"
        if total_pages > 1:
            count_label = f"{count_label} • {page_idx}/{total_pages}"
        tw = draw.textlength(count_label, font=f_pill)
        pw = int(tw + 34)
        px0 = W - PAD_X - pw
        py0 = 46
        pill_bg = "#312E81" if is_admin_only else "#EEF2FF"
        pill_fg = "#E0E7FF" if is_admin_only else "#4338CA"
        draw.rounded_rectangle([(px0, py0), (px0 + pw, py0 + 44)], radius=22, fill=pill_bg)
        draw.text((px0 + 17, py0 + 10), count_label, font=f_pill, fill=pill_fg)

        # --- IPO Cards ---
        y = HDR_H + 8
        for idx, ipo in enumerate(page_items):
            cx0, cy0 = PAD_X, y
            cx1, cy1 = cx0 + CARD_W, cy0 + CARD_H

            # Soft Drop Shadow + White Card Surface
            draw.rounded_rectangle([(cx0 + 2, cy0 + 5), (cx1 + 2, cy1 + 7)], radius=24, fill="#E2E8F0")
            draw.rounded_rectangle([(cx0, cy0), (cx1, cy1)], radius=24, fill="#FFFFFF", outline="#E5E7EB", width=2)

            # 1. Monogram Avatar Badge (Left)
            av_bg, av_fg, av_bd = _AVATAR_PALETTES[(idx + page_idx) % len(_AVATAR_PALETTES)]
            ax0, ay0 = cx0 + 24, cy0 + 22
            draw.rounded_rectangle([(ax0, ay0), (ax0 + 78, ay0 + 78)], radius=18, fill=av_bg, outline=av_bd, width=2)
            ini = _initials(ipo.get("name", "IPO"))
            itw = draw.textlength(ini, font=f_avatar)
            draw.text((ax0 + (78 - itw) / 2, ay0 + 22), ini, font=f_avatar, fill=av_fg)

            # 2. Company Name & Live Pill Row
            tx0 = ax0 + 98
            raw_name = (ipo.get("name") or "IPO").strip()
            title_txt = _truncate_text(draw, raw_name, f_title, CARD_W - 155)
            draw.text((tx0, cy0 + 20), title_txt, font=f_title, fill="#0F172A")

            # Status pill + Date + Countdown
            status_l = (ipo.get("status") or "Upcoming").lower()
            if ipo.get("closing_today") or status_l == "open":
                st_bg, st_dot, st_fg, st_lbl = "#FEECEE", "#EF4444", "#B91C1C", "Live"
            else:
                st_bg, st_dot, st_fg, st_lbl = "#EEF2FF", "#4F46E5", "#3730A3", "Upcoming"

            sp_w = int(draw.textlength(st_lbl, font=f_pill) + 46)
            spy0 = cy0 + 68
            draw.rounded_rectangle([(tx0, spy0), (tx0 + sp_w, spy0 + 34)], radius=17, fill=st_bg)
            draw.ellipse([(tx0 + 13, spy0 + 11), (tx0 + 25, spy0 + 23)], fill=st_dot)
            draw.text((tx0 + 32, spy0 + 4), st_lbl, font=f_pill, fill=st_fg)

            date_str = _format_short_date_range(ipo)
            dx0 = tx0 + sp_w + 14
            draw.text((dx0, spy0 + 4), date_str, font=f_meta, fill="#475569")

            cd_lbl, cd_col = _plain_countdown(ipo)
            if cd_lbl:
                cdx = dx0 + draw.textlength(date_str, font=f_meta) + 12
                draw.text((cdx, spy0 + 4), f"•  {cd_lbl}", font=f_meta_b, fill=cd_col)

            # 3. Inner 3x2 Metrics Panel + Subtle QIB/HNI/Retail Multipliers Row (#F4F5F8)
            mx0, my0 = cx0 + 24, cy0 + 118
            mx1, my1 = cx1 - 24, cy0 + 324
            draw.rounded_rectangle([(mx0, my0), (mx1, my1)], radius=16, fill="#F4F5F9")

            # Prepare values
            offer_price = _clean_offer_price(ipo.get("price_band", "TBA"))
            price_upper = float(ipo.get("price_upper") or 0.0)
            lot_str = (ipo.get("lot_size") or "").strip()
            qty_m = re.search(r"([\d,]+)\s*shares?", lot_str, re.IGNORECASE)
            amt_m = re.search(r"(₹\s*[\d,]+)", lot_str)
            lot_val = qty_m.group(1) if qty_m else "TBA"
            min_amt_val = amt_m.group(1).replace(" ", "") if amt_m else "TBA"
            subs_val = (ipo.get("subscription") or "").strip() or "—"
            size_val = (ipo.get("ipo_size") or "").strip() or "—"

            gmp_rs = float(ipo.get("gmp_rs") or 0.0)
            gmp_pct = float(ipo.get("gmp_percent") or 0.0)
            if price_upper > 0:
                est_val = price_upper + gmp_rs
                est_str = f"₹{est_val:,.0f}" if float(est_val).is_integer() else f"₹{est_val:,.1f}"
            else:
                est_str = "TBA"

            cols = [
                ("Offer Price", offer_price, "Issue Size", size_val),
                ("Lot Size", lot_val, "Min. Amount", min_amt_val),
                ("Subs", subs_val, "Est. Listing", est_str),
            ]
            col_w = (mx1 - mx0) / 3.0
            for ci, (lbl1, val1, lbl2, val2) in enumerate(cols):
                col_center = mx0 + col_w * (ci + 0.5)
                # Row 1
                lw1 = draw.textlength(lbl1, font=f_lbl)
                vw1 = draw.textlength(val1, font=f_val)
                draw.text((col_center - lw1 / 2, my0 + 14), lbl1, font=f_lbl, fill="#64748B")
                draw.text((col_center - vw1 / 2, my0 + 40), val1, font=f_val, fill="#0F172A")
                # Row 2
                lw2 = draw.textlength(lbl2, font=f_lbl)
                vw2 = draw.textlength(val2, font=f_val)
                draw.text((col_center - lw2 / 2, my0 + 88), lbl2, font=f_lbl, fill="#64748B")
                draw.text((col_center - vw2 / 2, my0 + 114), val2, font=f_val, fill="#0F172A")

            # Subtle vertical dividers inside grid (top 2 rows)
            for d_i in (1, 2):
                lx = int(mx0 + col_w * d_i)
                draw.line([(lx, my0 + 18), (lx, my0 + 150)], fill="#E2E8F0", width=1)

            # Small QIB / HNI / Retail Multipliers sub-strip inside bottom of #F4F5F9 panel
            div_y = my0 + 160
            draw.line([(mx0 + 18, div_y), (mx1 - 18, div_y)], fill="#E2E8F0", width=1)
            qib_v = (ipo.get("sub_qib") or "").strip() or "—"
            hni_v = (ipo.get("sub_hni") or "").strip() or "—"
            ret_v = (ipo.get("sub_retail") or "").strip() or "—"
            has_cat_subs = any(v != "—" for v in (qib_v, hni_v, ret_v))
            sub_y = div_y + 11
            sub_segments = [
                ("QIB: ", qib_v),
                ("   •   HNI: ", hni_v),
                ("   •   Retail: ", ret_v),
            ]
            total_sub_w = sum(
                draw.textlength(lbl, font=f_sub_lbl) + draw.textlength(val, font=f_sub_val)
                for lbl, val in sub_segments
            )
            sx = mx0 + ((mx1 - mx0) - total_sub_w) / 2.0
            for lbl, val in sub_segments:
                draw.text((sx, sub_y), lbl, font=f_sub_lbl, fill="#64748B")
                sx += draw.textlength(lbl, font=f_sub_lbl)
                draw.text((sx, sub_y - 1), val, font=f_sub_val, fill="#1E293B" if has_cat_subs else "#94A3B8")
                sx += draw.textlength(val, font=f_sub_val)

            # 4. BOLD UNOFFICIAL GMP BANNER (Full-width highlight strip at bottom of card)
            gx0, gy0 = cx0 + 24, cy0 + 338
            gx1, gy1 = cx1 - 24, cy1 - 20
            g_bg, g_bd, g_fg, g_tag = _gmp_banner_style(gmp_rs, gmp_pct)
            draw.rounded_rectangle([(gx0, gy0), (gx1, gy1)], radius=14, fill=g_bg, outline=g_bd, width=2)

            abs_rs = abs(gmp_rs)
            rs_num = f"{abs_rs:.0f}" if abs_rs.is_integer() else f"{abs_rs:.1f}"
            rs_str = f"-₹{rs_num}" if gmp_rs < 0 else f"₹{rs_num}"
            pct_str = f"+{gmp_pct:.1f}%" if gmp_pct > 0 else (f"{gmp_pct:.1f}%" if gmp_pct < 0 else "0.0%")
            gmp_main_txt = f"EST. UNOFFICIAL GMP:  {rs_str}  ({pct_str})"
            draw.text((gx0 + 22, gy0 + 15), gmp_main_txt, font=f_gmp, fill=g_fg)

            tag_w = draw.textlength(g_tag, font=f_gmp_tag)
            draw.text((gx1 - 22 - tag_w, gy0 + 19), g_tag, font=f_gmp_tag, fill=g_fg)

            y += CARD_H + CARD_GAP

        # --- Footer Note ---
        ftr_txt = "Unofficial GMP aggregated via IPOGuru, InvestorGain & IPOWatch  •  Mainboard Only  •  Reference only"
        fw = draw.textlength(ftr_txt, font=f_footer)
        draw.text(((W - fw) / 2, H - FTR_H + 14), ftr_txt, font=f_footer, fill="#64748B")

        out_path = out_dir / f"{filename_prefix}_p{page_idx}.png"
        img.save(out_path, format="PNG", optimize=True)
        generated_paths.append(out_path)

    return generated_paths
