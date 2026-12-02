# South East Water Usage Fetcher

Fetches water usage and billing data from [mySouthEastWater](https://my.southeastwater.com.au) using saved session cookies and the Salesforce Aura API.

## What it does

- Logs in via your browser (you sign in once, it saves the session)
- Calls the portal's internal API to retrieve billing history and meter data
- Outputs a text summary and a `report.html` visual report

## Status

> **Note:** Daily/hourly smart meter readings currently return `hasBlockedData: true` from the API — this is a South East Water account configuration issue, not a code bug. The report falls back to billing-period data (available every ~90 days). Call SEW to request activation of your smart meter data feed.

## Setup

```bash
pip install playwright requests
python -m playwright install chromium
```

## Usage

### 1. Save your session cookies (run once, re-run when session expires)

```bash
python dump_api_data.py
```

This opens a headless browser. You'll need to have already populated `cookies.json` by signing in via Kiro Crew's browser tool, or by using a browser extension like [EditThisCookie](https://editthiscookie.com) to export cookies from `my.southeastwater.com.au` after signing in manually.

Copy `cookies.example.json` → `cookies.json` and fill in your values, **or** let `dump_api_data.py` refresh them automatically once you have a valid starting session.

### 2. Fetch usage data

```bash
python fetch_usage.py
```

Outputs:
- Console summary
- `report.html` — visual report with billing trends
- `report.json` — raw data

## Exit codes

| Code | Meaning |
|------|---------|
| 0 | Success |
| 1 | Error (timeout, parse failure) |
| 2 | `REAUTH_NEEDED` — session expired, re-save cookies |

## Security

- **Never commit `cookies.json`** — it contains your live Salesforce session token
- `.gitignore` excludes it, `cookies.example.json` shows the structure
- Cookies expire after days–weeks; the script exits with `REAUTH_NEEDED` when they do

## Files

| File | Purpose |
|------|---------|
| `fetch_usage.py` | Main script — fetches data, writes report |
| `dump_api_data.py` | Dev tool — dumps raw API responses for inspection |
| `get_fwuid.py` | Extracts Salesforce `fwuid` token from a live page load |
| `cookies.example.json` | Template for `cookies.json` |

## How it works

The portal runs on Salesforce Experience Cloud. Usage data is served via Salesforce's Aura RPC endpoint (`/s/sfsites/aura`). The script:

1. Loads the usage page via Playwright to extract the session's `fwuid` and refresh cookies
2. Calls `cm_AccountBillingUsageAURA` Apex methods directly with `requests`
3. Parses billing history and daily meter readings (when available)
