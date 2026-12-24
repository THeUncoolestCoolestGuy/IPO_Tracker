"""
Tracker engine for filtering high-GMP IPOs and building alert messages.
Orchestrates the 8:00 AM IST Morning Alert, 12:30 PM IST Midday Reminder,
3:30 PM IST Final Reminder, and 10:00 PM IST Nightly Allotment Check.
Prioritizes GMP > 15% at the top, and displays 10% - 15% at the end.
"""

import sys
import re
import json
import logging
from datetime import datetime, timedelta
from typing import List, Dict, Tuple, Optional
from config import Config
from scraper import get_all_mainboard_ipos
from notifiers import dispatch_alert

# Ensure UTF-8 output on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

logger = logging.getLogger("ipo_tracker.tracker")

BROKER_APP_LINKS = {
    "Kite": "https://play.google.com/store/apps/details?id=com.zerodha.kite3",
    "Upstox": "https://play.google.com/store/apps/details?id=in.upstox.app",
    "Groww": "https://play.google.com/store/apps/details?id=com.nextbillion.groww",
    "Sharekhan": "https://play.google.com/store/apps/details?id=com.sharekhan.androidsharemobile"
}

DISPATCH_STATE_FILE = Config.DATA_DIR / "dispatch_state.json"
LEGACY_DISPATCH_FILE = Config.DATA_DIR / "last_dispatch.json"


def get_classified_ipos(threshold: float = 10.0, all_ipos: Optional[List[Dict]] = None) -> Tuple[List[Dict], List[Dict]]:
    """
    Classify Mainboard IPOs into:
    1. active_ipos: currently Open or Closing Today (start_date <= today <= last_filing_date)
    2. upcoming_near_ipos: opening in the next 1-2 days (today < start_date <= today + 2 days)
    Both exclude closed issues and require GMP % >= threshold (or closing today).
    """
    from scraper import get_all_mainboard_ipos, parse_date_str_to_date, is_sme_or_excluded_ipo

    if all_ipos is None:
        all_ipos = get_all_mainboard_ipos()
    today = datetime.now().date()
    near_future = today + timedelta(days=2)

    active_ipos = []
    upcoming_near_ipos = []

    for ipo in all_ipos:
        if is_sme_or_excluded_ipo(
            ipo.get("name", ""),
            issue_type=ipo.get("type", ""),
            lot_size=ipo.get("lot_size", ""),
            price_upper=float(ipo.get("price_upper") or 0.0),
        ):
            continue
        status = ipo.get("status", "").lower()
        if status == "closed":
            continue

        gmp_pct = ipo.get("gmp_percent", 0.0)
        # Keep if GMP >= threshold OR if closing today (so users never miss a closing deadline)
        if gmp_pct < threshold and not ipo.get("closing_today"):
            continue

        last_dt = parse_date_str_to_date(ipo.get("last_filing_date", ""))
        start_dt = parse_date_str_to_date(ipo.get("start_date", ""))

        last_date = last_dt.date() if last_dt else None
        start_date = start_dt.date() if start_dt else None

        # Exclude past/closed IPOs
        if last_date and last_date < today:
            continue

        # Case 1: Closing today or currently open
        if ipo.get("closing_today") or status == "open" or (start_date and last_date and start_date <= today <= last_date):
            active_ipos.append(ipo)
        # Case 2: Opening within the next 1-2 days
        elif start_date and today < start_date <= near_future:
            upcoming_near_ipos.append(ipo)
        # Case 3: Start date TBA/unknown, but last date is valid and >= today
        elif not start_date and last_date and last_date >= today:
            if status == "open":
                active_ipos.append(ipo)
            elif status == "upcoming" and last_date <= near_future:
                upcoming_near_ipos.append(ipo)

    active_ipos.sort(key=lambda x: x.get("gmp_percent", 0.0), reverse=True)
    upcoming_near_ipos.sort(key=lambda x: x.get("gmp_percent", 0.0), reverse=True)
    return active_ipos, upcoming_near_ipos


def get_eligible_ipos(threshold: float = 10.0) -> List[Dict]:
    """
    Fetch Mainboard IPOs that are active or upcoming within 1-2 days.
    Provides backwards compatibility for CLI and external callers.
    """
    active, upcoming = get_classified_ipos(threshold=threshold)
    return active + upcoming


