"""
PAN Allotment Checker for Indian IPOs.
Supports direct, CAPTCHA-free single and multi-PAN checks across:
  1. KFin Technologies
  2. Bigshare Services
  3. Maashitla Securities
  4. Skyline Financial Services
Respects CAPTCHA-protected portals (e.g., Link Intime / MUFG) with official 1-click links.
"""

import sys
import re
import time
import logging
from typing import List, Dict, Any, Optional
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# Ensure UTF-8 console output
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

logger = logging.getLogger("ipo_tracker.pan_checker")

COMMON_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
}

KFINTECH_QUERY_URL = "https://0uz601ms56.execute-api.ap-south-1.amazonaws.com/prod/api/query?type=pan"
BIGSHARE_QUERY_URL = "https://ipo.bigshareonline.com/Data.aspx/FetchIpodetails"
MAASHITLA_QUERY_BASE = "https://z1dpqsxxrj.execute-api.ap-south-1.amazonaws.com/prod/check"
SKYLINE_DISPLAY_URL = "https://www.skylinerta.com/display_application.php"

CAPTCHA_FREE_REGISTRARS = {
    "KFin Technologies",
    "Bigshare Services",
    "Maashitla Securities",
    "Skyline Financial",
}

PAN_REGEX = re.compile(r"\b([A-Z]{5}[0-9]{4}[A-Z]{1})\b", re.IGNORECASE)


def _safe_int(val: Any) -> int:
    """Safely parse integer share counts from registrar string/number fields."""
    if val is None:
        return 0
    cleaned = re.sub(r"[^\d]", "", str(val))
    return int(cleaned) if cleaned else 0


def extract_pans(text: str) -> List[str]:
    """
    Extract unique valid 10-character Indian PAN numbers from user input text.
    Preserves original order and converts to uppercase.
    """
    if not text:
        return []
    matches = PAN_REGEX.findall(text.upper())
    seen = set()
    unique_pans = []
    for pan in matches:
        if pan not in seen:
            seen.add(pan)
            unique_pans.append(pan)
    return unique_pans


def mask_pan(pan: str) -> str:
    """Mask middle digits of a PAN for privacy: ABCDE1234F -> ABCDE****F."""
    if len(pan) == 10:
        return f"{pan[:5]}****{pan[-1]}"
    return pan


def check_kfintech_pan(company_id: str, pan: str, timeout: int = 25) -> Dict[str, Any]:
    """
    Query KFintech API Gateway for a specific PAN and company ID.
    KFintech requires NO captcha and returns allotment details directly.
    """
    pan = pan.strip().upper()
    headers = {
        **COMMON_HEADERS,
        "reqparam": pan,
        "client_id": str(company_id).strip(),
        "Origin": "https://ipostatus.kfintech.com",
        "Referer": "https://ipostatus.kfintech.com/",
        "Accept": "application/json, text/plain, */*"
    }

    try:
        r = requests.get(KFINTECH_QUERY_URL, headers=headers, timeout=timeout)
        if r.status_code == 200:
            data = r.json()
            records = data if isinstance(data, list) else data.get("data", [])
            if records:
                rec = records[0]
                allotted_str = str(rec.get("All_Shares", "0")).strip()
                applied_str = str(rec.get("App_Shares", "0")).strip()
                try:
                    allotted = int(allotted_str)
                except ValueError:
                    allotted = 0
                try:
                    applied = int(applied_str)
                except ValueError:
                    applied = 0

                name = rec.get("Name", "").strip()
                app_no = rec.get("Appln_No", "").strip()
                category = rec.get("category", "RETAIL").strip()

                return {
                    "pan": pan,
                    "masked_pan": mask_pan(pan),
                    "status": "ALLOTTED" if allotted > 0 else "NOT_ALLOTTED",
                    "allotted_shares": allotted,
                    "applied_shares": applied,
                    "name": name,
                    "application_no": app_no,
                    "category": category,
                    "registrar": "KFin Technologies",
                    "raw": rec
                }

        elif r.status_code == 404:
            return {
                "pan": pan,
                "masked_pan": mask_pan(pan),
                "status": "NOT_FOUND",
                "allotted_shares": 0,
                "applied_shares": 0,
                "name": "",
                "application_no": "",
                "category": "",
                "registrar": "KFin Technologies",
                "message": "No application record found"
            }
        else:
            logger.warning(f"KFintech returned status {r.status_code} for PAN {mask_pan(pan)}")
            return {
                "pan": pan,
                "masked_pan": mask_pan(pan),
                "status": "ERROR",
                "allotted_shares": 0,
                "message": f"Server response code {r.status_code}"
            }
    except requests.exceptions.Timeout:
        logger.warning(f"Timeout querying KFintech for PAN {mask_pan(pan)}")
        return {
            "pan": pan,
            "masked_pan": mask_pan(pan),
            "status": "TIMEOUT",
            "allotted_shares": 0,
            "message": "KFintech server timed out. Try again later."
        }
    except Exception as e:
        logger.error(f"Error querying KFintech for PAN {mask_pan(pan)}: {e}")
        return {
            "pan": pan,
            "masked_pan": mask_pan(pan),
            "status": "ERROR",
            "allotted_shares": 0,
            "message": str(e)
        }


