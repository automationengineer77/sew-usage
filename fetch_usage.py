"""
South East Water — daily usage fetcher + Telegram report.

Intercepts the Salesforce Aura API responses via Playwright (headless Chrome),
parses billing and meter data, and sends a summary to Telegram.

Usage:
    python fetch_usage.py

Exit codes:
    0  Success
    1  Error
    2  REAUTH_NEEDED — session expired, re-save cookies.json
"""

import json
import sys
import re
import os
import requests
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).parent
COOKIE_FILE = SCRIPT_DIR / "cookies.json"
REPORT_JSON = SCRIPT_DIR / "report.json"
REPORT_HTML = SCRIPT_DIR / "report.html"

# Load .env if present
_env_file = SCRIPT_DIR / ".env"
if _env_file.exists():
    for _line in _env_file.read_text().splitlines():
        if "=" in _line and not _line.startswith("#"):
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip())

TELEGRAM_TOKEN   = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

LOGIN_FRAGMENT = "login"


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------

def send_telegram(text: str):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("  (Telegram not configured — skipping)")
        return
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            json={"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"},
            timeout=10,
        )
        if r.ok:
            print("  → Telegram message sent ✓")
        else:
            print(f"  → Telegram failed: {r.text[:200]}", file=sys.stderr)
    except Exception as e:
        print(f"  → Telegram error: {e}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Cookie helpers
# ---------------------------------------------------------------------------

def load_cookies():
    with open(COOKIE_FILE) as f:
        return json.load(f)

def save_cookies(browser_cookies: list):
    stored = load_cookies()
    fresh  = {c["name"]: c["value"] for c in browser_cookies
              if "southeastwater" in c.get("domain", "")}
    for c in stored:
        if c["name"] in fresh:
            c["value"] = fresh[c["name"]]
    with open(COOKIE_FILE, "w") as f:
        json.dump(stored, f, indent=2)


# ---------------------------------------------------------------------------
# Scraper
# ---------------------------------------------------------------------------

def scrape():
    from playwright.sync_api import sync_playwright

    captured = {}  # key -> parsed returnValue

    def on_response(response):
        if "sfsites/aura" not in response.url or response.status != 200:
            return
        try:
            ct = response.headers.get("content-type", "")
            if "json" not in ct:
                return
            body = response.json()
            for action in body.get("actions", []):
                rv = action.get("returnValue")
                if not isinstance(rv, dict):
                    continue
                inner = rv.get("returnValue")
                if inner is None:
                    continue
                action_id = action.get("id", "")
                captured[action_id] = inner
        except Exception:
            pass

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
        )
        ctx.add_cookies(load_cookies())
        page = ctx.new_page()
        page.on("response", on_response)

        page.goto("https://my.southeastwater.com.au/s/usage",
                  wait_until="networkidle", timeout=30_000)

        # Detect expired session
        if LOGIN_FRAGMENT in page.url.lower():
            print("REAUTH_NEEDED")
            sys.exit(2)

        # Wait a moment for all Aura calls to complete
        page.wait_for_timeout(3000)

        # Save refreshed cookies
        save_cookies(ctx.cookies())
        browser.close()

    return captured


# ---------------------------------------------------------------------------
# Parse
# ---------------------------------------------------------------------------

def extract_accounts(captured: dict):
    for val in captured.values():
        if isinstance(val, dict) and "billingAccounts" in val:
            return val["billingAccounts"]
        if isinstance(val, list) and val and isinstance(val[0], dict):
            if "HiAF_Account_Number_Check_Digit__c" in val[0]:
                return val
    return []


def extract_bill_readings(captured: dict):
    """Returns dict of billingAccountId -> list of bill reading dicts."""
    for val in captured.values():
        if isinstance(val, dict):
            # Bill readings come back as {accountId: [{...}, ...]}
            for k, v in val.items():
                if isinstance(v, list) and v and "Water_Volume__c" in v[0]:
                    return val
    return {}


