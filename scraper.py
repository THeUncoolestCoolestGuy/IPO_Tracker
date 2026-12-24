"""
Scraper module for Indian Mainboard IPOs and Grey Market Premium (GMP).
Primary Source: IPOWatch (live Mainboard GMP table)
Secondary / Cross-check: NSE India Upcoming IPOs API
"""

import sys
import os
import re
import logging
from typing import List, Dict, Optional
from datetime import datetime
import requests
import time
from bs4 import BeautifulSoup
from config import Config

# Ensure UTF-8 output on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

logger = logging.getLogger("ipo_tracker.scraper")

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:123.0) Gecko/20100101 Firefox/123.0"
]


def _clean_text(text: str) -> str:
    """Clean HTML entities and extra whitespace."""
    if not text:
        return ""
    text = re.sub(r"&nbsp;", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _parse_currency(val: str) -> float:
    """Extract numeric value from currency string like '₹140', '-₹10', 'Rs. 239', '₹-'."""
    if not val:
        return 0.0
    cleaned = (
        val.replace("\u2212", "-")
        .replace("–", "-")
        .replace("₹", "")
        .replace("Rs.", "")
        .replace("Rs", "")
        .replace(",", "")
        .replace("+", "")
        .strip()
    )
    # Normalize spaces between minus sign and digits e.g. '- 10' -> '-10'
    cleaned = re.sub(r"-\s+(\d)", r"-\1", cleaned)
    match = re.search(r"(-?\d+(?:\.\d+)?)", cleaned)
    if match:
        try:
            return float(match.group(1))
        except ValueError:
            return 0.0
    return 0.0


def _parse_price_band(price_str: str) -> float:
    """Extract the upper band price from strings like '₹140', '₹168 to ₹177', '₹632'."""
    if not price_str:
        return 0.0
    numbers = re.findall(r"(\d+(?:\.\d+)?)", price_str.replace(",", ""))
    if not numbers:
        return 0.0
    try:
        # If a range is given (e.g. 168 to 177), take the upper cut-off price
        return float(numbers[-1])
    except ValueError:
        return 0.0


# Month name to number mapping for date parsing
_MONTH_MAP = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12
}


def parse_date_str_to_date(d_str: str) -> Optional[datetime]:
    """
    Parse date string like '21 Oct', 'Oct 21', '3 Sept', '19 Oct' into a datetime object.
    Year is automatically assigned to match current year (with boundary handling).
    """
    if not d_str or d_str in ("TBA", "-", ""):
        return None
    m = re.search(r"(\d+)\s+([A-Za-z]+)", d_str)
    if m:
        day_str, month_str = m.groups()
    else:
        m2 = re.search(r"([A-Za-z]+)\s+(\d+)", d_str)
        if m2:
            month_str, day_str = m2.groups()
        else:
            return None

    month_key = month_str.lower()
    month_num = _MONTH_MAP.get(month_key[:4]) or _MONTH_MAP.get(month_key[:3])
    if not month_num:
        return None
    now = datetime.now()
    year = now.year
    try:
        dt = datetime(year, month_num, int(day_str))
        # Handle cross-year boundary (e.g. November checking January)
        if (dt - now).days > 200:
            dt = dt.replace(year=year - 1)
        elif (now - dt).days > 300:
            dt = dt.replace(year=year + 1)
        return dt
    except ValueError:
        return None


def is_sme_or_excluded_ipo(
    name: str,
    issue_type: str = "",
    lot_size: str = "",
    price_upper: float = 0.0
) -> bool:
    """
    Strictly enforce Mainboard equity IPOs only.
    Excludes SME / NSE Emerge / BSE SME (even when glued to InvestorGain badges like SMEU/SMEO),
    InvIT / REIT / NCD / Bonds, and any issue whose minimum lot value >= ₹40,000
    (SEBI mandates Mainboard retail lot ~₹14,000–₹15,000 vs SME >= ₹1,00,000+).
    """
    combined = f"{name or ''} {issue_type or ''}"
    if re.search(
        r"(?:^|\s)(?:(?:bse|nse)\s+)?sme|emerge|\b(?:sme|invit|reit|ncd|ncds|bond|bonds|debenture|debentures|tranche|rights\s+issue)\b",
        combined,
        re.IGNORECASE,
    ):
        return True

    clean_type = (issue_type or "").strip().lower()
    if clean_type and "mainboard" not in clean_type:
        return True

    if lot_size:
        amt_m = re.search(r"₹\s*([\d,]+)", lot_size)
        if amt_m:
            try:
                if float(amt_m.group(1).replace(",", "")) >= 40000:
                    return True
            except ValueError:
                pass
        elif price_upper and price_upper > 0:
            qty_m = re.search(r"([\d,]+)\s*shares?", lot_size, re.IGNORECASE)
            if qty_m:
                try:
                    qty = float(qty_m.group(1).replace(",", ""))
                    if qty * price_upper >= 40000:
                        return True
                except ValueError:
                    pass

    return False


def _clean_company_name_and_status(raw_name: str) -> tuple[str, str]:
    """
    Extract embedded status from IPOWatch company name and clean trailing indicators.
    e.g. 'Jio Platforms  Upcoming' -> ('Jio Platforms', 'Upcoming')
         'Bonfiglioli Transmissions  Open' -> ('Bonfiglioli Transmissions', 'Open')
         'Fusion CX (C)' -> ('Fusion CX', 'Closed')
         'HD Fire Protect (C)' -> ('HD Fire Protect', 'Closed')
         'Paras HealthcareUpcoming' -> ('Paras Healthcare', 'Upcoming')
    """
    cleaned = _clean_text(raw_name)
    extracted_status = ""

    if re.search(r"\((?:C|c)\)|closed", cleaned, re.IGNORECASE):
        extracted_status = "Closed"
    elif re.search(r"\bopen\b|open$", cleaned, re.IGNORECASE):
        extracted_status = "Open"
    elif re.search(r"\bupcoming\b|upcoming$", cleaned, re.IGNORECASE):
        extracted_status = "Upcoming"

    # Strip (C), Upcoming, Open, Closed from the trailing edge of the company name
    cleaned_name = re.sub(
        r"(?:\s*\((?:C|c)\)|\s*Upcoming|Upcoming|\s*Open|Open|\s*Closed|Closed)\s*$",
        "",
        cleaned,
        flags=re.IGNORECASE
    ).strip()

    return cleaned_name, extracted_status


def _recompute_ipo_status_and_closing(ipo: Dict) -> Dict:
    """
    Recompute dynamic status and closing_today against TODAY's current date.
    Used both on fresh scrape and when reading cached data to prevent stale flags.
    """
    now = datetime.now()
    today_date = now.date()

    last_filing_str = ipo.get("last_filing_date", "")
    start_date_str = ipo.get("start_date", "")
    last_dt = parse_date_str_to_date(last_filing_str)
    start_dt = parse_date_str_to_date(start_date_str)

    current_status = ipo.get("status", "Upcoming").capitalize()
    closing_today = False

    if last_dt is not None:
        last_date = last_dt.date()
        if last_date < today_date:
            current_status = "Closed"
        elif last_date == today_date:
            closing_today = True
            current_status = "Open"
        elif start_dt is not None:
            start_date = start_dt.date()
            if start_date <= today_date <= last_date:
                current_status = "Open"
            elif today_date < start_date:
                current_status = "Upcoming"
    
    ipo["closing_today"] = closing_today
    ipo["status"] = current_status
    return ipo


def _parse_dates(date_str: str) -> tuple[str, str]:
    """
    Parse date range like '1-3 Sept', '10-15 Sept', '28-1 Sept', '21-23 Oct', 'Oct 15-19', '17 Dec - 21 Dec 2026'.
    Returns (start_date, last_filing_date).
    """
    date_str = _clean_text(date_str)
    if not date_str or date_str in ("-", "TBA"):
        return ("TBA", "TBA")

    date_str = re.sub(r"\s*(?:→|->|—|–)\s*", " - ", date_str)

    # Strip optional trailing 4-digit year for uniform parsing e.g. '17 Dec - 21 Dec 2026' -> '17 Dec - 21 Dec'
    cleaned_date = re.sub(r"\s*,?\s*\b20\d{2}\b", "", date_str).strip()
    if not cleaned_date:
        return ("TBA", "TBA")

    # Match format like '10-15 Sept' or '21-23 Oct' or '10 to 15 Sept'
    m1 = re.match(r"^(\d+)\s*(?:-|to|–)\s*(\d+)\s+([A-Za-z]+)$", cleaned_date, re.IGNORECASE)
    if m1:
        start_day, end_day, month = m1.groups()
        return (f"{start_day} {month}", f"{end_day} {month}")

    # Match format like '28 Aug - 1 Sept' or '28 Aug to 1 Sept'
    m2 = re.match(r"^(\d+\s+[A-Za-z]+)\s*(?:-|to|–)\s*(\d+\s+[A-Za-z]+)$", cleaned_date, re.IGNORECASE)
    if m2:
        return (m2.group(1), m2.group(2))

    # Match format like 'Oct 15-19' or 'October 15 - 19'
    m3 = re.match(r"^([A-Za-z]+)\s+(\d+)\s*(?:-|to|–)\s*(\d+)$", cleaned_date, re.IGNORECASE)
    if m3:
        month, start_day, end_day = m3.groups()
        return (f"{start_day} {month}", f"{end_day} {month}")

    # Match format like 'Oct 15 - Oct 19'
    m4 = re.match(r"^([A-Za-z]+)\s+(\d+)\s*(?:-|to|–)\s*([A-Za-z]+)\s+(\d+)$", cleaned_date, re.IGNORECASE)
    if m4:
        m_start, d_start, m_end, d_end = m4.groups()
        return (f"{d_start} {m_start}", f"{d_end} {m_end}")

    # Match single date like 'Oct 16'
    m5 = re.match(r"^([A-Za-z]+)\s+(\d+)$", cleaned_date, re.IGNORECASE)
    if m5:
        month, day = m5.groups()
        normalized = f"{day} {month}"
        return (normalized, normalized)

    return (cleaned_date, cleaned_date)


