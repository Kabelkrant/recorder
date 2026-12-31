#!/usr/bin/env bash
set -euo pipefail

root=$(mktemp -d)
mkdir "$root/config" "$root/data"
# Houd zowel HTTP als de gesimuleerde FTP-overdracht op loopback.
url=http://127.0.0.1:18045
security=(--read-only --tmpfs /tmp:size=64m,mode=1777 --cap-drop ALL
          --cap-add SETUID --cap-add SETGID --security-opt no-new-privileges:true)
container=$(docker run -d --network host --init "${security[@]}" \
    -e WEB_BIND=127.0.0.1 -e WEB_PORT=18045 -e SYNC_INTERVAL_MINUTES=3 \
    -v "$root/config:/config" -v "$root/data:/data" \
    recorder:test)
trap 'docker logs "$container"; docker rm -f "$container" >/dev/null' EXIT
# Wacht tot Waitress de HTTP-poort op de host heeft geopend.
echo "Wacht op de inlogpagina (hostnetwerk)"
curl -fsS --retry 20 --retry-all-errors --retry-delay 1 --retry-max-time 30 \
    --max-time 3 --output "$root/login.html" "$url/"
grep -q 'Inloggen' "$root/login.html"
curl -fsS --max-time 5 "$url/static/vendor/hls-1.7.5/hls.light.min.js" -o "$root/hls.js"
test -s "$root/hls.js"
curl -fsS "$url/static/recorder.svg" | grep -q '<svg'
echo "Controleer authenticatie en bestandsrechten"
[[ "$(curl -s -o /dev/null -w '%{http_code}' "$url/api")" == 401 ]]
[[ "$(curl -s -o /dev/null -w '%{http_code}' "$url/api/progress")" == 401 ]]
[[ "$(curl -s -o /dev/null -w '%{http_code}' "$url/api/items/test/info/program")" == 401 ]]
[[ "$(curl -s -o /dev/null -w '%{http_code}' "$url/media/test/preview/test/index.m3u8")" == 401 ]]
[[ "$(stat -c '%a' "$root/config/toegangscode.txt")" == 600 ]]
python3 - "$root/config/toegangscode.txt" "$url" <<'PY'
import json, pathlib, sys, urllib.request as http
from http.cookiejar import CookieJar
client = http.build_opener(http.HTTPCookieProcessor(CookieJar()))
url = sys.argv[2]
body = json.dumps({"code": pathlib.Path(sys.argv[1]).read_text()}).encode()
headers = {"Origin": url, "Content-Type": "application/json", "X-Humax": "1"}
assert client.open(http.Request(url + "/api/login", body, headers)).status == 204
state = json.load(client.open(url + "/api"))
assert state["options"]["encoder"] == "cpu"
assert state["options"]["interval"] == 3 and state["locked"]["interval"] == "SYNC_INTERVAL_MINUTES"
assert state["options"]["bind"] == "127.0.0.1" and state["options"]["port"] == 18045
assert json.load(client.open(url + "/api/progress")) == {"download": None, "conversion": None}
PY
[[ "$(stat -c '%u' "$root/config/settings.json")" == "$(id -u)" ]]
[[ ! -e "$root/config/humax.sqlite" ]]
echo "Test actieve FTP via het hostnetwerk"
python3 test_ftp.py "$container"
echo "Test 1080i50, CPU-meting, veldselectie, snelheidslimiet en AAC-kopie met FFmpeg"
docker exec -i --user "$(id -u):$(id -g)" "$container" python - <<'PY'
from pathlib import Path
import subprocess
import tempfile
import media, transcode
# Iedere lijn heeft een eigen helderheidspatroon. Bij de 540p-proef
# mag de horizontale verkleining geen aangrenzende lijnen bijmengen.
raw = b"".join(bytes([16 + (row*31) % 210])*1920 for row in range(1080)) + bytes([128])*(1920*540)
expected = b"".join(raw[row*1920:row*1920+960] for row in range(0,1080,2))
for fmt in ("nv12", "yuv420p"):
    output = subprocess.check_output(media.FF + [
        "-f", "rawvideo", "-s", "1920x1080", "-pix_fmt", fmt, "-i", "pipe:0",
        "-vf", transcode.field_filter("cpu",540)+",format="+fmt, "-frames:v", "1",
        "-c:v", "rawvideo", "-f", "rawvideo", "pipe:1"], input=raw)
    assert output[:960*540] == expected
with tempfile.TemporaryDirectory() as work:
    source = Path(work) / "test.ts"
    info = media.test_source(source)
    assert transcode.supports_qsv(info) and info["duration"] > 0
    original = info["technical"]["video"]
    assert (original["width"], original["height"], original["fps"]) == (1920,1080,25)
    assert original["field_order"] in transcode.INTERLACED
    job = transcode.Progress("test", info["duration"])
    job.start("CPU")
    duration = transcode.encode(transcode.TS + ["-i", str(source)], Path(work) / "proxy.mp4",
                                "cpu", info=info, progress=job)
    assert duration > 0 and job.snapshot()["percent"] is not None
    proxy = job.proxy_info["video"]
    assert (proxy["width"], proxy["height"], proxy["fps"]) == (960,540,25)
    assert proxy["field_order"] == "progressive"
    assert job.wall > 0 and job.cpu > 0
    assert transcode.audio_mode(info, "auto") == "fast"
    for height in (360, 540):
        transcode.encode(transcode.TS + ["-i", str(source)], Path(work) / "field.mp4",
                         "cpu", info=info, progress=job, benchmark=True, test_field=height)
    aac = Path(work) / "aac.ts"
    subprocess.run(media.FF + ["-i", str(source), "-c:v", "copy", "-c:a", "aac", str(aac)], check=True)
    info = media.probe(aac)
    assert transcode.audio_mode(info, "auto") == "copy"
    target = Path(work) / "copy.mp4"
    transcode.encode(transcode.TS + ["-i", str(aac)], target, "cpu", info=info,
                     progress=job, speed=1, audio="copy", preview=True)
    assert job.wall >= .85
    def sound(path):
        return subprocess.check_output(media.FF + ["-i", str(path), "-map", "0:a:0", "-c:a", "copy",
                                                   "-f", "adts", "pipe:1"])
    assert sound(aac) == sound(target)
PY
echo "Test toegang tot /data uitsluitend via een extra opslaggroep"
docker run --rm --network none "${security[@]}" --group-add 23456 \
    --tmpfs /config:uid=12345,gid=12345,mode=0700,size=1m \
    --tmpfs /data:uid=0,gid=23456,mode=0770,size=1m \
    recorder:test python -c '
import os
from pathlib import Path
import start
start.use_config_owner(Path("/config"))
assert os.getuid() == os.getgid() == 12345
assert 23456 in os.getgroups() and 0 not in os.getgroups()
start.check_access(Path("/data"))
Path("/data/test").touch()
'
