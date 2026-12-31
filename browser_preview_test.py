"""Playwright + echte FFmpeg-conversie, zonder verbinding met een tuner."""
from concurrent.futures import ThreadPoolExecutor
import subprocess
from threading import Event
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

import browser_test as web
import library as lib
import media
import test_growing
import test_incoming


def wait(page, condition):
    # Playwrights wait_for_function gebruikt eval, geblokkeerd door onze CSP.
    page.evaluate("""() => new Promise((resolve,reject)=>{
        const start = performance.now();
        function check() {
            if (""" + condition + """) resolve();
            else if (performance.now()-start>16000) reject(new Error(document.querySelector('#detail').textContent));
            else requestAnimationFrame(check);
        }
        check();
    })""")


def check(browser, test):
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("response", lambda r: errors.append(r.status) if "/preview/" in r.url and r.status>=400 else None)
    page.route("**/*", web.simulate)
    page.goto(test.address)
    page.wait_for_selector(".recording.converting")
    page.click(".open-recording")
    video = page.locator("video")
    expect(page.locator("#mp4")).to_be_hidden()
    expect(page.locator("#ts")).to_be_visible()
    wait(page, "video.videoWidth===960 && video.videoHeight===540 && video.currentTime>0.3")
    assert page.evaluate("video.currentTime<3 && playback.available>=4 && playback.total>15")
    expect(page.locator("#transport")).to_be_visible()
    expect(page.locator("#player")).to_contain_text("Beschikbaar tot")
    assert page.evaluate("parseFloat($('seek').style.getPropertyValue('--available'))<100")
    for width in (1280,375,320):
        page.set_viewport_size({"width":width,"height":810})
        assert page.locator("#player").evaluate("el=>el.scrollWidth<=el.clientWidth")
        assert page.locator("#seek").bounding_box()["width"] > 80
    page.click("#togglePlay")
    expect(video).to_have_js_property("paused",True)
    bar = page.locator("#seek").bounding_box()
    page.mouse.move(bar["x"]+5,bar["y"]+bar["height"]/2)
    page.mouse.down()
    page.mouse.move(2,2,steps=4)
    page.mouse.up()
    expect(page.locator("#player")).to_be_visible()
    page.locator("#seek").press("End")
    wait(page, "!video.seeking && video.currentTime>2 && video.currentTime<playback.available")
    page.locator("#seek").press("Home")
    wait(page, "!video.seeking && video.currentTime<0.2")
    page.mouse.click(2,2)
    expect(page.locator("#player")).to_be_hidden()
    wait(page, "!video.hasAttribute('src') && playback===null")
    page.click(".open-recording")
    wait(page, "video.currentTime>0.2 && !video.paused")
    # Een tweede kijker houdt de video gepauzeerd tot de MP4 klaar is.
    paused = browser.new_page()
    paused.route("**/*", web.simulate)
    paused.on("pageerror", lambda e: errors.append(str(e)))
    paused.goto(test.address)
    paused.click(".open-recording")
    wait(paused, "video.currentTime>0.2 && !video.paused")
    paused.click("#togglePlay")
    paused.locator("#seek").press("End")
    wait(paused, "video.paused && !video.seeking && video.currentTime>2")
    return page, paused, errors


def check_old_proxy(browser, test):
    source = lib.DATA / "Archief_20261229_1200.ts"
    source.write_bytes(b"test")
    lib.index()
    row = lib.claim()
    proxy, poster = lib.DATA / "old.mp4", lib.DATA / "old.jpg"
    subprocess.run(media.FF + media.TEST + ["-c:v","libx264","-threads","2",str(proxy)], check=True)
    media.thumbnail(proxy,poster,1)
    lib.finish(row,{".mp4":proxy,".jpg":poster},"CPU",1)
    lib.index(startup=True)
    assert not media.process_next()
    page = browser.new_page()
    page.route("**/*", web.simulate)
    page.goto(test.address)
    page.locator(f'.recording[data-id="{row["id"]}"] .open-recording').click()
    expect(page.locator("#detail")).to_contain_text("360p")
    expect(page.locator("video")).to_have_js_property("videoHeight",360)
    page.close()