def fetch_mainboard_ipos_ipowatch() -> List[Dict]:
    """
    Fetch Mainboard IPOs and GMP from IPOWatch.
    Returns structured list of IPO dictionaries with cleanly separated names,
    verified dates, and accurate status.
    """
    url = "https://ipowatch.in/ipo-grey-market-premium-latest-ipo-gmp/"
    headers = {
        "User-Agent": USER_AGENTS[0],
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.google.com/"
    }

    html = None
    timeout_sec = getattr(Config, "SCRAPER_TIMEOUT", 60)
    for attempt in range(1, 4):
        try:
            response = requests.get(url, headers=headers, timeout=timeout_sec)
            response.raise_for_status()
            html = response.text
            break
        except Exception as e:
            logger.warning(f"IPOWatch fetch attempt {attempt}/3 failed: {e}. Retrying...")
            if attempt < 3:
                time.sleep(2)

    if not html:
        logger.error("Failed to fetch IPOWatch GMP after 3 attempts.")
        return []

    soup = BeautifulSoup(html, "html.parser")
    tables = soup.find_all("table")

    if not tables:
        logger.warning("No tables found on IPOWatch page")
        return []

    # Table 0 is always Mainboard IPOs on IPOWatch
    mainboard_table = tables[0]
    rows = mainboard_table.find_all("tr")
    if not rows:
        return []

    # Parse headers to identify column indices
    header_row = rows[0]
    header_cells = [_clean_text(c.get_text()) for c in header_row.find_all(["th", "td"])]

    # Guard against IPOWatch's post-SEBI 'List Date / Issue Price / List Price' archive table
    # (already-listed IPOs whose List Date would otherwise masquerade as Closing Today).
    hdrs_low = [h.lower().strip() for h in header_cells]
    if any("list date" in h for h in hdrs_low) and not any("gmp" in h for h in hdrs_low):
        logger.info("IPOWatch table contains only post-IPO List Dates (no live GMP/open schedule); skipping stale listing rows.")
        return []

    col_map = {
        "name": 0,
        "gmp": -1,
        "price": -1,
        "est_listing": -1,
        "date": -1,
        "type": -1,
        "status": -1
    }
    has_status_col = False
    for idx, h in enumerate(header_cells):
        h_lower = h.lower().strip()
        if "name" in h_lower or "company" in h_lower:
            col_map["name"] = idx
        elif "gmp" in h_lower:
            col_map["gmp"] = idx
        elif "price" in h_lower:
            col_map["price"] = idx
        elif "listing" in h_lower or "gain" in h_lower or "change" in h_lower or "%" in h_lower:
            col_map["est_listing"] = idx
        elif "type" in h_lower or "category" in h_lower or "board" in h_lower:
            col_map["type"] = idx
        elif "updated" in h_lower:
            # Never overwrite IPO application date column with 'LAST UPDATED' timestamp
            continue
        elif "date" in h_lower:
            col_map["date"] = idx
        elif "status" in h_lower:
            col_map["status"] = idx
            has_status_col = True

    results = []
    for r in rows[1:]:
        cells = [_clean_text(c.get_text()) for c in r.find_all(["td", "th"])]
        if len(cells) < 3:
            continue

        raw_company_cell = cells[col_map["name"]] if 0 <= col_map["name"] < len(cells) else ""
        if not raw_company_cell or raw_company_cell.lower() in ("ipo name", "company", "name"):
            continue

        # Filter out SME / NSE Emerge / BSE SME / InvIT / REIT rows using TYPE column or name
        issue_type = cells[col_map["type"]].strip() if 0 <= col_map["type"] < len(cells) else ""
        if is_sme_or_excluded_ipo(raw_company_cell, issue_type=issue_type):
            continue

        # Clean name and extract embedded status (e.g. '(C)', 'Open', 'Upcoming')
        clean_name, extracted_status = _clean_company_name_and_status(raw_company_cell)
        if not clean_name:
            continue

        raw_gmp = cells[col_map["gmp"]] if 0 <= col_map["gmp"] < len(cells) else "0"
        raw_price = cells[col_map["price"]] if 0 <= col_map["price"] < len(cells) else "TBA"
        raw_listing = cells[col_map["est_listing"]] if 0 <= col_map["est_listing"] < len(cells) else ""
        raw_date = cells[col_map["date"]] if 0 <= col_map["date"] < len(cells) else ""
        
        explicit_status = cells[col_map["status"]].strip().capitalize() if (has_status_col and 0 <= col_map["status"] < len(cells)) else ""
        initial_status = explicit_status or extracted_status or "Upcoming"

        gmp_val = _parse_currency(raw_gmp) if col_map["gmp"] >= 0 else 0.0
        price_val = _parse_price_band(raw_price) if col_map["price"] >= 0 else 0.0

        # Extract GMP % from est_listing like '₹158 (12.86%)' or '+34.25%' or calculate only when GMP column exists
        gmp_pct = 0.0
        if col_map["est_listing"] >= 0:
            pct_match = re.search(r"\(?([+-]?\d+(?:\.\d+)?)%\)?", raw_listing)
            if pct_match:
                try:
                    gmp_pct = float(pct_match.group(1))
                except ValueError:
                    gmp_pct = 0.0
        if gmp_pct == 0.0 and col_map["gmp"] >= 0 and price_val > 0 and gmp_val != 0:
            gmp_pct = round((gmp_val / price_val) * 100, 2)

        start_date, last_filing_date = _parse_dates(raw_date)

        ipo_dict = {
            "name": clean_name,
            "type": "Mainboard",
            "price_band": raw_price,
            "price_upper": price_val,
            "gmp_rs": gmp_val,
            "gmp_percent": gmp_pct,
            "date_range": raw_date,
            "start_date": start_date,
            "last_filing_date": last_filing_date,
            "closing_today": False,
            "status": initial_status,
            "est_listing": raw_listing
        }

        # Dynamically determine real status and closing_today from dates
        ipo_dict = _recompute_ipo_status_and_closing(ipo_dict)
        results.append(ipo_dict)

    return results


def fetch_nse_upcoming_ipos() -> List[Dict]:
    """
    Fetch upcoming official IPO issues directly from NSE India API.
    Used for official cross-referencing of dates and issue prices.
    """
    url = "https://www.nseindia.com/api/all-upcoming-issues?category=ipo"
    headers = {
        "User-Agent": USER_AGENTS[0],
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.nseindia.com/market-data/all-upcoming-issues-ipo"
    }

    try:
        session = requests.Session()
        # Prime session cookies with NSE homepage
        session.get("https://www.nseindia.com", headers=headers, timeout=10)
        res = session.get(url, headers=headers, timeout=10)
        if res.status_code == 200:
            data = res.json()
            if isinstance(data, list):
                return data
    except Exception as e:
        logger.debug(f"NSE API fetch notice (optional): {e}")
    return []


def _clean_investorgain_name(raw_name: str) -> str:
    """Clean InvestorGain company names and strip status/IPO badges (IPOO, IPOU, IPOC, IPOCT, IPOLT)."""
    clean_name = re.sub(r"\s*(?:BSE|NSE)?\s*SME.*$", "", raw_name, flags=re.IGNORECASE)
    clean_name = re.sub(r"\s*IPO(?:[OUC]|CT|LT|CAllotted|Allotted)?\s*$", "", clean_name, flags=re.IGNORECASE).strip()
    clean_name = re.sub(r"\s*IPO.*$", "", clean_name, flags=re.IGNORECASE).strip()
    clean_name = re.sub(r"\s*(?:Limited|Ltd\.?)\s*$", "", clean_name, flags=re.IGNORECASE).strip()
    return clean_name


def _format_sub_multiplier(raw_val: str) -> str:
    """Extract leading subscription multiplier like '46.01x' from cell values like '46.01' or '15.9221st Dec 17:08'."""
    if not raw_val:
        return ""
    cleaned = raw_val.strip().replace(",", "")
    # Match float before any attached date/day suffix like '15.9221st' -> wait: take '15.92' (max 2 decimals)
    m = re.match(r"^(\d+(?:\.\d{1,2})?)", cleaned)
    if not m:
        return ""
    try:
        num = float(m.group(1))
        if num < 0:
            return ""
        return f"{num:.2f}x"
    except ValueError:
        return ""