def check_bigshare_pan(company_id: str, pan: str, timeout: int = 25) -> Dict[str, Any]:
    """
    Query Bigshare Services direct JSON endpoint (NO CAPTCHA) for a PAN and company ID.
    Endpoint: https://ipo.bigshareonline.com/Data.aspx/FetchIpodetails
    """
    pan = pan.strip().upper()
    headers = {
        **COMMON_HEADERS,
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "X-Requested-With": "XMLHttpRequest",
        "Origin": "https://ipo.bigshareonline.com",
        "Referer": "https://ipo.bigshareonline.com/IPO_Status.html",
    }
    payload = {
        "Applicationno": "",
        "Company": str(company_id).strip(),
        "SelectionType": "PN",
        "PanNo": pan,
        "txtcsdl": "",
        "txtDPID": "",
        "txtClId": "",
        "ddlType": "0",
        "lang": "en",
    }

    for attempt in range(2):
        try:
            r = requests.post(BIGSHARE_QUERY_URL, headers=headers, json=payload, timeout=timeout, verify=False)
            if r.status_code in (429, 503):
                if attempt == 0:
                    time.sleep(2.0)
                    continue
                return {
                    "pan": pan,
                    "masked_pan": mask_pan(pan),
                    "status": "ERROR",
                    "allotted_shares": 0,
                    "registrar": "Bigshare Services",
                    "message": f"Bigshare server busy (HTTP {r.status_code}). Try again shortly.",
                }

            if r.status_code != 200:
                return {
                    "pan": pan,
                    "masked_pan": mask_pan(pan),
                    "status": "ERROR",
                    "allotted_shares": 0,
                    "registrar": "Bigshare Services",
                    "message": f"Server response code {r.status_code}",
                }

            comp = r.json().get("d") or {}
            status_flag = str(comp.get("Status", "")).strip().upper()
            if status_flag in ("RATELIMIT", "WARMING"):
                if attempt == 0:
                    time.sleep(2.0)
                    continue
                return {
                    "pan": pan,
                    "masked_pan": mask_pan(pan),
                    "status": "ERROR",
                    "allotted_shares": 0,
                    "registrar": "Bigshare Services",
                    "message": comp.get("Message") or "Bigshare temporarily rate-limited. Try again.",
                }

            records = comp.get("Records") or []
            if status_flag == "NOTFOUND" and not records:
                return {
                    "pan": pan,
                    "masked_pan": mask_pan(pan),
                    "status": "NOT_FOUND",
                    "allotted_shares": 0,
                    "applied_shares": 0,
                    "name": "",
                    "application_no": "",
                    "category": "",
                    "registrar": "Bigshare Services",
                    "message": "No application record found",
                }

            rec = records[0] if isinstance(records, list) and records else comp
            name = str(rec.get("Name", "")).strip()
            app_no = str(rec.get("APPLICATION_NO", "")).strip()
            applied = _safe_int(rec.get("APPLIED"))
            allotted = _safe_int(rec.get("ALLOTED"))

            if not name and not app_no and applied == 0 and allotted == 0:
                return {
                    "pan": pan,
                    "masked_pan": mask_pan(pan),
                    "status": "NOT_FOUND",
                    "allotted_shares": 0,
                    "applied_shares": 0,
                    "name": "",
                    "application_no": "",
                    "category": "",
                    "registrar": "Bigshare Services",
                    "message": "No application record found",
                }

            return {
                "pan": pan,
                "masked_pan": mask_pan(pan),
                "status": "ALLOTTED" if allotted > 0 else "NOT_ALLOTTED",
                "allotted_shares": allotted,
                "applied_shares": applied,
                "name": name,
                "application_no": app_no,
                "category": "RETAIL",
                "registrar": "Bigshare Services",
                "raw": comp,
            }
        except requests.exceptions.Timeout:
            return {
                "pan": pan,
                "masked_pan": mask_pan(pan),
                "status": "TIMEOUT",
                "allotted_shares": 0,
                "registrar": "Bigshare Services",
                "message": "Bigshare server timed out. Try again later.",
            }
        except Exception as e:
            logger.error(f"Error querying Bigshare for PAN {mask_pan(pan)}: {e}")
            return {
                "pan": pan,
                "masked_pan": mask_pan(pan),
                "status": "ERROR",
                "allotted_shares": 0,
                "registrar": "Bigshare Services",
                "message": str(e),
            }


