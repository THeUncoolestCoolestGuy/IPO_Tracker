"""
Comprehensive, Enterprise-Grade Automated Test Suite for Indian Mainboard IPO Tracker.
Covers critical edge cases, boundaries, and failure modes across:
  1. Scraper Parsing & Text Normalization
  2. Date Parsing & Calendar Boundaries
  3. Dynamic Lifecycle & Status Evaluation
  4. Alert Formatting & Telegram HTML Compliance
  5. PAN Security & AES-256 Cryptography
  6. Allotment Pipeline & Registrar Mapping
  7. Dispatch State Idempotency & Concurrency
  8. Scraper Failovers, Resilient Cache & Low-GMP Gating
  9. Subscriber Management & Bot Commands
  10. Notifier Resilience & Network Error Handling

Can be executed anytime via CLI:
  python test_suite.py [--notify-admin]
"""

import sys
import os
import re
import time
import json
import logging
import tempfile
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Tuple, Any
import requests
from unittest.mock import patch, MagicMock, mock_open

# Ensure UTF-8 console encoding
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

from config import Config
from scraper import (
    _clean_text,
    _parse_currency,
    _parse_price_band,
    _clean_company_name_and_status,
    _parse_dates,
    parse_date_str_to_date,
    _recompute_ipo_status_and_closing,
    _canonical_ipo_key,
    _reconcile_ipo_lists,
    is_sme_or_excluded_ipo,
    fetch_live_subscription_breakdown,
    fetch_mainboard_ipos_ipowatch,
    fetch_mainboard_ipos_investorgain,
    fetch_mainboard_ipos_ipoguru,
    get_all_mainboard_ipos,
)
from tracker import (
    _format_gmp_pair,
    _format_date_countdown,
    _split_lot_and_amount,
    format_ipo_dates,
    format_morning_alert,
    format_reminder_alert,
    format_admin_low_gmp_alert,
    get_classified_ipos,
    get_low_gmp_ipos,
    send_admin_low_gmp_digest,
    run_reminder_check,
    has_dispatched_today,
    _record_dispatch,
    BROKER_APP_LINKS,
)
from pan_checker import (
    extract_pans,
    mask_pan,
    check_kfintech_pan,
    format_allotment_report,
)
from crypto_utils import encrypt_pan, decrypt_pan
from notifiers.telegram_notifier import TelegramNotifier
from notifiers.console import ConsoleNotifier
from subscriber_manager import (
    _telegram_post_with_retry,
    load_subscribers_registry,
    save_subscribers_registry,
    deactivate_subscriber,
    process_incoming_telegram_updates,
)
from allotment_tracker import normalize_key


class TestResultTracker:
    def __init__(self):
        self.groups: Dict[str, List[Tuple[str, bool, str]]] = {}
        self.group_times: Dict[str, float] = {}
        self.start_time = time.time()

    def record(self, group: str, test_name: str, passed: bool, detail: str = ""):
        if group not in self.groups:
            self.groups[group] = []
        self.groups[group].append((test_name, passed, detail))

    @property
    def total_tests(self) -> int:
        return sum(len(tests) for tests in self.groups.values())

    @property
    def passed_tests(self) -> int:
        return sum(sum(1 for _, p, _ in tests if p) for tests in self.groups.values())

    @property
    def failed_tests(self) -> int:
        return self.total_tests - self.passed_tests

    @property
    def all_passed(self) -> bool:
        return self.failed_tests == 0

    @property
    def duration_sec(self) -> float:
        return time.time() - self.start_time


def validate_html_tags(html_str: str) -> bool:
    """Validate that standard Telegram HTML tags are properly opened and closed."""
    tags = ["b", "i", "code", "a", "s", "u"]
    for t in tags:
        open_count = len(re.findall(rf"<{t}(?:\s+[^>]*)?>", html_str, re.IGNORECASE))
        close_count = len(re.findall(rf"</{t}>", html_str, re.IGNORECASE))
        if open_count != close_count:
            return False
    return True