def get_low_gmp_ipos(threshold: float = 10.0, all_ipos: Optional[List[Dict]] = None) -> Tuple[List[Dict], List[Dict]]:
    """
    Collect non-closed Mainboard IPOs with GMP % below `threshold` (for Admin-only visibility).
    Returns (low_active_ipos, low_upcoming_ipos).
    """
    from scraper import get_all_mainboard_ipos, parse_date_str_to_date, is_sme_or_excluded_ipo

    if all_ipos is None:
        all_ipos = get_all_mainboard_ipos()

    today = datetime.now().date()
    low_active = []
    low_upcoming = []

    for ipo in all_ipos:
        if is_sme_or_excluded_ipo(
            ipo.get("name", ""),
            issue_type=ipo.get("type", ""),
            lot_size=ipo.get("lot_size", ""),
            price_upper=float(ipo.get("price_upper") or 0.0),
        ):
            continue
        status = ipo.get("status", "").lower()
        if status == "closed":
            continue

        gmp_pct = ipo.get("gmp_percent", 0.0)
        if gmp_pct >= threshold:
            continue

        last_dt = parse_date_str_to_date(ipo.get("last_filing_date", ""))
        start_dt = parse_date_str_to_date(ipo.get("start_date", ""))
        last_date = last_dt.date() if last_dt else None
        start_date = start_dt.date() if start_dt else None

        if last_date and last_date < today:
            continue

        if ipo.get("closing_today") or status == "open" or (start_date and last_date and start_date <= today <= last_date):
            low_active.append(ipo)
        elif status == "upcoming" or (start_date and today < start_date):
            low_upcoming.append(ipo)

    low_active.sort(key=lambda x: (bool(x.get("closing_today")), x.get("gmp_percent", 0.0)), reverse=True)
    low_upcoming.sort(key=lambda x: (x.get("gmp_percent", 0.0), x.get("name", "")), reverse=True)
    return low_active, low_upcoming


def format_ipo_dates(ipo: Dict) -> str:
    """
    Format IPO dates as 'opening date - closing date' (e.g. '15 Oct – 19 Oct').
    Falls back gracefully if only one date or a pre-formatted range is available.
    """
    start = ipo.get("start_date", "").strip()
    end = ipo.get("last_filing_date", "").strip()
    date_range = ipo.get("date_range", "").strip()

    if start and end and start.upper() != "TBA" and end.upper() != "TBA":
        if start.lower() == end.lower():
            return start
        return f"{start} – {end}"

    if date_range and date_range not in ("-", "TBA", ""):
        return date_range

    if end and end.upper() != "TBA":
        return f"Closes {end}"

    if start and start.upper() != "TBA":
        return f"Opens {start}"

    return "TBA"


def _format_gmp_pair(gmp_rs: float, gmp_pct: float) -> Tuple[str, str]:
    """Format GMP rupee and percentage cleanly for positive, zero, and negative values."""
    abs_rs = abs(gmp_rs)
    rs_num = f"{abs_rs:.0f}" if abs_rs.is_integer() else f"{abs_rs:.1f}"
    rs_str = f"-₹{rs_num}" if gmp_rs < 0 else f"₹{rs_num}"
    if gmp_pct > 0:
        pct_str = f"+{gmp_pct:.1f}%"
    elif gmp_pct < 0:
        pct_str = f"{gmp_pct:.1f}%"
    else:
        pct_str = "0.0%"
    return rs_str, pct_str


def _format_date_countdown(ipo: Dict) -> str:
    """
    Build clean IPO Ji-style urgency / countdown label from open/close dates
    e.g. '⚠️ CLOSES TODAY!', 'Closes tomorrow', 'Closes in 2 days', 'Opens tomorrow'.
    """
    from scraper import parse_date_str_to_date

    today = datetime.now().date()
    start_dt = parse_date_str_to_date(ipo.get("start_date", ""))
    last_dt = parse_date_str_to_date(ipo.get("last_filing_date", ""))
    start_d = start_dt.date() if start_dt else None
    last_d = last_dt.date() if last_dt else None

    if ipo.get("closing_today") or (last_d is not None and last_d == today):
        return "⚠️ <b>CLOSES TODAY!</b>"

    status = ipo.get("status", "").lower()
    if last_d is not None and (status == "open" or (start_d is not None and start_d <= today < last_d)):
        days_left = (last_d - today).days
        if days_left == 1:
            return "<b>Closes tomorrow</b>"
        if days_left > 1:
            return f"Closes in {days_left} days"

    if start_d is not None and start_d > today:
        days_to_open = (start_d - today).days
        if days_to_open == 1:
            return "<b>Opens tomorrow</b>"
        if days_to_open > 1:
            return f"Opens in {days_to_open} days"

    return ""