def analyse_bills(bill_map: dict):
    """Per-account bill analysis."""
    result = {}
    for acc_id, readings in bill_map.items():
        bills = []
        for r in readings:
            volume = r.get("Water_Volume__c")
            days   = r.get("Number_of_Days__c")
            cost   = r.get("Water_Cost__c")
            date   = (r.get("Current_Read_Date__c") or "")[:10]
            if volume is not None and days:
                daily_L = round(float(volume) * 1000 / float(days), 1)
                bills.append({
                    "date":       date,
                    "total_kL":   float(volume),
                    "total_L":    round(float(volume) * 1000, 0),
                    "days":       int(days),
                    "daily_L":    daily_L,
                    "cost":       cost,
                })
        bills.sort(key=lambda x: x["date"])
        latest = bills[-1] if bills else None
        prev   = bills[-2] if len(bills) > 1 else None
        trend  = None
        if latest and prev:
            delta = latest["daily_L"] - prev["daily_L"]
            sign  = "+" if delta >= 0 else ""
            trend = f"{sign}{delta:.0f} L/day vs prior bill"
        result[acc_id] = {
            "bills":          bills,
            "latest":         latest,
            "prev":           prev,
            "trend":          trend,
        }
    return result


# ---------------------------------------------------------------------------
# HTML report
# ---------------------------------------------------------------------------

def build_html(accounts, bill_analysis, run_time):
    cards = ""
    for acc in accounts:
        addr  = re.sub(r"<[^>]+>", " ", acc.get("Property_Address__c", "")).strip()
        acc_n = acc.get("HiAF_Account_Number_Check_Digit__c", "")
        ba    = bill_analysis.get(acc["Id"], {})
        bills = ba.get("bills", [])

        # Bill rows
        rows = ""
        for b in bills:
            rows += f"""
            <tr>
              <td>{b['date']}</td>
              <td>{b['days']}</td>
              <td>{b['total_kL']} kL</td>
              <td>{b['total_L']:,.0f} L</td>
              <td>{b['daily_L']} L/day</td>
              <td>${b['cost']:.2f}</td>
            </tr>"""

        # Trend badge
        trend_html = ""
        if ba.get("trend"):
            colour = "#e74c3c" if "+" in ba["trend"] else "#2ecc71"
            trend_html = f'<span style="color:{colour};font-weight:700">{ba["trend"]}</span>'

        latest = ba.get("latest")
        hero = ""
        if latest:
            daily = latest["daily_L"]
            colour = "#2ecc71" if daily < 400 else "#f39c12" if daily < 700 else "#e74c3c"
            hero = f"""
            <div class="hero">
              <div class="big" style="color:{colour}">{daily} L/day</div>
              <div class="sub">latest billing period avg &nbsp;·&nbsp; {latest['date']} &nbsp;·&nbsp; ${latest['cost']:.2f}</div>
              {f'<div class="trend">{trend_html}</div>' if trend_html else ''}
            </div>"""

        cards += f"""
        <div class="card">
          <h2>🏠 {addr}</h2>
          <p class="acc">Account {acc_n}</p>
          {hero}
          <table>
            <tr>
              <th>Bill date</th><th>Days</th><th>Volume (kL)</th>
              <th>Volume (L)</th><th>Daily avg</th><th>Cost</th>
            </tr>
            {rows if rows else '<tr><td colspan="6">No billing data</td></tr>'}
          </table>
        </div>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Water Usage — {run_time}</title>
<style>
  body  {{ font-family:system-ui,sans-serif; max-width:860px; margin:2rem auto;
           color:#222; padding:0 1rem; }}
  h1   {{ color:#005baa; }}
  h2   {{ color:#005baa; margin:0 0 .2rem; font-size:1.1rem; }}
  .acc  {{ color:#888; font-size:.85rem; margin:0 0 .75rem; }}
  .card {{ background:#f4f8ff; border-left:4px solid #005baa;
           padding:1rem 1.5rem; margin:1.5rem 0; border-radius:4px; }}
  .hero {{ margin:.5rem 0 1rem; }}
  .big  {{ font-size:2.5rem; font-weight:700; line-height:1.1; }}
  .sub  {{ font-size:.85rem; color:#555; margin:.2rem 0; }}
  .trend {{ margin:.3rem 0; }}
  table {{ border-collapse:collapse; width:100%; margin-top:.5rem; }}
  th,td {{ text-align:left; padding:.4rem .6rem; border-bottom:1px solid #ddd; }}
  th    {{ background:#005baa; color:#fff; }}
  tr:hover {{ background:#e8f0ff; }}
  .note {{ background:#fffbea; border-left:4px solid #f39c12;
           padding:.6rem 1rem; border-radius:4px; margin:1rem 0;
           font-size:.9rem; }}
  .footer {{ font-size:.8rem; color:#888; margin-top:2rem;
             border-top:1px solid #ddd; padding-top:1rem; }}
</style>
</head>
<body>
<h1>💧 South East Water — Usage Report</h1>
<p style="color:#666">Generated: {run_time}</p>
<div class="note">
  ⚠️ Smart meter daily/hourly data is currently blocked by South East Water
  (<code>hasBlockedData: true</code>). This report shows billing-period data only.
  Call SEW to request activation of your digital meter data feed
  (account 24886158, meter SAHL001144).
</div>
{cards}
<p class="footer">
  Data via mySouthEastWater Salesforce Aura API · Cookies expire periodically ·
  Re-run <code>python fetch_usage.py</code> for fresh data ·
  Exit code 2 = session expired, re-save cookies.json
</p>
</body>
</html>"""