def check_maashitla_pan(company_id: str, pan: str, timeout: int = 25) -> Dict[str, Any]:
    """
    Query Maashitla Securities allotment API (NO CAPTCHA) for a PAN and company slug.
    """
    pan = pan.strip().upper()
    slug = str(company_id).strip()
    url = f"{MAASHITLA_QUERY_BASE}/{slug}"
    headers = {
        **COMMON_HEADERS,
        "Origin": "https://maashitla.com",
        "Referer": "https://maashitla.com/",
        "Accept": "application/json, text/plain, */*",
    }
    try:
        r = requests.get(url, params={"pan": pan}, headers=headers, timeout=timeout, verify=False)
        if r.status_code == 404:
            return {
                "pan": pan,
                "masked_pan": mask_pan(pan),
                "status": "NOT_FOUND",
                "allotted_shares": 0,
                "applied_shares": 0,
                "name": "",
                "application_no": "",
                "category": "",
                "registrar": "Maashitla Securities",
                "message": "No application record found",
            }
        if r.status_code != 200:
            return {
                "pan": pan,
                "masked_pan": mask_pan(pan),
                "status": "ERROR",
                "allotted_shares": 0,
                "registrar": "Maashitla Securities",
                "message": f"Server response code {r.status_code}",
            }

        data = r.json()
        if isinstance(data, list):
            data = data[0] if data else {}
        if not isinstance(data, dict) or not any(data.get(k) for k in ("name", "shares_allotted", "shares_applied", "application_no")):
            return {
                "pan": pan,
                "masked_pan": mask_pan(pan),
                "status": "NOT_FOUND",
                "allotted_shares": 0,
                "applied_shares": 0,
                "name": "",
                "application_no": "",
                "category": "",
                "registrar": "Maashitla Securities",
                "message": "No application record found",
            }

        allotted = _safe_int(data.get("shares_allotted"))
        applied = _safe_int(data.get("shares_applied"))
        return {
            "pan": pan,
            "masked_pan": mask_pan(pan),
            "status": "ALLOTTED" if allotted > 0 else "NOT_ALLOTTED",
            "allotted_shares": allotted,
            "applied_shares": applied,
            "name": str(data.get("name", "")).strip(),
            "application_no": str(data.get("application_no", "")).strip(),
            "category": str(data.get("category", "RETAIL")).strip() or "RETAIL",
            "registrar": "Maashitla Securities",
            "raw": data,
        }
    except requests.exceptions.Timeout:
        return {
            "pan": pan,
            "masked_pan": mask_pan(pan),
            "status": "TIMEOUT",
            "allotted_shares": 0,
            "registrar": "Maashitla Securities",
            "message": "Maashitla server timed out. Try again later.",
        }
    except Exception as e:
        logger.error(f"Error querying Maashitla for PAN {mask_pan(pan)}: {e}")
        return {
            "pan": pan,
            "masked_pan": mask_pan(pan),
            "status": "ERROR",
            "allotted_shares": 0,
            "registrar": "Maashitla Securities",
            "message": str(e),
        }