def _split_lot_and_amount(lot_size_str: str) -> Tuple[str, str]:
    """Split '35 Shares (₹14,875)' into ('35', '₹14,875') matching IPO Ji app cards."""
    if not lot_size_str:
        return "", ""
    qty_m = re.search(r"([\d,]+)\s*shares?", lot_size_str, re.IGNORECASE)
    amt_m = re.search(r"(₹\s*[\d,]+)", lot_size_str)
    qty = qty_m.group(1) if qty_m else lot_size_str.strip()
    amt = amt_m.group(1).replace(" ", "") if amt_m else ""
    return qty, amt


def _format_ipo_card(
    ipo: Dict,
    index: Optional[int] = None,
    include_status_badge: bool = True,
    closing_cutoff: bool = False
) -> List[str]:
    """
    Render a clean, mobile-first IPO Ji-style vertical card mirroring the IPO Ji app
    (Live/Upcoming pill, Date + Countdown, Offer Price, Lot Size, Subs, Issue Size, Min. Amount)
    with a BOLD multi-source Unofficial GMP banner.
    """
    from scraper import _parse_price_band

    raw_name = ipo["name"].strip()
    display_name = raw_name if re.search(r"\bipo\b", raw_name, re.IGNORECASE) else f"{raw_name} IPO"

    price = ipo.get("price_band", "TBA").strip()
    if not price or price == "₹0":
        price = "TBA"
    price_upper = float(ipo.get("price_upper") or 0.0)
    if price_upper <= 0.0 and price != "TBA":
        price_upper = _parse_price_band(price)

    gmp_rs_val = float(ipo.get("gmp_rs") or 0.0)
    gmp_pct_val = float(ipo.get("gmp_percent") or 0.0)
    gmp_rs, gmp_pct = _format_gmp_pair(gmp_rs_val, gmp_pct_val)

    if gmp_pct_val >= 15.0:
        gmp_icon = "🔥"
    elif gmp_pct_val >= 10.0:
        gmp_icon = "📊"
    elif gmp_pct_val > 0.0:
        gmp_icon = "📈"
    elif gmp_pct_val < 0.0:
        gmp_icon = "📉"
    else:
        gmp_icon = "➖"

    est_note = ""
    if price_upper > 0:
        est_price = price_upper + gmp_rs_val
        est_str = f"₹{est_price:,.0f}" if float(est_price).is_integer() else f"₹{est_price:,.1f}"
        est_note = f"  •  Est: {est_str}"

    status_raw = ipo.get("status", "").upper()
    if not include_status_badge:
        status_pill = ""
    elif ipo.get("closing_today") or status_raw == "OPEN":
        status_pill = "🔴 <b>Live</b>"
    elif status_raw == "UPCOMING":
        status_pill = "⏳ <b>Upcoming</b>"
    else:
        status_pill = f"<b>{status_raw}</b>"

    countdown = _format_date_countdown(ipo)
    meta_strip_parts = [p for p in [status_pill, f"🕒 <b>IPO Date:</b> {format_ipo_dates(ipo)}", countdown] if p]

    lot_qty, min_amt = _split_lot_and_amount(ipo.get("lot_size", "").strip())
    sub = ipo.get("subscription", "").strip()
    ipo_size = ipo.get("ipo_size", "").strip()

    prefix = f"{index}. " if index is not None else "• "
    card = [
        f"📌 <b>{prefix}{display_name}</b>",
        f"   {'  •  '.join(meta_strip_parts)}",
        f"   {gmp_icon} <b>GMP: {gmp_rs} ({gmp_pct}){est_note}</b>",
    ]

    row1_parts = [f"<b>Offer Price:</b> {price}"]
    if sub:
        row1_parts.append(f"<b>Subs:</b> {sub}")
    card.append(f"   • {'  |  '.join(row1_parts)}")

    if lot_qty and min_amt:
        card.append(f"   • <b>Lot Size:</b> {lot_qty}  |  <b>Min. Amt:</b> {min_amt}")
    elif lot_qty:
        card.append(f"   • <b>Lot Size:</b> {lot_qty}")

    if ipo_size:
        card.append(f"   • <b>Issue Size:</b> {ipo_size}")

    cat_subs = []
    if ipo.get("sub_qib"):
        cat_subs.append(f"QIB: {ipo['sub_qib']}")
    if ipo.get("sub_hni"):
        cat_subs.append(f"HNI: {ipo['sub_hni']}")
    if ipo.get("sub_retail"):
        cat_subs.append(f"Retail: {ipo['sub_retail']}")
    if cat_subs:
        card.append(f"   <i>↳ {' • '.join(cat_subs)}</i>")

    if closing_cutoff:
        card.append("   ⏰ <b>Cut-off:</b> TODAY at 5:00 PM IST")

    card.append("")
    return card


