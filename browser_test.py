"""Optionele ontwikkeltest: Playwright met Chromium. Geen verbinding met echte hosts."""
import json
import secrets
from unittest.mock import patch
from playwright.sync_api import expect, sync_playwright
from test_container import ContainerTests
from test_hmt import example as hmt_example
import humax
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


def check_dialogs(browser, fallback):
    page = browser.new_page(has_touch=True, viewport={"width":375,"height":810})
    page.route("**/*", simulate)
    if fallback:
        page.add_init_script("delete HTMLDialogElement.prototype.closedBy")
    page.goto(test.address)
    for selector, opener in (("#information",".info"),("#player",".open-recording")):
        dialog = page.locator(selector)
        button = page.locator(".recording").first.locator(opener)
        for click in (page.mouse.click,page.touchscreen.tap):
            button.click()
            expect(dialog).to_be_visible()
            box = dialog.bounding_box()
            click(box["x"]+12,box["y"]+12)
            expect(dialog).to_be_visible()
            click(2,2)
            expect(dialog).to_be_hidden()
            expect(button).to_be_focused()
    page.close()


if __name__ == "__main__":
    test = ContainerTests()
    test.setUp()
    pref.OVERRIDES, pref.LOCKS = pref.environment({"HUMAX_PORT":"2121","WEB_BIND":"127.0.0.1"})
    test.post("options",{"host":"192.168.1.50", "pin":str(secrets.randbelow(10000)).zfill(4)})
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
            test.movie.with_suffix(".hmt").write_bytes(hmt_example())
            lib.finish(lib.claim(), {".mp4":proxy,".jpg":poster}, "CPU", 7200,
                       original_info={"video":{"codec_name":"h264","width":1920,"height":1080,"fps":25,
                                               "field_order":"tt"},"audio":[{"codec_name":"mp2","channels":2}]},
                       proxy_info={"video":{"codec_name":"h264","width":640,"height":360,"fps":25,
                                            "field_order":"progressive"},"audio":[{"codec_name":"aac"}]})
            (lib.DATA / ("Lang programma " * 8 + "_20261229_1200.ts")).write_bytes(b"test")
            lib.index()
            page.goto(test.address)
            page.fill("#code", (lib.CONFIG / "toegangscode.txt").read_text().strip())
            page.click("form button")
            sync = page.locator("header .bar > button")
            expect(sync).to_have_count(1)
            expect(sync).to_have_accessible_name("Synchronisatie onderbreken")
            expect(sync).to_have_css("background-color","rgba(0, 0, 0, 0)")
            expect(page.locator(".status button")).to_have_count(0)
            with page.expect_response("**/api/start/scan") as scan:
                page.get_by_role("button", name="Vernieuw", exact=True).click()
            assert scan.value.status == 202
            rows = page.locator("#recordings > li")
            expect(rows.first.locator("img")).to_have_js_property("naturalWidth",160)
            assert rows.count() == 2
            page.fill("#search","café")
            expect(rows).to_have_count(1)
            expect(rows.first.locator(".recording-title")).to_have_text("Café <test>")
            expect(rows.first.locator(".recording-title test")).to_have_count(0)
            page.fill("#search","")
            for selector in ("main","header .bar"):
                rect = page.locator(selector).bounding_box()
                assert rect["width"] == 1120 and rect["x"] == 80
            assert "10 B" not in rows.first.locator(".recording-meta").inner_text()
            assert "4 B" not in rows.last.locator(".recording-meta").inner_text()
            planned = rows.first.locator(".recording-meta > time")
            expect(planned).to_have_attribute("title", "Geplande start: 29/12/2026 22:00")
            expect(planned.locator("span")).to_have_text(["22:00", "29/12"])
            expect(rows.last.locator(".recording-meta > time span")).to_have_text(["12:00", "29/12"])
            expect(rows.first.locator(".channel")).to_have_text("Test HD")
            expect(rows.last.locator(".channel")).to_have_count(0)
            # De zender begint bij korte en lange opnames in dezelfde kolom.
            items = lib.overview()
            items.append(dict(items[0], id="d"*32, title="Zonder duur", scheduledLocal="2026-09-01T10:00:00",
                              duration=None, proxy="wachtrij", channel="NPO 3"))
            items.append(dict(items[0], id="c"*32, title="Test", scheduledLocal="2026-08-05T18:57:00",
                              duration=120, channel="Voorbeeld Televisienetwerk"))
            with patch.object(lib, "overview", return_value=items):
                page.evaluate("refresh()")
                expect(rows.last.locator(".recording-meta > time span")).to_have_text(["18:57","05/08"])
                expect(rows.last.locator(".duration")).to_have_text("2min.")
                for width in (1280,801,768,600,421,375,320):
                    page.set_viewport_size({"width":width,"height":810})
                    channel = rows.last.locator(".channel").bounding_box()
                    assert rows.locator(".channel").evaluate_all("els=>new Set(els.map(el=>el.offsetLeft)).size===1")
                    assert channel["x"] + channel["width"] <= rows.last.locator(".info").bounding_box()["x"]
                    duration = rows.last.locator(".duration").bounding_box()
                    if width > 600:
                        assert channel["y"] == duration["y"] and channel["x"] > duration["x"] + duration["width"]
                    else:
                        assert channel["y"] >= duration["y"] + duration["height"]
                    assert rows.last.evaluate("el=>el.scrollWidth<=el.clientWidth")
                page.set_viewport_size({"width":1280,"height":810})
            page.evaluate("refresh()")
            # Een andere opname valt tussen de gids- en de bestandsdatum.
            server.watch.pending["b"*32] = {"id":"b"*32,"title":"Later","recorded":"2026-12-29T23:00:00",
                                            "size":1000,"remote":"growing"}
            page.evaluate("refresh()")
            expect(rows.first.locator(".recording-title")).to_have_text("Later")
            page.select_option("#sort", "old")
            expect(rows.last.locator(".recording-title")).to_have_text("Later")
            server.watch.pending.clear()
            page.evaluate("refresh()")
            page.select_option("#sort", "new")
            expect(rows.first.locator(".duration")).to_have_text("120min.")
            server.watch.online = True
            server.watch.measure({}, 0, 2)
            page.evaluate("refresh()")
            expect(page.locator("#activity")).to_contain_text("Opnamelijst leeg, wacht op bevestiging")
            expect(rows.locator(".warning")).to_have_count(0)
            server.watch.measure({}, 180, 2)
            page.evaluate("refresh()")
            expect(page.locator("#activity")).to_contain_text("geen automatische verwijdering")
            expect(rows.first.locator(".warning")).to_have_text("Niet gevonden op Humax")
            expect(rows.last.locator(".warning")).to_have_count(0)
            page.select_option("#filter", "missing")
            expect(rows).to_have_count(1)
            expect(rows.first.locator(".recording-title")).to_have_text("Café <test>")
            server.watch.reset_samples()
            page.evaluate("refresh()")
            expect(rows).to_have_count(0)
            page.select_option("#filter", "all")
            assert "In wachtrij" in rows.last.inner_text()
            assert "360p" not in page.inner_text("#recordings")
            expect(rows.locator(".info")).to_have_count(2)
            check_dialogs(browser, fallback=False)
            check_dialogs(browser, fallback=True)
            dialog = page.locator("#information")
            rows.first.locator(".info").click()
            expect(dialog).to_be_visible()
            expect(page.locator("#player")).to_be_hidden()
            expect(dialog.get_by_role("tab")).to_have_text(["Programma","Media","Proxy"])
            panel = dialog.get_by_role("tabpanel")
            expect(panel).to_contain_text("Café <test>")
            assert not panel.locator("test").count()
            expect(panel).to_contain_text("Een scène met één acteur.")
            expect(panel).to_contain_text("5 · Test HD")
            for width in (1280,375,320):
                page.set_viewport_size({"width":width,"height":810})
                for text in ("1920 × 1080","640 × 360","Café <test>"):
                    page.keyboard.press("ArrowRight")
                    expect(panel).to_contain_text(text)
                    if text.startswith("1920"):
                        expect(panel).to_contain_text("10 B")
                    assert dialog.evaluate("el=>el.scrollWidth<=el.clientWidth")
            page.keyboard.press("Escape")
            expect(rows.first.locator(".info")).to_be_focused()
            page.keyboard.press("ArrowDown")
            page.keyboard.press("Enter")
            expect(panel).to_contain_text("Geen leesbare programmagegevens")
            page.click("#proxyTab")
            expect(panel).to_contain_text("wachtrij")
            page.click("#infoClose")
            page.evaluate("""() => {
                const buttons = document.querySelectorAll('.recording .info');
                buttons[0].click();
                document.getElementById('information').close();
                buttons[1].click();
            }""")
            expect(panel).to_contain_text("Geen leesbare programmagegevens")
            page.click("#infoClose")
            page.set_viewport_size({"width":1280,"height":810})
            converting = lib.claim()
            media._progress = media.Progress(converting["id"], 100)
            media._progress.start("Intel Quick Sync")
            media._progress.report({"out_time_us":"42000000", "speed":"2.5x"})
            poster.write_bytes(test.movie.with_suffix(".jpg").read_bytes())
            lib.publish_poster(converting, poster)
            page.evaluate("refresh()")
            expect(rows.last.locator("img")).to_have_js_property("naturalWidth",160)
            assert "Proxy maken" in rows.last.inner_text()
            assert rows.last.locator(".play, .quality").count() == 0
            assert rows.first.locator(".play").count() == 1
            conversion = page.locator(".meter.conversion")
            assert conversion.locator("progress").evaluate("p=>p.value") == 42
            assert "Intel Quick Sync" in conversion.inner_text()
            assert "2,5×" in conversion.inner_text() and "0:24 resterend" in conversion.inner_text().replace("\xa0"," ")
            rows.first.locator("img").evaluate("img=>window.posterBefore=img")
            server.activity = server.SYNC_TASKS[1]
            job = {"id":"a"*32, "title":"Nieuw <programma>", "recorded":"2026-12-31T12:00:00",
                   "size":3000000000, "total":3000000000, "received":750000000, "ms":75000}
            server.worker_line(lib.DOWNLOADING + json.dumps(job))
            page.evaluate("refresh()")
            assert rows.count() == 3 and "1 download · 1 conversie" in page.inner_text("#jobs")
            assert page.evaluate("posterBefore.isConnected")
            page.select_option("#filter", "active")
            assert rows.count() == 2 and rows.first.locator("button:not(.info), .play").count() == 0
            assert "Nieuw <programma>" in rows.first.inner_text()
            download = rows.first.locator(".meter.download")
            assert "25%" in download.inner_text() and "750 MB / 3 GB" in download.inner_text()
            assert "10 MB/s" in download.inner_text() and "3:45 resterend" in download.inner_text().replace("\xa0"," ")
            rows.last.locator(".lock").focus()
            page.keyboard.press("ArrowUp")
            page.keyboard.press("Enter")
            assert not page.locator("dialog[open]").count()
            page.evaluate("window.beforeUpdate=document.activeElement")
            with page.expect_response("**/api/progress"):
                media._progress.report({"out_time_us":"48000000", "speed":"2x"})
                server.worker_line(lib.DOWNLOADING + json.dumps({**job,"received":1500000000,"ms":150000}))
            expect(download.locator("progress")).to_have_js_property("value",50)
            assert conversion.locator("progress").evaluate("p=>p.value") == 48
            assert page.evaluate("beforeUpdate===document.activeElement && beforeUpdate.parentNode.classList.contains('incoming')")
            expect(sync).to_have_accessible_name("Synchronisatie onderbreken")
            for width in (1280, 1001, 801, 768, 421, 390, 375, 320):
                page.set_viewport_size({"width":width,"height":810})
                assert sync.bounding_box()["y"] < page.locator(".brand").bounding_box()["y"] + 20
                tools = page.locator("#library .tools").bounding_box()
                scan_button = page.locator("#library .tools #scan").bounding_box()
                assert abs(scan_button["x"]+scan_button["width"]-tools["x"]-tools["width"]) < 1
                neighbor = page.locator("#sort" if width>600 else ".search").bounding_box()
                assert neighbor["x"]+neighbor["width"] < scan_button["x"]
                assert abs(neighbor["y"]-scan_button["y"]) <= 2
                first, second = rows.first.bounding_box(), rows.last.bounding_box()
                thumb = rows.first.locator(".thumbnail").bounding_box()
                title = rows.first.locator(".recording-title").bounding_box()
                assert first["y"] + first["height"] <= second["y"] + 1
                assert thumb["width"] <= 144 and thumb["x"] + thumb["width"] < title["x"]
                if width == 1280:
                    assert thumb["width"] == 144 and title["x"] - thumb["x"] - thumb["width"] >= 40
                assert page.evaluate("document.body.scrollWidth") <= width
                assert page.locator(".meter").evaluate_all(
                    "ms=>ms.every(m=>m.scrollWidth<=m.clientWidth && m.querySelector('progress').offsetWidth>60)")
            page.set_viewport_size({"width":375,"height":810})
            # Bij het aanvullen van bijbestanden hoort de download bij de bestaande regel.
            server.worker_line(lib.DOWNLOADING + json.dumps({**job,"id":converting["id"]}))
            page.evaluate("refresh()")
            assert rows.count()==1 and rows.first.locator("progress").count()==2
            server.worker_line(lib.DOWNLOADING + json.dumps(job))
            page.evaluate("refresh()")
            assert rows.count()==2
            page.once("dialog", lambda dialog: dialog.dismiss())
            sync.click()
            assert server.activity == server.SYNC_TASKS[1]
            page.once("dialog", lambda dialog: dialog.accept())
            with page.expect_response("**/api/pause") as stopped:
                sync.click()
            assert stopped.value.status == 202
            expect(sync).to_have_accessible_name("Synchronisatie hervatten")
            expect(sync).to_be_disabled()
            server.activity = None
            server.worker_line(lib.DOWNLOADING + "null")
            page.evaluate("refresh()")
            assert rows.count()==1 and conversion.is_visible() and not download.count()
            media._progress = None
            lib.finish(converting)
            page.evaluate("refresh()")
            assert not rows.count() and page.locator("#jobs").is_hidden()
            page.select_option("#filter", "all")
            assert rows.count()==2 and "Conversie mislukt" in rows.last.inner_text()
            expect(sync).to_be_enabled()
            with page.expect_response("**/api/resume"):
                sync.click()
            expect(sync).to_have_accessible_name("Synchronisatie onderbreken")
            server.watch.online = True
            server.watch.due = server.time.monotonic()+180
            server.watch.pending[job["id"]] = {**job,"remote":"growing"}
            page.evaluate("refresh()")
            expect(page.locator("#activity")).to_contain_text("Humax online · Volgende controle over")
            assert "Wordt opgenomen" in rows.first.inner_text() and rows.count()==3
            rows.first.locator(".info").click()
            expect(panel).to_contain_text("na de download")
            page.click("#infoClose")
            assert page.evaluate("document.body.scrollWidth") <= 375
            sync.click()
            expect(page.locator("#activity")).to_contain_text("gepauzeerd")
            expect(sync).to_have_accessible_name("Synchronisatie hervatten")
            assert rows.count()==2
            page.set_viewport_size({"width":1280,"height":810})
            rows.first.locator(".lock").click()
            page.wait_for_selector(".locked")
            assert not page.locator("dialog[open]").count()
            rows.first.locator(".open-recording").focus()
            page.keyboard.press("ArrowDown")
            assert rows.last.locator(".open-recording").evaluate("el=>el===document.activeElement")
            page.keyboard.press("Enter")
            page.wait_for_selector("dialog[open]")
            expect(page.locator("#mp4")).to_be_hidden()
            expect(page.locator("#ts")).to_be_visible()
            expect(page.locator("#retry")).to_be_visible()
            page.click("#close")
            rows.first.locator(".recording-title").click()
            page.wait_for_selector("dialog[open]")
            expect(page.locator("#name")).to_have_text("Café <test>")
            proxy_link = page.get_by_role("link", name="Download proxy", exact=True)
            original_link = page.get_by_role("link", name="Download origineel", exact=True)
            assert proxy_link.get_attribute("href").endswith("/proxy")
            assert original_link.get_attribute("href").endswith("/original")
            for width in (1280,768,375,320):
                page.set_viewport_size({"width":width,"height":810})
                left,right = proxy_link.bounding_box(),original_link.bounding_box()
                group = page.locator("#player .downloads").bounding_box()
                assert left["y"]==right["y"] and left["x"]+left["width"]<right["x"]
                assert abs(right["x"]+right["width"]-group["x"]-group["width"])<1
                assert page.locator("#player").evaluate("el=>el.scrollWidth<=el.clientWidth")
            page.set_viewport_size({"width":1280,"height":810})
            page.click("#close")
            page.fill("#search", "onbekend")
            page.wait_for_selector("#empty")
            page.fill("#search", "")
            page.select_option("#filter", "locked")
            assert rows.count() == 1
            page.click("text=Instellingen")
            expect(page.locator("#diagnose")).to_be_hidden()
            page.fill("#host", "192.168.1.50")
            assert page.locator("#ftpPort").is_disabled()
            assert page.locator("#ftpPort").input_value() == "2121"
            assert page.locator("#layout").input_value() == "YYYY-MM-DD"
            page.select_option("#layout", "YYYY/MM/DD")
            assert page.locator("#interval").input_value()=="3"
            page.fill("#interval", "4")
            page.fill("#days", "20")
            expect(page.locator("#growing")).to_be_checked()
            page.uncheck("#growing")
            page.uncheck("#automatic")
            page.fill("#stableChecks","3")
            page.fill("#connectTimeout","6")
            with page.expect_response("**/api/options"):
                page.click("text=Wijzigingen opslaan")
            page.wait_for_selector("#toast")
            assert not lib.options()["automatic"]
            assert not lib.options()["growing"]
            expect(sync).to_have_accessible_name("Nu synchroniseren")
            expect(sync).to_be_enabled()
            expect(page.locator("#activity")).to_contain_text("Handmatig")
            with patch.object(humax, "connect", side_effect=ConnectionRefusedError):
                with page.expect_response("**/api/start/sync") as started:
                    sync.click()
                assert started.value.status==202
                page.evaluate("refresh()")
                expect(page.locator("#activity")).to_contain_text("Humax offline",timeout=7000)
            server.activity = server.SYNC_TASKS[0]
            page.evaluate("refresh()")
            expect(sync).to_have_accessible_name("Synchronisatie stoppen")
            page.once("dialog", lambda dialog: dialog.accept())
            with page.expect_response("**/api/stop") as stopped:
                sync.click()
            assert stopped.value.status == 202
            server.activity = None
            page.evaluate("refresh()")
            expect(sync).to_have_accessible_name("Nu synchroniseren")
            assert lib.options()["stableChecks"]==3 and lib.options()["connectTimeout"]==6
            assert lib.options()["layout"] == "YYYY/MM/DD"
            assert lib.options()["interval"] == 4 and lib.options()["days"] == 20
            page.click("#serverTab")
            assert page.locator("#bind").is_disabled()
            assert page.locator("#port").is_enabled()
            for field in ("#newCode", "#repeatCode"):
                page.fill(field, secrets.token_urlsafe(6)[:7])
                assert not page.locator(field).evaluate("el=>el.checkValidity()")
                page.fill(field, secrets.token_urlsafe(6))
                assert page.locator(field).evaluate("el=>el.checkValidity()")
                page.fill(field, "")
            page.click("#videoTab")
            expect(page.locator("#videoTest")).to_be_hidden()
            expect(page.locator("#benchmark")).to_be_hidden()
            page.select_option("#encoder", "auto")
            page.select_option("#speed", "2")
            page.select_option("#audio", "fast")
            page.select_option("#intel", "vaapi")
            with page.expect_response("**/api/video"):
                page.click("#videoOptions button")
            assert lib.options()["encoder"] == "auto"
            assert lib.options()["speed"] == 2 and lib.options()["audio"] == "fast" and lib.options()["intel"] == "vaapi"
            page.select_option("#encoder", "required")
            with page.expect_response("**/api/video"):
                page.click("#videoOptions button")
            assert lib.options()["encoder"] == "required"
            assert not lib.options()["automatic"]
            page.get_by_role("button", name="Diagnose", exact=True).click()
            expect(page.locator("#diagnoseTab")).to_have_attribute("aria-pressed","true")
            expect(page.locator("#videoOptions")).to_be_hidden()
            with patch.object(media,"diagnose",side_effect=lambda:lib.put("diagnose",{"FTP":"Test voltooid"})):
                with page.expect_response("**/api/start/diagnose") as started:
                    page.click("#diagnose")
                assert started.value.status==202
                expect(page.locator("#report")).to_contain_text("Test voltooid",timeout=7000)
                expect(page.locator("#copy")).to_be_visible()
            with patch.object(media,"test_video",side_effect=lambda:lib.put("video_test",{"CPU":"Geslaagd"})):
                with page.expect_response("**/api/start/video") as started:
                    page.click("#videoTest")
                assert started.value.status==202
                expect(page.locator("#videoResult")).to_contain_text("Geslaagd",timeout=7000)
            result = {"time":"2026-12-31T12:00:00","rows":[
                {"route":"Intel Quick Sync","method":"Veld via CPU","height":540,"audio":"AAC snel",
                 "cpu":1.5,"load":75,"speed":3,"perHour":900,"size":800000},
                {"route":"Intel VAAPI","method":"Bob","height":360,"audio":"AAC snel","error":"ValueError"}]}
            with patch.object(media,"benchmark",return_value=result):
                with page.expect_response("**/api/start/benchmark"):
                    page.click("#benchmark")
                page.wait_for_selector("#benchRows tr",timeout=7000)
            assert "540p25" in page.inner_text("#benchRows") and "75%" in page.inner_text("#benchRows")
            assert "Mislukt" in page.inner_text("#benchRows")
            for width in (1120,801,600,375,320):
                page.set_viewport_size({"width":width,"height":810})
                assert page.evaluate("document.body.scrollWidth") <= width
            page.set_viewport_size({"width":1280,"height":810})
            page.click("#videoTab")
            old = test.old_movie(".recorder-abc12_34")
            page.click("#findOld")
            page.wait_for_selector("#removeOld")
            assert old.parent.name in page.inner_text("#oldFiles")
            page.once("dialog",lambda dialog:dialog.dismiss())
            page.click("#removeOld")
            assert old.exists()
            page.once("dialog",lambda dialog:dialog.accept())
            page.click("#removeOld")
            expect(page.locator("#oldCount")).to_contain_text("Verwijderd: 1")
            assert not old.exists()
            page.set_viewport_size({"width":375,"height":810})
            assert page.evaluate("document.body.scrollWidth") <= 375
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