def check_skyline_pan(company_id: str, pan: str, timeout: int = 25) -> Dict[str, Any]:
    """
    Query Skyline Financial Services allotment form (NO CAPTCHA) using CSRF session token.
    """
    from bs4 import BeautifulSoup

    pan = pan.strip().upper()
    cid = str(company_id).strip()
    headers = {
        **COMMON_HEADERS,
        "Origin": "https://www.skylinerta.com",
        "Referer": "https://www.skylinerta.com/ipo.php",
    }
    try:
        sess = requests.Session()
        r1 = sess.post(SKYLINE_DISPLAY_URL, data={"company": cid}, headers=headers, timeout=timeout, verify=False)
        if r1.status_code != 200:
            return {
                "pan": pan,
                "masked_pan": mask_pan(pan),
                "status": "ERROR",
                "allotted_shares": 0,
                "registrar": "Skyline Financial",
                "message": f"Server response code {r1.status_code}",
            }

        tok_m = re.search(r'id=["\']csrf_token["\'][^>]+value=["\']([^"\']+)["\']', r1.text, re.IGNORECASE)
        csrf_token = tok_m.group(1) if tok_m else ""
        r2 = sess.post(
            SKYLINE_DISPLAY_URL,
            data={
                "company": cid,
                "client_id": "",
                "application_no": "",
                "pan": pan,
                "csrf_token": csrf_token,
                "action": "search",
            },
            headers={**headers, "Referer": SKYLINE_DISPLAY_URL},
            timeout=timeout,
            verify=False,
        )
        if r2.status_code != 200:
            return {
                "pan": pan,
                "masked_pan": mask_pan(pan),
                "status": "ERROR",
                "allotted_shares": 0,
                "registrar": "Skyline Financial",
                "message": f"Search response code {r2.status_code}",
            }

        soup = BeautifulSoup(r2.text, "html.parser")
        err_el = soup.find("p", class_="error_message")
        body_low = soup.get_text(" ", strip=True).lower()
        if err_el or "no record found" in body_low or "could not find any application" in body_low:
            return {
                "pan": pan,
                "masked_pan": mask_pan(pan),
                "status": "NOT_FOUND",
                "allotted_shares": 0,
                "applied_shares": 0,
                "name": "",
                "application_no": "",
                "category": "",
                "registrar": "Skyline Financial",
                "message": "No application record found",
            }

        # Extract allotment result fields from result table / summary list
        name, app_no, applied, allotted = "", "", 0, 0
        for tr in soup.find_all("tr"):
            cells = [" ".join(c.get_text().split()) for c in tr.find_all(["th", "td"])]
            if len(cells) >= 2:
                k_low, v = cells[0].lower(), cells[1]
                if "name" in k_low and "company" not in k_low and not name:
                    name = v
                elif ("application" in k_low or "appl" in k_low) and not app_no:
                    app_no = v
                elif "applied" in k_low or "bid" in k_low:
                    applied = _safe_int(v)
                elif "allot" in k_low:
                    allotted = _safe_int(v)

        if not name and not app_no and applied == 0 and allotted == 0:
            return {
                "pan": pan,
                "masked_pan": mask_pan(pan),
                "status": "NOT_FOUND",
                "allotted_shares": 0,
                "applied_shares": 0,
                "name": "",
                "application_no": "",
                "category": "",
                "registrar": "Skyline Financial",
                "message": "No application record found",
            }

        return {
            "pan": pan,
            "masked_pan": mask_pan(pan),
            "status": "ALLOTTED" if allotted > 0 else "NOT_ALLOTTED",
            "allotted_shares": allotted,
            "applied_shares": applied,
            "name": name,
            "application_no": app_no,
            "category": "RETAIL",
            "registrar": "Skyline Financial",
        }
    except requests.exceptions.Timeout:
        return {
            "pan": pan,
            "masked_pan": mask_pan(pan),
            "status": "TIMEOUT",
            "allotted_shares": 0,
            "registrar": "Skyline Financial",
            "message": "Skyline server timed out. Try again later.",
        }
    except Exception as e:
        logger.error(f"Error querying Skyline for PAN {mask_pan(pan)}: {e}")
        return {
            "pan": pan,
            "masked_pan": mask_pan(pan),
            "status": "ERROR",
            "allotted_shares": 0,
            "registrar": "Skyline Financial",
            "message": str(e),
        }


def check_registrar_pan(registrar: str, company_id: str, pan: str, timeout: int = 25) -> Dict[str, Any]:
    """Route direct PAN lookup cleanly to the appropriate CAPTCHA-free registrar checker."""
    handlers = {
        "KFin Technologies": check_kfintech_pan,
        "Bigshare Services": check_bigshare_pan,
        "Maashitla Securities": check_maashitla_pan,
        "Skyline Financial": check_skyline_pan,
    }
    handler = handlers.get(registrar)
    if not handler:
        return {
            "pan": pan.strip().upper(),
            "masked_pan": mask_pan(pan.strip().upper()),
            "status": "ERROR",
            "allotted_shares": 0,
            "registrar": registrar,
            "message": f"Unsupported registrar for direct lookup: {registrar}",
        }
    return handler(company_id=company_id, pan=pan, timeout=timeout)