def fetch_live_subscription_breakdown() -> Dict[str, Dict[str, str]]:
    """
    Fetch live category-wise subscription multipliers (Total, QIB, NII/HNI, RII/Retail)
    for Mainboard IPOs from InvestorGain's live subscription report.
    Returns mapping: canonical_ipo_key -> {'sub_qib': ..., 'sub_hni': ..., 'sub_retail': ..., 'subscription': ...}
    """
    url = "https://www.investorgain.com/report/ipo-subscription-live/333/"
    headers = {
        "User-Agent": USER_AGENTS[0],
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Referer": "https://www.google.com/"
    }
    breakdown: Dict[str, Dict[str, str]] = {}
    try:
        res = requests.get(url, headers=headers, timeout=getattr(Config, "SCRAPER_TIMEOUT", 25))
        if res.status_code != 200:
            return {}
        soup = BeautifulSoup(res.text, "html.parser")
        table = soup.find("table")
        if not table:
            return {}

        col_map = {"name": 0, "total": 1, "qib": 2, "nii": 5, "rii": 6}
        for row in table.find_all("tr"):
            cells = [" ".join(c.get_text().split()) for c in row.find_all(["td", "th"])]
            if not cells:
                continue
            first_clean = re.sub(r"[^a-z]", "", cells[0].lower())
            if first_clean in ("name", "iponame", "company") and len(cells) >= 6:
                cmap = {"name": 0, "total": -1, "qib": -1, "nii": -1, "rii": -1}
                for idx, rh in enumerate(cells):
                    hl = re.sub(r"[^a-z0-9\s]", "", rh.lower()).strip()
                    if "name" in hl:
                        cmap["name"] = idx
                    elif hl == "total":
                        cmap["total"] = idx
                    elif hl == "qib":
                        cmap["qib"] = idx
                    elif hl == "nii" or hl == "hni":
                        cmap["nii"] = idx
                    elif hl == "rii" or "retail" in hl:
                        cmap["rii"] = idx
                col_map = cmap
                continue

            if len(cells) < 6:
                continue
            raw_name = cells[col_map["name"]].strip() if 0 <= col_map["name"] < len(cells) else ""
            if not raw_name or is_sme_or_excluded_ipo(raw_name):
                continue

            clean_name = _clean_investorgain_name(raw_name)
            if not clean_name or is_sme_or_excluded_ipo(clean_name):
                continue

            key = _canonical_ipo_key(clean_name)
            if not key:
                continue

            qib = _format_sub_multiplier(cells[col_map["qib"]]) if 0 <= col_map.get("qib", -1) < len(cells) else ""
            hni = _format_sub_multiplier(cells[col_map["nii"]]) if 0 <= col_map.get("nii", -1) < len(cells) else ""
            retail = _format_sub_multiplier(cells[col_map["rii"]]) if 0 <= col_map.get("rii", -1) < len(cells) else ""
            total = _format_sub_multiplier(cells[col_map["total"]]) if 0 <= col_map.get("total", -1) < len(cells) else ""

            if any([qib, hni, retail, total]):
                breakdown[key] = {
                    "sub_qib": qib,
                    "sub_hni": hni,
                    "sub_retail": retail,
                    "subscription": total,
                }
    except Exception as e:
        logger.debug(f"Live subscription breakdown fetch notice: {e}")
    return breakdown


def _parse_investorgain_header(cells: List[str]) -> Dict[str, int]:
    """Build dynamic column map from an InvestorGain header row (handles GMP removal cleanly)."""
    cmap = {"name": 0, "gmp": -1, "sub": -1, "price": -1, "size": -1, "lot": -1, "open": -1, "close": -1}
    for idx, raw_h in enumerate(cells):
        h = re.sub(r"[^a-z0-9\s%]", "", raw_h.lower()).strip()
        if "name" in h:
            cmap["name"] = idx
        elif "gmp" in h:
            cmap["gmp"] = idx
        elif h == "sub" or "subscription" in h:
            cmap["sub"] = idx
        elif "price" in h and "size" not in h:
            cmap["price"] = idx
        elif "size" in h:
            cmap["size"] = idx
        elif h == "lot" or "lot size" in h:
            cmap["lot"] = idx
        elif "open" in h:
            cmap["open"] = idx
        elif "close" in h:
            cmap["close"] = idx
    return cmap


def fetch_mainboard_ipos_investorgain() -> List[Dict]:
    """
    Secondary live scraper: Scrapes Mainboard IPOs (and GMP when published) from InvestorGain.
    Uses header-driven column mapping so schema shifts (such as SEBI GMP column removal)
    never misalign Price, Size, Subscription, or Open/Close dates.
    """
    url = "https://www.investorgain.com/report/live-ipo-gmp/331/"
    headers = {
        "User-Agent": USER_AGENTS[0],
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Referer": "https://www.google.com/"
    }
    try:
        response = requests.get(url, headers=headers, timeout=getattr(Config, "SCRAPER_TIMEOUT", 30))
        if response.status_code != 200:
            logger.warning(f"InvestorGain returned HTTP {response.status_code}")
            return []
        soup = BeautifulSoup(response.text, "html.parser")
        table = soup.find("table")
        if not table:
            return []
        rows = table.find_all("tr")

        # Default legacy 9+ col map for headerless mocks (e.g. unit tests), updated dynamically if header row exists
        col_map = {"name": 0, "gmp": 1, "sub": 3, "price": 4, "size": 5, "lot": 6, "open": 7, "close": 8}
        results = []

        for row in rows:
            cells = [" ".join(c.get_text().split()) for c in row.find_all(["td", "th"])]
            if not cells:
                continue

            first_clean = re.sub(r"[^a-z]", "", cells[0].lower())
            if first_clean in ("name", "iponame", "company") and len(cells) >= 6:
                col_map = _parse_investorgain_header(cells)
                continue

            if len(cells) < 7:
                continue

            raw_name = cells[col_map["name"]].strip() if 0 <= col_map["name"] < len(cells) else ""
            if not raw_name or raw_name.lower() in ("h1", "h2", "name", "ipo name", "company"):
                continue
            if is_sme_or_excluded_ipo(raw_name):
                continue  # Filter out SME / NSE Emerge / InvIT / REIT issues (including SMEU/SMEO/SMEC badges)

            clean_name = _clean_investorgain_name(raw_name)
            if not clean_name:
                continue

            raw_gmp = cells[col_map["gmp"]] if 0 <= col_map["gmp"] < len(cells) else ""
            raw_sub = cells[col_map["sub"]] if 0 <= col_map["sub"] < len(cells) else ""
            raw_price = cells[col_map["price"]] if 0 <= col_map["price"] < len(cells) else ""
            raw_size = cells[col_map["size"]] if 0 <= col_map["size"] < len(cells) else ""
            raw_lot = cells[col_map["lot"]] if 0 <= col_map.get("lot", -1) < len(cells) else ""
            raw_open = cells[col_map["open"]] if 0 <= col_map["open"] < len(cells) else ""
            raw_close = cells[col_map["close"]] if 0 <= col_map["close"] < len(cells) else ""

            gmp_match = re.search(r"([+-]?₹?\s*[+-]?\d+(?:\.\d+)?)\s*\(([+-]?\d+(?:\.\d+)?)%\)", raw_gmp) if raw_gmp else None
            gmp_rs = _parse_currency(gmp_match.group(1)) if gmp_match else 0.0
            gmp_pct = float(gmp_match.group(2)) if gmp_match else 0.0

            p_match = re.search(r"([\d,]+)", raw_price)
            price_val = float(p_match.group(1).replace(",", "")) if p_match else 0.0

            lot_m = re.search(r"([\d,]+)", raw_lot)
            lot_qty = int(lot_m.group(1).replace(",", "")) if lot_m else 0
            if lot_qty > 0 and price_val > 0:
                lot_size_str = f"{lot_qty:,} Shares (₹{int(round(lot_qty * price_val)):,})"
            elif lot_qty > 0:
                lot_size_str = f"{lot_qty:,} Shares"
            else:
                lot_size_str = ""

            op = re.search(r"(\d+)\s*[-/]\s*([A-Za-z]{3})", raw_open)
            cl = re.search(r"(\d+)\s*[-/]\s*([A-Za-z]{3})", raw_close)
            start_date = f"{op.group(1)} {op.group(2)}" if op else "TBA"
            last_filing_date = f"{cl.group(1)} {cl.group(2)}" if cl else "TBA"
            date_range = f"{start_date} - {last_filing_date}" if start_date != "TBA" else "TBA"

            sub_match = re.search(r"(\d+(?:\.\d+)?x)", raw_sub, re.IGNORECASE)
            subscription = sub_match.group(1) if sub_match else ""
            ipo_size = raw_size.strip() if "cr" in raw_size.lower() else ""

            if is_sme_or_excluded_ipo(clean_name, lot_size=lot_size_str, price_upper=price_val):
                continue

            ipo_dict = {
                "name": clean_name,
                "type": "Mainboard",
                "price_band": f"₹{price_val:.0f}" if price_val else "TBA",
                "price_upper": price_val,
                "gmp_rs": gmp_rs,
                "gmp_percent": gmp_pct,
                "date_range": date_range,
                "start_date": start_date,
                "last_filing_date": last_filing_date,
                "closing_today": False,
                "status": "Upcoming",
                "est_listing": f"₹{price_val + gmp_rs:.0f} ({gmp_pct:.2f}%)" if price_val else "",
                "subscription": subscription,
                "ipo_size": ipo_size,
                "lot_size": lot_size_str,
                "source": "InvestorGain"
            }
            results.append(_recompute_ipo_status_and_closing(ipo_dict))

        return results
    except Exception as e:
        logger.warning(f"Error fetching from InvestorGain: {e}")
        return []