# ---------------------------------------------------------------------------
# Telegram message builder
# ---------------------------------------------------------------------------

def build_telegram_msg(accounts, bill_analysis, run_time):
    lines = [f"💧 <b>South East Water</b> — {datetime.now():%d %b %Y}"]
    for acc in accounts:
        addr = re.sub(r"<[^>]+>", " ", acc.get("Property_Address__c", "")).strip()
        ba   = bill_analysis.get(acc["Id"], {})
        latest = ba.get("latest")
        lines.append(f"\n🏠 <b>{addr}</b>")
        if latest:
            lines.append(f"  Latest avg: <b>{latest['daily_L']} L/day</b>")
            lines.append(f"  Period: {latest['date']} · {latest['days']} days · ${latest['cost']:.2f}")
            if ba.get("trend"):
                arrow = "📈" if "+" in ba["trend"] else "📉"
                lines.append(f"  {arrow} {ba['trend']}")
        else:
            lines.append("  No billing data available")

    lines.append("\n⚠️ Daily smart meter data blocked — billing data only")
    lines.append("Run script again for fresh data.")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    print(f"[{datetime.now():%Y-%m-%d %H:%M}] Fetching South East Water data...")

    print("  → Loading page and intercepting API calls...")
    captured = scrape()
    print(f"  → Captured {len(captured)} API responses")

    accounts = extract_accounts(captured)
    if not accounts:
        print("No accounts found — session may be expired.")
        sys.exit(2)
    print(f"  → {len(accounts)} account(s) found")

    bill_map      = extract_bill_readings(captured)
    bill_analysis = analyse_bills(bill_map)

    run_time = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    # Write JSON
    with open(REPORT_JSON, "w") as f:
        json.dump({
            "generated":    run_time,
            "accounts":     accounts,
            "bill_analysis": {k: v["bills"] for k, v in bill_analysis.items()},
        }, f, indent=2)

    # Write HTML
    with open(REPORT_HTML, "w") as f:
        f.write(build_html(accounts, bill_analysis, run_time))

    # Print summary
    print(f"\n{'='*56}")
    print(f"  SOUTH EAST WATER  —  {datetime.now():%Y-%m-%d %H:%M}")
    print(f"{'='*56}")
    for acc in accounts:
        addr = re.sub(r"<[^>]+>", " ", acc.get("Property_Address__c", "")).strip()
        ba   = bill_analysis.get(acc["Id"], {})
        print(f"\n  {addr}")
        for b in ba.get("bills", []):
            print(f"    {b['date']}  {b['daily_L']:7.1f} L/day  "
                  f"{b['total_kL']} kL  ${b['cost']:.2f}  ({b['days']} days)")
        if ba.get("trend"):
            print(f"    Trend: {ba['trend']}")
    print(f"\n{'='*56}")
    print(f"  Report: {REPORT_HTML}")

    # Send Telegram
    msg = build_telegram_msg(accounts, bill_analysis, run_time)
    send_telegram(msg)


if __name__ == "__main__":
    main()
