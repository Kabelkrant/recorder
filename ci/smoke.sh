#!/usr/bin/env bash
set -euo pipefail

root=$(mktemp -d)
mkdir "$root/config" "$root/data"
mode=${1:-bridge}
security=()
if [[ "$mode" == bridge ]]; then
    gateway=$(docker network inspect bridge -f '{{(index .IPAM.Config 0).Gateway}}')
    network=(-p 127.0.0.1:18045:8045 -p "$gateway:51000-51003:51000-51003"
             -e "HUMAX_HOST=$gateway" -e "FTP_ACTIVE_IP=$gateway")
    url=http://127.0.0.1:18045
else
    network=(--network host -e HUMAX_HOST=192.168.1.50 -e WEB_BIND=127.0.0.1)
    # Test bij het hostnetwerk ook de optionele beperkingen uit INSTALLATIE.md.
    security=(--read-only --tmpfs /tmp:size=64m,mode=1777 --cap-drop ALL
              --cap-add SETUID --cap-add SETGID --security-opt no-new-privileges:true)
    url=http://127.0.0.1:8045
fi
container=$(docker run -d "${network[@]}" --init "${security[@]}" \
    -v "$root/config:/config" -v "$root/data:/data" \
    recorder:test)
trap 'docker logs "$container"; docker rm -f "$container" >/dev/null' EXIT
# Docker kan de poort al doorsturen voordat Waitress luistert. De eerste
# verbinding kan dan worden geweigerd (curl 7) of verbroken (curl 56).
echo "Wacht op de inlogpagina ($mode)"
curl -fsS --retry 20 --retry-all-errors --retry-delay 1 --retry-max-time 30 \
    --max-time 3 --output "$root/login.html" "$url/"
grep -q 'Inloggen' "$root/login.html"
echo "Controleer authenticatie en bestandsrechten ($mode)"
[[ "$(curl -s -o /dev/null -w '%{http_code}' "$url/api")" == 401 ]]
[[ "$(curl -s -o /dev/null -w '%{http_code}' "$url/api/progress")" == 401 ]]
[[ "$(stat -c '%a' "$root/config/toegangscode.txt")" == 600 ]]
python3 - "$root/config/toegangscode.txt" "$url" <<'PY'
import json, pathlib, sys, urllib.request as http
from http.cookiejar import CookieJar
client = http.build_opener(http.HTTPCookieProcessor(CookieJar()))
url = sys.argv[2]
body = json.dumps({"code": pathlib.Path(sys.argv[1]).read_text()}).encode()
headers = {"Origin": url, "Content-Type": "application/json", "X-Humax": "1"}
assert client.open(http.Request(url + "/api/login", body, headers)).status == 204
assert json.load(client.open(url + "/api"))["options"]["encoder"] == "cpu"
assert json.load(client.open(url + "/api/progress")) == {"download": None, "conversion": None}
PY
[[ "$(stat -c '%u' "$root/config/settings.json")" == "$(id -u)" ]]
[[ ! -e "$root/config/humax.sqlite" ]]
if [[ "$mode" == bridge ]]; then
    echo "Test actieve FTP via de gepubliceerde Docker-poorten"
    python3 test_ftp.py "$gateway" "$container"
else
    echo "Test 1080i-bron, voortgang en 360p-uitvoer met de meegeleverde FFmpeg"
    docker exec -i --user "$(id -u):$(id -g)" "$container" python - <<'PY'
from pathlib import Path
import tempfile
import media, transcode
with tempfile.TemporaryDirectory() as work:
    source = Path(work) / "test.ts"
    info = media.test_source(source)
    assert transcode.supports_qsv(info) and info["duration"] > 0
    job = transcode.Progress("test", info["duration"])
    job.start("CPU")
    duration = transcode.encode(transcode.TS + ["-i", str(source)], Path(work) / "proxy.mp4",
                                "cpu", info=info, progress=job)
    assert duration > 0 and job.snapshot()["percent"] is not None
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
fi
