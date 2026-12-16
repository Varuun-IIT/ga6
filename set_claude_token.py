"""Store a new CLAUDE_CODE_OAUTH_TOKEN repo secret from the clipboard (never printed),
then restart the Actions watcher so it picks the token up.
Usage: copy the sk-ant-oat... token, then run  python set_claude_token.py"""
import json, subprocess, sys, time, urllib.request
from base64 import b64encode
import truststore; truststore.inject_into_ssl()
from nacl import encoding, public

REPO = "Varuun-IIT/ga6"
out = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\nusername=Varuun-IIT\n\n",
                     capture_output=True, text=True).stdout
gh_token = dict(l.split("=", 1) for l in out.splitlines() if "=" in l)["password"]


def gh(path, data=None, method=None):
    req = urllib.request.Request("https://api.github.com" + path, method=method, headers={
        "Authorization": f"Bearer {gh_token}", "Accept": "application/vnd.github+json", "User-Agent": "ga6-setup"})
    if data is not None:
        req.data = json.dumps(data).encode()
    try:
        with urllib.request.urlopen(req) as r:
            body = r.read()
            return r.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        body = e.read()
        return e.code, json.loads(body) if body else {}


import os
tok = os.environ.get("CLAUDE_TOKEN") or subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                     capture_output=True, text=True, encoding="utf-8").stdout.strip()
if not tok.startswith("sk-ant-oat"):
    sys.exit("Clipboard does not hold an sk-ant-oat... token. Run `claude setup-token`, copy the token, retry.")
print(f"Read a token from the clipboard ({len(tok)} chars, starts sk-ant-oat).")

_, key = gh(f"/repos/{REPO}/actions/secrets/public-key")
box = public.SealedBox(public.PublicKey(key["key"].encode(), encoding.Base64Encoder()))
code, _ = gh(f"/repos/{REPO}/actions/secrets/CLAUDE_CODE_OAUTH_TOKEN",
             {"encrypted_value": b64encode(box.encrypt(tok.encode())).decode(), "key_id": key["key_id"]}, "PUT")
print("Secret CLAUDE_CODE_OAUTH_TOKEN:", "saved" if code in (201, 204) else f"FAILED ({code})")
if code not in (201, 204):
    sys.exit(1)
subprocess.run(["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value ' '"])  # wipe clipboard

_, runs = gh(f"/repos/{REPO}/actions/runs?status=in_progress")
for r in runs.get("workflow_runs", []):
    c, _ = gh(f"/repos/{REPO}/actions/runs/{r['id']}/cancel", {}, "POST")
    print("Cancelled old run", r["id"], c)
time.sleep(10)
c, _ = gh(f"/repos/{REPO}/actions/workflows/night-chart.yml/dispatches", {"ref": "main"}, "POST")
print("Started a fresh watcher run" if c == 204 else f"Could not start run ({c})")
print(f"Watch: https://github.com/{REPO}/actions")