def run_all_tests() -> TestResultTracker:
    """Execute all 10 unit test suites with full isolation and sub-second speed."""
    # Quiet expected error and warning logs during intentional negative testing
    prev_log_level = logging.root.manager.disable
    logging.disable(logging.CRITICAL)

    tracker = TestResultTracker()

    try:
        # ---------------------------------------------------------
        # SUITE 1: Scraper Parsing & Text Normalization
        # ---------------------------------------------------------
        g1 = "1. Scraper Parsing & Text Normalization"
        t_start = time.time()

        # Price Band
        tracker.record(g1, "Price Band: Range ('168 to 177')", _parse_price_band("168 to 177") == 177.0)
        tracker.record(g1, "Price Band: Single ('₹586')", _parse_price_band("₹586") == 586.0)
        tracker.record(g1, "Price Band: Comma ('₹1,119')", _parse_price_band("₹1,119") == 1119.0)
        tracker.record(g1, "Price Band: Dual Symbol Range ('₹1,200 to ₹1,250')", _parse_price_band("₹1,200 to ₹1,250") == 1250.0)
        tracker.record(g1, "Price Band: Hyphen Range ('100 - 120')", _parse_price_band("100 - 120") == 120.0)
        tracker.record(g1, "Price Band: Invalid Placeholder ('TBA')", _parse_price_band("TBA") == 0.0)
        tracker.record(g1, "Price Band: Dash Only ('-')", _parse_price_band("-") == 0.0)
        tracker.record(g1, "Price Band: Empty String ('')", _parse_price_band("") == 0.0)

        # Currency
        tracker.record(g1, "Currency: Standard ('₹225')", _parse_currency("₹225") == 225.0)
        tracker.record(g1, "Currency: Decimal ('₹130.50')", _parse_currency("₹130.50") == 130.5)
        tracker.record(g1, "Currency: 'Rs.' Prefix ('Rs. 450')", _parse_currency("Rs. 450") == 450.0)
        tracker.record(g1, "Currency: Comma with Decimal ('₹1,250.75')", _parse_currency("₹1,250.75") == 1250.75)
        tracker.record(g1, "Currency: Zero ('0')", _parse_currency("0") == 0.0)
        tracker.record(g1, "Currency: Dash ('-')", _parse_currency("-") == 0.0)
        tracker.record(g1, "Currency: Positive ('+₹8') & Negative ('-₹10')", _parse_currency("+₹8") == 8.0 and _parse_currency("-₹10") == -10.0)

        # Clean Company Name & Embedded Status
        n1, s1 = _clean_company_name_and_status("Bonfiglioli Transmissions  Open")
        tracker.record(g1, "Clean Name: Embedded 'Open'", n1 == "Bonfiglioli Transmissions" and s1 == "Open")

        n2, s2 = _clean_company_name_and_status("Fusion CX (C)")
        tracker.record(g1, "Clean Name: Embedded '(C)' -> Closed", n2 == "Fusion CX" and s2 == "Closed")

        n3, s3 = _clean_company_name_and_status("HD Fire Protect (c)")
        tracker.record(g1, "Clean Name: Embedded '(c)' lower -> Closed", n3 == "HD Fire Protect" and s3 == "Closed")

        n4, s4 = _clean_company_name_and_status("Paras HealthcareUpcoming")
        tracker.record(g1, "Clean Name: Embedded 'Upcoming'", n4 == "Paras Healthcare" and s4 == "Upcoming")

        n5, s5 = _clean_company_name_and_status("Acme Industries Closed")
        tracker.record(g1, "Clean Name: Embedded 'Closed'", n5 == "Acme Industries" and s5 == "Closed")

        tracker.record(g1, "Clean Text: HTML Entities & Space Normalization", _clean_text("Acme&nbsp;Corp  ") == "Acme Corp")

        n6, s6 = _clean_company_name_and_status("Tata Motors Ltd")
        tracker.record(g1, "Clean Name: Plain Name Unchanged", n6 == "Tata Motors Ltd" and s6 == "")
        tracker.group_times[g1] = time.time() - t_start

        # ---------------------------------------------------------
        # SUITE 2: Date Parsing & Calendar Boundaries
        # ---------------------------------------------------------
        g2 = "2. Date Parsing & Calendar Boundaries"
        t_start = time.time()

        tracker.record(g2, "Range: Hyphenated ('15-19 Oct')", _parse_dates("15-19 Oct") == ("15 Oct", "19 Oct"))
        tracker.record(g2, "Range: Space Padded ('21 - 23 Oct')", _parse_dates("21 - 23 Oct") == ("21 Oct", "23 Oct"))
        tracker.record(g2, "Range: Cross-Month ('28 Aug - 1 Sept')", _parse_dates("28 Aug - 1 Sept") == ("28 Aug", "1 Sept"))
        tracker.record(g2, "Range: Word 'to' ('10 to 15 Sept')", _parse_dates("10 to 15 Sept") == ("10 Sept", "15 Sept"))
        tracker.record(g2, "Range: Month First ('Oct 15 - 19')", _parse_dates("Oct 15 - 19") == ("15 Oct", "19 Oct"))
        tracker.record(g2, "Range: Month First Dual ('Oct 15 - Oct 19')", _parse_dates("Oct 15 - Oct 19") == ("15 Oct", "19 Oct"))
        tracker.record(g2, "Range: With Year ('17 Dec – 21 Dec 2026')", _parse_dates("17 Dec – 21 Dec 2026") == ("17 Dec", "21 Dec"))
        tracker.record(g2, "Single Day: Day First ('16 Oct')", _parse_dates("16 Oct") == ("16 Oct", "16 Oct"))
        tracker.record(g2, "Single Day: Month First ('Oct 16')", _parse_dates("Oct 16") == ("16 Oct", "16 Oct"))
        tracker.record(g2, "Placeholder: 'TBA'", _parse_dates("TBA") == ("TBA", "TBA"))
        tracker.record(g2, "Placeholder: Dash ('-')", _parse_dates("-") == ("TBA", "TBA"))

        # parse_date_str_to_date
        dt1 = parse_date_str_to_date("19 Oct")
        dt2 = parse_date_str_to_date("Oct 19")
        tracker.record(g2, "parse_date_str: Day vs Month First Equivalence", dt1 is not None and dt2 is not None and dt1.day == 19 and dt1.month == 10 and dt2.day == 19)

        dt3 = parse_date_str_to_date("15 Sept")
        dt4 = parse_date_str_to_date("15 Sep")
        tracker.record(g2, "parse_date_str: 4-letter ('Sept') vs 3-letter ('Sep')", dt3 is not None and dt4 is not None and dt3.month == 9 and dt4.month == 9)

        tracker.record(g2, "parse_date_str: Invalid Format ('InvalidDate')", parse_date_str_to_date("InvalidDate") is None)
        tracker.record(g2, "parse_date_str: Empty / TBA Inputs", parse_date_str_to_date("TBA") is None and parse_date_str_to_date("") is None)
        tracker.group_times[g2] = time.time() - t_start

        # ---------------------------------------------------------
        # SUITE 3: Dynamic Lifecycle & Status Evaluation
        # ---------------------------------------------------------
        g3 = "3. Dynamic Lifecycle & Status Evaluation"
        t_start = time.time()

        now = datetime.now()
        today_str = now.strftime("%d %b")
        yesterday_str = (now - timedelta(days=2)).strftime("%d %b")
        tomorrow_str = (now + timedelta(days=1)).strftime("%d %b")
        future_str = (now + timedelta(days=5)).strftime("%d %b")

        # 1. Past IPO -> Closed
        past_ipo = {"name": "Past Corp", "start_date": "10 Aug", "last_filing_date": yesterday_str, "status": "Open", "price_band": "₹100"}
        _recompute_ipo_status_and_closing(past_ipo)
        tracker.record(g3, "Past IPO Auto-Closed", past_ipo["status"] == "Closed" and not past_ipo["closing_today"])

        # 2. Closing Today
        closing_ipo = {"name": "Closing Corp", "start_date": yesterday_str, "last_filing_date": today_str, "status": "Upcoming"}
        _recompute_ipo_status_and_closing(closing_ipo)
        tracker.record(g3, "Closing Today Detection", closing_ipo["closing_today"] is True and closing_ipo["status"] == "Open")

        # 3. Currently Open
        open_ipo = {"name": "Open Corp", "start_date": yesterday_str, "last_filing_date": tomorrow_str, "status": "Upcoming"}
        _recompute_ipo_status_and_closing(open_ipo)
        tracker.record(g3, "Currently Open Detection", open_ipo["status"] == "Open" and not open_ipo["closing_today"])

        # 4. Future Upcoming
        up_ipo = {"name": "Upcoming Corp", "start_date": tomorrow_str, "last_filing_date": future_str, "status": "Upcoming"}
        _recompute_ipo_status_and_closing(up_ipo)
        tracker.record(g3, "Future Upcoming Detection", up_ipo["status"] == "Upcoming" and not up_ipo["closing_today"])

        # 5. Single-day IPO (opens & closes today)
        single_day_ipo = {"name": "SingleDay Corp", "start_date": today_str, "last_filing_date": today_str, "status": "Upcoming"}
        _recompute_ipo_status_and_closing(single_day_ipo)
        tracker.record(g3, "Single-day IPO Opens & Closes Today", single_day_ipo["closing_today"] is True and single_day_ipo["status"] == "Open")

        # 6. Missing start date with future closing
        tba_start_ipo = {"name": "TBA Start Corp", "start_date": "TBA", "last_filing_date": tomorrow_str, "status": "Open"}
        _recompute_ipo_status_and_closing(tba_start_ipo)
        tracker.record(g3, "TBA Start Date with Future Closing", tba_start_ipo["status"] == "Open" and not tba_start_ipo["closing_today"])

        # 7. Both dates TBA
        all_tba_ipo = {"name": "All TBA Corp", "start_date": "TBA", "last_filing_date": "TBA", "status": "Upcoming"}
        _recompute_ipo_status_and_closing(all_tba_ipo)
        tracker.record(g3, "Both Dates TBA Retains Original Status", all_tba_ipo["status"] == "Upcoming" and not all_tba_ipo["closing_today"])

        # 8. Preservation of other metadata fields
        meta_ipo = {"name": "Meta Corp", "price_band": "₹500", "gmp_percent": 45.0, "start_date": yesterday_str, "last_filing_date": today_str}
        _recompute_ipo_status_and_closing(meta_ipo)
        tracker.record(g3, "Non-lifecycle Fields Preserved Intact", meta_ipo.get("price_band") == "₹500" and meta_ipo.get("gmp_percent") == 45.0)
        tracker.group_times[g3] = time.time() - t_start

        # ---------------------------------------------------------
        # SUITE 4: Alert Formatting & Telegram HTML Compliance
        # ---------------------------------------------------------
        g4 = "4. Alert Formatting & Telegram HTML Compliance"
        t_start = time.time()

        # format_ipo_dates
        tracker.record(g4, "Format Range ('15 Oct – 19 Oct')", format_ipo_dates({"start_date": "15 Oct", "last_filing_date": "19 Oct"}) == "15 Oct – 19 Oct")
        tracker.record(g4, "Format Single Day ('21 Oct')", format_ipo_dates({"start_date": "21 Oct", "last_filing_date": "21 Oct"}) == "21 Oct")
        tracker.record(g4, "Format Missing Start ('Closes 23 Oct')", format_ipo_dates({"start_date": "TBA", "last_filing_date": "23 Oct"}) == "Closes 23 Oct")
        tracker.record(g4, "Format Missing End ('Opens 15 Oct')", format_ipo_dates({"start_date": "15 Oct", "last_filing_date": "TBA"}) == "Opens 15 Oct")
        tracker.record(g4, "Format All TBA ('TBA')", format_ipo_dates({"start_date": "TBA", "last_filing_date": "TBA"}) == "TBA")

        # Morning Alert HTML and Content
        mock_active = [
            {"name": "Tonbo Imaging", "price_band": "₹700", "gmp_rs": 516.0, "gmp_percent": 73.7, "start_date": "15 Oct", "last_filing_date": "19 Oct", "status": "OPEN", "closing_today": False},
            {"name": "Sahajanand Medical", "price_band": "₹344", "gmp_rs": 35.0, "gmp_percent": 10.2, "start_date": "15 Oct", "last_filing_date": "19 Oct", "status": "OPEN", "closing_today": False},
            {"name": "Subdued Closing", "price_band": "₹150", "gmp_rs": 5.0, "gmp_percent": 3.3, "start_date": "15 Oct", "last_filing_date": "19 Oct", "status": "OPEN", "closing_today": True}
        ]
        mock_upcoming = [
            {"name": "Jio Platforms", "price_band": "₹1,119", "gmp_rs": 225.0, "gmp_percent": 20.1, "start_date": "21 Oct", "last_filing_date": "23 Oct", "status": "UPCOMING", "closing_today": False}
        ]
        morning_text = format_morning_alert(mock_active, mock_upcoming)
        tracker.record(g4, "Morning Alert: HTML Tag Balance", validate_html_tags(morning_text))
        tracker.record(g4, "Morning Alert: Modern Header ('IPO Date:') Present", "IPO Date:" in morning_text)
        tracker.record(g4, "Morning Alert: Legacy Header ('Last Filing:') Absent", "Last Filing:" not in morning_text)
        tracker.record(g4, "Morning Alert: Strong Conviction Section (>15%)", "STRONG CONVICTION (GMP &gt; 15%)" in morning_text and "Tonbo Imaging" in morning_text)
        tracker.record(g4, "Morning Alert: Moderate Section (10%-15%)", "MODERATE GMP (10% – 15%)" in morning_text and "Sahajanand Medical" in morning_text)
        tracker.record(g4, "Morning Alert: Subdued Closing Today Section", "ALSO CLOSING TODAY (Subdued GMP &lt; 10%)" in morning_text and "Subdued Closing" in morning_text)

        # Empty Active Morning Alert
        empty_morning_text = format_morning_alert([], mock_upcoming)
        tracker.record(g4, "Morning Alert: Empty Active Notice", "No Mainboard IPOs are currently active" in empty_morning_text)
        tracker.record(g4, "Morning Alert: Character Limit Safe (< 4096 chars)", len(morning_text) < 4096 and len(empty_morning_text) < 4096)

        # Reminder Alert HTML and Content
        closing_only = [{"name": "Urgent Corp", "price_band": "₹200", "gmp_rs": 40.0, "gmp_percent": 20.0, "start_date": "15 Oct", "last_filing_date": "19 Oct", "status": "Open", "closing_today": True}]
        reminder_text, is_closing = format_reminder_alert(closing_only)
        tracker.record(g4, "Reminder Alert: Tag Balance", validate_html_tags(reminder_text))
        tracker.record(g4, "Reminder Alert: Urgent Closing Returns True", is_closing is True)
        tracker.record(g4, "Reminder Alert: Cut-off Notice Included", "5:00 PM IST" in reminder_text)

        open_only = [{"name": "Open Corp", "price_band": "₹200", "gmp_rs": 40.0, "gmp_percent": 20.0, "start_date": "15 Oct", "last_filing_date": "25 Oct", "status": "open", "closing_today": False}]
        open_rem_text, is_closing_open = format_reminder_alert(open_only)
        tracker.record(g4, "Reminder Alert: Open Only Returns False", is_closing_open is False and "Active Mainboard IPOs OPEN" in open_rem_text)

        empty_rem_text, is_empty = format_reminder_alert([])
        tracker.record(g4, "Reminder Alert: Empty Returns Empty & False", empty_rem_text == "" and is_empty is False)

        # Negative GMP formatting, Sub enrichment & no misleading fire icon on low-GMP closing
        neg_rs, neg_pct = _format_gmp_pair(-5.0, -3.2)
        tracker.record(g4, "Negative GMP Formatting ('-₹5', '-3.2%')", neg_rs == "-₹5" and neg_pct == "-3.2%")

        low_closing_rem, _ = format_reminder_alert([
            {"name": "Zero GMP Corp", "price_band": "₹114", "gmp_rs": 0.0, "gmp_percent": 0.0, "start_date": "1 Dec", "last_filing_date": "5 Dec", "status": "Open", "closing_today": True, "subscription": "2.35x"}
        ])
        tracker.record(g4, "Reminder Alert: No Fire Icon on 0% GMP & Shows Sub", "🔥" not in low_closing_rem and "2.35x" in low_closing_rem and "unofficial grey-market" in low_closing_rem)

        # Admin-Only Low-GMP Watchlist: Classification, Formatting & Strict Admin-Only Dispatch
        sample_mix = [
            {"name": "HighGMP Corp", "price_band": "₹500", "gmp_rs": 150.0, "gmp_percent": 30.0, "start_date": yesterday_str, "last_filing_date": tomorrow_str, "status": "Open", "closing_today": False},
            {"name": "LowActive Corp", "price_band": "₹774 - ₹819", "price_upper": 819.0, "gmp_rs": 30.0, "gmp_percent": 3.66, "start_date": yesterday_str, "last_filing_date": tomorrow_str, "status": "Open", "closing_today": False, "subscription": "3.73x", "lot_size": "18 Shares (₹14,742)", "ipo_size": "₹306.72 Cr", "sub_qib": "12.43x", "sub_hni": "11.86x", "sub_retail": "4.91x"},
            {"name": "LowUpcoming Corp", "price_band": "₹0", "gmp_rs": 0.0, "gmp_percent": 0.0, "start_date": tomorrow_str, "last_filing_date": future_str, "status": "Upcoming", "closing_today": False},
            {"name": "LowClosed Corp", "price_band": "₹100", "gmp_rs": 2.0, "gmp_percent": 2.0, "start_date": "10 Aug", "last_filing_date": yesterday_str, "status": "Closed", "closing_today": False},
        ]
        l_active, l_upcoming = get_low_gmp_ipos(threshold=10.0, all_ipos=sample_mix)
        low_filter_ok = (
            len(l_active) == 1 and l_active[0]["name"] == "LowActive Corp"
            and len(l_upcoming) == 1 and l_upcoming[0]["name"] == "LowUpcoming Corp"
        )
        tracker.record(g4, "Admin Low-GMP Filter Excludes High-GMP & Closed", low_filter_ok)

        low_msg = format_admin_low_gmp_alert(l_active, l_upcoming, threshold=10.0)
        low_fmt_ok = (
            validate_html_tags(low_msg)
            and "[ADMIN ONLY]" in low_msg
            and "LowActive Corp IPO" in low_msg
            and "LowUpcoming Corp IPO" in low_msg
            and "<b>Lot Size:</b> 18" in low_msg and "<b>Min. Amt:</b> ₹14,742" in low_msg
            and "<b>Issue Size:</b> ₹306.72 Cr" in low_msg
            and "Est: ₹849" in low_msg
            and "<b>Subs:</b> 3.73x" in low_msg
            and "QIB: 12.43x • HNI: 11.86x • Retail: 4.91x" in low_msg
            and "<b>Offer Price:</b> TBA" in low_msg
            and format_admin_low_gmp_alert([], []) == ""
        )
        tracker.record(g4, "Admin Low-GMP IPO Ji Card HTML Balance & Content", low_fmt_ok)

        # Countdown pills & lot splitting (matching IPO Ji app screenshot)
        tomorrow_day = (now + timedelta(days=1)).strftime("%d %b")
        cd_ok = (
            "CLOSES TODAY" in _format_date_countdown({"start_date": yesterday_str, "last_filing_date": today_str, "closing_today": True, "status": "Open"})
            and "Closes tomorrow" in _format_date_countdown({"start_date": yesterday_str, "last_filing_date": tomorrow_day, "closing_today": False, "status": "Open"})
            and "Opens tomorrow" in _format_date_countdown({"start_date": tomorrow_day, "last_filing_date": future_str, "closing_today": False, "status": "Upcoming"})
            and _split_lot_and_amount("35 Shares (₹14,875)") == ("35", "₹14,875")
        )
        tracker.record(g4, "IPO Ji Card Countdowns (Closes/Opens tomorrow) & Lot Splitting", cd_ok)

        with patch("notifiers.telegram_notifier.TelegramNotifier.send_direct_photo", return_value=True) as mock_photo, \
             patch("notifiers.telegram_notifier.TelegramNotifier.send_direct", return_value=True) as mock_direct, \
             patch("tracker.dispatch_alert") as mock_broadcast:
            d_res = send_admin_low_gmp_digest(dry_run=False, all_ipos=sample_mix, include_upcoming=True)
            only_admin_sent = (
                d_res.get("sent") is True
                and mock_broadcast.call_count == 0
                and mock_photo.call_count >= 1
                and str(mock_photo.call_args[0][0]) == str(Config.ADMIN_CHAT_ID)
            )
            tracker.record(g4, "Admin Low-GMP Sent Strictly to Admin Only (Zero Broadcast)", only_admin_sent)

        # PNG Card Renderer: Dimensions, Pagination & Empty Input Guard
        from PIL import Image
        from ui_renderer import render_ipo_cards_images
        with tempfile.TemporaryDirectory() as tmp_card_dir:
            paginated_sample = [dict(sample_mix[1], name=f"CardTest {i}") for i in range(5)]
            png_paths = render_ipo_cards_images(
                paginated_sample,
                title="Mainboard Test",
                output_dir=Path(tmp_card_dir),
                filename_prefix="unit_card",
                cards_per_page=4,
            )
            dims_ok = False
            if len(png_paths) == 2 and all(p.exists() for p in png_paths):
                with Image.open(png_paths[0]) as im1, Image.open(png_paths[1]) as im2:
                    dims_ok = (im1.width == 1080 and im1.height > im2.height and im2.width == 1080)
            empty_pngs = render_ipo_cards_images([], output_dir=Path(tmp_card_dir))
            tracker.record(g4, "PNG Card Renderer: High-DPI 1080px, Pagination & Empty Guard", dims_ok and empty_pngs == [])

        # Dual Reminder Schedule (12:30 PM Midday + 3:30 PM Final) & independent dispatch key checks
        sched_dual_ok = (
            getattr(Config, "REMINDER_SCHEDULE_TIME", "") == "12:30"
            and getattr(Config, "AFTERNOON_SCHEDULE_TIME", "") == "15:30"
        )
        tracker.record(g4, "Schedule Config: Dual Reminders ('12:30' & '15:30')", sched_dual_ok)
        wf_yml = Path(__file__).parent / ".github" / "workflows" / "ipo_alerts.yml"
        wf_text = wf_yml.read_text(encoding="utf-8") if wf_yml.exists() else ""
        wf_guard_ok = (
            "'25 2 * * *'" in wf_text
            and "'55 6 * * *'" in wf_text
            and "'55 9 * * *'" in wf_text
            and "'25 16 * * *'" in wf_text
            and "--run-reminder --skip-if-already-dispatched" in wf_text
            and "--run-afternoon-reminder --skip-if-already-dispatched" in wf_text
        )
        tracker.record(g4, "GitHub Workflow Configures All 4 Crons & Dual Reminder Routing", wf_guard_ok)
        with patch("tracker.get_all_mainboard_ipos", return_value=[{"name": "Closing Afternoon Corp", "price_band": "₹500", "price_upper": 500.0, "gmp_rs": 120.0, "gmp_percent": 24.0, "start_date": yesterday_str, "last_filing_date": today_str, "closing_today": True, "status": "Open", "sub_qib": "1.2x", "sub_hni": "15.0x", "sub_retail": "8.4x"}]), \
             patch("subscriber_manager.process_incoming_telegram_updates"), \
             patch("allotment_tracker.check_and_notify_new_allotments"), \
             patch("tracker.has_dispatched_today", side_effect=lambda k: k == "reminder"), \
             patch("builtins.print"):
            aft_res = run_reminder_check(dry_run=True, skip_if_already_dispatched=True, window="afternoon")
            tracker.record(g4, "3:30 PM Reminder Runs Independently Even After 12:30 PM Dispatch", aft_res.get("status") == "dry_run" and aft_res.get("count") == 1 and "IPO REMINDER ALERT" in aft_res.get("message", ""))

        with patch("tracker.has_dispatched_today", side_effect=lambda k: k == "afternoon_reminder"), \
             patch("subscriber_manager.process_incoming_telegram_updates"), \
             patch("allotment_tracker.check_and_notify_new_allotments"), \
             patch("builtins.print"):
            dup_res = run_reminder_check(dry_run=True, skip_if_already_dispatched=True, window="afternoon")
            tracker.record(g4, "3:30 PM Reminder Skips Duplicate Using 'afternoon_reminder' Key", dup_res.get("status") == "skipped_duplicate")

        # Broker links
        broker_urls_valid = all(url.startswith("https://") for url in BROKER_APP_LINKS.values())
        tracker.record(g4, "Broker Referral Links Valid HTTPS URLs", broker_urls_valid)
        tracker.group_times[g4] = time.time() - t_start

        # ---------------------------------------------------------
        # SUITE 5: PAN Security & AES-256 Cryptography
        # ---------------------------------------------------------
        g5 = "5. PAN Security & AES-256 Cryptography"
        t_start = time.time()

        # Extraction
        sample_text = "Here are PANs: ABCDE1234F, abcde1234f, BCDEF2345G and bad ones 12345ABCDE, XYZ123."
        extracted = extract_pans(sample_text)
        tracker.record(g5, "PAN Extraction: Regex & Deduplication", extracted == ["ABCDE1234F", "BCDEF2345G"])

        prose_sample = "Check PAN (ABCDE1234F) and [BCDEF2345G] please."
        tracker.record(g5, "PAN Extraction: Embedded within Prose & Brackets", extract_pans(prose_sample) == ["ABCDE1234F", "BCDEF2345G"])

        invalid_sample = "12345ABCDE, ABCDE12345, ABC1234F, ABCDEF1234G"
        tracker.record(g5, "PAN Extraction: Rejection of Invalid Structures", extract_pans(invalid_sample) == [])

        # Masking
        tracker.record(g5, "PAN Masking: Standard ('ABCDE****F')", mask_pan("ABCDE1234F") == "ABCDE****F")
        tracker.record(g5, "PAN Masking: Short/Invalid Inputs Safe", mask_pan("ABC") == "ABC" and mask_pan("") == "")

        # AES-256 Fernet Cryptography
        original_pan = "AAAPA1234M"
        encrypted = encrypt_pan(original_pan)
        decrypted = decrypt_pan(encrypted)
        tracker.record(g5, "AES-256: Ciphertext Prefix ('enc:')", encrypted.startswith("enc:"))
        tracker.record(g5, "AES-256: Roundtrip Encryption/Decryption", decrypted == original_pan)
        tracker.record(g5, "AES-256: Encryption Idempotency", encrypt_pan(encrypted) == encrypted)
        tracker.record(g5, "AES-256: Legacy Plaintext Pass-Through", decrypt_pan("XYZPA9999Z") == "XYZPA9999Z")
        tracker.record(g5, "AES-256: Corrupted Ciphertext Graceful Handling", decrypt_pan("enc:corrupted_token_123") == "enc:corrupted_token_123")
        tracker.record(g5, "AES-256: Empty / None Inputs", encrypt_pan("") == "" and decrypt_pan("") == "")
        tracker.group_times[g5] = time.time() - t_start

        # ---------------------------------------------------------
        # SUITE 6: Allotment Pipeline & Registrar Mapping
        # ---------------------------------------------------------
        g6 = "6. Allotment Pipeline & Registrar Mapping"
        t_start = time.time()

        n1 = normalize_key("Manipal Payment And Identity Solutions Limited - IPO")
        n2 = normalize_key("Manipal Payment and Identity Solutions Ltd")
        tracker.record(g6, "Registrar Company Name Normalization", n1 == n2)
        tracker.record(g6, "Normalization Suffix Stripping ('Limited/Ltd/IPO/SME')", normalize_key("Acme Tech SME Limited IPO") == "acmetech")

        # Allotment Report Formatter (Captcha Required)
        captcha_report = format_allotment_report({
            "captcha_required": True,
            "company_name": "Test Captcha IPO",
            "registrar": "Link Intime",
            "portal_url": "https://linkintime.co.in"
        })
        tracker.record(g6, "Captcha Allotment Report HTML & Links", validate_html_tags(captcha_report) and "Link Intime" in captcha_report and "bseindia.com" in captcha_report)

        # Allotment Report Formatter (Direct API Success - Multi-PAN)
        direct_report = format_allotment_report({
            "success": True,
            "company_name": "Steamhouse India",
            "registrar": "KFin Technologies",
            "results": [
                {"masked_pan": "ABCDE****F", "status": "ALLOTTED", "allotted_shares": 185, "applied_shares": 185, "application_no": "APP123", "category": "RETAIL"},
                {"masked_pan": "BCDEF****G", "status": "NOT_ALLOTTED", "allotted_shares": 0, "applied_shares": 185, "application_no": "APP124"},
                {"masked_pan": "CDEFG****H", "status": "NOT_FOUND", "allotted_shares": 0, "applied_shares": 0}
            ]
        })
        tracker.record(g6, "Direct API Allotment Report HTML Balance", validate_html_tags(direct_report))
        tracker.record(g6, "Direct API Allotted Status Formatting", "ALLOTTED: 185 Shares!" in direct_report)
        tracker.record(g6, "Direct API Not Allotted Formatting", "Status: Not Allotted" in direct_report)
        tracker.record(g6, "Direct API Summary Counts Line", "1 Allotted" in direct_report and "1 Not Allotted" in direct_report and "1 Not Found" in direct_report)

        # KFintech Query Simulation
        mock_kfin_resp = MagicMock()
        mock_kfin_resp.status_code = 200
        mock_kfin_resp.json.return_value = [{"All_Shares": "150", "App_Shares": "150", "Name": "Investor", "Appln_No": "1001", "category": "RETAIL"}]
        with patch("requests.get", return_value=mock_kfin_resp):
            res = check_kfintech_pan("123", "ABCDE1234F")
            tracker.record(g6, "KFintech API Query: Success (Allotted)", res.get("status") == "ALLOTTED" and res.get("allotted_shares") == 150)

        mock_kfin_404 = MagicMock()
        mock_kfin_404.status_code = 404
        with patch("requests.get", return_value=mock_kfin_404):
            res_404 = check_kfintech_pan("123", "ABCDE1234F")
            tracker.record(g6, "KFintech API Query: 404 Not Found", res_404.get("status") == "NOT_FOUND")

        with patch("requests.get", side_effect=requests.exceptions.Timeout("Timed out")):
            res_timeout = check_kfintech_pan("123", "ABCDE1234F")
            tracker.record(g6, "KFintech API Query: Timeout Recovery", res_timeout.get("status") == "TIMEOUT")

        # Bigshare, Maashitla & Skyline Direct CAPTCHA-Free PAN Checks
        from pan_checker import check_bigshare_pan, check_maashitla_pan, check_skyline_pan, batch_check_pans
        mock_bs_allot = MagicMock()
        mock_bs_allot.status_code = 200
        mock_bs_allot.json.return_value = {"d": {"Status": "OK", "Name": "CHIRAG", "APPLICATION_NO": "BS999", "APPLIED": "18", "ALLOTED": "18", "MatchCount": 1, "Records": []}}
        mock_bs_nf = MagicMock()
        mock_bs_nf.status_code = 200
        mock_bs_nf.json.return_value = {"d": {"Status": "NOTFOUND", "Message": "No data found", "MatchCount": 0, "Records": []}}
        with patch("requests.post", side_effect=[mock_bs_allot, mock_bs_nf]):
            bs_ok = check_bigshare_pan("9058", "ABCDE1234F")
            bs_nf = check_bigshare_pan("9058", "ABCDE1234F")
            tracker.record(g6, "Bigshare Direct API (No Captcha): Allotted & Not Found", bs_ok.get("status") == "ALLOTTED" and bs_ok.get("allotted_shares") == 18 and bs_nf.get("status") == "NOT_FOUND")

        mock_maa_allot = MagicMock()
        mock_maa_allot.status_code = 200
        mock_maa_allot.json.return_value = {"name": "INVESTOR B", "shares_applied": 100, "shares_allotted": 0, "application_no": "M123"}
        mock_maa_empty = MagicMock()
        mock_maa_empty.status_code = 200
        mock_maa_empty.json.return_value = {}
        with patch("requests.get", side_effect=[mock_maa_allot, mock_maa_empty]):
            maa_na = check_maashitla_pan("test-ipo", "ABCDE1234F")
            maa_nf = check_maashitla_pan("test-ipo", "ABCDE1234F")
            tracker.record(g6, "Maashitla Direct API (No Captcha): Not Allotted & Not Found", maa_na.get("status") == "NOT_ALLOTTED" and maa_nf.get("status") == "NOT_FOUND")

        mock_sky_step1 = MagicMock()
        mock_sky_step1.status_code = 200
        mock_sky_step1.text = '<form><input type="hidden" id="csrf_token" value="tok123"></form>'
        mock_sky_step2 = MagicMock()
        mock_sky_step2.status_code = 200
        mock_sky_step2.text = "<table><tr><th>Applicant Name</th><td>MITA P</td></tr><tr><th>Shares Applied</th><td>50</td></tr><tr><th>Shares Allotted</th><td>50</td></tr></table>"
        mock_sky_nf = MagicMock()
        mock_sky_nf.status_code = 200
        mock_sky_nf.text = '<p class="error_message">No record found.</p>'
        with patch("requests.Session.post", side_effect=[mock_sky_step1, mock_sky_step2, mock_sky_step1, mock_sky_nf]):
            sky_ok = check_skyline_pan("3418", "ABCDE1234F")
            sky_nf = check_skyline_pan("3418", "ABCDE1234F")
            tracker.record(g6, "Skyline Direct Form (No Captcha): Allotted & Not Found", sky_ok.get("status") == "ALLOTTED" and sky_ok.get("allotted_shares") == 50 and sky_nf.get("status") == "NOT_FOUND")

        with patch("pan_checker.check_bigshare_pan", return_value={"pan": "ABCDE1234F", "masked_pan": "ABCDE****F", "status": "ALLOTTED", "allotted_shares": 18, "applied_shares": 18, "application_no": "BS1", "registrar": "Bigshare Services"}):
            batch_bs = batch_check_pans({"name": "APPL Containers", "registrar": "Bigshare Services", "company_id": "9058"}, ["ABCDE1234F"])
            batch_li = batch_check_pans({"name": "Carlsberg India", "registrar": "Link Intime", "company_id": "11989", "portal_url": "https://in.mpms.mufg.com"}, ["ABCDE1234F"])
            tracker.record(g6, "Batch Lookup Direct-Checks Bigshare & Protects Link Intime Captcha", batch_bs.get("success") is True and batch_bs.get("captcha_required") is False and batch_li.get("captcha_required") is True)
        tracker.group_times[g6] = time.time() - t_start

        # ---------------------------------------------------------
        # SUITE 7: Dispatch State Idempotency & Concurrency
        # ---------------------------------------------------------
        g7 = "7. Dispatch State Idempotency & Concurrency"
        t_start = time.time()

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_dispatch = Path(tmp_dir) / "dispatch_state.json"
            with patch("tracker.DISPATCH_STATE_FILE", tmp_dispatch), \
                 patch("tracker.LEGACY_DISPATCH_FILE", Path(tmp_dir) / "last_dispatch.json"):

                # Fresh state
                tracker.record(g7, "Fresh State: Not Dispatched", has_dispatched_today("morning") is False)

                # Record morning dispatch
                _record_dispatch("morning")
                tracker.record(g7, "Recorded Key: Dispatched Today", has_dispatched_today("morning") is True)
                tracker.record(g7, "Unrecorded Key: Isolation Preserved", has_dispatched_today("reminder") is False)

                # Date rollover test (yesterday's date)
                yesterday_iso = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
                with open(tmp_dispatch, "w", encoding="utf-8") as f:
                    json.dump({"morning": yesterday_iso}, f)
                tracker.record(g7, "Date Rollover: Yesterday's Dispatch Returns False", has_dispatched_today("morning") is False)

                # Corrupted JSON recovery
                with open(tmp_dispatch, "w", encoding="utf-8") as f:
                    f.write("corrupted { invalid json")
                tracker.record(g7, "Corrupted JSON Recovery", has_dispatched_today("morning") is False)
        tracker.group_times[g7] = time.time() - t_start

        # ---------------------------------------------------------
        # SUITE 8: Scraper Failovers, Resilient Cache & Low-GMP Gating
        # ---------------------------------------------------------
        g8 = "8. Scraper Failovers, Resilient Cache & Gating"
        t_start = time.time()

        # 1. IPOWatch HTML parsing (legacy 7-col) & 9-col Drift Regression ('LAST UPDATED' + 'TYPE' SME filter)
        mock_ipowatch_html = """
        <table>
          <tr><th>IPO Name</th><th>GMP</th><th>Trend</th><th>Price</th><th>Est Listing</th><th>IPO Date</th><th>Status</th></tr>
          <tr><td>Acme Technologies Open</td><td>₹120</td><td>Up</td><td>₹500</td><td>₹620 (24.0%)</td><td>15-19 Oct</td><td>Open</td></tr>
        </table>
        """
        mock_resp_ipowatch = MagicMock()
        mock_resp_ipowatch.status_code = 200
        mock_resp_ipowatch.text = mock_ipowatch_html
        with patch("requests.get", return_value=mock_resp_ipowatch):
            ipowatch_res = fetch_mainboard_ipos_ipowatch()
            tracker.record(g8, "IPOWatch HTML Parsing & GMP Extraction", len(ipowatch_res) == 1 and ipowatch_res[0]["name"] == "Acme Technologies" and ipowatch_res[0]["gmp_percent"] == 24.0)

        mock_ipowatch_9col = """
        <table>
          <tr><th>IPO NAME</th><th>IPO GMP</th><th>TREND</th><th>PRICE BAND</th><th>% CHANGE</th><th>DATE</th><th>TYPE</th><th>STATUS</th><th>LAST UPDATED</th></tr>
          <tr><td>A J Packaging</td><td>+₹8</td><td>↑</td><td>₹175 - ₹180</td><td>+4.44%</td><td>1 Dec - 3 Dec</td><td>NSE Emerge</td><td>Closed</td><td>5 Dec 2026</td></tr>
          <tr><td>Vishwas Refoils & Consumer</td><td>+₹3</td><td>↑</td><td>₹85 - ₹90</td><td>+3.33%</td><td>3 Dec - 7 Dec</td><td>BSE SME</td><td>Open</td><td>5 Dec 2026</td></tr>
          <tr><td>Encube Ethicals</td><td>+₹225</td><td>↑</td><td>₹625 - ₹657</td><td>+34.25%</td><td>3 Dec - 7 Dec</td><td>Mainboard</td><td>Open</td><td>5 Dec 2026</td></tr>
        </table>
        """
        mock_resp_iw9 = MagicMock()
        mock_resp_iw9.status_code = 200
        mock_resp_iw9.text = mock_ipowatch_9col
        with patch("requests.get", return_value=mock_resp_iw9):
            iw9_res = fetch_mainboard_ipos_ipowatch()
            iw9_ok = (
                len(iw9_res) == 1
                and iw9_res[0]["name"] == "Encube Ethicals"
                and iw9_res[0]["start_date"] == "3 Dec"
                and iw9_res[0]["last_filing_date"] == "7 Dec"
                and iw9_res[0]["gmp_percent"] == 34.25
            )
            tracker.record(g8, "IPOWatch 9-Col Drift ('LAST UPDATED' Preserves Dates & Excludes SME)", iw9_ok)

        # IPOWatch 6-Col Schema Drift (GMP removed): Price Band must NOT leak into GMP, InvIT excluded
        mock_ipowatch_6col = """
        <table>
          <tr><th>IPO NAME</th><th>PRICE BAND</th><th>DATE</th><th>TYPE</th><th>STATUS</th><th>LAST UPDATED</th></tr>
          <tr><td>Hotel Polo Towers</td><td>₹268</td><td>17 Dec - 21 Dec</td><td>Mainboard</td><td>Open</td><td>17 Dec 2026</td></tr>
          <tr><td>NDR InvIT Trust</td><td>₹145</td><td>18 Dec - 22 Dec</td><td>Mainboard</td><td>Open</td><td>17 Dec 2026</td></tr>
        </table>
        """
        mock_resp_iw6 = MagicMock()
        mock_resp_iw6.status_code = 200
        mock_resp_iw6.text = mock_ipowatch_6col
        with patch("requests.get", return_value=mock_resp_iw6):
            iw6_res = fetch_mainboard_ipos_ipowatch()
            iw6_ok = (
                len(iw6_res) == 1
                and iw6_res[0]["name"] == "Hotel Polo Towers"
                and iw6_res[0]["price_upper"] == 268.0
                and iw6_res[0]["gmp_rs"] == 0.0
                and iw6_res[0]["gmp_percent"] == 0.0
            )
            tracker.record(g8, "IPOWatch 6-Col GMP-Removed Drift (No Fake 100% GMP, Excludes InvIT)", iw6_ok)

        # IPOWatch Post-SEBI 'List Date' Archive Table Guard (must not fake Closing Today for Listed SMEs)
        mock_ipowatch_listdate = """
        <table>
          <tr><th>Company</th><th>List Date</th><th>Issue Price</th><th>List Price</th><th>List Gain</th><th>Returns</th></tr>
          <tr><td>Harit Industries</td><td>24 Dec 2026</td><td>₹114</td><td>₹114</td><td>₹0</td><td>0.00%</td></tr>
        </table>
        """
        mock_resp_iw_ld = MagicMock()
        mock_resp_iw_ld.status_code = 200
        mock_resp_iw_ld.text = mock_ipowatch_listdate
        with patch("requests.get", return_value=mock_resp_iw_ld):
            iw_ld_res = fetch_mainboard_ipos_ipowatch()
            tracker.record(g8, "IPOWatch Post-IPO 'List Date' Table Excluded Safely", iw_ld_res == [])

        # IPOGuide /mainboard-ipo.php + /gmp.php Live Unofficial GMP & Timestamp Safety
        from scraper import fetch_mainboard_ipos_ipoguide, fetch_mainboard_ipos_ipomaster
        mock_ig_mb = """
        <table>
          <tr><th>Company Name</th><th>Open Date</th><th>Close Date</th><th>Price Band</th><th>Live CMP</th><th>Lot Size</th><th>Subscription</th><th>Rating</th><th>Status</th></tr>
          <tr><td>Supreet Chemicals Limited CLOSING TODAY</td><td>22 Dec 2026</td><td>24 Dec 2026</td><td>₹134 – ₹142</td><td>-</td><td>105</td><td>5.71x</td><td>Pending</td><td>CLOSING TODAY</td></tr>
        </table>
        """
        mock_ig_gmp = """
        <table>
          <tr><th>IPO / Company</th><th>Price Band</th><th>GMP &amp; Est. Gain (%)</th><th>Est. Listing Price</th><th>Lot Size</th><th>Est. Profit/Lot</th></tr>
          <tr><td>Supreet Chemicals Limited CLOSING TODAY</td><td>₹134 – ₹142</td><td>₹15 +10.56% 24 Dec, 09:34</td><td>₹157</td><td>105</td><td>₹1,575</td></tr>
          <tr><td>Maharaja Polyfab Limited (BSE SME) CLOSING TODAY</td><td>₹84</td><td>₹20 +23.81% 24 Dec, 09:37</td><td>₹104</td><td>1,600</td><td>₹32,000</td></tr>
          <tr><td>Negative GMP Mainboard DRAFT</td><td>₹190 – ₹200</td><td>−₹5 (-2.50%) 24 Dec, 09:35</td><td>₹195</td><td>70</td><td>-₹350</td></tr>
        </table>
        """
        def _mock_ipoguide_get(url, *args, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            resp.text = mock_ig_gmp if "gmp.php" in url else mock_ig_mb
            return resp
        with patch("requests.get", side_effect=_mock_ipoguide_get):
            gd_res = fetch_mainboard_ipos_ipoguide()
            gd_names = [x["name"] for x in gd_res]
            supreet_gd = next((x for x in gd_res if "Supreet" in x["name"]), {})
            neg_gd = next((x for x in gd_res if "Negative" in x["name"]), {})
            gd_ok = (
                "Maharaja Polyfab" not in " ".join(gd_names)
                and supreet_gd.get("gmp_rs") == 15.0
                and supreet_gd.get("gmp_percent") == 10.56
                and supreet_gd.get("start_date") == "22 Dec"
                and supreet_gd.get("last_filing_date") == "24 Dec"
                and supreet_gd.get("subscription") == "5.71x"
                and neg_gd.get("gmp_rs") == -5.0
                and neg_gd.get("gmp_percent") == -2.5
            )
            tracker.record(g8, "IPOGuide /gmp.php + /mainboard-ipo.php Live GMP & Anti-SME Guard", gd_ok)

        # IPOMaster /ipo-gmp + /all-ipos?type=mainboard Arrow Dates & Unofficial GMP
        mock_im_gmp = """
        <table>
          <tr><th>IPO</th><th>GMP</th><th>GMP %</th><th>Est. listing</th><th>Gain / lot</th><th>Subs.</th><th>Price</th><th>Size</th><th>Dates</th></tr>
          <tr><td>Conceptia Technologies IPO SME NSE</td><td>₹20</td><td>+24.69%</td><td>₹101</td><td>₹32,000</td><td>—</td><td>₹81</td><td>₹21.07 Cr</td><td>28 Dec – 30 Dec 2026</td></tr>
          <tr><td>Supreet Chemicals IPO Mainboard BSE,NSE</td><td>₹12</td><td>+8.45%</td><td>₹154</td><td>+₹1,260</td><td>7.42x</td><td>₹142</td><td>₹400.00 Cr</td><td>22 Dec → 24 Dec 2026</td></tr>
        </table>
        """
        mock_im_mb = """
        <table>
          <tr><th>Company</th><th>Dates</th><th>Price band</th><th>Issue size</th><th>Subs.</th><th>GMP / Listing</th><th>Status</th></tr>
          <tr><td>Supreet Chemicals IPO Mainboard BSE,NSE · Chemicals</td><td>22 Dec → 24 Dec 2026</td><td>₹134–142</td><td>₹400 Cr</td><td>7.42x</td><td>+8.5% GMP</td><td>Closes today</td></tr>
        </table>
        """
        def _mock_ipomaster_get(url, *args, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            if "ipo-gmp" in url:
                resp.text = mock_im_gmp
            elif "all-ipos" in url:
                resp.text = mock_im_mb
            else:
                resp.text = "<html></html>"
            return resp
        with patch("requests.get", side_effect=_mock_ipomaster_get):
            im_res = fetch_mainboard_ipos_ipomaster()
            im_ok = (
                len(im_res) == 1
                and im_res[0]["name"] == "Supreet Chemicals"
                and im_res[0]["price_band"] == "₹134 - ₹142"
                and im_res[0]["gmp_rs"] == 12.0
                and im_res[0]["gmp_percent"] == 8.45
                and im_res[0]["start_date"] == "22 Dec"
                and im_res[0]["last_filing_date"] == "24 Dec"
            )
            tracker.record(g8, "IPOMaster /ipo-gmp & Mainboard Arrow-Date Parsing + SME Filter", im_ok)

        # Alphave /ipo/gmp 20-min Live GMP, Subscription (Unicode ×) & Mainboard/SME Filtering
        from scraper import fetch_mainboard_ipos_alphave
        mock_alphave_html = """
        <table>
          <tr><th>Company</th><th>Bidding dates</th><th>Price band</th><th>Min invest</th><th>Issue size</th><th>GMP ⓘ</th><th>Subscription</th><th></th></tr>
          <tr><td>Supreet Chemicals Limited Mainboard SUPREET</td><td>22 Dec – 24 Dec Closing today Lists 30 Dec</td><td>₹134–142</td><td>₹14,910 105 sh / lot</td><td>₹423.88 Cr</td><td>₹15 + 10.6 %</td><td>8.422 ×</td><td>View α</td></tr>
          <tr><td>Maharaja Polyfab SME MAHARAJA</td><td>22 Dec – 24 Dec Closing today</td><td>₹84–84</td><td>₹2,68,800 3200 sh · 2 lots</td><td>—</td><td>₹10 + 11.9 %</td><td>1.222 ×</td><td>View α</td></tr>
        </table>
        """
        mock_av_resp = MagicMock()
        mock_av_resp.status_code = 200
        mock_av_resp.text = mock_alphave_html
        with patch("requests.get", return_value=mock_av_resp):
            av_res = fetch_mainboard_ipos_alphave()
            av_ok = (
                len(av_res) == 1
                and av_res[0]["name"] == "Supreet Chemicals"
                and av_res[0]["gmp_rs"] == 15.0
                and av_res[0]["gmp_percent"] == 10.6
                and av_res[0]["subscription"] == "8.42x"
                and av_res[0]["lot_size"] == "105 Shares (₹14,910)"
                and av_res[0]["start_date"] == "22 Dec"
                and av_res[0]["last_filing_date"] == "24 Dec"
            )
            tracker.record(g8, "Alphave /ipo/gmp 20-Min Live GMP, Unicode Sub & SME Guard", av_ok)

        # IPOGuru /mainboard-ipos Header-Driven Parse Without GMP Column + FAQ Ignore
        mock_guru_no_gmp = """
        <table>
          <tr><th>IPO</th><th>Dates</th><th>Price band</th><th>Lot size</th><th>Issue size</th><th>Subscribed</th></tr>
          <tr><td>Sagar Defence Engineering IPO Closes today BSE, NSE</td><td>22 Dec – 24 Dec 2026</td><td>₹93 – 98</td><td>153 shares ₹14,994</td><td>₹3,409.5 Cr</td><td>0.5x</td></tr>
        </table>
        """
        mock_guru_faq = "<table><tr><th>Question</th><th>GMP</th><th>IPO analysis</th></tr><tr><td>Where does it come from?</td><td>Private</td><td>Bids</td></tr></table>"
        def _mock_guru_nogmp_get(url, *args, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            resp.text = mock_guru_no_gmp if "mainboard-ipos" in url else mock_guru_faq
            return resp
        with patch("requests.get", side_effect=_mock_guru_nogmp_get), patch("scraper.Config.IPOGURU_API_KEY", ""):
            gr_ng = fetch_mainboard_ipos_ipoguru()
            gr_ng_ok = (
                len(gr_ng) == 1
                and gr_ng[0]["name"] == "Sagar Defence Engineering"
                and gr_ng[0]["price_band"] == "₹93 - ₹98"
                and gr_ng[0]["subscription"] == "0.5x"
            )
            tracker.record(g8, "IPOGuru /mainboard-ipos Survives Missing GMP Column & Ignores FAQ", gr_ng_ok)

        # 2. InvestorGain Parsing: SME/SMEU/SMEO Exclusion, Repeat Header Skip, Sub & Negative GMP
        mock_ig_html = """
        <table>
          <tr><th>H1</th></tr>
          <tr><th>H2</th></tr>
          <tr>
            <td>Tonbo Imaging India IPOO</td>
            <td>₹520 (74.29%)</td>
            <td>★4</td>
            <td>2.35x</td>
            <td>₹700</td>
            <td>₹852.18 Cr</td>
            <td>21</td>
            <td>15-Oct</td>
            <td>19-Oct</td>
          </tr>
          <tr><th>Name</th><th>GMP</th><th>Rating</th><th>Sub</th><th>Price</th><th>Size</th><th>Lot</th><th>Open</th><th>Close</th></tr>
          <tr>
            <td>Discount Mainboard IPOO</td>
            <td>-₹10 (-5.00%)</td>
            <td>★1</td>
            <td>0.12x</td>
            <td>₹200</td>
            <td>₹500.00 Cr</td>
            <td>75</td>
            <td>15-Oct</td>
            <td>19-Oct</td>
          </tr>
          <tr>
            <td>Shellz India Ltd SME IPO</td>
            <td>₹30 (16.76%)</td>
            <td>★3</td>
            <td>1.5x</td>
            <td>₹179</td>
            <td>₹59.97 Cr</td>
            <td>800</td>
            <td>15-Oct</td>
            <td>19-Oct</td>
          </tr>
          <tr>
            <td>Vishwas Refoils & Consumer BSE SMEO</td>
            <td>₹3 (3.33%)</td>
            <td>★1</td>
            <td>3.6x</td>
            <td>₹90</td>
            <td>₹25.78 Cr</td>
            <td>1600</td>
            <td>3-Dec</td>
            <td>7-Dec</td>
          </tr>
        </table>
        """
        mock_resp_ig = MagicMock()
        mock_resp_ig.status_code = 200
        mock_resp_ig.text = mock_ig_html
        with patch("requests.get", return_value=mock_resp_ig):
            ig_results = fetch_mainboard_ipos_investorgain()
            ig_pass = (
                len(ig_results) == 2
                and ig_results[0]["name"] == "Tonbo Imaging India"
                and ig_results[0]["gmp_percent"] == 74.29
                and ig_results[0]["subscription"] == "2.35x"
                and ig_results[1]["name"] == "Discount Mainboard"
                and ig_results[1]["gmp_rs"] == -10.0
                and ig_results[1]["gmp_percent"] == -5.0
            )
            tracker.record(g8, "InvestorGain SMEU/SMEO Exclusion, Repeat Header Skip, Sub & Neg GMP", ig_pass)

        # InvestorGain 12-Col Schema Drift (GMP removed): Price & Dates stay aligned via headers
        mock_ig_12col = """
        <table>
          <tr><th>Name</th><th>Rating</th><th>Sub</th><th>Price (₹)</th><th>IPO Size</th><th>Lot</th><th>Open</th><th>Close</th><th>BoA Dt</th><th>Listing</th><th>Updated-On</th><th>Anchor</th></tr>
          <tr><td>Carlsberg India IPOO</td><td>★★★★</td><td>2.32x</td><td>425</td><td>₹3672.80 Cr</td><td>35</td><td>17-Dec</td><td>21-Dec</td><td>22-Dec</td><td>24-Dec</td><td>20-Dec</td><td>A</td></tr>
          <tr><td>NDR InvIT Trust InvIT IPOO</td><td>-</td><td>0.01x</td><td>145</td><td>₹750.00 Cr</td><td>103</td><td>18-Dec</td><td>22-Dec</td><td>28-Dec</td><td>31-Dec</td><td>20-Dec</td><td>-</td></tr>
        </table>
        """
        mock_resp_ig12 = MagicMock()
        mock_resp_ig12.status_code = 200
        mock_resp_ig12.text = mock_ig_12col
        with patch("requests.get", return_value=mock_resp_ig12):
            ig12_res = fetch_mainboard_ipos_investorgain()
            ig12_ok = (
                len(ig12_res) == 1
                and ig12_res[0]["name"] == "Carlsberg India"
                and ig12_res[0]["price_upper"] == 425.0
                and ig12_res[0]["subscription"] == "2.32x"
                and ig12_res[0]["start_date"] == "17 Dec"
                and ig12_res[0]["last_filing_date"] == "21 Dec"
            )
            tracker.record(g8, "InvestorGain 12-Col Header Mapping (No IPO-Size/BoA Column Shift)", ig12_ok)

        # 3. IPOGuru HTML Scraping & SME Exclusion
        mock_guru_html = """
        <table>
          <tr><th>Company</th><th>Issue Price</th><th>IPO GMP</th><th>GMP %</th></tr>
          <tr><td>Tonbo Imaging India Mainboard 15 Oct - 19 Oct</td><td>Rs 700</td><td>Rs 520</td><td>74.29%</td></tr>
          <tr><td>Shellz India SME 15 Oct - 19 Oct</td><td>Rs 179</td><td>Rs 41</td><td>22.91%</td></tr>
        </table>
        """
        mock_guru_resp = MagicMock()
        mock_guru_resp.status_code = 200
        mock_guru_resp.text = mock_guru_html
        with patch("requests.get", return_value=mock_guru_resp), patch("scraper.Config.IPOGURU_API_KEY", ""):
            guru_results = fetch_mainboard_ipos_ipoguru()
            guru_pass = len(guru_results) == 1 and guru_results[0]["name"] == "Tonbo Imaging India" and guru_results[0]["gmp_percent"] == 74.29
            tracker.record(g8, "IPOGuru Live HTML Parsing & SME Exclusion", guru_pass)

        # IPOGuru /mainboard-ipos 7-Col Table (Full Price Band, GMP, Live Sub & Year Dates)
        mock_guru_mb_html = """
        <table>
          <tr><th>IPO</th><th>Dates</th><th>Price band</th><th>Lot size</th><th>Issue size</th><th>GMP</th><th>Subscribed</th></tr>
          <tr><td>APPL Containers IPO Open now BSE, NSE Capital Goods</td><td>17 Dec – 21 Dec 2026</td><td>₹774 – 819</td><td>18 shares ₹14,742</td><td>₹306.72 Cr</td><td>₹30 +3.66%</td><td>3.73x</td></tr>
        </table>
        """
        mock_guru_mb_resp = MagicMock()
        mock_guru_mb_resp.status_code = 200
        mock_guru_mb_resp.text = mock_guru_mb_html
        with patch("requests.get", return_value=mock_guru_mb_resp), patch("scraper.Config.IPOGURU_API_KEY", ""):
            mb_res = fetch_mainboard_ipos_ipoguru()
            mb_ok = (
                len(mb_res) == 1
                and mb_res[0]["name"] == "APPL Containers"
                and mb_res[0]["price_band"] == "₹774 - ₹819"
                and mb_res[0]["gmp_rs"] == 30.0
                and mb_res[0]["gmp_percent"] == 3.66
                and mb_res[0]["subscription"] == "3.73x"
                and mb_res[0]["lot_size"] == "18 Shares (₹14,742)"
                and mb_res[0]["ipo_size"] == "₹306.72 Cr"
                and mb_res[0]["start_date"] == "17 Dec"
                and mb_res[0]["last_filing_date"] == "21 Dec"
            )
            tracker.record(g8, "IPOGuru /mainboard-ipos Full Band, Lot, Sub & Year Date Parsing", mb_ok)

        # 4. IPOGuru Developer REST API Parsing
        mock_api_payload = {
            "success": True,
            "data": [
                {"name": "API Test IPO", "type": "Mainboard", "status": "Open", "gmp": {"price": "50", "percentage": "25%", "estimated_listing_price": 250}},
                {"name": "API SME IPO", "type": "SME", "status": "Open", "gmp": {"price": "10", "percentage": "10%", "estimated_listing_price": 110}}
            ]
        }
        mock_api_resp = MagicMock()
        mock_api_resp.status_code = 200
        mock_api_resp.json.return_value = mock_api_payload
        with patch("requests.get", return_value=mock_api_resp), patch("scraper.Config.IPOGURU_API_KEY", "mock_key"):
            api_results = fetch_mainboard_ipos_ipoguru()
            api_pass = len(api_results) == 1 and api_results[0]["name"] == "API Test IPO" and api_results[0]["gmp_percent"] == 25.0
            tracker.record(g8, "IPOGuru Developer API Parsing & Validation", api_pass)

        # 5. Multi-source Failovers & Cross-Source Reconciliation (SEBI Blanking Resilience)
        mock_guru_failover = [{"name": "Guru Failover", "start_date": "15 Oct", "last_filing_date": "19 Oct", "status": "Open", "gmp_percent": 18.0, "price_band": "₹300"}]
        with patch("scraper.fetch_mainboard_ipos_ipoguide", return_value=[]), \
             patch("scraper.fetch_mainboard_ipos_alphave", return_value=[]), \
             patch("scraper.fetch_mainboard_ipos_ipomaster", return_value=[]), \
             patch("scraper.fetch_mainboard_ipos_ipowatch", return_value=[]), \
             patch("scraper.fetch_mainboard_ipos_investorgain", return_value=[]), \
             patch("scraper.fetch_live_subscription_breakdown", return_value={}), \
             patch("scraper.fetch_mainboard_ipos_ipoguru", return_value=mock_guru_failover), \
             patch("builtins.open", create=True):
            res_tier2 = get_all_mainboard_ipos()
            tracker.record(g8, "Multi-Source Failover: Survives with IPOGuru Only", len(res_tier2) == 1 and res_tier2[0]["name"] == "Guru Failover")

        mock_secondary_data = [{"name": "InvestorGain Failover", "start_date": "15 Oct", "last_filing_date": "19 Oct", "status": "Open", "gmp_percent": 20.0, "price_band": "₹500"}]
        with patch("scraper.fetch_mainboard_ipos_ipoguide", return_value=[]), \
             patch("scraper.fetch_mainboard_ipos_alphave", return_value=[]), \
             patch("scraper.fetch_mainboard_ipos_ipomaster", return_value=[]), \
             patch("scraper.fetch_mainboard_ipos_ipowatch", return_value=[]), \
             patch("scraper.fetch_mainboard_ipos_ipoguru", return_value=[]), \
             patch("scraper.fetch_live_subscription_breakdown", return_value={}), \
             patch("scraper.fetch_mainboard_ipos_investorgain", return_value=mock_secondary_data), \
             patch("builtins.open", create=True):
            res_tier3 = get_all_mainboard_ipos()
            tracker.record(g8, "Multi-Source Failover: Survives with InvestorGain Only", len(res_tier3) == 1 and res_tier3[0]["name"] == "InvestorGain Failover")

        # Live Category Subscription Breakdown (QIB, NII/HNI, RII/Retail) + SME exclusion
        mock_sub_html = """
        <table>
          <tr><th>Name</th><th>Total</th><th>QIB</th><th>SHNI</th><th>BHNI</th><th>NII</th><th>RII</th><th>Anchor</th></tr>
          <tr><td>Neptune HolidaysBSE SMEO</td><td>0.0221st Dec 17:07</td><td>0.00</td><td>0.03</td><td>0.00</td><td>0.01</td><td>0.02</td><td>-</td></tr>
          <tr><td>Anjali LabtechIPOCT</td><td>15.9221st Dec 17:08</td><td>0.23</td><td>51.51</td><td>43.25</td><td>46.01</td><td>11.99</td><td>-</td></tr>
        </table>
        """
        mock_sub_resp = MagicMock()
        mock_sub_resp.status_code = 200
        mock_sub_resp.text = mock_sub_html
        with patch("requests.get", return_value=mock_sub_resp):
            sub_map = fetch_live_subscription_breakdown()
            anjali_sub = sub_map.get(_canonical_ipo_key("Anjali Labtech"), {})
            sme_excluded = _canonical_ipo_key("Neptune Holidays") not in sub_map
            sub_ok = (
                sme_excluded
                and anjali_sub.get("subscription") == "15.92x"
                and anjali_sub.get("sub_qib") == "0.23x"
                and anjali_sub.get("sub_hni") == "46.01x"
                and anjali_sub.get("sub_retail") == "11.99x"
            )
            tracker.record(g8, "Live QIB / HNI / Retail Subscription Parsing & SME Exclusion", sub_ok)

        # Cross-source merge: Canonical matching + SEBI GMP blanking fallback + Price range enrichment
        canon_ok = (
            _canonical_ipo_key("TMC Transformers India") == _canonical_ipo_key("Tmc Transformers (India)")
            and _canonical_ipo_key("Mehta Hitech") == _canonical_ipo_key("Mehta Hitech Industries")
            and _canonical_ipo_key("Oravel Stays (OYO)") == _canonical_ipo_key("Oravel Stays (OYO")
            and _canonical_ipo_key("Gujarat Victory Forging") == _canonical_ipo_key("Gujarat Victory Forgings")
        )
        tracker.record(g8, "Canonical IPO Name Matching Across Sources", canon_ok)

        reconciled = _reconcile_ipo_lists([
            ("InvestorGain", [
                {"name": "Encube Ethicals", "price_band": "₹657", "gmp_rs": 0.0, "gmp_percent": 0.0, "start_date": "3 Dec", "last_filing_date": "7 Dec", "subscription": "2.35x"},
                {"name": "Gujarat Victory Forging", "price_band": "₹152", "gmp_rs": 17.0, "gmp_percent": 11.18, "start_date": "7 Dec", "last_filing_date": "9 Dec"}
            ]),
            ("IPOWatch", [
                {"name": "Encube Ethicals", "price_band": "₹625 - ₹657", "gmp_rs": 225.0, "gmp_percent": 34.25, "start_date": "3 Dec", "last_filing_date": "7 Dec"}
            ]),
        ])
        reconcile_ok = (
            len(reconciled) == 2
            and reconciled[0]["price_band"] == "₹625 - ₹657"
            and reconciled[0]["gmp_percent"] == 34.25
            and reconciled[0]["subscription"] == "2.35x"
            and reconciled[1]["name"] == "Gujarat Victory Forging"
        )
        tracker.record(g8, "Cross-Source Reconciliation & SEBI Blanked-GMP Recovery", reconcile_ok)

        # 6. Resilient Cache Retention (>6h old cache not discarded) & Dynamic Date Recomputation
        old_iso = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()
        mock_cache_data = {
            "_cached_at": old_iso,
            "data": [
                {"name": "Bonfiglioli Transmissions", "start_date": "15 Oct", "last_filing_date": today_str, "status": "Upcoming", "gmp_percent": 22.2, "price_band": "₹586"}
            ]
        }
        with patch("scraper.fetch_mainboard_ipos_ipoguide", return_value=[]), \
             patch("scraper.fetch_mainboard_ipos_alphave", return_value=[]), \
             patch("scraper.fetch_mainboard_ipos_ipomaster", return_value=[]), \
             patch("scraper.fetch_mainboard_ipos_ipowatch", return_value=[]), \
             patch("scraper.fetch_mainboard_ipos_ipoguru", return_value=[]), \
             patch("scraper.fetch_mainboard_ipos_investorgain", return_value=[]), \
             patch("scraper.fetch_live_subscription_breakdown", return_value={}), \
             patch("pathlib.Path.exists", return_value=True), \
             patch("builtins.open", mock_open(read_data=json.dumps(mock_cache_data))):
            cached_res = get_all_mainboard_ipos()
            cache_survives = len(cached_res) == 1 and cached_res[0]["name"] == "Bonfiglioli Transmissions"
            date_recomputed = cached_res[0].get("closing_today") is True and cached_res[0].get("status") == "Open"
            tracker.record(g8, "Resilient Cache Retained (>6h old)", cache_survives)
            tracker.record(g8, "Cache Dynamic Date Recomputation", date_recomputed)

        # 7. Low-GMP Closing-Today Retention (Zetwerk 3.3%)
        mock_classified_input = [
            {"name": "Tonbo Imaging", "gmp_percent": 74.3, "start_date": "15 Oct", "last_filing_date": today_str, "closing_today": True, "status": "Open"},
            {"name": "Zetwerk", "gmp_percent": 3.3, "start_date": "15 Oct", "last_filing_date": today_str, "closing_today": True, "status": "Open"},
            {"name": "Subdued Non-Closing", "gmp_percent": 4.0, "start_date": "15 Oct", "last_filing_date": future_str, "closing_today": False, "status": "Open"},
        ]
        with patch("scraper.get_all_mainboard_ipos", return_value=mock_classified_input):
            c_active, c_upcoming = get_classified_ipos(threshold=10.0)
            c_names = [x["name"] for x in c_active]
            tracker.record(g8, "Low-GMP Closing-Today Retained (<10%)", "Zetwerk" in c_names and "Tonbo Imaging" in c_names)
            tracker.record(g8, "Low-GMP Non-Closing Excluded", "Subdued Non-Closing" not in c_names and "Subdued Non-Closing" not in [x["name"] for x in c_upcoming])
            tracker.record(g8, "Active IPOs Sorted Descending by GMP %", c_active[0]["gmp_percent"] >= c_active[1]["gmp_percent"])

        # 8. Strict Mainboard-Only / Anti-SME Multi-Layer Guard (Keywords, Board Type & Lot Cap >= ₹40k)
        sme_guard_ok = (
            is_sme_or_excluded_ipo("Harit Industries NSE SMEO") is True
            and is_sme_or_excluded_ipo("Hidden SME Corp", issue_type="NSE Emerge") is True
            and is_sme_or_excluded_ipo("Unlabeled SME Corp", lot_size="1,200 Shares (₹1,44,000)", price_upper=120.0) is True
            and is_sme_or_excluded_ipo("Unlabeled ShareCount SME", lot_size="1,600 Shares", price_upper=84.0) is True
            and is_sme_or_excluded_ipo("NDR InvIT Trust InvIT") is True
            and is_sme_or_excluded_ipo("APPL Containers", issue_type="Mainboard", lot_size="18 Shares (₹14,742)", price_upper=819.0) is False
        )
        tracker.record(g8, "Strict Anti-SME Guard (Keywords, Type & SEBI Lot Cap >= ₹40k)", sme_guard_ok)

        mixed_board_input = [
            {"name": "Real Mainboard Corp", "type": "Mainboard", "gmp_percent": 25.0, "start_date": today_str, "last_filing_date": future_str, "closing_today": False, "status": "Open", "lot_size": "27 Shares (₹14,553)"},
            {"name": "Hidden SME Alert", "type": "Mainboard", "gmp_percent": 30.0, "start_date": today_str, "last_filing_date": future_str, "closing_today": False, "status": "Open", "lot_size": "1,200 Shares (₹1,44,000)"},
            {"name": "LowGMP Mainboard Corp", "type": "Mainboard", "gmp_percent": 2.0, "start_date": today_str, "last_filing_date": future_str, "closing_today": False, "status": "Open", "lot_size": "55 Shares (₹14,740)"},
            {"name": "LowGMP SME Leak", "type": "NSE Emerge", "gmp_percent": 3.0, "start_date": today_str, "last_filing_date": future_str, "closing_today": False, "status": "Open"},
        ]
        mb_active, _ = get_classified_ipos(threshold=10.0, all_ipos=mixed_board_input)
        mb_low_active, _ = get_low_gmp_ipos(threshold=10.0, all_ipos=mixed_board_input)
        tracker.record(
            g8,
            "Tracker & Admin Low-GMP Enforce Strictly Mainboard Only",
            [x["name"] for x in mb_active] == ["Real Mainboard Corp"]
            and [x["name"] for x in mb_low_active] == ["LowGMP Mainboard Corp"]
        )
        tracker.group_times[g8] = time.time() - t_start

        # ---------------------------------------------------------
        # SUITE 9: Subscriber Management & Bot Commands
        # ---------------------------------------------------------
        g9 = "9. Subscriber Management & Bot Commands"
        t_start = time.time()

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_sub_file = Path(tmp_dir) / "subscribers.json"
            with patch("subscriber_manager.SUBSCRIBERS_FILE", tmp_sub_file):
                # Baseline test
                reg = load_subscribers_registry()
                tracker.record(g9, "Registry Baseline Auto-Initialization", "2056597708" in reg and reg["2056597708"]["role"] == "admin")

                # Save with PAN cards
                reg["2056597708"]["pans"] = ["ABCDE1234F", "BCDEF2345G"]
                save_subscribers_registry(reg)

                # Check that on-disk representation is encrypted
                with open(tmp_sub_file, "r", encoding="utf-8") as f:
                    disk_data = json.load(f)
                p1_disk = disk_data["2056597708"]["pans"][0]
                tracker.record(g9, "On-Disk Registry: PAN Encrypted with 'enc:'", p1_disk.startswith("enc:"))

                # Reload and verify in-memory decryption
                reloaded = load_subscribers_registry()
                p1_mem = reloaded["2056597708"]["pans"][0]
                tracker.record(g9, "In-Memory Registry: PAN Decrypted to Plaintext", p1_mem == "ABCDE1234F")

                # Deactivation
                deactivate_subscriber("2056597708", "blocked")
                reg_deactivated = load_subscribers_registry()
                tracker.record(g9, "User Deactivation Status Update", reg_deactivated["2056597708"].get("status") == "blocked")

                # Corrupted file recovery
                with open(tmp_sub_file, "w", encoding="utf-8") as f:
                    f.write("corrupted json {")
                recovered = load_subscribers_registry()
                tracker.record(g9, "Corrupted subscribers.json Recovery", "2056597708" in recovered)

                # Bot Command: /pan with valid PANs
                updates_pan = [{
                    "update_id": 1,
                    "message": {
                        "chat": {"id": 999999, "first_name": "Test", "username": "testuser"},
                        "text": "/pan ABCDE1234F, BCDEF2345G"
                    }
                }]
                mock_up_resp = MagicMock()
                mock_up_resp.json.return_value = {"ok": True, "result": updates_pan}
                with patch("requests.get", return_value=mock_up_resp), \
                     patch("subscriber_manager._telegram_post_with_retry", return_value=True), \
                     patch("subscriber_manager.Config.TELEGRAM_BOT_TOKEN", "mock_token"):
                    process_incoming_telegram_updates(notify_admin=False)
                    updated_reg = load_subscribers_registry()
                    user_pans = updated_reg.get("999999", {}).get("pans", [])
                    tracker.record(g9, "Command /pan: Saves Multiple PANs", "ABCDE1234F" in user_pans and "BCDEF2345G" in user_pans)

                # Bot Command: /removepan
                updates_clear = [{
                    "update_id": 2,
                    "message": {
                        "chat": {"id": 999999, "first_name": "Test", "username": "testuser"},
                        "text": "/removepan"
                    }
                }]
                mock_clear_resp = MagicMock()
                mock_clear_resp.json.return_value = {"ok": True, "result": updates_clear}
                with patch("requests.get", return_value=mock_clear_resp), \
                     patch("subscriber_manager._telegram_post_with_retry", return_value=True), \
                     patch("subscriber_manager.Config.TELEGRAM_BOT_TOKEN", "mock_token"):
                    process_incoming_telegram_updates(notify_admin=False)
                    cleared_reg = load_subscribers_registry()
                    tracker.record(g9, "Command /removepan: Clears Saved PANs", cleared_reg.get("999999", {}).get("pans") == [])
        tracker.group_times[g9] = time.time() - t_start

        # ---------------------------------------------------------
        # SUITE 10: Notifier Resilience & Network Error Handling
        # ---------------------------------------------------------
        g10 = "10. Notifier Resilience & Network Error Handling"
        t_start = time.time()

        # 1. Post with Retry: Success HTTP 200
        mock_post_ok = MagicMock()
        mock_post_ok.json.return_value = {"ok": True}
        with patch("requests.post", return_value=mock_post_ok):
            ok = _telegram_post_with_retry("token", {"chat_id": "123", "text": "hello"})
            tracker.record(g10, "Telegram Post: Success HTTP 200", ok is True)

        # 2. Post with Retry: Parse Error Recovery (strips parse_mode and succeeds)
        mock_post_parse_err = MagicMock()
        mock_post_parse_err.json.side_effect = [
            {"ok": False, "error_code": 400, "description": "Bad Request: can't parse entities"},
            {"ok": True}
        ]
        with patch("requests.post", return_value=mock_post_parse_err):
            payload = {"chat_id": "123", "text": "<b>unclosed tag", "parse_mode": "HTML"}
            ok_recovery = _telegram_post_with_retry("token", payload)
            tracker.record(g10, "Telegram Post: Parse Error Fallback to Plain Text", ok_recovery is True and "parse_mode" not in payload)

        # 3. Post with Retry: Permanent Client Error HTTP 403 (User blocked bot)
        mock_post_403 = MagicMock()
        mock_post_403.json.return_value = {"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked by the user"}
        with patch("requests.post", return_value=mock_post_403):
            ok_403 = _telegram_post_with_retry("token", {"chat_id": "123", "text": "hello"}, max_retries=2)
            tracker.record(g10, "Telegram Post: Permanent Error HTTP 403 No Loop", ok_403 is False)

        # 4. TelegramNotifier: Missing Token & Photo Dispatch Handled Safely
        notifier_no_token = TelegramNotifier(bot_token="")
        tracker.record(g10, "TelegramNotifier: Missing Token Returns False Gracefully", notifier_no_token.send_direct("123", "msg") is False)

        with tempfile.TemporaryDirectory() as tmp_pdir:
            tmp_img = Path(tmp_pdir) / "sample.png"
            from PIL import Image
            Image.new("RGB", (10, 10), "#FFFFFF").save(tmp_img)
            mock_photo_post = MagicMock()
            mock_photo_post.json.return_value = {"ok": True}
            notif_ok = TelegramNotifier(bot_token="mock_token", chat_ids=["123"])
            with patch("requests.post", return_value=mock_photo_post) as req_mock:
                sent_img = notif_ok.send_direct_photo("123", tmp_img, caption="<b>Hi</b>")
                posted_url = req_mock.call_args[0][0] if req_mock.call_args else ""
                tracker.record(g10, "TelegramNotifier: sendPhoto Upload & HTML Caption", sent_img is True and posted_url.endswith("/sendPhoto"))

        # 5. ConsoleNotifier: Dispatch without Error
        console_notifier = ConsoleNotifier()
        with patch("builtins.print"):
            console_res = console_notifier.send(["admin"], "Test message")
        tracker.record(g10, "ConsoleNotifier: Dispatches without Error", console_res.get("success") is True)

        # 6. Admin Test Report Generator HTML Balance & Summary
        report_text = build_concise_admin_report(tracker)
        tracker.record(g10, "Admin Report: HTML Tag Balance", validate_html_tags(report_text))
        tracker.record(g10, "Admin Report: Contains Status & Counts", "Overall:" in report_text and "Tests Passed" in report_text)
        tracker.group_times[g10] = time.time() - t_start

    finally:
        logging.disable(prev_log_level)

    return tracker


def build_concise_admin_report(tracker: TestResultTracker) -> str:
    """Format an executive, concise report suitable for Telegram delivery to Admin."""
    today_str = datetime.now().strftime("%d %b %Y • %I:%M %p IST")
    status_icon = "✅" if tracker.all_passed else "❌"
    overall_status = "ALL PASSED" if tracker.all_passed else "FAILED"

    lines = [
        f"🧪 <b>[ADMIN] IPO Tracker Engine Test Report</b>",
        f"📅 <i>{today_str}</i>",
        "────────────────────────",
        f"<b>Overall: {status_icon} {overall_status} ({tracker.passed_tests}/{tracker.total_tests} Tests Passed)</b>",
        f"⏱️ <i>Execution Time: {tracker.duration_sec:.2f}s</i>",
        "────────────────────────"
    ]

    for group, tests in tracker.groups.items():
        group_passed = sum(1 for _, p, _ in tests if p)
        group_total = len(tests)
        g_icon = "🟢" if group_passed == group_total else "🔴"
        g_time = tracker.group_times.get(group, 0.0)
        lines.append(f"{g_icon} <b>{group}:</b> {group_passed}/{group_total} <i>({g_time*1000:.1f}ms)</i>")

    lines.append("────────────────────────")
    if tracker.all_passed:
        lines.append("🚀 <b>System Status:</b> Fully healthy, robust & production ready!")
    else:
        lines.append("⚠️ <b>Failures Detected:</b>")
        for group, tests in tracker.groups.items():
            for name, passed, detail in tests:
                if not passed:
                    lines.append(f"• [{group}] {name}: {detail}")

    return "\n".join(lines).strip()


def send_test_report_to_admin(tracker: TestResultTracker) -> bool:
    """Send the concise test report directly to the Admin Telegram chat ID."""
    report_msg = build_concise_admin_report(tracker)
    admin_id = getattr(Config, "ADMIN_CHAT_ID", "2056597708")
    notifier = TelegramNotifier()
    return notifier.send_direct(admin_id, report_msg)


if __name__ == "__main__":
    notify_admin = "--notify-admin" in sys.argv or "-n" in sys.argv
    print("\n" + "=" * 80)
    print("🚀 COMPREHENSIVE IPO TRACKER & GMP ALERT ENGINE TEST SUITE")
    print("=" * 80)
    print(f"Timestamp: {datetime.now().strftime('%d %b %Y, %I:%M %p IST')} | Platform: {sys.platform}\n")

    tracker = run_all_tests()

    for group, tests in tracker.groups.items():
        g_time = tracker.group_times.get(group, 0.0)
        passed_count = sum(1 for _, p, _ in tests if p)
        print(f"\n📁 {group} ({passed_count}/{len(tests)} passed in {g_time*1000:.1f}ms):")
        for name, passed, detail in tests:
            status = "✅ PASS" if passed else "❌ FAIL"
            detail_str = f" - {detail}" if detail else ""
            print(f"  {status:<8} {name}{detail_str}")

    print("\n" + "=" * 80)
    status_label = "✅ ALL 10 TEST SUITES PASSED" if tracker.all_passed else "❌ SUITE FAILURES DETECTED"
    print(f"Summary: {tracker.passed_tests}/{tracker.total_tests} Tests Passed in {tracker.duration_sec:.2f}s  [{status_label}]")
    print("=" * 80 + "\n")

    if notify_admin:
        print(f"📲 Sending Concise Test Report to Admin ({Config.ADMIN_CHAT_ID})...")
        ok = send_test_report_to_admin(tracker)
        if ok:
            print("✅ Report successfully delivered to Admin on Telegram!")
        else:
            print("❌ Failed to deliver report to Admin.")
    else:
        print("💡 To also notify admin on Telegram, run: python test_suite.py --notify-admin")

    sys.exit(0 if tracker.all_passed else 1)