def find_ipo_by_name(query: str, all_ipos: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    """
    Search active IPOs across registrars matching query string.
    Optionally accepts pre-fetched all_ipos to avoid redundant HTTP requests.
    """
    if all_ipos is None:
        from allotment_scraper import get_all_live_allotments
        ipos = get_all_live_allotments()
    else:
        ipos = all_ipos

    if not ipos:
        return None

    query_clean = re.sub(r"[^a-zA-Z0-9]", "", query.lower())
    for ipo in ipos:
        name_clean = re.sub(r"[^a-zA-Z0-9]", "", ipo["name"].lower())
        if query_clean in name_clean or name_clean in query_clean:
            return ipo
    return None


def batch_check_pans(company_query: Optional[str], pans: List[str]) -> Dict[str, Any]:
    """
    Batch check multiple PAN cards against an IPO.
    If company_query is None, defaults to the newest available KFintech IPO.
    """
    if not pans:
        return {
            "success": False,
            "message": "No PAN numbers provided.",
            "results": []
        }

    from allotment_scraper import get_kfintech_ipos

    target_ipo = None
    if isinstance(company_query, dict):
        target_ipo = company_query
    elif company_query:
        target_ipo = find_ipo_by_name(company_query)
        if not target_ipo:
            kfin_ipos = get_kfintech_ipos()
            for k in kfin_ipos:
                if str(k.get("company_id")) == str(company_query).strip():
                    target_ipo = k
                    break

    if not target_ipo:
        kfin_ipos = get_kfintech_ipos()
        if kfin_ipos:
            target_ipo = kfin_ipos[0]

    if not target_ipo:
        return {
            "success": False,
            "message": "Could not find any active IPO to check against.",
            "results": []
        }

    registrar = target_ipo.get("registrar", "")
    company_name = target_ipo.get("name", "Unknown IPO")
    company_id = target_ipo.get("company_id", "")

    if registrar not in CAPTCHA_FREE_REGISTRARS:
        portal_url = target_ipo.get("portal_url", "https://www.bseindia.com/investors/appli_check.aspx")
        return {
            "success": False,
            "captcha_required": True,
            "company_name": company_name,
            "registrar": registrar,
            "portal_url": portal_url,
            "message": f"⚠️ <b>{company_name}</b> is hosted on <b>{registrar}</b>, which requires image CAPTCHA verification.\nAutomated lookup cannot bypass their captcha.",
            "results": []
        }

    results = []
    for idx, pan in enumerate(pans):
        res = check_registrar_pan(registrar=registrar, company_id=company_id, pan=pan)
        results.append(res)
        if idx < len(pans) - 1:
            time.sleep(0.3)

    return {
        "success": True,
        "captcha_required": False,
        "company_name": company_name,
        "registrar": registrar,
        "results": results
    }


def check_all_recent_ipos(pans: List[str], max_ipos: int = 8) -> List[Dict[str, Any]]:
    """
    Check PANs across the recent active equity IPOs in the allotment window.
    Checks ALL CAPTCHA-free registrars (KFintech, Bigshare, Maashitla, Skyline).
    Returns allotment results for all IPOs where actual applications were found.
    """
    if not pans:
        return []

    from allotment_tracker import get_active_allotment_pipeline, is_debt_or_excluded_issue
    pipeline = get_active_allotment_pipeline()
    direct_ipos = list(pipeline.get("direct_ready") or pipeline.get("kfin_ready", []))

    # Include recent equity IPOs from direct CAPTCHA-free registrars as additional fallback
    from allotment_scraper import get_all_live_allotments
    raw_all = get_all_live_allotments()
    seen_keys = {(i.get("registrar"), str(i.get("company_id"))) for i in direct_ipos}
    for item in raw_all:
        reg = item.get("registrar", "")
        cid = str(item.get("company_id", ""))
        if reg in CAPTCHA_FREE_REGISTRARS and not is_debt_or_excluded_issue(item.get("name", "")) and (reg, cid) not in seen_keys:
            direct_ipos.append(item)
            seen_keys.add((reg, cid))
        if len(direct_ipos) >= max_ipos:
            break

    found_reports = []
    for ipo in direct_ipos:
        registrar = ipo.get("registrar", "KFin Technologies")
        company_id = ipo.get("company_id", "")
        company_name = ipo.get("name", "Unknown IPO")
        results = []
        has_any_application = False
        for idx, pan in enumerate(pans):
            res = check_registrar_pan(registrar=registrar, company_id=company_id, pan=pan)
            results.append(res)
            if res.get("status") in ("ALLOTTED", "NOT_ALLOTTED"):
                has_any_application = True
            if idx < len(pans) - 1:
                time.sleep(0.15)

        if has_any_application:
            found_reports.append({
                "success": True,
                "captcha_required": False,
                "company_name": company_name,
                "registrar": registrar,
                "results": results
            })

    if found_reports:
        return found_reports

    if direct_ipos:
        return [batch_check_pans(direct_ipos[0], pans)]

    return []


def format_allotment_report(batch_response: Dict[str, Any]) -> str:
    """
    Format clean, visually appealing, airy Telegram HTML report for batch PAN results.
    """
    if batch_response.get("captcha_required"):
        company = batch_response.get("company_name", "IPO")
        registrar = batch_response.get("registrar", "Registrar")
        portal_url = batch_response.get("portal_url", "")
        bse_url = "https://www.bseindia.com/investors/appli_check.aspx"

        lines = [
            f"🏛️ <b>ALLOTMENT LOOKUP: {company}</b>\n",
            f"Registrar: <b>{registrar}</b>\n",
            "⚠️ <i>This registrar enforces image CAPTCHA / bot verification. Automated server lookup is protected.</i>\n",
            "📲 <b>Check directly on official portals:</b>",
            f"👉 <a href=\"{portal_url}\">{registrar} Official Portal</a>",
            f"👉 <a href=\"{bse_url}\">BSE Allotment Portal</a>"
        ]
        return "\n".join(lines)

    if not batch_response.get("success"):
        return f"❌ {batch_response.get('message', 'Unable to check allotment.')}"

    company = batch_response.get("company_name", "IPO")
    registrar = batch_response.get("registrar", "Registrar")
    results = batch_response.get("results", [])

    allotted_count = sum(1 for r in results if r.get("status") == "ALLOTTED")
    not_allotted_count = sum(1 for r in results if r.get("status") == "NOT_ALLOTTED")
    not_found_count = sum(1 for r in results if r.get("status") == "NOT_FOUND")

    lines = [
        f"🎯 <b>ALLOTMENT RESULT: {company}</b>",
        f"Registrar: {registrar} (Direct Lookup — No Captcha)\n",
        "────────────────────────"
    ]

    for idx, r in enumerate(results, 1):
        status = r.get("status")
        mpan = r.get("masked_pan", "")
        name = r.get("name", "")
        name_str = f" ({name})" if name else ""

        if status == "ALLOTTED":
            shares = r.get("allotted_shares", 0)
            applied = r.get("applied_shares", 0)
            app_no = r.get("application_no", "N/A")
            cat = r.get("category", "RETAIL")
            lines.append(f"<b>{idx}. {mpan}</b>{name_str}")
            lines.append(f"   🟢 <b>ALLOTTED: {shares} Shares!</b> 🎉")
            lines.append(f"   • Applied: {applied} | App No: <code>{app_no}</code> | Cat: {cat}\n")

        elif status == "NOT_ALLOTTED":
            applied = r.get("applied_shares", 0)
            app_no = r.get("application_no", "N/A")
            lines.append(f"<b>{idx}. {mpan}</b>{name_str}")
            lines.append("   🔴 <b>Status: Not Allotted</b>")
            lines.append(f"   • Applied: {applied} | App No: <code>{app_no}</code>\n")

        elif status == "NOT_FOUND":
            lines.append(f"<b>{idx}. {mpan}</b>")
            lines.append("   ⚪ <b>Status: No Application Found</b>")
            lines.append("   • Verify PAN or check if application was submitted\n")

        else:
            lines.append(f"<b>{idx}. {mpan}</b>")
            lines.append(f"   ⚠️ Status: {r.get('message', 'Error')}\n")

    lines.append("────────────────────────")
    lines.append(
        f"📊 <b>Summary:</b> 🟢 {allotted_count} Allotted  •  🔴 {not_allotted_count} Not Allotted  •  ⚪ {not_found_count} Not Found"
    )
    lines.append("")
    lines.append("💡 <i>Check any other IPO by name:</i>\n👉 <code>/check &lt;company&gt;</code> (e.g. <code>/check pranav</code> or <code>/check kanohar</code>)")

    return "\n".join(lines)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print("Testing PAN extraction...")
    test_pans = extract_pans("Test PANs: ABCDE1234F, bcdef2345g and another CDEFG3456H with invalid XYZ123")
    print("Extracted:", test_pans)
    print("Masked:", [mask_pan(p) for p in test_pans])
