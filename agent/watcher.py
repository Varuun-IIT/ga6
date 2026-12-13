"""GA6 'The chart without a CSV' overnight agent.

Polls the exam's night-chart status every 30 s. When a chart opens it:
  1. downloads the chart page,
  2. runs Claude Code headless to extract exact values into report.json,
  3. commits report.json + README.md + extract.txt to the public repo, pushes,
  4. submits the commit permalink and retries with feedback until full marks
     or the deadline.

Secrets live in config.json (never copied into the repo). Run: python watcher.py
"""
import ctypes, datetime as dt, glob, json, os, re, subprocess, sys, time
import urllib.parse, urllib.request
try:  # use the OS certificate store (fixes CERTIFICATE_VERIFY_FAILED behind antivirus HTTPS inspection)
    import truststore; truststore.inject_into_ssl()
except ImportError:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
CI = bool(os.environ.get("GITHUB_ACTIONS"))
if CI:  # GitHub Actions: secrets come from env, the checkout is the report repo
    CFG = {"email": os.environ["GA6_EMAIL"], "quizSign": os.environ["GA6_QUIZSIGN"],
           "repo_url": f"https://github.com/{os.environ['GITHUB_REPOSITORY']}", "claude_exe": "claude"}
    REPO_DIR = os.environ["GITHUB_WORKSPACE"]
    WORK = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "work")
else:
    CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
    REPO_DIR = os.path.join(HERE, CFG.get("repo_dir", "ga6-chart"))
    WORK = os.path.join(HERE, "work")
BASE = "https://exam.sanand.workers.dev"
QID = "q-night-chart-server"
EMAIL, SIGN = CFG["email"], CFG["quizSign"]
REPO_URL = CFG["repo_url"].rstrip("/").removesuffix(".git")  # https://github.com/user/ga6-chart
os.makedirs(WORK, exist_ok=True)
LOG = os.path.join(WORK if CI else HERE, "watcher.log")
POLL = 30
# Stop polling after this many seconds when idle (Actions jobs max out at 6 h). 0 = forever.
MAX_IDLE_RUNTIME = int(os.environ.get("MAX_IDLE_RUNTIME", "0"))
START = time.time()
QS = urllib.parse.urlencode({"email": EMAIL, "quizSign": SIGN, "questionId": QID})
UA = {"User-Agent": "Mozilla/5.0 ga6-night-agent"}


def log(*a):
    line = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S ") + " ".join(map(str, a))
    for secret in (SIGN, EMAIL, urllib.parse.quote(EMAIL), urllib.parse.quote_plus(SIGN)):
        if secret:
            line = line.replace(secret, "***")
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def keep_awake():
    try:  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED: stop Windows idle-sleeping while we run
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
    except Exception:
        pass


def http(path, data=None, timeout=60):
    req = urllib.request.Request(BASE + path, headers=dict(UA))
    if data is not None:
        req.data = json.dumps(data).encode()
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def status():
    code, body = http("/night-chart-status?" + QS)
    if code != 200:
        raise RuntimeError(f"status HTTP {code}: {body[:200]}")
    return json.loads(body)


def parse_deadline(d):
    if d is None:
        return time.time() + 30 * 60
    if isinstance(d, (int, float)):
        return d / 1000 if d > 1e11 else d
    return dt.datetime.fromisoformat(str(d).replace("Z", "+00:00")).timestamp()


def git(*args, check=True):
    r = subprocess.run(["git", "-C", REPO_DIR, *args], capture_output=True, text=True, timeout=180)
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout.strip()


def find_claude():
    if CFG.get("claude_exe"):
        return CFG["claude_exe"]
    hits = glob.glob(os.path.expanduser(r"~\.vscode\extensions\anthropic.claude-code-*\resources\native-binary\claude.exe"))
    if not hits:
        raise RuntimeError("claude.exe not found; set claude_exe in config.json")
    return max(hits, key=os.path.getmtime)