def fetch_mainboard_ipos_ipoguru() -> List[Dict]:
    """
    Scrapes Mainboard IPOs & GMP from IPOGuru (https://www.ipoguru.in/live-ipo-gmp).
    Also supports official IPOGuru REST API (https://www.ipoguru.in/api/v2/gmp?status=open)
    if IPOGURU_API_KEY is configured in Config or environment.
    Unblocked on datacenter/cloud runner IPs.
    """
    api_key = getattr(Config, "IPOGURU_API_KEY", "") or os.environ.get("IPOGURU_API_KEY", "")
    if api_key:
        try:
            api_url = "https://www.ipoguru.in/api/v2/gmp?status=open"
            headers = {"X-API-KEY": api_key, "Accept": "application/json"}
            res = requests.get(api_url, headers=headers, timeout=getattr(Config, "SCRAPER_TIMEOUT", 15))
            if res.status_code == 200:
                data = res.json()
                if data.get("success") and data.get("data"):
                    results = []
                    for item in data["data"]:
                        if item.get("type", "").lower() != "mainboard":
                            continue
                        gmp_info = item.get("gmp", {})
                        gmp_p = re.sub(r"[^\d.]", "", str(gmp_info.get("price", "0")))
                        gmp_rs = float(gmp_p) if gmp_p else 0.0
                        pct_s = re.sub(r"[^\d.]", "", str(gmp_info.get("percentage", "0")))
                        gmp_pct = float(pct_s) if pct_s else 0.0
                        est_p = float(gmp_info.get("estimated_listing_price", 0.0) or 0.0)
                        price_val = float(est_p - gmp_rs) if est_p and est_p > gmp_rs else 0.0

                        ipo_dict = {
                            "name": item.get("name", ""),
                            "type": "Mainboard",
                            "price_band": f"₹{price_val:.0f}" if price_val else "TBA",
                            "price_upper": price_val,
                            "gmp_rs": gmp_rs,
                            "gmp_percent": gmp_pct,
                            "date_range": "TBA",
                            "start_date": "TBA",
                            "last_filing_date": "TBA",
                            "closing_today": False,
                            "status": item.get("status", "Upcoming"),
                            "est_listing": f"₹{est_p:.0f} ({gmp_pct:.2f}%)" if est_p else ""
                        }
                        results.append(_recompute_ipo_status_and_closing(ipo_dict))
                    if results:
                        logger.info(f"Successfully retrieved {len(results)} Mainboard IPOs from IPOGuru Developer API.")
                        return results
        except Exception as e:
            logger.warning(f"IPOGuru Developer API failed, falling back to HTML scraper: {e}")

    # Fallback to IPOGuru HTML pages:
    # 1) /mainboard-ipos (Table 0: Pure Mainboard with full Price Bands, Sizes, Live Sub & Unofficial GMP)
    # 2) /live-ipo-gmp (Additional Mainboard GMP rows)
    headers = {
        "User-Agent": USER_AGENTS[0],
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Referer": "https://www.google.com/"
    }

    mainboard_results: List[Dict] = []
    try:
        resp_mb = requests.get("https://www.ipoguru.in/mainboard-ipos", headers=headers, timeout=getattr(Config, "SCRAPER_TIMEOUT", 20))
        if resp_mb.status_code == 200:
            soup_mb = BeautifulSoup(resp_mb.text, "html.parser")
            table_mb = soup_mb.find("table")
            if table_mb:
                hdrs = [" ".join(c.get_text().split()).lower() for c in table_mb.find("tr").find_all(["th", "td"])]
                if any("price" in h for h in hdrs) and any("date" in h for h in hdrs):
                    def _find_col(names: tuple[str, ...], default_idx: int) -> int:
                        for n in names:
                            for i, h in enumerate(hdrs):
                                if n in h:
                                    return i
                        return default_idx

                    idx_date = _find_col(("date",), 1)
                    idx_band = _find_col(("price",), 2)
                    idx_lot = _find_col(("lot",), 3)
                    idx_size = _find_col(("issue size", "size"), 4)
                    idx_gmp = _find_col(("gmp",), -1)
                    idx_sub = _find_col(("sub",), -1)

                    for row in table_mb.find_all("tr")[1:]:
                        cells = [" ".join(c.get_text().split()) for c in row.find_all(["td", "th"])]
                        if len(cells) < 5:
                            continue
                        raw_title = cells[0]
                        if re.search(r"\b(?:sme|invit|reit|ncd)\b", raw_title, re.IGNORECASE):
                            continue
                        clean_name = re.sub(r"\s+IPO\b.*$", "", raw_title, flags=re.IGNORECASE).strip()
                        clean_name = re.sub(r"\s*(?:Limited|Ltd\.?)\s*$", "", clean_name, flags=re.IGNORECASE).strip()
                        if not clean_name:
                            continue

                        date_cell = cells[idx_date] if 0 <= idx_date < len(cells) else ""
                        start_date, last_filing_date = _parse_dates(date_cell)
                        date_range = f"{start_date} - {last_filing_date}" if start_date != "TBA" else "TBA"

                        raw_band = cells[idx_band] if 0 <= idx_band < len(cells) else ""
                        price_val = _parse_price_band(raw_band)
                        band_nums = re.findall(r"(\d+(?:\.\d+)?)", raw_band.replace(",", ""))
                        if len(band_nums) >= 2:
                            price_band_fmt = f"₹{float(band_nums[0]):.0f} - ₹{float(band_nums[-1]):.0f}"
                        elif price_val:
                            price_band_fmt = f"₹{price_val:.0f}"
                        else:
                            price_band_fmt = "TBA"

                        lot_cell = cells[idx_lot] if 0 <= idx_lot < len(cells) else ""
                        lot_m = re.match(r"([\d,]+)\s*shares?\s*(₹[\d,]+)?", lot_cell, re.IGNORECASE)
                        if lot_m:
                            lot_qty = lot_m.group(1)
                            lot_amt = lot_m.group(2) or ""
                            lot_size_str = f"{lot_qty} Shares ({lot_amt})" if lot_amt else f"{lot_qty} Shares"
                        else:
                            lot_size_str = ""

                        size_cell = cells[idx_size] if 0 <= idx_size < len(cells) else ""
                        ipo_size = size_cell.strip() if "cr" in size_cell.lower() else ""

                        gmp_pct, gmp_rs = 0.0, 0.0
                        if 0 <= idx_gmp < len(cells):
                            raw_gmp_cell = cells[idx_gmp].replace("\u2212", "-")
                            gmp_pct_m = re.search(r"([+-]?\d+(?:\.\d+)?)%", raw_gmp_cell)
                            gmp_pct = float(gmp_pct_m.group(1)) if gmp_pct_m else 0.0
                            gmp_rs_m = re.search(r"([+-]?₹?\s*[+-]?\d+(?:\.\d+)?)", raw_gmp_cell)
                            gmp_rs = _parse_currency(gmp_rs_m.group(1)) if gmp_rs_m else 0.0

                        sub_cell = cells[idx_sub] if 0 <= idx_sub < len(cells) else ""
                        sub_m = re.search(r"(\d+(?:\.\d+)?x)", sub_cell, re.IGNORECASE)
                        subscription = sub_m.group(1) if sub_m else ""

                        if is_sme_or_excluded_ipo(clean_name, lot_size=lot_size_str, price_upper=price_val):
                            continue

                        ipo_dict = {
                            "name": clean_name,
                            "type": "Mainboard",
                            "price_band": price_band_fmt,
                            "price_upper": price_val,
                            "gmp_rs": gmp_rs,
                            "gmp_percent": gmp_pct,
                            "date_range": date_range,
                            "start_date": start_date,
                            "last_filing_date": last_filing_date,
                            "closing_today": False,
                            "status": "Upcoming",
                            "est_listing": f"₹{price_val + gmp_rs:.0f} ({gmp_pct:.2f}%)" if price_val else "",
                            "subscription": subscription,
                            "ipo_size": ipo_size,
                            "lot_size": lot_size_str,
                            "source": "IPOGuru"
                        }
                        mainboard_results.append(_recompute_ipo_status_and_closing(ipo_dict))
    except Exception as e:
        logger.debug(f"IPOGuru /mainboard-ipos optional fetch notice: {e}")

    url = "https://www.ipoguru.in/live-ipo-gmp"
    gmp_results: List[Dict] = []
    try:
        response = requests.get(url, headers=headers, timeout=getattr(Config, "SCRAPER_TIMEOUT", 20))
        if response.status_code != 200:
            logger.warning(f"IPOGuru returned HTTP {response.status_code}")
            return mainboard_results
        soup = BeautifulSoup(response.text, "html.parser")
        table = soup.find("table")
        if not table:
            return mainboard_results
        rows = table.find_all("tr")
        if not rows:
            return mainboard_results
        gmp_hdrs = [" ".join(c.get_text().split()).lower() for c in rows[0].find_all(["th", "td"])]
        if any("question" in h or "analysis" in h for h in gmp_hdrs) or not any("company" in h or "ipo" in h or "name" in h for h in gmp_hdrs):
            return mainboard_results
        for row in rows[1:]:
            cells = [" ".join(c.get_text().split()) for c in row.find_all(["td", "th"])]
            if len(cells) < 4:
                continue
            company_cell = cells[0]
            if re.search(r"\b(?:sme|emerge|invit|reit|ncd)\b", company_cell, re.IGNORECASE):
                continue

            date_match = re.search(
                r"(\d+\s+[A-Za-z]{3,9}\s*[-–to]+\s*\d+\s+[A-Za-z]{3,9}|\d+\s*[-–to]+\s*\d+\s+[A-Za-z]{3,9})",
                company_cell,
                re.IGNORECASE
            )
            if date_match:
                start_date, last_filing_date = _parse_dates(date_match.group(1))
            else:
                start_date, last_filing_date = ("TBA", "TBA")

            clean_name = re.sub(r"\s*(?:Mainboard|SME).*$", "", company_cell, flags=re.IGNORECASE)
            clean_name = re.sub(r"\s*IPO.*$", "", clean_name, flags=re.IGNORECASE).strip()
            clean_name = re.sub(r"\s*(?:Limited|Ltd\.?)\s*$", "", clean_name, flags=re.IGNORECASE).strip()
            if not clean_name:
                continue

            raw_price = cells[1]
            raw_gmp = cells[2]
            raw_pct = cells[3]

            price_val = _parse_price_band(raw_price)
            gmp_rs = _parse_currency(raw_gmp)
            pct_clean = re.sub(r"[^\d.\-]", "", raw_pct)
            try:
                gmp_pct = float(pct_clean) if pct_clean and pct_clean != "-" else 0.0
            except ValueError:
                gmp_pct = 0.0
            if gmp_pct == 0.0 and price_val > 0 and gmp_rs != 0:
                gmp_pct = round((gmp_rs / price_val) * 100, 2)
            date_range = f"{start_date} - {last_filing_date}" if start_date != "TBA" else "TBA"

            if is_sme_or_excluded_ipo(clean_name, price_upper=price_val):
                continue

            ipo_dict = {
                "name": clean_name,
                "type": "Mainboard",
                "price_band": f"₹{price_val:.0f}" if price_val else "TBA",
                "price_upper": price_val,
                "gmp_rs": gmp_rs,
                "gmp_percent": gmp_pct,
                "date_range": date_range,
                "start_date": start_date,
                "last_filing_date": last_filing_date,
                "closing_today": False,
                "status": "Upcoming",
                "est_listing": f"₹{price_val + gmp_rs:.0f} ({gmp_pct:.2f}%)" if price_val else "",
                "source": "IPOGuru"
            }
            gmp_results.append(_recompute_ipo_status_and_closing(ipo_dict))

        if mainboard_results and gmp_results:
            return _reconcile_ipo_lists([("IPOGuru", mainboard_results), ("IPOGuruGMP", gmp_results)])
        return mainboard_results or gmp_results
    except Exception as e:
        logger.warning(f"Error fetching from IPOGuru: {e}")
        return mainboard_results


