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
curl -fsS --retry 6 --retry-connrefused --retry-max-time 30 "$url/" | grep -q 'Inloggen'
[[ "$(curl -s -o /dev/null -w '%{http_code}' "$url/api")" == 401 ]]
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
PY
[[ "$(stat -c '%u' "$root/config/settings.json")" == "$(id -u)" ]]
[[ ! -e "$root/config/humax.sqlite" ]]
if [[ "$mode" == bridge ]]; then
    python3 test_ftp.py "$gateway" "$container"
fi
