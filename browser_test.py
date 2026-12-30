"""Optionele ontwikkeltest: Playwright met Chromium. Geen verbinding met echte hosts."""
from playwright.sync_api import sync_playwright
from test_container import ContainerTests
import library as lib
import preferences as pref


def simulate(req_route):
    req = req_route.request
    path = req.url.removeprefix(test.address)
    if not path.startswith("/"):
        req_route.abort()
        return
    with test.client.open(path, base_url=test.address, method=req.method,
                          headers=req.headers, data=req.post_data_buffer) as res:
        req_route.fulfill(status=res.status_code, headers=dict(res.headers), body=res.data)


if __name__ == "__main__":
    test = ContainerTests()
    test.setUp()
    pref.OVERRIDES, pref.LOCKS = pref.environment({"HUMAX_PORT":"2121","WEB_BIND":"127.0.0.1"})
    test.post("logout")
    errors = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page()
            page.set_default_timeout(4000)
            page.route("**/*", simulate)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(test.address)
            page.fill("#code", (lib.CONFIG / "toegangscode.txt").read_text().strip())
            page.click("form button")
            with page.expect_response("**/api/start/scan") as scan:
                page.get_by_role("button", name="Vernieuw", exact=True).click()
            assert scan.value.status == 202
            page.click(".lock")
            page.wait_for_selector(".locked")
            page.click(".preview")
            page.wait_for_selector("dialog[open]")
            page.click("#close")
            page.fill("#search", "onbekend")
            page.wait_for_selector("#empty")
            page.fill("#search", "")
            page.select_option("#filter", "locked")
            page.wait_for_selector(".card")
            page.click("text=Instellingen")
            assert page.locator("#ftpPort").is_disabled()
            assert page.locator("#ftpPort").input_value() == "2121"
            assert page.locator("#layout").input_value() == "YYYY-MM-DD"
            page.select_option("#layout", "YYYY/MM/DD")
            page.fill("#minutes", "45")
            page.fill("#days", "20")
            page.click("#add")
            page.locator(".slot input").nth(2).fill("15:00")
            page.locator(".slot input").nth(3).fill("16:00")
            with page.expect_response("**/api/options"):
                page.click("text=Wijzigingen opslaan")
            page.wait_for_selector("#toast")
            assert len(lib.options()["windows"]) == 2
            assert lib.options()["layout"] == "YYYY/MM/DD"
            assert lib.options()["minutes"] == 45 and lib.options()["days"] == 20
            page.click("#serverTab")
            assert page.locator("#bind").is_disabled()
            assert page.locator("#port").is_enabled()
            page.click("#videoTab")
            page.check("#quickSync")
            with page.expect_response("**/api/video"):
                page.click("#videoOptions button")
            assert lib.options()["encoder"] == "auto"
            assert len(lib.options()["windows"]) == 2
            page.click("text=Logboek")
            page.wait_for_selector("#events span")
            page.set_viewport_size({"width": 375, "height": 810})
            for name in ["library", "logs", "settings"]:
                page.click("[data-tab=" + name + "]")
                assert page.evaluate("document.body.scrollWidth") <= 375, name
            page.click("#logout")
            page.wait_for_selector("#code")
            assert not errors, errors
            browser.close()
    finally:
        test.doCleanups()
