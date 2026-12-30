#!/usr/bin/env bash
set -euo pipefail

root=$(mktemp -d)
mkdir "$root/config" "$root/data"
container=$(docker run -d --network host --init --read-only --tmpfs /tmp \
    --cap-drop ALL --cap-add SETUID --cap-add SETGID --security-opt no-new-privileges:true \
    -v "$root/config:/config" -v "$root/data:/data" \
    -e HUMAX_HOST=192.168.1.50 -e WEB_BIND=127.0.0.1 recorder:test)
trap 'docker logs "$container"; docker rm -f "$container" >/dev/null' EXIT
url=http://127.0.0.1:8045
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
[[ "$(stat -c '%u' "$root/config/humax.sqlite")" == "$(id -u)" ]]
