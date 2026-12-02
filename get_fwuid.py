"""Extract the Salesforce Aura fwuid from the usage page."""
import re, json
from playwright.sync_api import sync_playwright

cookies = json.load(open("cookies.json"))

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    ctx = browser.new_context()
    ctx.add_cookies(cookies)
    page = ctx.new_page()

    state = {"fwuid": None, "app": None}

    def on_response(response):
        if "aura" in response.url and not state["fwuid"]:
            try:
                body = response.text()
                m = re.search(r'"fwuid"\s*:\s*"([^"]+)"', body)
                if m:
                    state["fwuid"] = m.group(1)
                m2 = re.search(r'"app"\s*:\s*"([^"]+)"', body)
                if m2:
                    state["app"] = m2.group(1)
            except Exception:
                pass

    page.on("response", on_response)
    page.goto("https://my.southeastwater.com.au/s/usage",
              wait_until="domcontentloaded", timeout=20000)
    page.wait_for_timeout(3000)
    browser.close()

print(json.dumps({"fwuid": state["fwuid"], "app": state["app"] or "siteforce:communityApp"}))
