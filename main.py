"""
Main entry point and CLI for Indian Mainboard IPO Tracker & GMP Alert System.
"""

import sys
import argparse
import logging
from config import Config
from scraper import get_all_mainboard_ipos
from tracker import run_morning_check, run_reminder_check, run_allotment_check
from scheduler import start_scheduler_daemon
from notifiers import dispatch_alert
from notifiers.base import strip_html

# Ensure UTF-8 output on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("ipo_tracker.main")


def print_banner():
    banner = r"""
  ___ ____   ___    _____              _             
 |_ _|  _ \ / _ \  |_   _| __ __ _  ___| | _____ _ __ 
  | || |_) | | | |   | || '__/ _` |/ __| |/ / _ \ '__|
  | ||  __/| |_| |   | || | | (_| | (__|   <  __/ |   
 |___|_|    \___/    |_||_|  \__,_|\___|_|\_\___|_|   
    """
    print(banner)
    print(" Indian Mainboard IPO & GMP Alert System (NSE / BSE)")
    print(f" Target Numbers:   {', '.join(Config.PHONE_NUMBERS)}")
    if Config.WHATSAPP_PHONE_NUMBERS:
        print(f" WhatsApp Targets: {', '.join(Config.WHATSAPP_PHONE_NUMBERS)} (Chirag & Mita Paunwala only)")
    print(f" GMP Threshold:    > {Config.GMP_THRESHOLD_PERCENT}%")
    print(f" Schedules:        08:00 AM, 12:30 PM, 03:30 PM & 10:00 PM IST")
    print(f" Channels:         {', '.join(Config.NOTIFICATION_CHANNELS)}")
    print("=" * 65 + "\n")


def list_current_ipos():
    """Display all current Mainboard IPOs in a formatted table."""
    print("🔍 Fetching live Mainboard IPOs from NSE/BSE sources...\n")
    ipos = get_all_mainboard_ipos()
    if not ipos:
        print("❌ No IPOs found or network error.")
        return

    print(f"Found {len(ipos)} Mainboard IPO(s):\n")
    header = f"{'#':<3} | {'IPO Name':<26} | {'Price Band':<10} | {'GMP (₹)':<8} | {'GMP %':<8} | {'IPO Dates':<16} | {'Status'}"
    print(header)
    print("-" * len(header))

    for idx, ipo in enumerate(ipos, 1):
        gmp_highlight = "🔥" if ipo['gmp_percent'] >= Config.GMP_THRESHOLD_PERCENT else "  "
        closing_mark = "⚠️" if ipo.get("closing_today") else "  "
        start = ipo.get("start_date", "")
        end = ipo.get("last_filing_date", "")
        dr = f"{start} - {end}" if start and end and start != end else (start or end or ipo.get("date_range", "-"))
        print(f"{idx:<3} | {ipo['name'][:25]:<26} | {ipo['price_band']:<10} | ₹{ipo['gmp_rs']:<7.1f} | {ipo['gmp_percent']:>5.2f}% {gmp_highlight} | {dr:<16} {closing_mark} | {ipo['status']}")

    print("\nLegend: 🔥 = GMP exceeds threshold (>15%) | ⚠️ = Closes today\n")


def test_notification():
    """Send a test message to verify notification configuration."""
    print("📲 Sending Test Notification across configured channels...")
    test_msg = (
        "✅ <b>IPO Tracker Test Alert:</b>\n\n"
        "Your IPO alert service is connected successfully!\n"
        "You will receive daily updates:\n"
        "• <b>08:00 AM:</b> Morning Alert (GMP > 15%)\n"
        "• <b>12:30 PM:</b> Midday Reminder (IPOs closing today)\n"
        "• <b>03:30 PM:</b> Final Reminder (before 4 PM HNI / 5 PM Retail cut-off)\n"
        "• <b>10:00 PM:</b> Nightly Allotment Declaration Alert"
    )
    results = dispatch_alert(test_msg)
    print("\nDispatch Results:")
    for res in results:
        status_symbol = "✅" if res.get("success") else "❌"
        print(f"  {status_symbol} Channel [{res['channel']}]: {res}")