def _format_broker_footer(compact: bool = False) -> List[str]:
    """Render standardized 1-Click Apply & Free Demat Account footer links."""
    lines = [
        "<i>ℹ️ GMP values are unofficial grey-market estimates for reference only.</i>",
        "────────────────────────",
        "📲 <b>1-Click Apply:</b>",
        (
            f'<a href="{BROKER_APP_LINKS["Kite"]}">Kite</a>  •  '
            f'<a href="{BROKER_APP_LINKS["Upstox"]}">Upstox</a>  •  '
            f'<a href="{BROKER_APP_LINKS["Groww"]}">Groww</a>  •  '
            f'<a href="{BROKER_APP_LINKS["Sharekhan"]}">Sharekhan</a>'
        ),
        "",
        "🎁 <b>Open Free Demat Account:</b>",
    ]
    if compact:
        lines.append(
            f'• <a href="{Config.ZERODHA_REFERRAL_URL}">Zerodha Kite</a>  •  '
            f'<a href="{Config.UPSTOX_REFERRAL_URL}">Upstox</a>  •  '
            f'<a href="{Config.GROWW_REFERRAL_URL}">Groww</a>'
        )
    else:
        lines.append(f'• <a href="{Config.ZERODHA_REFERRAL_URL}">Zerodha Kite</a>')
        lines.append(f'• <a href="{Config.UPSTOX_REFERRAL_URL}">Upstox</a> (Zero AMC)')
        lines.append(f'• <a href="{Config.GROWW_REFERRAL_URL}">Groww</a> (Code: <code>{Config.GROWW_REFERRAL_CODE}</code>)')
    return lines


def format_morning_alert(active_ipos: List[Dict], upcoming_ipos: Optional[List[Dict]] = None) -> str:
    """
    Format clean, IPO Ji-style 8:00 AM IST Morning Alert.
    - If active IPOs exist: Shows Strong Conviction (GMP >= 15%), Moderate (10%-15%), and Closing-Today (<10%).
    - If NO active IPOs: Explicitly states 'No Mainboard IPOs are currently active or closing today.'
    - Displays upcoming IPOs opening in the next 1-2 days.
    """
    if upcoming_ipos is None:
        upcoming_ipos = []

    today_str = datetime.now().strftime("%d %b %Y")
    lines = [
        f"🔔 <b>MAINBOARD IPO ALERT</b> • {today_str}",
        "━━━━━━━━━━━━━━━━━━━━━━",
        ""
    ]

    strong_ipos = [ipo for ipo in active_ipos if ipo.get("gmp_percent", 0.0) >= 15.0]
    moderate_ipos = [ipo for ipo in active_ipos if 10.0 <= ipo.get("gmp_percent", 0.0) < 15.0]
    closing_other = [ipo for ipo in active_ipos if ipo.get("closing_today") and ipo.get("gmp_percent", 0.0) < 10.0]

    if active_ipos:
        if strong_ipos:
            lines.append("🔥 <b>STRONG CONVICTION (GMP &gt; 15%):</b>")
            lines.append("")
            for idx, ipo in enumerate(strong_ipos, 1):
                lines.extend(_format_ipo_card(ipo, index=idx))

        if moderate_ipos:
            if strong_ipos:
                lines.append("────────────────────────")
            lines.append("📊 <b>MODERATE GMP (10% – 15%):</b>")
            lines.append("")
            for idx, ipo in enumerate(moderate_ipos, 1):
                lines.extend(_format_ipo_card(ipo, index=idx))

        if closing_other:
            if strong_ipos or moderate_ipos:
                lines.append("────────────────────────")
            lines.append("⚠️ <b>ALSO CLOSING TODAY (Subdued GMP &lt; 10%):</b>")
            lines.append("")
            for idx, ipo in enumerate(closing_other, 1):
                lines.extend(_format_ipo_card(ipo, index=idx))
    else:
        lines.append("ℹ️ <b>No Mainboard IPOs are currently active or closing today.</b>")
        lines.append("")

    if upcoming_ipos:
        lines.append("────────────────────────")
        lines.append("📅 <b>UPCOMING (Opening in Next 1–2 Days):</b>")
        lines.append("")
        for idx, ipo in enumerate(upcoming_ipos, 1):
            lines.extend(_format_ipo_card(ipo, index=idx))
    elif not active_ipos:
        lines.append("────────────────────────")
        lines.append("📅 <i>No new Mainboard IPOs scheduled to open in the next 1–2 days.</i>")
        lines.append("")

    lines.extend(_format_broker_footer(compact=False))
    return "\n".join(lines).strip()