def check_download(browser, test):
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/*", web.simulate)
    with test_incoming.staged(test_incoming.example()) as (number,resume,sync,conversion):
        page.goto(test.address)
        row = page.locator(f'.recording[data-id="{number}"]')
        expect(row.locator(".meter.download")).to_be_visible()
        expect(row.locator(".meter.conversion")).to_be_visible()
        expect(row.locator("img")).to_have_js_property("naturalWidth",640)
        expect(row.locator(".play")).to_be_visible()
        page.select_option("#filter","ready")
        expect(row).to_be_visible()
        page.set_viewport_size({"width":360,"height":800})
        assert row.evaluate("el=>el.scrollWidth<=el.clientWidth")
        row.locator(".open-recording").click()
        wait(page, "video.currentTime>0.3 && current.incoming && video.videoHeight===540")
        expect(page.locator("#name")).to_have_text("Test")
        expect(page.locator("#ts")).to_be_hidden()
        expect(page.locator("#mp4")).to_be_hidden()
        page.evaluate("window.initialSource = video.currentSrc; window.initialPlayer = playback.hls")
        page.locator("#seek").press("End")
        wait(page, "playback.waiting && video.currentTime>playback.available-0.5")
        before = page.evaluate("video.currentTime")
        assert not sync.done() and not conversion.done()
        resume.set()
        sync.result(timeout=10)
        assert conversion.result(timeout=20)
        wait(page, f"playback.complete && playback.finalLength>19 && video.currentTime>{before}+0.3")
        source, _ = lib.current(number)
        source.with_suffix(".hmt").write_bytes(web.hmt_example())
        lib.index()
        page.evaluate("refresh()")
        expect(row.locator(".recording-title")).to_have_text("Café <test>")
        expect(page.locator("#name")).to_have_text("Café <test>")
        assert page.evaluate("video.currentSrc===initialSource && playback.hls===initialPlayer")
        expect(page.locator("#ts")).to_be_visible()
        expect(page.locator("#mp4")).to_be_visible()
        assert not errors, errors
    page.close()


def check_growing(browser, stable_seconds=4):
    test = web.test = web.ContainerTests()
    test.setUp()
    page = browser.new_page(viewport={"width":375,"height":810})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/*", web.simulate)
    try:
        lib.finish(lib.claim())
        with test_growing.staged(test_growing.example(),stable_seconds=stable_seconds) as (number,resume,checking,sync,conversion):
            page.goto(test.address)
            row = page.locator(f'.recording[data-id="{number}"]')
            expect(row.locator(".meter.download")).to_contain_text("Wordt opgenomen")
            expect(row.locator(".meter .percent")).to_have_text(["",""])
            expect(row.locator(".play")).to_be_visible(timeout=12000)
            assert row.evaluate("el=>el.scrollWidth<=el.clientWidth")
            row.locator(".open-recording").click()
            wait(page,"current.incoming && video.videoHeight===540 && video.currentTime>0.3")
            expect(page.locator("#name")).to_have_text("Café <test>")
            expect(page.locator("#detail")).to_contain_text("Wordt opgenomen")
            page.evaluate("window.originalSource=video.currentSrc;window.originalPlayer=playback.hls")
            resume.set()
            assert checking.wait(10)
            page.evaluate("refresh()")
            expect(page.locator("#detail")).to_contain_text("Eindcontrole")
            expect(page.locator("#ts")).to_be_hidden()
            expect(page.locator("#mp4")).to_be_hidden()
            # Laat de browser ook tijdens de eindcontrole de afspeellijst vernieuwen.
            expect(page.locator("#mp4")).to_be_visible(timeout=(stable_seconds+15)*1000)
            sync.result(timeout=12)
            assert conversion.result(timeout=15)
            wait(page,"playback.complete && playback.finalLength>23 && video.currentTime>1")
            assert page.evaluate("video.currentSrc===originalSource && playback.hls===originalPlayer")
            expect(page.locator("#ts")).to_be_visible()
            assert not errors, errors
    finally:
        page.close()
        test.doCleanups()


if __name__ == "__main__":
    test = web.test = web.ContainerTests()
    test.setUp()
    release = Event()
    try:
        subprocess.run(media.FF + ["-f","lavfi","-i","testsrc2=size=640x360:rate=25:duration=18",
                       "-f","lavfi","-i","anullsrc=duration=18","-c:v","mpeg2video","-c:a","aac",
                       "-f","mpegts",str(test.movie)], check=True)
        test.mark_managed()
        lib.index()
        lib.put("options",{"speed":2})
        # Laat de browser de gepubliceerde grens inhalen, ook op een snelle CPU.
        original = media.Progress.report
        def gate(job, fields):
            original(job, fields)
            if job.snapshot().get("available",0)>=4:
                assert release.wait(25)
        with sync_playwright() as pw, patch.object(media.Progress,"report",gate), ThreadPoolExecutor(1) as pool:
            browser = pw.chromium.launch()
            conversion = pool.submit(media.process_next)
            try:
                page, paused, errors = check(browser,test)
                for viewer in (page, paused):
                    viewer.evaluate("window.initialSource = video.currentSrc; window.initialPlayer = playback.hls")
                position = paused.evaluate("video.currentTime")
                page.locator("#seek").press("End")
                wait(page, "playback.waiting && video.currentTime>playback.available-0.5")
                before = page.evaluate("video.currentTime")
                release.set()
                wait(page, f"video.currentTime>{before}+0.3")
                assert conversion.result(timeout=30)
                wait(page, "playback.complete && playback.finalLength>17 && video.readyState>=2 && !video.paused")
                assert page.evaluate("video.currentTime") >= before
                wait(paused, "playback.complete && playback.finalLength>17 && video.readyState>=2 && !video.seeking")
                assert paused.evaluate("video.paused")
                assert abs(paused.evaluate("video.currentTime")-position)<0.2
                for viewer in (page, paused):
                    assert viewer.evaluate("video.currentSrc===initialSource && playback.hls===initialPlayer")
                    expect(viewer.locator("#detail")).to_contain_text("540p")
                    expect(viewer.locator("#mp4")).to_be_visible()
                    expect(viewer.locator("#transport")).to_be_visible()
                    assert viewer.evaluate("parseFloat($('seek').style.getPropertyValue('--available'))===100")
                page.click("#close")
                wait(page, "playback===null")
                lib.index(startup=True)
                page.reload()
                page.click(".open-recording")
                wait(page, "playback.complete && playback.finalLength>17 && video.currentTime>0.2")
                expect(page.locator("#detail")).to_contain_text("540p")
                assert page.evaluate("video.currentTime<3")
                page.locator("#seek").press("End")
                wait(page, "video.ended")
                expect(page.locator("#available")).to_be_empty()
                assert not errors, errors
                page.close()
                paused.close()
                check_download(browser, test)
                check_old_proxy(browser, test)
                check_growing(browser)
            finally:
                release.set()
                browser.close()
    finally:
        test.doCleanups()