def _format_price_band_str(raw_band: str, price_upper: float) -> str:
    """Format a price band string cleanly as '₹134 - ₹142' or '₹142'."""
    nums = re.findall(r"(\d+(?:\.\d+)?)", (raw_band or "").replace(",", ""))
    if len(nums) >= 2 and float(nums[0]) != float(nums[-1]):
        return f"₹{float(nums[0]):g} - ₹{float(nums[-1]):g}"
    if price_upper:
        return f"₹{price_upper:g}"
    return "TBA"


def _strip_common_ipo_name(raw_name: str) -> str:
    """Normalize raw company title by stripping exchange/status tags and Limited/Ltd suffixes."""
    cleaned = _clean_text(raw_name)
    cleaned = re.sub(r"\([^)]*(?:SME|Emerge|BSE|NSE)[^)]*\)", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"\s+(?:CLOSING TODAY|Closes today|LISTING TODAY|ALLOTMENT OUT|DRAFT|OPEN|CLOSED|UPCOMING|LIVE)\b.*$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s+(?:Mainboard|BSE\s*&\s*NSE|BSE,NSE|BSE|NSE)\b.*$", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+IPO\b.*$", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*(?:Limited|Ltd\.?)\s*$", "", cleaned, flags=re.IGNORECASE)
    return cleaned.strip(" -–—·")


def fetch_mainboard_ipos_ipoguide() -> List[Dict]:
    """
    Scrape live Mainboard IPOs & real-time unofficial GMP from IPOGuide:
      1) https://www.ipoguide.in/mainboard-ipo.php (Mainboard calendar, dates, price bands, lot, subscription)
      2) https://www.ipoguide.in/gmp.php (Live timestamped unofficial GMP table)
    """
    headers = {
        "User-Agent": USER_AGENTS[0],
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Referer": "https://www.google.com/",
    }
    timeout = getattr(Config, "SCRAPER_TIMEOUT", 20)
    mb_items: List[Dict] = []
    gmp_items: List[Dict] = []

    # 1. Pure Mainboard schedule page
    try:
        r_mb = requests.get("https://www.ipoguide.in/mainboard-ipo.php", headers=headers, timeout=timeout)
        if r_mb.status_code == 200:
            soup = BeautifulSoup(r_mb.text, "html.parser")
            table = soup.find("table")
            if table and table.find("tr"):
                hdrs = [" ".join(c.get_text().split()).lower() for c in table.find("tr").find_all(["th", "td"])]
                if any("company" in h or "ipo" in h for h in hdrs) and any("open" in h or "price" in h for h in hdrs):
                    def _col(names: tuple[str, ...], default: int) -> int:
                        for i, h in enumerate(hdrs):
                            if any(n in h for n in names):
                                return i
                        return default

                    i_name = _col(("company", "ipo"), 0)
                    i_open = _col(("open",), 1)
                    i_close = _col(("close",), 2)
                    i_price = _col(("price",), 3)
                    i_lot = _col(("lot",), 5)
                    i_sub = _col(("sub",), 6)

                    for row in table.find_all("tr")[1:]:
                        cells = [_clean_text(c.get_text(" ", strip=True)) for c in row.find_all(["td", "th"])]
                        if len(cells) <= max(i_name, i_close, i_price):
                            continue
                        raw_name = cells[i_name]
                        if re.search(r"\b(?:sme|emerge|invit|reit|ncd)\b", raw_name, re.IGNORECASE):
                            continue
                        clean_name = _strip_common_ipo_name(raw_name)
                        if not clean_name:
                            continue

                        open_s, _ = _parse_dates(cells[i_open] if i_open < len(cells) else "")
                        _, close_s = _parse_dates(cells[i_close] if i_close < len(cells) else "")
                        if open_s != "TBA" and close_s != "TBA":
                            date_range = f"{open_s} - {close_s}"
                        elif close_s != "TBA":
                            date_range = close_s
                        else:
                            date_range = "TBA"

                        raw_price = cells[i_price] if i_price < len(cells) else ""
                        price_val = _parse_price_band(raw_price)
                        price_band_fmt = _format_price_band_str(raw_price, price_val)

                        lot_raw = cells[i_lot] if 0 <= i_lot < len(cells) else ""
                        lot_qty_clean = re.sub(r"[^\d]", "", lot_raw)
                        lot_size_str = ""
                        if lot_qty_clean:
                            qty_int = int(lot_qty_clean)
                            amt_str = f" (₹{int(round(qty_int * price_val)):,})" if price_val else ""
                            lot_size_str = f"{qty_int:,} Shares{amt_str}"

                        sub_raw = cells[i_sub] if 0 <= i_sub < len(cells) else ""
                        sub_m = re.search(r"(\d+(?:\.\d+)?x)", sub_raw, re.IGNORECASE)
                        subscription = sub_m.group(1) if sub_m else ""

                        if is_sme_or_excluded_ipo(clean_name, lot_size=lot_size_str, price_upper=price_val):
                            continue

                        mb_items.append(_recompute_ipo_status_and_closing({
                            "name": clean_name,
                            "type": "Mainboard",
                            "price_band": price_band_fmt,
                            "price_upper": price_val,
                            "gmp_rs": 0.0,
                            "gmp_percent": 0.0,
                            "date_range": date_range,
                            "start_date": open_s,
                            "last_filing_date": close_s,
                            "closing_today": False,
                            "status": "Upcoming",
                            "est_listing": "",
                            "subscription": subscription,
                            "lot_size": lot_size_str,
                            "source": "IPOGuide",
                        }))
    except Exception as e:
        logger.debug(f"IPOGuide /mainboard-ipo.php notice: {e}")

    # 2. Live unofficial GMP table
    try:
        r_gmp = requests.get("https://www.ipoguide.in/gmp.php", headers=headers, timeout=timeout)
        if r_gmp.status_code == 200:
            soup = BeautifulSoup(r_gmp.text, "html.parser")
            table = soup.find("table")
            if table and table.find("tr"):
                hdrs = [" ".join(c.get_text().split()).lower() for c in table.find("tr").find_all(["th", "td"])]
                if any("gmp" in h for h in hdrs) and any("price" in h for h in hdrs):
                    def _gcol(names: tuple[str, ...], default: int) -> int:
                        for i, h in enumerate(hdrs):
                            if any(n in h for n in names):
                                return i
                        return default

                    i_name = _gcol(("ipo", "company"), 0)
                    i_price = _gcol(("price band", "price"), 1)
                    i_gmp = _gcol(("gmp",), 2)
                    i_est = _gcol(("est. listing", "listing"), 3)
                    i_lot = _gcol(("lot",), 4)

                    for row in table.find_all("tr")[1:]:
                        cells = [_clean_text(c.get_text(" ", strip=True)) for c in row.find_all(["td", "th"])]
                        if len(cells) <= max(i_name, i_price, i_gmp):
                            continue
                        raw_name = cells[i_name]
                        if re.search(r"\b(?:sme|emerge|invit|reit|ncd)\b", raw_name, re.IGNORECASE):
                            continue
                        clean_name = _strip_common_ipo_name(raw_name)
                        if not clean_name:
                            continue

                        raw_price = cells[i_price]
                        price_val = _parse_price_band(raw_price)
                        price_band_fmt = _format_price_band_str(raw_price, price_val)

                        lot_raw = cells[i_lot] if 0 <= i_lot < len(cells) else ""
                        lot_qty_clean = re.sub(r"[^\d]", "", lot_raw)
                        lot_size_str = ""
                        if lot_qty_clean:
                            qty_int = int(lot_qty_clean)
                            amt_str = f" (₹{int(round(qty_int * price_val)):,})" if price_val else ""
                            lot_size_str = f"{qty_int:,} Shares{amt_str}"

                        if is_sme_or_excluded_ipo(clean_name, lot_size=lot_size_str, price_upper=price_val):
                            continue

                        gmp_cell = cells[i_gmp].replace("\u2212", "-")
                        pct_m = re.search(r"([+-]?\d+(?:\.\d+)?)\s*%", gmp_cell)
                        gmp_pct = float(pct_m.group(1)) if pct_m else 0.0
                        # Parse Rupee GMP strictly from the leading token before any timestamp like '24 Dec, 09:34'
                        prefix_gmp = gmp_cell.split("%")[0] if "%" in gmp_cell else gmp_cell
                        prefix_gmp = re.sub(r"\([^)]*\)", "", prefix_gmp).strip()
                        rs_m = re.match(r"^\s*([+-]?\s*₹?\s*[+-]?\d+(?:\.\d+)?)", prefix_gmp)
                        gmp_rs = _parse_currency(rs_m.group(1)) if rs_m else 0.0
                        if gmp_pct == 0.0 and price_val > 0 and gmp_rs != 0.0:
                            gmp_pct = round((gmp_rs / price_val) * 100, 2)

                        est_raw = cells[i_est] if 0 <= i_est < len(cells) else ""
                        est_listing = f"{est_raw} ({gmp_pct:+.2f}%)" if est_raw and est_raw != "-" else ""

                        gmp_items.append(_recompute_ipo_status_and_closing({
                            "name": clean_name,
                            "type": "Mainboard",
                            "price_band": price_band_fmt,
                            "price_upper": price_val,
                            "gmp_rs": gmp_rs,
                            "gmp_percent": gmp_pct,
                            "date_range": "TBA",
                            "start_date": "TBA",
                            "last_filing_date": "TBA",
                            "closing_today": False,
                            "status": "Upcoming",
                            "est_listing": est_listing,
                            "lot_size": lot_size_str,
                            "source": "IPOGuide",
                        }))
    except Exception as e:
        logger.debug(f"IPOGuide /gmp.php notice: {e}")

    if mb_items and gmp_items:
        # Keep Mainboard items (with real dates) and attach live unofficial GMP from gmp_items;
        # also keep upcoming draft Mainboard IPOs listed on gmp.php.
        reconciled = _reconcile_ipo_lists([("IPOGuide", mb_items), ("IPOGuideGMP", gmp_items)])
        for item in reconciled:
            item["source"] = "IPOGuide"
        return reconciled
    return mb_items or gmp_items


