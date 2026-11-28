#!/usr/bin/env python3
"""scrutiny: reviews the pull requests waiting on you.

Asks GitHub for the open pull requests that request your review. For each PR
head not reviewed yet, a quick check picks the review's rigor, and scrutiny
starts a Codex review thread at that rigor through a local `codex app-server`,
the way the ChatGPT app starts its threads. Every thread runs in one workspace
folder and clones what it needs into a folder for its PR, which goes once the
PR is merged or closed. The app lists the threads in its sidebar under the
workspace, so you can continue them there. When a review is done, it DMs you
in Slack, if you gave it a Slack app.

    scrutiny.py list              the pull requests waiting on you, oldest first
    scrutiny.py review <PR URL>   one pull request, waiting on you or not
    scrutiny.py once              every waiting pull request whose head is new
    scrutiny.py loop              once every SCRUTINY_INTERVAL seconds (300)

Settings come from the environment or .env next to this file (.env.example).
"""
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENV_FILE = HERE / ".env"
PR_URL = re.compile(r"^https://github\.com/([^/]+)/([^/]+)/pull/(\d+)$")

if ENV_FILE.exists():
    for line in ENV_FILE.read_text().splitlines():
        key, sep, value = line.partition("=")
        if sep and not key.lstrip().startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))

WORKSPACE = Path(os.environ.get("SCRUTINY_WORKSPACE", Path.home() / ".scrutiny")).expanduser()
REVIEWS = WORKSPACE / "reviews"  # a folder per PR, which its review thread clones into
# The GitHub search that finds the pull requests waiting on you. The default
# is the open ones that request your review by name.
SEARCH = os.environ.get("SCRUTINY_SEARCH", "is:pr is:open archived:false user-review-requested:@me")
# The model and effort a review thread runs at, per rigor. A quick check at
# low effort (prompts/rigor.md) picks one for each PR. gpt-6-luna didn't find the
# GitHub connector, so it couldn't read the PR.
RIGOR = {"normal": ("gpt-6.2-sol", "xhigh"), "high": ("gpt-6.2-astra", "ultra")}
CHECK = ("gpt-6.2-sol", "low")
SLACK_TOKEN = os.environ.get("SLACK_SCRUTINY_BOT_TOKEN")  # unset: no DM
SLACK_CHANNEL = os.environ.get("SLACK_CHANNEL")  # your Slack member ID: who the bot DMs
if SLACK_TOKEN and not SLACK_CHANNEL:
    sys.exit(f"Set SLACK_CHANNEL in {ENV_FILE} to your Slack member ID, so the bot knows who to DM")


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def gh(*args):
    return subprocess.run(["gh", *args], check=True, stdout=subprocess.PIPE, text=True).stdout


def post(url, body, auth):
    headers = {"Authorization": auth, "Content-Type": "application/json; charset=utf-8"}
    with urllib.request.urlopen(urllib.request.Request(url, json.dumps(body).encode(), headers)) as response:
        return json.load(response)


def waiting():
    """The pull requests waiting on you, oldest first: each one's URL and title."""
    found = json.loads(gh("api", "-X", "GET", "search/issues", "-f", f"q={SEARCH}",
                          "-f", "sort=created", "-f", "order=asc", "-f", "per_page=100"))
    return {item["html_url"]: item["title"] for item in found["items"]}


class Codex:
    """A local `codex app-server`, the program the ChatGPT app talks to."""

    def __init__(self):
        # notify=[] drops the turn-ended hook the ChatGPT app adds to ~/.codex/config.toml.
        # The hook signals Codex Computer Use, which macOS would ask permission
        # for on behalf of whatever app started scrutiny.
        self.server = subprocess.Popen(["codex", "app-server", "-c", "notify=[]"],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.ids = itertools.count()
        self.incoming = self._messages()
        self.request("initialize", {"clientInfo": {"name": "scrutiny", "title": "scrutiny", "version": "1"}})
        self.send({"method": "initialized"})

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.server.terminate()

    def send(self, message):
        self.server.stdin.write(json.dumps(message) + "\n")
        self.server.stdin.flush()

    def _messages(self):
        for line in self.server.stdout:
            message = json.loads(line)
            if "method" in message and "id" in message:
                # Approvals go to Codex's auto review, so nothing should ask us.
                print(f"refused {message['method']}", file=sys.stderr)
                self.send({"id": message["id"], "error": {"code": -32601, "message": "scrutiny takes no requests"}})
            else:
                yield message
        raise RuntimeError(f"codex app-server exited with {self.server.wait()}")

    def request(self, method, params):
        id = next(self.ids)
        self.send({"method": method, "id": id, "params": params})
        for message in self.incoming:
            if message.get("id") == id:
                if "error" in message:
                    raise RuntimeError(f"{method}: {message['error']}")
                return message["result"]

    def has_thread(self, title):
        """Whether a thread with this title exists, archived or not."""
        return any(self.request("thread/list", {"searchTerm": title, "archived": archived})["data"]
                   for archived in (False, True))

    def turn(self, folder, prompt, model, effort, title=None, sandbox="workspace-write"):
        """Runs one turn in a new thread with the settings the ChatGPT app uses.
        A thread with no title is ephemeral: Codex doesn't keep it, so the app
        never lists it. Returns the thread id and the thread's last message."""
        thread = self.request("thread/start", {
            "cwd": str(folder), "model": model, "sandbox": sandbox, "ephemeral": title is None,
            "approvalPolicy": "on-request", "approvalsReviewer": "auto_review",
        })["thread"]["id"]
        if title:
            self.request("thread/name/set", {"threadId": thread, "name": title})
        self.request("turn/start", {"threadId": thread, "effort": effort, "input": [{"type": "text", "text": prompt}]})
        report = ""
        for message in self.incoming:
            params = message.get("params", {})
            if params.get("threadId") != thread:
                continue  # a sub-agent's own thread
            if message.get("method") == "item/completed" and params["item"]["type"] == "agentMessage":
                report = params["item"]["text"]
            elif message.get("method") == "error" and params["willRetry"]:
                error = params["error"]
                print(f"{now()} {title or 'rigor check'} on {model}: {error['message']} {error['additionalDetails'] or ''}", file=sys.stderr)
            elif message.get("method") == "turn/completed":
                turn = params["turn"]
                if turn["status"] != "completed":
                    raise RuntimeError(f"the review turn ended {turn['status']}: {turn.get('error')}")
                return thread, report


def slack_markdown(text):
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"<\2|\1>", text)
    return re.sub(r"\*\*(.+?)\*\*", r"*\1*", text)


