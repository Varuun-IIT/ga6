"""One-time interactive setup for watcher.py. Run: python setup.py"""
import json, os, subprocess, sys, urllib.request
try:  # use the Windows certificate store (antivirus/proxy HTTPS inspection breaks Python's own CA bundle)
    import truststore; truststore.inject_into_ssl()
except ImportError:
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "truststore"])
    import truststore; truststore.inject_into_ssl()

HERE = os.path.dirname(os.path.abspath(__file__))
OWNER, REPO_NAME = "Varuun-IIT", "ga6"   # existing public repo https://github.com/Varuun-IIT/ga6

def parse_user(text):
    text = text.strip().strip("﻿")
    for _ in range(2):  # handles both raw JSON and a quoted/double-encoded string
        text = json.loads(text) if isinstance(text, str) else text
    if not isinstance(text, dict) or not text.get("email") or not text.get("quizSign"):
        raise ValueError("JSON has no email/quizSign - are you signed in on the GA6 page?")
    return text

print("""Step 1: open https://exam.sanand.workers.dev/tds-2026-09-ga6 in your browser (signed in),
press F12 -> Console, type:   copy(localStorage.user)   and press Enter.
Then come back here and just press Enter (I read it from the clipboard).""")
while True:
    typed = input("> ").strip()
    src = typed or subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                                  capture_output=True, text=True, encoding="utf-8").stdout
    try:
        user = parse_user(src)
        break
    except Exception as e:
        print(f"  Could not read it ({type(e).__name__}: {e}).")
        print(f"  Got {len(src)} chars starting with: {src[:12]!r}. Run copy(localStorage.user) again, then press Enter.")
cfg = {"email": user["email"], "quizSign": user["quizSign"]}
print("  OK, signed in as", user["email"])

print("\nStep 2: getting your GitHub token from Git Credential Manager (a sign-in window may pop up)...")
print(f"   If asked, sign in as {OWNER} (not another GitHub account).")
out = subprocess.run(["git", "credential", "fill"], input=f"protocol=https\nhost=github.com\nusername={OWNER}\n\n",
                     capture_output=True, text=True).stdout
token = dict(l.split("=", 1) for l in out.splitlines() if "=" in l).get("password")
if not token:
    sys.exit("No GitHub credential. Run `git push` once in any GitHub repo, then retry.")
subprocess.run(["git", "credential", "approve"], input=out + "\n", text=True)

def gh(path, data=None):
    req = urllib.request.Request("https://api.github.com" + path, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "ga6-setup"})
    if data is not None:
        req.data = json.dumps(data).encode()
    try:
        with urllib.request.urlopen(req) as r:
            body = r.read()
            return r.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")

_, me = gh("/user")
print("   GitHub token belongs to:", me.get("login"))
code, repo = gh(f"/repos/{OWNER}/{REPO_NAME}")
if code != 200 or not repo.get("permissions", {}).get("push"):
    sys.exit(f"This GitHub login ({me.get('login')}) cannot push to {OWNER}/{REPO_NAME}. "
             f"Sign in as {OWNER}: run  git credential-manager github login  and retry.")
login = OWNER
cfg["repo_url"] = f"https://github.com/{OWNER}/{REPO_NAME}"
cfg["repo_dir"] = "ga6-repo"   # separate clone, so config.json/work never end up in the public repo
repo_dir = os.path.join(HERE, cfg["repo_dir"])
if not os.path.isdir(os.path.join(repo_dir, ".git")):
    subprocess.run(["git", "clone", f"https://{OWNER}@github.com/{OWNER}/{REPO_NAME}.git", repo_dir], check=True)
if subprocess.run(["git", "-C", repo_dir, "rev-parse", "HEAD"], capture_output=True).returncode:
    # repo is empty: create the first commit on main
    subprocess.run(["git", "-C", repo_dir, "checkout", "-q", "-B", "main"], check=True)
    open(os.path.join(repo_dir, "README.md"), "w").write("# GA6 night chart report\n")
    subprocess.run(["git", "-C", repo_dir, "add", "README.md"], check=True)
    subprocess.run(["git", "-C", repo_dir, "commit", "-q", "-m", "Initial commit"], check=True)
    subprocess.run(["git", "-C", repo_dir, "push", "-q", "-u", "origin", "main"], check=True)
subprocess.run(["git", "-C", repo_dir, "push", "--dry-run", "origin", "HEAD"], check=True)

json.dump(cfg, open(os.path.join(HERE, "config.json"), "w"), indent=2)
print("\nconfig.json written. Checking exam status...")
subprocess.run([sys.executable, os.path.join(HERE, "watcher.py"), "--check"])

# ---------- GitHub Actions: copy agent into the repo, push, set secrets, start ----------
print("\nStep 3: publishing the agent + workflow to", cfg["repo_url"])
import shutil
os.makedirs(os.path.join(repo_dir, "agent"), exist_ok=True)
os.makedirs(os.path.join(repo_dir, ".github", "workflows"), exist_ok=True)
for f in ("watcher.py", "harvest.py"):
    shutil.copy(os.path.join(HERE, f), os.path.join(repo_dir, "agent", f))
shutil.copy(os.path.join(HERE, "night-chart.yml"), os.path.join(repo_dir, ".github", "workflows", "night-chart.yml"))
g = lambda *a, **k: subprocess.run(["git", "-C", repo_dir, *a], **k)
g("add", "agent", ".github", check=True)
if g("diff", "--cached", "--quiet").returncode:
    g("commit", "-q", "-m", "Add night-chart watcher (GitHub Actions)", check=True)
g("push", "-q", "origin", "HEAD", check=True)

print("\nStep 4: storing repo secrets (encrypted)")
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "pynacl"], check=True)
from base64 import b64encode
from nacl import encoding, public

def put_secret(name, value):
    _, key = gh(f"/repos/{login}/{REPO_NAME}/actions/secrets/public-key")
    box = public.SealedBox(public.PublicKey(key["key"].encode(), encoding.Base64Encoder()))
    enc = b64encode(box.encrypt(value.encode())).decode()
    req_code, _ = gh_put(f"/repos/{login}/{REPO_NAME}/actions/secrets/{name}", {"encrypted_value": enc, "key_id": key["key_id"]})
    print(" ", name, "OK" if req_code in (201, 204) else f"FAILED ({req_code})")

def gh_put(path, data):
    req = urllib.request.Request("https://api.github.com" + path, method="PUT", data=json.dumps(data).encode(), headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "ga6-setup"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, None
    except urllib.error.HTTPError as e:
        return e.code, e.read()

put_secret("GA6_EMAIL", cfg["email"])
put_secret("GA6_QUIZSIGN", cfg["quizSign"])
print("""
Step 5: Claude Code token for Actions. A browser opens to authorise your Claude subscription;
when it prints a token starting with sk-ant-oat..., copy it and paste it below.""")
import glob
exes = glob.glob(os.path.expanduser(r"~\.vscode\extensions\anthropic.claude-code-*\resources\native-binary\claude.exe"))
if exes:
    subprocess.run([max(exes, key=os.path.getmtime), "setup-token"])
put_secret("CLAUDE_CODE_OAUTH_TOKEN", input("token> ").strip())

code, _ = gh(f"/repos/{login}/{REPO_NAME}/actions/workflows/night-chart.yml/dispatches", {"ref": "main"})
print("\nStarted first Actions run" if code == 204 else f"\nCould not start run ({code}); start it from the Actions tab")
print(f"Watch it at {cfg['repo_url']}/actions")
print("\nOptional local backup as well:  start_watcher.bat")
