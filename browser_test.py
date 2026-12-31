"""Optionele ontwikkeltest: Playwright met Chromium. Geen verbinding met echte hosts."""
from playwright.sync_api import sync_playwright
from test_container import ContainerTests
import library as lib
import media
import preferences as pref
import server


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
            # Eén afspeelbare rij met een kleine testafbeelding en één rij in de wachtrij.
            poster = lib.DATA / "preview.jpg"
            poster.write_bytes(page.screenshot(type="jpeg",clip={"x":0,"y":0,"width":160,"height":90}))
            proxy = lib.DATA / "preview.mp4"
            proxy.write_bytes(b"test")
            lib.finish(lib.claim(), {".mp4":proxy,".jpg":poster}, "CPU", 7200)
            (lib.DATA / ("Lang programma " * 8 + "_20261229_1200.ts")).write_bytes(b"test")
            lib.index()
            page.goto(test.address)
            page.fill("#code", (lib.CONFIG / "toegangscode.txt").read_text().strip())
            page.click("form button")
            with page.expect_response("**/api/start/scan") as scan:
                page.get_by_role("button", name="Vernieuw", exact=True).click()
            assert scan.value.status == 202
            rows = page.locator("#recordings > li")
            rows.first.locator(".thumbnail img").evaluate("img => img.decode()")
            assert rows.count() == 2
            assert "120 min" in rows.first.inner_text()
            assert "In wachtrij" in rows.last.inner_text()
            converting = lib.claim()
            media._progress = media.Progress(converting["id"], 100)
            media._progress.start("Intel Quick Sync")
            media._progress.report({"out_time_us":"42000000", "speed":"2.5x"})
            poster.write_bytes(test.movie.with_suffix(".jpg").read_bytes())
            lib.publish_poster(converting, poster)
            page.evaluate("refresh()")
            rows.last.locator(".thumbnail img").evaluate("img => img.decode()")
            assert "Proxy maken" in rows.last.inner_text()
            assert rows.last.locator(".play, .quality").count() == 0
            assert rows.first.locator(".play").count() == 1
            assert page.locator("#videoProgress").evaluate("p=>p.value") == 42
            assert "Intel Quick Sync" in page.locator("#videoStats").inner_text()
            assert "2,5×" in page.locator("#videoStats").inner_text()
            server.activity = "Geplande synchronisatie"
            page.evaluate("refresh()")
            stop = page.get_by_role("button", name="Synchronisatie stoppen")
            assert stop.is_visible() and not page.locator("#sync").is_visible()
            for width in (1280, 375):
                page.set_viewport_size({"width":width,"height":810})
                first, second = rows.first.bounding_box(), rows.last.bounding_box()
                thumb = rows.first.locator(".thumbnail").bounding_box()
                title = rows.first.locator(".recording-title").bounding_box()
                assert first["y"] + first["height"] <= second["y"] + 1
                assert thumb["width"] <= 112 and thumb["x"] + thumb["width"] < title["x"]
                assert page.evaluate("document.body.scrollWidth") <= width
            page.once("dialog", lambda dialog: dialog.dismiss())
            stop.click()
            assert server.activity == "Geplande synchronisatie"
            page.once("dialog", lambda dialog: dialog.accept())
            with page.expect_response("**/api/stop") as stopped:
                stop.click()
            assert stopped.value.status == 202
            page.wait_for_selector("#stop:disabled")
            server.activity = None
            media._progress = None
            page.evaluate("refresh()")
            assert page.locator("#conversion").is_hidden()
            assert page.locator("#sync").is_enabled() and page.locator("#stop").is_hidden()
            page.set_viewport_size({"width":1280,"height":810})
            rows.first.locator(".lock").click()
            page.wait_for_selector(".locked")
            assert not page.locator("dialog").is_visible()
            rows.first.locator(".open-recording").focus()
            page.keyboard.press("ArrowDown")
            assert rows.last.locator(".open-recording").evaluate("el=>el===document.activeElement")
            page.keyboard.press("Enter")
            page.wait_for_selector("dialog[open]")
            page.click("#close")
            rows.first.locator(".recording-title").click()
            page.wait_for_selector("dialog[open]")
            page.click("#close")
            page.fill("#search", "onbekend")
            page.wait_for_selector("#empty")
            page.fill("#search", "")
            page.select_option("#filter", "locked")
            assert rows.count() == 1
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
            page.select_option("#encoder", "auto")
            with page.expect_response("**/api/video"):
                page.click("#videoOptions button")
            assert lib.options()["encoder"] == "auto"
            page.select_option("#encoder", "required")
            with page.expect_response("**/api/video"):
                page.click("#videoOptions button")
            assert lib.options()["encoder"] == "required"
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