def fetch_mainboard_ipos_ipomaster() -> List[Dict]:
    """
    Scrape Mainboard IPOs & live unofficial GMP from IPOMaster:
      1) https://ipomaster.net/ipo-gmp (Live Rupee GMP, % GMP, Est. listing, Price, Size, Dates)
      2) https://ipomaster.net/all-ipos?type=mainboard (Mainboard calendar & full price bands)
      3) https://ipomaster.net/ (Homepage open/closing table with Lot sizes)
    """
    headers = {
        "User-Agent": USER_AGENTS[0],
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Referer": "https://www.google.com/",
    }
    timeout = getattr(Config, "SCRAPER_TIMEOUT", 20)
    gmp_items: List[Dict] = []
    mb_items: List[Dict] = []
    home_items: List[Dict] = []

    # 1. /ipo-gmp table
    try:
        r_gmp = requests.get("https://ipomaster.net/ipo-gmp", headers=headers, timeout=timeout)
        if r_gmp.status_code == 200:
            soup = BeautifulSoup(r_gmp.text, "html.parser")
            table = soup.find("table")
            if table and table.find("tr"):
                hdrs = [" ".join(c.get_text().split()).lower() for c in table.find("tr").find_all(["th", "td"])]
                if any("ipo" in h for h in hdrs) and any("gmp" in h for h in hdrs):
                    def _col(names: tuple[str, ...], default: int) -> int:
                        for i, h in enumerate(hdrs):
                            if h in names or any(n in h for n in names):
                                return i
                        return default

                    i_name = _col(("ipo", "company"), 0)
                    i_gmp = 1
                    i_pct = 2
                    for idx_h, h in enumerate(hdrs):
                        if h == "gmp":
                            i_gmp = idx_h
                        elif "gmp %" in h or "gmp%" in h:
                            i_pct = idx_h
                    i_est = _col(("est. listing", "listing"), 3)
                    i_sub = _col(("sub",), 5)
                    i_price = _col(("price",), 6)
                    i_size = _col(("size",), 7)
                    i_dates = _col(("date",), 8)

                    for row in table.find_all("tr")[1:]:
                        cells = [_clean_text(c.get_text(" ", strip=True)) for c in row.find_all(["td", "th"])]
                        if len(cells) <= max(i_name, i_gmp, i_price):
                            continue
                        raw_name = cells[i_name]
                        if re.search(r"\b(?:sme|emerge|invit|reit|ncd)\b", raw_name, re.IGNORECASE) and "mainboard" not in raw_name.lower():
                            continue
                        clean_name = _strip_common_ipo_name(raw_name)
                        if not clean_name:
                            continue

                        raw_price = cells[i_price] if i_price < len(cells) else ""
                        price_val = _parse_price_band(raw_price)
                        price_band_fmt = _format_price_band_str(raw_price, price_val)

                        gmp_rs = _parse_currency(cells[i_gmp]) if i_gmp < len(cells) else 0.0
                        pct_str = cells[i_pct].replace("\u2212", "-") if i_pct < len(cells) else ""
                        pct_m = re.search(r"([+-]?\d+(?:\.\d+)?)\s*%", pct_str)
                        gmp_pct = float(pct_m.group(1)) if pct_m else 0.0
                        if gmp_pct == 0.0 and price_val > 0 and gmp_rs != 0.0:
                            gmp_pct = round((gmp_rs / price_val) * 100, 2)

                        dates_raw = cells[i_dates] if i_dates < len(cells) else ""
                        start_d, end_d = _parse_dates(dates_raw)
                        date_range = f"{start_d} - {end_d}" if start_d != "TBA" else "TBA"

                        sub_raw = cells[i_sub] if i_sub < len(cells) else ""
                        sub_m = re.search(r"(\d+(?:\.\d+)?x)", sub_raw, re.IGNORECASE)
                        subscription = sub_m.group(1) if sub_m else ""

                        size_raw = cells[i_size] if i_size < len(cells) else ""
                        ipo_size = size_raw if "cr" in size_raw.lower() else ""

                        est_raw = cells[i_est] if i_est < len(cells) else ""
                        est_listing = f"{est_raw} ({gmp_pct:+.2f}%)" if est_raw and est_raw not in ("-", "—") else ""

                        if is_sme_or_excluded_ipo(clean_name, price_upper=price_val):
                            continue

                        gmp_items.append(_recompute_ipo_status_and_closing({
                            "name": clean_name,
                            "type": "Mainboard",
                            "price_band": price_band_fmt,
                            "price_upper": price_val,
                            "gmp_rs": gmp_rs,
                            "gmp_percent": gmp_pct,
                            "date_range": date_range,
                            "start_date": start_d,
                            "last_filing_date": end_d,
                            "closing_today": False,
                            "status": "Upcoming",
                            "est_listing": est_listing,
                            "subscription": subscription,
                            "ipo_size": ipo_size,
                            "source": "IPOMaster",
                        }))
    except Exception as e:
        logger.debug(f"IPOMaster /ipo-gmp notice: {e}")

    # 2. /all-ipos?type=mainboard table (full Mainboard price bands, issue sizes & extra active rows)
    try:
        r_mb = requests.get("https://ipomaster.net/all-ipos?type=mainboard", headers=headers, timeout=timeout)
        if r_mb.status_code == 200:
            soup = BeautifulSoup(r_mb.text, "html.parser")
            table = soup.find("table")
            if table and table.find("tr"):
                hdrs = [" ".join(c.get_text().split()).lower() for c in table.find("tr").find_all(["th", "td"])]
                if any("company" in h for h in hdrs) and any("price" in h for h in hdrs):
                    for row in table.find_all("tr")[1:]:
                        cells = [_clean_text(c.get_text(" ", strip=True)) for c in row.find_all(["td", "th"])]
                        if len(cells) < 6:
                            continue
                        raw_name = cells[0]
                        if re.search(r"\b(?:sme|emerge|invit|reit|ncd)\b", raw_name, re.IGNORECASE) and "mainboard" not in raw_name.lower():
                            continue
                        clean_name = _strip_common_ipo_name(raw_name)
                        if not clean_name:
                            continue

                        start_d, end_d = _parse_dates(cells[1])
                        date_range = f"{start_d} - {end_d}" if start_d != "TBA" else "TBA"
                        raw_price = cells[2]
                        price_val = _parse_price_band(raw_price)
                        price_band_fmt = _format_price_band_str(raw_price, price_val)
                        ipo_size = cells[3] if "cr" in cells[3].lower() else ""
                        sub_m = re.search(r"(\d+(?:\.\d+)?x)", cells[4], re.IGNORECASE)
                        subscription = sub_m.group(1) if sub_m else ""

                        gmp_cell = cells[5].replace("\u2212", "-")
                        pct_m = re.search(r"([+-]?\d+(?:\.\d+)?)\s*%", gmp_cell)
                        gmp_pct = float(pct_m.group(1)) if pct_m else 0.0
                        gmp_rs = round((gmp_pct / 100.0) * price_val, 2) if (price_val > 0 and gmp_pct != 0.0) else 0.0

                        if is_sme_or_excluded_ipo(clean_name, price_upper=price_val):
                            continue

                        mb_items.append(_recompute_ipo_status_and_closing({
                            "name": clean_name,
                            "type": "Mainboard",
                            "price_band": price_band_fmt,
                            "price_upper": price_val,
                            "gmp_rs": gmp_rs,
                            "gmp_percent": gmp_pct,
                            "date_range": date_range,
                            "start_date": start_d,
                            "last_filing_date": end_d,
                            "closing_today": False,
                            "status": "Upcoming",
                            "est_listing": f"₹{price_val + gmp_rs:.0f} ({gmp_pct:+.2f}%)" if price_val and gmp_rs else "",
                            "subscription": subscription,
                            "ipo_size": ipo_size,
                            "source": "IPOMaster",
                        }))
    except Exception as e:
        logger.debug(f"IPOMaster /all-ipos?type=mainboard notice: {e}")

    # 3. Homepage Table 0 (Live Open/Closing Mainboard IPOs with exact GMP & Lot Size)
    try:
        r_home = requests.get("https://ipomaster.net/", headers=headers, timeout=timeout)
        if r_home.status_code == 200:
            soup = BeautifulSoup(r_home.text, "html.parser")
            table = soup.find("table")
            if table and table.find("tr"):
                hdrs = [" ".join(c.get_text().split()).lower() for c in table.find("tr").find_all(["th", "td"])]
                if any("company" in h for h in hdrs) and any("gmp" in h for h in hdrs) and any("lot" in h for h in hdrs):
                    for row in table.find_all("tr")[1:]:
                        cells = [_clean_text(c.get_text(" ", strip=True)) for c in row.find_all(["td", "th"])]
                        if len(cells) < 8:
                            continue
                        clean_name = _strip_common_ipo_name(cells[0])
                        if not clean_name:
                            continue
                        start_d, end_d = _parse_dates(cells[1])
                        date_range = f"{start_d} - {end_d}" if start_d != "TBA" else "TBA"
                        price_val = _parse_price_band(cells[2])
                        price_band_fmt = _format_price_band_str(cells[2], price_val)
                        lot_qty = re.sub(r"[^\d,]", "", cells[3])
                        min_inv = cells[4] if "₹" in cells[4] else ""
                        lot_size_str = f"{lot_qty} Shares ({min_inv})" if lot_qty and min_inv else (f"{lot_qty} Shares" if lot_qty else "")

                        if is_sme_or_excluded_ipo(clean_name, lot_size=lot_size_str, price_upper=price_val):
                            continue

                        gmp_cell = cells[5].replace("\u2212", "-")
                        pct_m = re.search(r"([+-]?\d+(?:\.\d+)?)\s*%", gmp_cell)
                        gmp_pct = float(pct_m.group(1)) if pct_m else 0.0
                        prefix_gmp = gmp_cell.split("%")[0]
                        rs_m = re.search(r"([+-]?\s*₹?\s*[+-]?\d+(?:\.\d+)?)", prefix_gmp)
                        gmp_rs = _parse_currency(rs_m.group(1)) if rs_m else 0.0
                        sub_m = re.search(r"(\d+(?:\.\d+)?x)", cells[6], re.IGNORECASE)
                        subscription = sub_m.group(1) if sub_m else ""
                        ipo_size = cells[7] if "cr" in cells[7].lower() else ""

                        home_items.append(_recompute_ipo_status_and_closing({
                            "name": clean_name,
                            "type": "Mainboard",
                            "price_band": price_band_fmt,
                            "price_upper": price_val,
                            "gmp_rs": gmp_rs,
                            "gmp_percent": gmp_pct,
                            "date_range": date_range,
                            "start_date": start_d,
                            "last_filing_date": end_d,
                            "closing_today": False,
                            "status": "Upcoming",
                            "est_listing": f"₹{price_val + gmp_rs:.0f} ({gmp_pct:+.2f}%)" if price_val else "",
                            "subscription": subscription,
                            "ipo_size": ipo_size,
                            "lot_size": lot_size_str,
                            "source": "IPOMaster",
                        }))
    except Exception as e:
        logger.debug(f"IPOMaster homepage notice: {e}")

    batches = []
    if gmp_items:
        batches.append(("IPOMasterGMP", gmp_items))
    if home_items:
        batches.append(("IPOMasterHome", home_items))
    if mb_items:
        batches.append(("IPOMasterMainboard", mb_items))
    if not batches:
        return []
    reconciled = _reconcile_ipo_lists(batches)
    for item in reconciled:
        item["source"] = "IPOMaster"
    return reconciled