def rigor(codex, pr):
    """Has a quick check judge how much rigor the PR's review deserves.
    Returns the level and the check's reason."""
    prompt = (HERE / "prompts" / "rigor.md").read_text().replace("{{PR_URL}}", pr)
    _, answer = codex.turn(WORKSPACE, prompt, *CHECK, sandbox="read-only")
    first, _, why = answer.strip().partition("\n")
    level = first.strip(" *.:`").lower()
    if level not in RIGOR:
        raise RuntimeError(f"the rigor check answered {answer!r}")
    return level, why.strip()


def notify(url, title, thread, level, report):
    """DMs the thread's name and the report's first paragraph, which the brief
    makes the decision and its reason. The rest stays in the thread."""
    if SLACK_TOKEN:
        decision = report.strip().partition("\n\n")[0]
        text = f"*<{url}|{title}>* · {level} rigor\n{slack_markdown(decision)}"
        sent = post("https://slack.com/api/chat.postMessage",
                    {"channel": SLACK_CHANNEL, "text": text, "unfurl_links": False}, f"Bearer {SLACK_TOKEN}")
        if not sent.get("ok"):
            raise RuntimeError(f"Slack: {sent.get('error')}")
    print(f"{now()} {title}: ready in thread {thread}")


def run(url):
    """Reviews a PR at its head commit, unless a thread already did. A thread
    whose review failed counts too, so a failure isn't retried every pass."""
    owner, repo, number = PR_URL.match(url).groups()
    head = gh("pr", "view", url, "--json", "headRefOid", "--jq", ".headRefOid").strip()
    title = f"Review {repo}#{number} at {head[:12]}"
    with Codex() as codex:
        if codex.has_thread(title):
            print(f"{title}: done already")
            return
        folder = REVIEWS / owner / f"{repo}-{number}"
        folder.mkdir(parents=True, exist_ok=True)
        level, why = rigor(codex, url)
        print(f"{now()} reviewing {url} at {level} rigor: {why}")
        brief = (HERE / "prompts" / "review.md").read_text()
        if SLACK_TOKEN:  # there is a DM to react to
            brief += "\n" + (HERE / "prompts" / "slack.md").read_text()
        prompt = brief.replace("{{PR_URL}}", url).replace("{{REVIEW_DIR}}", str(folder)).replace("{{ENV_FILE}}", str(ENV_FILE))
        thread, report = codex.turn(WORKSPACE, prompt, *RIGOR[level], title=title)
    notify(url, title, thread, level, report)


def clean_up():
    """Deletes the folders of PRs that were merged or closed."""
    for folder in REVIEWS.glob("*/*-*"):
        repo, _, number = folder.name.rpartition("-")
        if not (folder.is_dir() and number.isdigit()):
            continue
        name = f"{folder.parent.name}/{repo}"
        try:
            state = gh("pr", "view", f"https://github.com/{name}/pull/{number}", "--json", "state", "--jq", ".state").strip()
        except subprocess.CalledProcessError as error:
            print(f"{name}#{number}: couldn't read its PR: {error}", file=sys.stderr)
            continue
        if state in ("MERGED", "CLOSED"):
            shutil.rmtree(folder)
            print(f"{now()} {name}#{number} is {state.lower()}: deleted {folder}")


def once():
    for url in waiting():
        try:
            run(url)
        except Exception as error:  # one PR's failure doesn't hold up the others
            print(f"{url}: review failed: {error}", file=sys.stderr)
    clean_up()


def main():
    command, *args = sys.argv[1:] or ["help"]
    if command == "list":
        for url, title in waiting().items():
            print(f"{url}  {title}")
    elif command == "review" and args and PR_URL.match(args[0]):
        run(args[0])
    elif command == "once":
        once()
    elif command == "loop":
        while True:
            try:
                once()
            except Exception as error:  # the next pass is the retry
                print(f"{now()} pass failed: {error}", file=sys.stderr)
            time.sleep(int(os.environ.get("SCRUTINY_INTERVAL", "300")))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