def run_claude(prompt, timeout):
    exe = find_claude()
    log(f"running Claude ({exe}), timeout {int(timeout)}s")
    # Unattended, so no prompts can be answered: pre-approve only what extraction needs.
    cmd = [exe, "-p", prompt, "--permission-mode", "acceptEdits",
           "--allowedTools", "Read", "Write", "Edit", "Glob", "Grep",
           "Bash(python:*)", "Bash(python -I:*)", "Bash(node:*)", "Bash(ls:*)", "Bash(cat:*)", "Bash(head:*)",
           "Bash(grep:*)", "Bash(curl:*)",
           "--output-format", "text"]
    if CFG.get("model"):
        cmd += ["--model", CFG["model"]]
    try:
        r = subprocess.run(cmd, cwd=WORK, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=max(60, timeout))
        log("claude exit", r.returncode, "|", (r.stdout or "")[-1500:], (r.stderr or "")[-500:])
    except subprocess.TimeoutExpired:
        log("claude timed out")


PROMPT = """You are an autonomous data-extraction agent working unattended against a deadline ({mins} minutes left). Work fast.

Task: extract the EXACT revenue values from an interactive chart and write them to report.json in the current directory.

Inputs in the current directory:
- chart.html : the chart page HTML as served (inspect it and every script/data it references).
- chart_url.txt : the live chart URL (contains a private sign-in token: NEVER write it, the token or any email address into report.json, extract.txt or notes.md).
- harvest/ : already captured from the LIVE chart in headless Chromium:
    rendered.html (DOM after JS ran), page_text.txt, screenshot_full.png and screenshot_chart_*.png (look at them),
    chart_objects.json (Chart.js/ECharts/Highcharts/Plotly/d3-bound data and page globals),
    net/ (every network response body; net/index.txt lists them), console.txt,
    tooltips.txt (every text that appeared while the mouse swept the chart, with x,y; usually contains the exact values).
- Python 3.10 (with playwright) and Node are installed if you need to decode/compute something. Running a live browser yourself may be blocked; rely on harvest/ first.

Required output files (current directory):
1. report.json : {{"assignment": "<the assignment ID shown on the chart>", "values": {{"D01": 12345, "D02": 67890, ...}}}}
   - Every date code shown on the chart must be present; values are whole-dollar integers (exact, not estimated from pixel heights).
2. extract.txt : a reproducible extraction script or step-by-step agent instructions describing how you got the values (refer to the chart URL only as <CHART_URL>).
3. notes.md : one short paragraph on what the chart was and your method (no secrets).

You are unattended: nobody can answer questions or approve anything, so never ask; just act. Keep every script and file you create inside the current directory (no scratchpad/temp dirs), and only touch files in the current directory. Do not use git or submit anything; the caller publishes report.json.

Strategy: first look for the underlying data in the HTML/JS (embedded arrays, JSON, encoded/obfuscated data, fetched endpoints). If the values are only available interactively (tooltips, hover, clicks, pagination, zoom), drive the live page with Playwright (headless Chromium) and read every tooltip/label. Cross-check: the number of date codes and plausibility of values. Read any on-chart instructions carefully (units, currency, scaling such as "in thousands" -> convert to whole dollars).
{feedback}
Do not stop until report.json is written and valid JSON."""


def scrub_check(text):
    low = text.lower()
    if EMAIL.lower() in low or SIGN in text or "quizsign" in low or "questiondata?" in low:
        raise RuntimeError("secret detected in output file; refusing to publish")


def sync_repo():
    # Start from the remote tip so a laptop and an Actions run never conflict; we rewrite our files anyway.
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    git("fetch", "-q", "origin", branch)
    git("reset", "-q", "--hard", f"origin/{branch}")