def format_reminder_alert(ipos: List[Dict]) -> Tuple[str, bool]:
    """
    Format clean, IPO Ji-style 3:30 PM IST Reminder Alert.
    Prioritizes IPOs closing TODAY or currently OPEN.
    Returns (message_text, has_urgent_closing_today).
    """
    today_str = datetime.now().strftime("%d %b %Y")
    closing_today = [ipo for ipo in ipos if ipo.get("closing_today")]
    currently_open = [ipo for ipo in ipos if ipo.get("status", "").lower() == "open"]

    lines = [
        f"⚠️ <b>IPO REMINDER ALERT</b> • {today_str}",
        "━━━━━━━━━━━━━━━━━━━━━━",
        ""
    ]

    if closing_today:
        lines.append("🚨 <b>CLOSING TODAY (Last Chance to Apply!):</b>")
        lines.append("")
        for idx, ipo in enumerate(closing_today, 1):
            lines.extend(_format_ipo_card(ipo, index=idx, include_status_badge=False, closing_cutoff=True))

        lines.append("⏰ <i>Submit your ASBA / UPI bid before 5:00 PM IST today!</i>")
        lines.extend(_format_broker_footer(compact=True))
        return "\n".join(lines).strip(), True

    elif currently_open:
        strong_open = [ipo for ipo in currently_open if ipo.get("gmp_percent", 0.0) >= 15.0]
        moderate_open = [ipo for ipo in currently_open if 10.0 <= ipo.get("gmp_percent", 0.0) < 15.0]

        if strong_open:
            lines.append("🔥 <b>Active Mainboard IPOs OPEN (GMP &gt; 15%):</b>")
            lines.append("")
            for idx, ipo in enumerate(strong_open, 1):
                lines.extend(_format_ipo_card(ipo, index=idx))

        if moderate_open:
            if strong_open:
                lines.append("────────────────────────")
            lines.append("📊 <b>Moderate GMP OPEN (10% – 15%):</b>")
            lines.append("")
            for idx, ipo in enumerate(moderate_open, 1):
                lines.extend(_format_ipo_card(ipo, index=idx))

        lines.extend(_format_broker_footer(compact=True))
        return "\n".join(lines).strip(), False

    return "", False


def format_admin_low_gmp_alert(
    low_active: List[Dict],
    low_upcoming: List[Dict],
    threshold: float = 10.0
) -> str:
    """
    Format private Admin-only IPO Ji-style watchlist listing non-closed Mainboard IPOs with GMP < threshold.
    Strictly sent to Config.ADMIN_CHAT_ID only — never to general subscribers.
    """
    if not low_active and not low_upcoming:
        return ""

    today_str = datetime.now().strftime("%d %b %Y")
    thresh_label = f"{threshold:.0f}%" if float(threshold).is_integer() else f"{threshold:.1f}%"
    lines = [
        f"🔒 <b>[ADMIN ONLY] LOW-GMP MAINBOARD IPOs (&lt; {thresh_label})</b>",
        f"📅 <i>{today_str}</i>",
        "━━━━━━━━━━━━━━━━━━━━━━",
        ""
    ]

    if low_active:
        lines.append(f"📉 <b>OPEN / ACTIVE (&lt; {thresh_label} GMP):</b>")
        lines.append("")
        for idx, ipo in enumerate(low_active, 1):
            lines.extend(_format_ipo_card(ipo, index=idx))

    if low_upcoming:
        if low_active:
            lines.append("────────────────────────")
        lines.append(f"🗓️ <b>UPCOMING (&lt; {thresh_label} GMP):</b>")
        lines.append("")
        for idx, ipo in enumerate(low_upcoming, 1):
            lines.extend(_format_ipo_card(ipo, index=idx))

    lines.append("────────────────────────")
    lines.append("<i>ℹ️ Private Admin watchlist only — excluded from subscriber broadcasts. Unofficial GMP estimates.</i>")
    return "\n".join(lines).strip()


def _format_photo_caption(headline: str, compact: bool = False) -> str:
    """Build crisp Telegram photo caption (< 1024 chars) with clickable 1-Click Apply & Demat links."""
    lines = [
        headline,
        "",
        "📲 <b>1-Click Apply:</b> "
        + f'<a href="{BROKER_APP_LINKS["Kite"]}">Kite</a> • '
        + f'<a href="{BROKER_APP_LINKS["Upstox"]}">Upstox</a> • '
        + f'<a href="{BROKER_APP_LINKS["Groww"]}">Groww</a> • '
        + f'<a href="{BROKER_APP_LINKS["Sharekhan"]}">Sharekhan</a>',
    ]
    if not compact:
        lines.append(
            "🎁 <b>Free Demat:</b> "
            + f'<a href="{Config.ZERODHA_REFERRAL_URL}">Zerodha Kite</a> • '
            + f'<a href="{Config.UPSTOX_REFERRAL_URL}">Upstox</a> • '
            + f'<a href="{Config.GROWW_REFERRAL_URL}">Groww</a> (<code>{Config.GROWW_REFERRAL_CODE}</code>)'
        )
    lines.append("<i>ℹ️ Unofficial GMP for reference only.</i>")
    return "\n".join(lines).strip()


