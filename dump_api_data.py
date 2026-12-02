"""Capture the full JSON responses from the South East Water Aura API calls."""
from playwright.sync_api import sync_playwright
import json

cookies = json.load(open("cookies.json"))
results = {}

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    ctx = browser.new_context()
    ctx.add_cookies(cookies)
    page = ctx.new_page()

    def on_response(response):
        url = response.url
        if "sfsites/aura" in url and response.status == 200:
            try:
                ct = response.headers.get("content-type", "")
                if "json" in ct:
                    body = response.json()
                    # Look for actions with returnValue containing real data
                    for action in body.get("actions", []):
                        rv = action.get("returnValue", {})
                        if isinstance(rv, dict):
                            inner = rv.get("returnValue")
                            if inner and inner not in (None, "", True, False):
                                key = f"r={url.split('r=')[1][:3] if 'r=' in url else '?'}_{action.get('id','')}"
                                results[key] = inner
            except Exception as e:
                pass

    page.on("response", on_response)
    page.goto("https://my.southeastwater.com.au/s/usage",
              wait_until="networkidle", timeout=30000)
    page.wait_for_timeout(3000)
    browser.close()

# Save full dump
with open("api_dump.json", "w") as f:
    json.dump(results, f, indent=2)

print(f"Captured {len(results)} data responses. Saved to api_dump.json\n")

# Print a summary of each
for key, data in results.items():
    print(f"--- {key} ---")
    s = json.dumps(data)
    print(s[:600])
    print()