def main():
    parser = argparse.ArgumentParser(description="Indian Mainboard IPO & GMP Alert System")
    parser.add_argument("--run-now", action="store_true", help="Run the 8:00 AM Morning Check immediately")
    parser.add_argument("--run-reminder", action="store_true", help="Run the 12:30 PM Midday Reminder Check immediately")
    parser.add_argument("--run-afternoon-reminder", action="store_true", help="Run the 3:30 PM Final Reminder Check immediately")
    parser.add_argument("--dry-run", action="store_true", help="Preview alert message without sending paid SMS")
    parser.add_argument("--daemon", action="store_true", help="Start the continuous background scheduler daemon (IST)")
    parser.add_argument("--list", action="store_true", help="List all current Mainboard IPOs and their GMP")
    parser.add_argument("--test-notification", action="store_true", help="Send a test message to configured channels")
    parser.add_argument("--subscribers", action="store_true", help="Check for newly joined Telegram users and list active subscribers")
    parser.add_argument("--check-allotment", action="store_true", help="Scan registrars for newly declared IPO allotments (10:00 PM Nightly)")
    parser.add_argument("--check-pan", action="store_true", help="Check allotment status for specific PAN(s)")
    parser.add_argument("--pans", type=str, default="", help="Comma-separated PAN numbers for --check-pan (e.g. ABCDE1234F,BCDEF2345G)")
    parser.add_argument("--company", type=str, default=None, help="Company name or ID for --check-pan")
    parser.add_argument("--sync-messages", action="store_true", help="Process pending Telegram commands and user messages")
    parser.add_argument("--admin-report", action="store_true", help="Send the daily subscriber update report to Admin")
    parser.add_argument("--send-admin", action="store_true", help="Send the current IPO alert privately to Admin only")
    parser.add_argument("--run-tests", action="store_true", help="Run the comprehensive 7-suite test engine")
    parser.add_argument("--notify-admin", action="store_true", help="Send test report to Admin on Telegram")
    parser.add_argument("--force", action="store_true", help="Force send even if already dispatched today")
    parser.add_argument("--skip-if-already-dispatched", action="store_true", help="Skip if today's alert was already dispatched")

    args = parser.parse_args()

    print_banner()

    if args.subscribers:
        print("▶ Checking for new Telegram subscribers and user updates...")
        from subscriber_manager import process_incoming_telegram_updates, load_subscribers_registry
        new_users = process_incoming_telegram_updates(notify_admin=True)
        if new_users:
            print(f"🎉 Detected {len(new_users)} new user(s) and notified Admin!")
            for u in new_users:
                print(f"  + Added: {u['name']} (Chat ID: {u['id']})")
        else:
            print("No new subscribers detected.")

        registry = load_subscribers_registry()
        print(f"\n📋 Currently Enrolled Subscribers ({len(registry)}):")
        for cid, info in registry.items():
            role_tag = f"[{info.get('role', 'member').upper()}]"
            pan_count = len(info.get("pans", []))
            pan_str = f"({pan_count} saved PANs)" if pan_count > 0 else "(no PANs saved)"
            status_tag = f" [{info.get('status').upper()}]" if info.get('status') else ""
            print(f"  • {info.get('name', 'Unknown')} (ID: {cid}) {role_tag} {pan_str}{status_tag}")
        print()

    elif args.sync_messages:
        print("▶ Processing incoming Telegram commands and messages...")
        from subscriber_manager import process_incoming_telegram_updates
        new_users = process_incoming_telegram_updates(notify_admin=True)
        print("✅ Telegram sync completed.")

    elif args.check_pan:
        from pan_checker import extract_pans, batch_check_pans, check_all_recent_ipos, format_allotment_report
        pan_list = extract_pans(args.pans) if args.pans else []
        if not pan_list:
            print("❌ No valid PAN numbers specified. Use --pans ABCDE1234F,BCDEF2345G")
            return

        if args.company:
            print(f"▶ Checking {len(pan_list)} PAN(s) for company: {args.company}...")
            res = batch_check_pans(args.company, pan_list)
            report = format_allotment_report(res)
            print("\n" + strip_html(report) + "\n")
        else:
            print(f"▶ Checking {len(pan_list)} PAN(s) across recent active IPOs...")
            reports = check_all_recent_ipos(pan_list)
            for r in reports:
                report = format_allotment_report(r)
                print("\n" + strip_html(report) + "\n")

    elif args.admin_report:
        print("▶ Sending Daily Subscriber Report to Admin...")
        from subscriber_manager import send_daily_admin_subscriber_report
        res = send_daily_admin_subscriber_report(dry_run=args.dry_run, force=args.force)
        print(f"Completed with status: {res['status']} (New today: {res.get('new_today', 0)})")

    elif args.send_admin:
        print("▶ Sending IPO Ji Card Images & Private Low-GMP Watchlist to Admin only...")
        from datetime import datetime
        from tracker import get_classified_ipos, format_morning_alert, send_admin_low_gmp_digest, _format_photo_caption
        from ui_renderer import render_ipo_cards_images
        from notifiers.telegram_notifier import TelegramNotifier
        all_ipos = get_all_mainboard_ipos()
        active_ipos, upcoming_ipos = get_classified_ipos(threshold=10.0, all_ipos=all_ipos)
        msg = format_morning_alert(active_ipos, upcoming_ipos)
        card_items = active_ipos + upcoming_ipos
        today_disp = datetime.now().strftime("%d %b %Y")
        img_paths = render_ipo_cards_images(
            card_items,
            title="Mainboard IPOs",
            subtitle=f"NSE / BSE Mainboard  •  {today_disp}",
            badge_text=f"{len(active_ipos)} Live" if active_ipos else f"{len(upcoming_ipos)} Upcoming",
            filename_prefix="admin_preview",
        ) if card_items else []
        caption = _format_photo_caption(
            f"🔔 <b>MAINBOARD IPO ALERT</b> • {today_disp} ({len(active_ipos)} Live, {len(upcoming_ipos)} Upcoming)"
        )
        if args.dry_run:
            print("\n--- [DRY-RUN] ADMIN ALERT PREVIEW ---")
            print(msg)
            if img_paths:
                print(f"[PNG Cards Generated]: {[str(p) for p in img_paths]}")
            print("-------------------------------------\n")
            send_admin_low_gmp_digest(dry_run=True, all_ipos=all_ipos, include_upcoming=True)
        else:
            notifier = TelegramNotifier()
            admin_id = Config.ADMIN_CHAT_ID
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
            if ok:
                print(f"✅ IPO Card Image/Alert successfully sent to Admin ({admin_id}) on Telegram!")
            else:
                print(f"❌ Failed to send alert to Admin ({admin_id}). Check logs.")
            low_res = send_admin_low_gmp_digest(dry_run=False, all_ipos=all_ipos, include_upcoming=True)
            print(f"🔒 Admin-only Low-GMP Watchlist: status={low_res.get('status')} (count={low_res.get('count', 0)})")

    elif args.run_tests:
        print("▶ Executing Comprehensive IPO Tracker Test Suite...")
        from test_suite import run_all_tests, send_test_report_to_admin
        tracker = run_all_tests()
        for group, tests in tracker.groups.items():
            print(f"\n📁 {group}:")
            for name, passed, detail in tests:
                status = "✅ PASS" if passed else "❌ FAIL"
                print(f"  {status:<8} {name}")
        print("\n" + "=" * 60)
        print(f"Summary: {tracker.passed_tests}/{tracker.total_tests} passed in {tracker.duration_sec:.2f}s")
        print("=" * 60 + "\n")
        if args.notify_admin:
            print(f"📲 Sending Concise Test Report to Admin ({Config.ADMIN_CHAT_ID})...")
            ok = send_test_report_to_admin(tracker)
            if ok:
                print("✅ Report successfully delivered to Admin on Telegram!")
            else:
                print("❌ Failed to deliver report to Admin.")

    elif args.check_allotment:
        print("▶ Executing 10:00 PM Nightly IPO Allotment Check across registrars...")
        res = run_allotment_check(dry_run=args.dry_run, force=args.force)
        print(f"Completed with status: {res['status']} (New allotments: {res.get('new_allotments', [])})")

    elif args.run_now:
        print("▶ Executing Morning 8:00 AM IPO Check...")
        res = run_morning_check(dry_run=args.dry_run, skip_if_already_dispatched=args.skip_if_already_dispatched)
        print(f"Completed with status: {res['status']} (Found {res['count']} qualifying IPOs)")

    elif args.run_reminder:
        print("▶ Executing 12:30 PM Midday Reminder IPO Check...")
        res = run_reminder_check(dry_run=args.dry_run, skip_if_already_dispatched=args.skip_if_already_dispatched, window="midday")
        print(f"Completed with status: {res['status']} (Found {res['count']} qualifying IPOs)")

    elif args.run_afternoon_reminder:
        print("▶ Executing 3:30 PM Final Reminder IPO Check...")
        res = run_reminder_check(dry_run=args.dry_run, skip_if_already_dispatched=args.skip_if_already_dispatched, window="afternoon")
        print(f"Completed with status: {res['status']} (Found {res['count']} qualifying IPOs)")

    elif args.daemon:
        print("▶ Starting background scheduler daemon...")
        start_scheduler_daemon()

    elif args.test_notification:
        test_notification()

    elif args.list:
        list_current_ipos()

    else:
        list_current_ipos()
        print("Quick Commands:")
        print("  python main.py --run-now --dry-run      : Test morning alert without sending SMS")
        print("  python main.py --run-reminder --dry-run           : Test 12:30 PM reminder without sending SMS")
        print("  python main.py --run-afternoon-reminder --dry-run : Test 3:30 PM final reminder without sending SMS")
        print("  python main.py --check-allotment        : Scan registrars for newly declared IPO allotments (10:00 PM)")
        print("  python main.py --admin-report           : Send daily subscriber update report to Admin")
        print("  python main.py --check-pan --pans <PANS>: Check allotment status for single/multiple PANs")
        print("  python main.py --sync-messages          : Process pending Telegram user commands (/pan, /check)")
        print("  python main.py --run-now                : Run live morning alert (sends messages)")
        print("  python main.py --daemon                 : Keep running in background on this PC")
        print("  python main.py --test-notification      : Test your notification channels\n")


if __name__ == "__main__":
    main()