def publish(report, extract, notes):
    sync_repo()
    vals = report["values"]
    readme = (f"# GA6 night chart report\n\nAssignment: `{report['assignment']}`\n\n"
              f"Extracted {len(vals)} exact daily revenue values into `report.json` "
              f"by an unattended AI agent (Claude Code, headless). Method and reproduction steps are in `extract.txt`.\n\n"
              f"{notes.strip()}\n\nGenerated {dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}.\n")
    files = {"report.json": json.dumps(report, indent=2) + "\n", "README.md": readme, "extract.txt": extract}
    for name, content in files.items():
        scrub_check(content)
        with open(os.path.join(REPO_DIR, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
    git("add", *files)
    git("commit", "-q", "-m", f"Report for {report['assignment']}", "--allow-empty")
    try:
        git("push", "-q", "origin", "HEAD")
    except RuntimeError:  # someone else pushed meanwhile: replay our commit on top and retry once
        sha = git("rev-parse", "HEAD")
        sync_repo()
        git("cherry-pick", "-q", "--strategy-option=theirs", sha)
        git("push", "-q", "origin", "HEAD")
    sha = git("rev-parse", "HEAD")
    return f"{REPO_URL}/blob/{sha}/report.json"


def load_outputs():
    p = os.path.join(WORK, "report.json")
    if not os.path.exists(p):
        raise RuntimeError("Claude did not write report.json")
    report = json.load(open(p, encoding="utf-8"))
    assert isinstance(report.get("assignment"), str) and report["assignment"], "missing assignment"
    vals = report.get("values")
    assert isinstance(vals, dict) and vals, "missing values"
    report["values"] = {k: int(round(float(v))) for k, v in vals.items()}
    rd = lambda n: open(os.path.join(WORK, n), encoding="utf-8").read() if os.path.exists(os.path.join(WORK, n)) else ""
    extract = rd("extract.txt") or "Values extracted by a headless Claude Code agent from the chart page (<CHART_URL>); see README.md."
    return report, extract, rd("notes.md")


def handle_window(st):
    deadline = parse_deadline(st.get("deadline"))
    log("CHART OPEN. deadline", dt.datetime.fromtimestamp(deadline), "score", st.get("score"))
    os.makedirs(WORK, exist_ok=True)
    for f in ("report.json", "extract.txt", "notes.md"):
        try: os.remove(os.path.join(WORK, f))
        except FileNotFoundError: pass
    chart_url = BASE + "/questionData?" + QS
    code, html = http("/questionData?" + QS)
    log("chart page HTTP", code, len(html), "bytes")
    open(os.path.join(WORK, "chart.html"), "w", encoding="utf-8").write(html)
    open(os.path.join(WORK, "chart_url.txt"), "w", encoding="utf-8").write(chart_url)
    try:
        r = subprocess.run([sys.executable, os.path.join(HERE, "harvest.py"), chart_url, os.path.join(WORK, "harvest")],
                           capture_output=True, text=True, timeout=330)
        log("harvest:", r.stdout.strip()[-300:], r.stderr.strip()[-500:])
    except Exception as e:
        log("harvest failed:", repr(e))

    feedback, attempt, best = "", 0, None
    while time.time() < deadline - 45:
        attempt += 1
        left = deadline - time.time()
        run_claude(PROMPT.format(mins=int(left // 60), feedback=feedback), timeout=left - 40)
        try:
            report, extract, notes = load_outputs()
            link = publish(report, extract, notes)
            log("submitting", link)
            code, body = http("/night-chart-submit", {"email": EMAIL, "quizSign": SIGN, "url": link})
            log("submit HTTP", code, body[:500])
            res = json.loads(body)
        except Exception as e:
            log("attempt", attempt, "failed:", repr(e))
            feedback = f"\nPREVIOUS ATTEMPT FAILED: {e}. Fix this.\n"
            continue
        if code == 200 and res.get("total") and res.get("correct") == res.get("total"):
            log(f"FULL MARKS {res['correct']}/{res['total']} score {res.get('score')}")
            return True
        best = res
        feedback = (f"\nA previous attempt is in report.json and was graded: {res.get('correct')}/{res.get('total')} exact values "
                    f"(server said: {body[:300]}). Some values are wrong or missing. Re-examine the chart carefully, "
                    f"find which values are wrong (exact integers, all date codes, correct assignment ID), and rewrite report.json.\n")
        # keep previous report.json in place so Claude can improve it
    log("window ended; best result", best)
    return False


def main():
    log("watcher started; repo", REPO_DIR)
    while True:
        keep_awake()
        try:
            st = status()
            if st.get("active"):
                if handle_window(st) or status().get("score", 0) >= 1:
                    log("done: best score is full. Exiting.")
                    return
            elif st.get("score", 0) >= 1:
                log("best score already full; exiting.")
                return
        except Exception as e:
            log("poll error:", repr(e))
        if dt.datetime.now(dt.timezone.utc) > dt.datetime(2026, 12, 20, 18, 35, tzinfo=dt.timezone.utc):
            log("past assignment due date; exiting.")
            return
        if MAX_IDLE_RUNTIME and time.time() - START > MAX_IDLE_RUNTIME:
            log("idle runtime budget used; handing over to the next scheduled run.")
            return
        time.sleep(POLL)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        print(status())
    else:
        main()