def send_admin_low_gmp_digest(
    dry_run: bool = False,
    all_ipos: Optional[List[Dict]] = None,
    include_upcoming: bool = True,
    dispatch_key: Optional[str] = None,
    skip_if_already_dispatched: bool = False
) -> Dict:
    """
    Send the Low-GMP (< 10%) Mainboard IPO watchlist strictly to Admin on Telegram.
    Renders clean IPO Ji-style PNG cards (with HTML text fallback).
    """
    if skip_if_already_dispatched and dispatch_key and has_dispatched_today(dispatch_key):
        return {"status": "skipped_duplicate", "count": 0, "sent": False}

    low_active, low_upcoming = get_low_gmp_ipos(threshold=10.0, all_ipos=all_ipos)
    upcoming_part = low_upcoming if include_upcoming else []
    items_for_card = low_active + upcoming_part
    total = len(items_for_card)

    if total == 0:
        return {"status": "empty", "count": 0, "sent": False}

    msg = format_admin_low_gmp_alert(low_active, upcoming_part, threshold=10.0)
    today_str = datetime.now().strftime("%d %b %Y")
    img_paths = []
    try:
        from ui_renderer import render_ipo_cards_images
        img_paths = render_ipo_cards_images(
            items_for_card,
            title="Low-GMP Mainboard (< 10%)",
            subtitle=f"Private Admin Watchlist • {today_str}",
            badge_text=f"{total} Watchlist",
            filename_prefix="admin_low_gmp",
            is_admin_only=True,
        )
    except Exception as e:
        logger.warning(f"Admin PNG card render skipped, using text fallback: {e}")

    if dry_run:
        print("\n--- [DRY-RUN] ADMIN-ONLY LOW-GMP WATCHLIST PREVIEW ---")
        print(msg)
        if img_paths:
            print(f"[PNG Cards Generated]: {[str(p) for p in img_paths]}")
        print("--------------------------------------------------------\n")
        return {"status": "dry_run", "count": total, "message": msg, "image_paths": [str(p) for p in img_paths], "sent": False}

    from notifiers.telegram_notifier import TelegramNotifier
    notifier = TelegramNotifier()
    admin_id = Config.ADMIN_CHAT_ID
    caption = (
        f"🔒 <b>[ADMIN ONLY] Low-GMP Mainboard Watchlist (&lt; 10%)</b> • {today_str}\n"
        f"<i>Private watchlist ({len(low_active)} Open, {len(upcoming_part)} Upcoming) — excluded from subscribers.</i>"
    )

    ok = False
    if img_paths:
        ok = True
        for i, p in enumerate(img_paths):
            cap = caption if (i == len(img_paths) - 1) else ""
            if not notifier.send_direct_photo(admin_id, p, caption=cap, parse_mode="HTML"):
                ok = False
                break
    if not ok:
        ok = notifier.send_direct(admin_id, msg)

    if ok and dispatch_key:
        _record_dispatch(dispatch_key)
    return {"status": "sent" if ok else "failed", "count": total, "message": msg, "image_paths": [str(p) for p in img_paths], "sent": ok}