def fetch_mainboard_ipos_alphave() -> List[Dict]:
    """
    Scrape live Mainboard IPOs & 20-minute unofficial GMP quotes from Alphave
    (https://www.alphave.in/ipo/gmp). Parses both Active/Open (Table 0) and Upcoming (Table 1)
    tables while strictly filtering out SME / InvIT / REIT / NCD issues.
    """
    url = "https://www.alphave.in/ipo/gmp"
    headers = {
        "User-Agent": USER_AGENTS[0],
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Referer": "https://www.google.com/",
    }
    timeout = getattr(Config, "SCRAPER_TIMEOUT", 20)
    results: List[Dict] = []

    try:
        resp = requests.get(url, headers=headers, timeout=timeout)
        if resp.status_code != 200:
            logger.warning(f"Alphave returned HTTP {resp.status_code}")
            return []
        soup = BeautifulSoup(resp.text, "html.parser")
        for table in soup.find_all("table"):
            rows = table.find_all("tr")
            if len(rows) < 2:
                continue
            hdrs = [_clean_text(c.get_text(" ", strip=True)).lower() for c in rows[0].find_all(["th", "td"])]
            if not (any("company" in h for h in hdrs) and any("gmp" in h for h in hdrs) and any("price" in h for h in hdrs)):
                continue

            def _acol(names: tuple[str, ...], default: int) -> int:
                for n in names:
                    for i, h in enumerate(hdrs):
                        if n in h:
                            return i
                return default

            i_name = _acol(("company", "ipo"), 0)
            i_dates = _acol(("bidding date", "issue date", "date"), 1)
            i_price = _acol(("price band", "price"), 2)
            i_min = _acol(("min invest", "lot"), 3)
            i_size = _acol(("issue size", "size"), 4)
            i_gmp = _acol(("gmp",), 5)
            i_sub = _acol(("subscription", "sub"), -1)

            for row in rows[1:]:
                cells = [_clean_text(c.get_text(" ", strip=True)) for c in row.find_all(["td", "th"])]
                if len(cells) <= max(i_name, i_price, i_gmp):
                    continue
                raw_name = cells[i_name]
                if re.search(r"\b(?:sme|emerge|invit|reit|ncd)\b", raw_name, re.IGNORECASE) and "mainboard" not in raw_name.lower():
                    continue
                clean_name = _strip_common_ipo_name(raw_name)
                if not clean_name:
                    continue

                raw_dates = cells[i_dates] if 0 <= i_dates < len(cells) else ""
                range_m = re.search(
                    r"(\d{1,2}\s+[A-Za-z]{3,9}\s*[–\-→]+\s*\d{1,2}\s+[A-Za-z]{3,9}(?:\s+20\d{2})?)",
                    raw_dates,
                    re.IGNORECASE,
                )
                start_d, end_d = _parse_dates(range_m.group(1) if range_m else raw_dates)
                date_range = f"{start_d} - {end_d}" if start_d != "TBA" else "TBA"

                raw_price = cells[i_price] if 0 <= i_price < len(cells) else ""
                price_val = _parse_price_band(raw_price)
                price_band_fmt = _format_price_band_str(raw_price, price_val)

                lot_cell = cells[i_min] if 0 <= i_min < len(cells) else ""
                sh_m = re.search(r"([\d,]+)\s*sh", lot_cell, re.IGNORECASE)
                amt_m = re.search(r"(₹[\d,]+)", lot_cell)
                if sh_m and amt_m:
                    lot_size_str = f"{sh_m.group(1)} Shares ({amt_m.group(1)})"
                elif sh_m:
                    lot_size_str = f"{sh_m.group(1)} Shares"
                else:
                    lot_size_str = ""

                if is_sme_or_excluded_ipo(clean_name, lot_size=lot_size_str, price_upper=price_val):
                    continue

                size_raw = cells[i_size] if 0 <= i_size < len(cells) else ""
                ipo_size = size_raw if "cr" in size_raw.lower() else ""

                gmp_cell = cells[i_gmp].replace("\u2212", "-")
                pct_m = re.search(r"([+-]?\s*\d+(?:\.\d+)?)\s*%", gmp_cell)
                gmp_pct = float(re.sub(r"\s+", "", pct_m.group(1))) if pct_m else 0.0
                prefix_gmp = gmp_cell.split("%")[0]
                # Remove trailing pct token inside prefix (e.g. '₹15 + 10.6 ')
                rs_part = re.match(r"^\s*([+-]?\s*₹?\s*[+-]?\d+(?:\.\d+)?)", prefix_gmp)
                gmp_rs = _parse_currency(rs_part.group(1)) if rs_part else 0.0
                if gmp_pct == 0.0 and price_val > 0 and gmp_rs != 0.0:
                    gmp_pct = round((gmp_rs / price_val) * 100, 2)

                sub_raw = cells[i_sub] if (0 <= i_sub < len(cells)) else ""
                sub_m = re.search(r"(\d+(?:\.\d+)?)\s*[x×]", sub_raw, re.IGNORECASE)
                subscription = f"{float(sub_m.group(1)):.2f}x" if sub_m else ""

                results.append(_recompute_ipo_status_and_closing({
                    "name": clean_name,
                    "type": "Mainboard",
                    "price_band": price_band_fmt,
                    "price_upper": price_val,
                    "gmp_rs": gmp_rs,
                    "gmp_percent": gmp_pct,
                    "date_range": date_range,
                    "start_date": start_d,
                    "last_filing_date": end_d,
                    "closing_today": False,
                    "status": "Upcoming",
                    "est_listing": f"₹{price_val + gmp_rs:g} ({gmp_pct:+.2f}%)" if price_val else "",
                    "subscription": subscription,
                    "ipo_size": ipo_size,
                    "lot_size": lot_size_str,
                    "source": "Alphave",
                }))
    except Exception as e:
        logger.debug(f"Alphave fetch notice: {e}")

    return results


def _canonical_ipo_key(name: str) -> str:
    """
    Build a canonical lowercase alphanumeric key for cross-source IPO matching.
    Unifies variations like 'TMC Transformers India' vs 'Tmc Transformers (India)',
    'Oravel Stays (OYO)' vs 'Oravel Stays (OYO', and 'Forging' vs 'Forgings'.
    """
    cleaned = re.sub(r"\([^)]*(?:\)|$)", " ", name.lower())
    cleaned = re.sub(r"\b(?:limited|ltd|india|industries|ipo|sme|mainboard|emerge)\b", " ", cleaned)
    tokens = [
        (tok[:-1] if len(tok) > 4 and tok.endswith("s") else tok)
        for tok in re.findall(r"[a-z0-9]+", cleaned)
    ]
    key = "".join(tokens)
    if len(key) < 4:
        key = re.sub(r"[^a-z0-9]", "", name.lower())
    return key


def _reconcile_ipo_lists(source_batches: List[tuple[str, List[Dict]]]) -> List[Dict]:
    """
    Reconcile Mainboard IPO records across multiple live unofficial-GMP sources.
    - Combines coverage so upcoming/active IPOs missing from one site are captured from others.
    - Preserves full price band ranges (e.g. '₹625 - ₹657') when available.
    - Survives SEBI advisory blanking: if one site stops publishing GMP (0 / '--'),
      retains live unofficial GMP from any active source that still reports it.
    - Enriches records with live official subscription multiples (e.g. '2.35x').
    """
    merged: Dict[str, Dict] = {}
    order: List[str] = []

    for source_name, batch in source_batches:
        for raw_item in batch or []:
            item = dict(raw_item)
            name = item.get("name", "").strip()
            if not name:
                continue
            # Defense-in-depth Mainboard filter (excludes SME, NSE Emerge, InvIT, REIT, NCD & SME lot sizes)
            if is_sme_or_excluded_ipo(
                name,
                issue_type=item.get("type", ""),
                lot_size=item.get("lot_size", ""),
                price_upper=float(item.get("price_upper") or 0.0),
            ):
                continue

            key = _canonical_ipo_key(name)
            if not key:
                continue

            if key not in merged:
                item.setdefault("gmp_sources", [source_name] if (item.get("gmp_rs", 0) != 0 or item.get("gmp_percent", 0) != 0) else [])
                merged[key] = item
                order.append(key)
                continue

            existing = merged[key]

            # 1. Prefer full Price Band range ('₹625 - ₹657') over single upper price ('₹657')
            ex_pb = existing.get("price_band", "TBA")
            new_pb = item.get("price_band", "TBA")
            ex_has_range = ("-" in ex_pb or " to " in ex_pb.lower()) and ex_pb != "TBA"
            new_has_range = ("-" in new_pb or " to " in new_pb.lower()) and new_pb != "TBA"
            if (new_has_range and not ex_has_range) or (ex_pb in ("", "TBA") and new_pb not in ("", "TBA")):
                existing["price_band"] = new_pb
            if not existing.get("price_upper") and item.get("price_upper"):
                existing["price_upper"] = item["price_upper"]

            # 2. Prefer verified multi-day date window over single date / TBA
            ex_s, ex_e = existing.get("start_date", "TBA"), existing.get("last_filing_date", "TBA")
            new_s, new_e = item.get("start_date", "TBA"), item.get("last_filing_date", "TBA")
            ex_date_score = (2 if (ex_s != "TBA" and ex_e != "TBA" and ex_s != ex_e) else (1 if ex_e != "TBA" else 0))
            new_date_score = (2 if (new_s != "TBA" and new_e != "TBA" and new_s != new_e) else (1 if new_e != "TBA" else 0))
            if new_date_score > ex_date_score:
                existing["start_date"] = new_s
                existing["last_filing_date"] = new_e
                existing["date_range"] = item.get("date_range", f"{new_s} - {new_e}")

            # 3. Unofficial GMP: keep non-zero unofficial GMP if existing is 0 (SEBI blanking fallback)
            ex_has_gmp = existing.get("gmp_percent", 0.0) != 0.0 or existing.get("gmp_rs", 0.0) != 0.0
            new_has_gmp = item.get("gmp_percent", 0.0) != 0.0 or item.get("gmp_rs", 0.0) != 0.0
            if new_has_gmp:
                sources_list = existing.setdefault("gmp_sources", [])
                if source_name not in sources_list:
                    sources_list.append(source_name)
                if not ex_has_gmp:
                    existing["gmp_rs"] = item.get("gmp_rs", 0.0)
                    existing["gmp_percent"] = item.get("gmp_percent", 0.0)
                    if item.get("est_listing"):
                        existing["est_listing"] = item["est_listing"]

            # 4. Enrich with official subscription (total & QIB/HNI/Retail), issue size & lot size if missing
            for sub_field in ("subscription", "sub_qib", "sub_hni", "sub_retail", "ipo_size", "lot_size"):
                if not existing.get(sub_field) and item.get(sub_field):
                    existing[sub_field] = item[sub_field]
            if existing.get("price_band") == "₹0":
                existing["price_band"] = "TBA"

    reconciled = []
    for k in order:
        rec = _recompute_ipo_status_and_closing(merged[k])
        if rec.get("price_band") == "₹0":
            rec["price_band"] = "TBA"
        reconciled.append(rec)
    return reconciled


def get_all_mainboard_ipos() -> List[Dict]:
    """
    Master function: Fetches Mainboard IPOs & Unofficial GMP concurrently across
    multiple live sources (IPOGuide, IPOMaster, IPOGuru, InvestorGain, IPOWatch),
    reconciles records (protecting against missing upcoming IPOs, SME leakage, or
    single-site SEBI GMP blanking), and falls back to resilient local cache with
    dynamic calendar-date recomputation.
    """
    import json
    from datetime import timezone
    from concurrent.futures import ThreadPoolExecutor

    cache_file = Config.DATA_DIR / "cached_mainboard_ipos.json"

    # Fetch all 6 live IPO sources + live category subscription breakdown concurrently
    source_results: Dict[str, List[Dict]] = {
        "IPOGuide": [],
        "Alphave": [],
        "IPOMaster": [],
        "IPOGuru": [],
        "InvestorGain": [],
        "IPOWatch": [],
    }
    sub_breakdown: Dict[str, Dict[str, str]] = {}
    with ThreadPoolExecutor(max_workers=7) as executor:
        futures = {
            "IPOGuide": executor.submit(fetch_mainboard_ipos_ipoguide),
            "Alphave": executor.submit(fetch_mainboard_ipos_alphave),
            "IPOMaster": executor.submit(fetch_mainboard_ipos_ipomaster),
            "InvestorGain": executor.submit(fetch_mainboard_ipos_investorgain),
            "IPOGuru": executor.submit(fetch_mainboard_ipos_ipoguru),
            "IPOWatch": executor.submit(fetch_mainboard_ipos_ipowatch),
        }
        sub_future = executor.submit(fetch_live_subscription_breakdown)
        for name, fut in futures.items():
            try:
                source_results[name] = fut.result(timeout=getattr(Config, "SCRAPER_TIMEOUT", 30)) or []
            except Exception as e:
                logger.warning(f"Concurrent scrape error for {name}: {e}")
                source_results[name] = []
        try:
            sub_breakdown = sub_future.result(timeout=getattr(Config, "SCRAPER_TIMEOUT", 30)) or {}
        except Exception as e:
            logger.debug(f"Subscription breakdown future error: {e}")

    # Ordered reconciliation: IPOGuide, Alphave & IPOMaster lead with live unofficial GMP, true dates & full bands;
    # IPOGuru, InvestorGain & IPOWatch enrich upcoming breadth, lot sizes & live subscription.
    ipos = _reconcile_ipo_lists([
        ("IPOGuide", source_results["IPOGuide"]),
        ("Alphave", source_results["Alphave"]),
        ("IPOMaster", source_results["IPOMaster"]),
        ("IPOGuru", source_results["IPOGuru"]),
        ("InvestorGain", source_results["InvestorGain"]),
        ("IPOWatch", source_results["IPOWatch"]),
    ])

    # Merge live QIB / HNI (NII) / Retail (RII) subscription multipliers onto reconciled Mainboard IPOs
    if ipos and sub_breakdown:
        for ipo in ipos:
            s_data = sub_breakdown.get(_canonical_ipo_key(ipo.get("name", "")))
            if not s_data:
                continue
            for sf in ("sub_qib", "sub_hni", "sub_retail"):
                if s_data.get(sf):
                    ipo[sf] = s_data[sf]
            if not ipo.get("subscription") and s_data.get("subscription"):
                ipo["subscription"] = s_data["subscription"]

    # Persist reconciled live dataset to disk cache
    if ipos:
        try:
            Config.DATA_DIR.mkdir(parents=True, exist_ok=True)
            cache_payload = {
                "_cached_at": datetime.now(timezone.utc).isoformat(),
                "data": ipos
            }
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump(cache_payload, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.warning(f"Failed to save mainboard IPO cache: {e}")
        return ipos

    # Resilient Fallback Cache: dynamically recomputes status for TODAY
    if cache_file.exists():
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                cached = json.load(f)

            cached_ipos = cached.get("data", []) if isinstance(cached, dict) else (cached if isinstance(cached, list) else [])
            if cached_ipos:
                logger.info(f"Using cached IPO data ({len(cached_ipos)} items) as fallback with dynamic date recomputation.")
                filtered_cache = []
                for item in cached_ipos:
                    rec = _recompute_ipo_status_and_closing(dict(item))
                    if not is_sme_or_excluded_ipo(
                        rec.get("name", ""),
                        issue_type=rec.get("type", ""),
                        lot_size=rec.get("lot_size", ""),
                        price_upper=float(rec.get("price_upper") or 0.0),
                    ):
                        filtered_cache.append(rec)
                return filtered_cache

        except Exception as e:
            logger.error(f"Error loading cached mainboard IPOs: {e}")

    return []


if __name__ == "__main__":
    print("\n🔍 Fetching Live Mainboard IPOs & GMP Data...\n")
    ipos = get_all_mainboard_ipos()
    print(f"Found {len(ipos)} Mainboard IPOs:\n")
    print(f"{'IPO Name':<28} | {'Price':<10} | {'GMP (₹)':<8} | {'GMP %':<8} | {'IPO Dates':<16} | {'Status'}")
    print("-" * 90)
    for ipo in ipos:
        start = ipo.get("start_date", "")
        end = ipo.get("last_filing_date", "")
        dr = f"{start} - {end}" if start and end and start != end else (start or end or ipo.get("date_range", "-"))
        print(f"{ipo['name'][:26]:<28} | {ipo['price_band']:<10} | ₹{ipo['gmp_rs']:<7.1f} | {ipo['gmp_percent']:>5.2f}% | {dr:<16} | {ipo['status']}")