def _record_dispatch(dispatch_type: str):
    """Record the date of the successful dispatch in dispatch_state.json to prevent duplicate alerts."""
    try:
        Config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        data = {}
        if DISPATCH_STATE_FILE.exists():
            try:
                with open(DISPATCH_STATE_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = {}
        today_str = datetime.now().strftime("%Y-%m-%d")
        data[dispatch_type] = today_str
        with open(DISPATCH_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        logger.debug(f"Could not record dispatch state: {e}")


def has_dispatched_today(dispatch_type: str) -> bool:
    """Check if an alert of this type has already been dispatched today."""
    try:
        today_str = datetime.now().strftime("%Y-%m-%d")
        if DISPATCH_STATE_FILE.exists():
            with open(DISPATCH_STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get(dispatch_type) == today_str:
                return True
        if LEGACY_DISPATCH_FILE.exists():
            with open(LEGACY_DISPATCH_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get(dispatch_type) == today_str:
                return True
    except Exception:
        pass
    return False


def run_morning_check(dry_run: bool = False, skip_if_already_dispatched: bool = False) -> Dict:
    """
    Execute the 8:00 AM IST Morning Workflow.
    Syncs Telegram subscribers and checks for newly declared IPO allotments.
    """
    today_str = datetime.now().strftime("%Y-%m-%d")
    if skip_if_already_dispatched and has_dispatched_today("morning"):
        logger.info(f"Morning alert for today ({today_str}) has already been sent. Suppressing duplicate run.")
        return {"status": "skipped_duplicate", "count": 0, "message": "Already dispatched today"}

    logger.info("Executing 8:00 AM Morning IPO Check...")

    try:
        from subscriber_manager import process_incoming_telegram_updates
        process_incoming_telegram_updates()
    except Exception as e:
        logger.error(f"Error processing Telegram updates in morning check: {e}")

    try:
        from allotment_tracker import check_and_notify_new_allotments
        check_and_notify_new_allotments(dry_run=dry_run)
    except Exception as e:
        logger.error(f"Error checking allotments in morning check: {e}")

    all_ipos = get_all_mainboard_ipos()
    active_ipos, upcoming_ipos = get_classified_ipos(threshold=10.0, all_ipos=all_ipos)
    total_qualifying = len(active_ipos) + len(upcoming_ipos)

    message = format_morning_alert(active_ipos, upcoming_ipos)
    card_items = active_ipos + upcoming_ipos
    img_paths = []
    photo_caption = ""
    if card_items:
        try:
            from ui_renderer import render_ipo_cards_images
            today_disp = datetime.now().strftime("%d %b %Y")
            img_paths = render_ipo_cards_images(
                card_items,
                title="Mainboard IPOs",
                subtitle=f"NSE / BSE Mainboard  •  {today_disp}",
                badge_text=f"{len(active_ipos)} Live" if active_ipos else f"{len(upcoming_ipos)} Upcoming",
                filename_prefix="morning_alert",
            )
            photo_caption = _format_photo_caption(
                f"🔔 <b>MAINBOARD IPO ALERT</b> • {today_disp} ({len(active_ipos)} Live, {len(upcoming_ipos)} Upcoming)"
            )
        except Exception as e:
            logger.warning(f"Morning PNG card render skipped, using text fallback: {e}")

    if dry_run:
        print("\n--- [DRY-RUN] MORNING ALERT PREVIEW ---")
        print(message)
        if img_paths:
            print(f"[PNG Cards Generated]: {[str(p) for p in img_paths]}")
        print("---------------------------------------\n")
        admin_low_res = send_admin_low_gmp_digest(
            dry_run=True,
            all_ipos=all_ipos,
            include_upcoming=True
        )
        return {
            "status": "dry_run",
            "count": total_qualifying,
            "message": message,
            "image_paths": [str(p) for p in img_paths],
            "admin_low_gmp": admin_low_res
        }

    dispatch_results = dispatch_alert(message, image_paths=img_paths, caption=photo_caption)
    _record_dispatch("morning")

    admin_low_res = send_admin_low_gmp_digest(
        dry_run=False,
        all_ipos=all_ipos,
        include_upcoming=True,
        dispatch_key="admin_low_gmp_morning",
        skip_if_already_dispatched=skip_if_already_dispatched
    )

    return {
        "status": "dispatched",
        "count": total_qualifying,
        "message": message,
        "results": dispatch_results,
        "admin_low_gmp": admin_low_res
    }


def run_reminder_check(
    dry_run: bool = False,
    skip_if_already_dispatched: bool = False,
    window: str = "midday"
) -> Dict:
    """
    Execute the Intraday Reminder Workflow:
      - window="midday"    -> 12:30 PM IST Reminder (uses dispatch_key='reminder')
      - window="afternoon" -> 3:30 PM IST Final Reminder (uses dispatch_key='afternoon_reminder')
    """
    is_afternoon = (window or "midday").lower() == "afternoon"
    dispatch_key = "afternoon_reminder" if is_afternoon else "reminder"
    admin_dispatch_key = "admin_low_gmp_afternoon" if is_afternoon else "admin_low_gmp_reminder"
    time_label = "3:30 PM" if is_afternoon else "12:30 PM"

    today_str = datetime.now().strftime("%Y-%m-%d")
    if skip_if_already_dispatched and has_dispatched_today(dispatch_key):
        logger.info(f"{time_label} reminder alert for today ({today_str}) has already been sent. Suppressing duplicate run.")
        return {"status": "skipped_duplicate", "count": 0, "message": "Already dispatched today"}

    logger.info(f"Executing {time_label} Reminder IPO Check...")

    try:
        from subscriber_manager import process_incoming_telegram_updates
        process_incoming_telegram_updates()
    except Exception as e:
        logger.error(f"Error processing Telegram updates in {time_label} reminder check: {e}")

    try:
        from allotment_tracker import check_and_notify_new_allotments
        check_and_notify_new_allotments(dry_run=dry_run)
    except Exception as e:
        logger.error(f"Error checking allotments in {time_label} reminder check: {e}")

    all_ipos = get_all_mainboard_ipos()
    active_ipos, _ = get_classified_ipos(threshold=10.0, all_ipos=all_ipos)

    admin_low_res = send_admin_low_gmp_digest(
        dry_run=dry_run,
        all_ipos=all_ipos,
        include_upcoming=False,
        dispatch_key=admin_dispatch_key,
        skip_if_already_dispatched=skip_if_already_dispatched
    )

    if not active_ipos:
        logger.info(f"No active Mainboard IPOs for {time_label} reminder.")
        return {"status": "no_reminder_needed", "count": 0, "message": None, "admin_low_gmp": admin_low_res}

    message, has_urgent = format_reminder_alert(active_ipos)
    if not message:
        return {"status": "no_reminder_needed", "count": 0, "message": None, "admin_low_gmp": admin_low_res}

    closing_only = [ipo for ipo in active_ipos if ipo.get("closing_today")]
    rem_items = closing_only if has_urgent else [ipo for ipo in active_ipos if ipo.get("status", "").lower() == "open"]
    rem_img_paths = []
    rem_caption = ""
    if rem_items:
        try:
            from ui_renderer import render_ipo_cards_images
            today_disp = datetime.now().strftime("%d %b %Y")
            rem_title = "Closing Today! (Before 5 PM)" if has_urgent else "Open Mainboard IPOs"
            sub_prefix = "3:30 PM Final Reminder" if is_afternoon else "12:30 PM Reminder"
            rem_img_paths = render_ipo_cards_images(
                rem_items,
                title=rem_title,
                subtitle=f"{sub_prefix}  •  {today_disp}",
                badge_text="FINAL CALL" if (is_afternoon and has_urgent) else ("URGENT" if has_urgent else f"{len(rem_items)} Open"),
                filename_prefix="afternoon_reminder_alert" if is_afternoon else "reminder_alert",
            )
            if is_afternoon and has_urgent:
                hdr_note = f"🚨 <b>3:30 PM FINAL CALL!</b> Submit ASBA/UPI before 5:00 PM IST ({today_disp})"
            elif has_urgent:
                hdr_note = f"🚨 <b>CLOSING TODAY!</b> Submit ASBA/UPI before 5:00 PM IST ({today_disp})"
            else:
                hdr_note = f"⚠️ <b>{time_label} IPO REMINDER</b> • {today_disp} ({len(rem_items)} Active)"
            rem_caption = _format_photo_caption(hdr_note, compact=True)
        except Exception as e:
            logger.warning(f"{time_label} reminder PNG card render skipped, using text fallback: {e}")

    if dry_run:
        print(f"\n--- [DRY-RUN] {time_label} REMINDER PREVIEW ---")
        print(message)
        if rem_img_paths:
            print(f"[PNG Cards Generated]: {[str(p) for p in rem_img_paths]}")
        print("------------------------------------------\n")
        return {"status": "dry_run", "count": len(active_ipos), "message": message, "image_paths": [str(p) for p in rem_img_paths], "admin_low_gmp": admin_low_res}

    dispatch_results = dispatch_alert(message, image_paths=rem_img_paths, caption=rem_caption)
    _record_dispatch(dispatch_key)

    return {
        "status": "dispatched",
        "count": len(active_ipos),
        "message": message,
        "results": dispatch_results,
        "admin_low_gmp": admin_low_res
    }


def run_allotment_check(dry_run: bool = False, force: bool = False) -> Dict:
    """
    Dedicated 10:00 PM IST Nightly IPO Allotment Check.
    1. Processes any pending Telegram user commands (/pan, /check).
    2. Scans Link Intime, KFintech, and Bigshare for new allotments.
    3. Auto-checks registered subscriber PANs for captcha-free registrars.
    """
    logger.info("Executing 10:00 PM Nightly IPO Allotment Check...")
    try:
        from subscriber_manager import process_incoming_telegram_updates
        process_incoming_telegram_updates()
    except Exception as e:
        logger.error(f"Error syncing Telegram messages before allotment check: {e}")

    admin_report_res = {}
    try:
        from subscriber_manager import send_daily_admin_subscriber_report
        admin_report_res = send_daily_admin_subscriber_report(dry_run=dry_run, force=force)
    except Exception as e:
        logger.error(f"Error sending daily admin subscriber report: {e}")

    from allotment_tracker import check_and_notify_new_allotments
    allotment_res = check_and_notify_new_allotments(dry_run=dry_run, force_check=force)
    allotment_res["admin_report"] = admin_report_res
    return allotment_res
