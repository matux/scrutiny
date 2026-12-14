# scrutiny

scrutiny reviews the pull requests that wait on you. It asks GitHub for the open pull requests that request your review, and starts a review of each new head commit in a Codex thread, the way the ChatGPT app's "Review with Codex" does. The thread shows up in the app's sidebar under a scrutiny folder, so you can open it, ask questions, or have it post the review. When a review is done, scrutiny can DM you in Slack.

It runs on your machine, as you: your `gh` login and your Codex account. Nothing is hosted. Nothing is posted to GitHub until you tell a thread to post.

```bash
./scrutiny.py list              # the pull requests waiting on you, oldest first
./scrutiny.py review <PR URL>   # one pull request, waiting on you or not
./scrutiny.py once              # every waiting pull request whose head is new
./scrutiny.py loop              # once, every 5 minutes
```

## What it needs

- Python 3. scrutiny uses the standard library only.
- [`gh`](https://cli.github.com), signed in. scrutiny and its reviewers read GitHub with it.
- [`codex`](https://github.com/openai/codex) 0.177 or later, the first that offers `gpt-6.3-astra`, signed in with ChatGPT.
- The ChatGPT desktop app, to read and continue the review threads.

It is built and used on a Mac. Other setups are untested.

Nothing needs to be cloned beforehand, and there is nothing to install: clone this repo and run `scrutiny.py`.

## Settings

All settings are optional. They come from the environment or from `.env` next to `scrutiny.py`; copy `.env.example` to start. `.env` is gitignored.

- `SCRUTINY_SEARCH`: the GitHub search that finds the pull requests waiting on you. The default is `is:pr is:open archived:false user-review-requested:@me`, the open pull requests that request your review by name. Use `review-requested:@me` to include requests to your teams, or add `org:` or `repo:` to narrow it. The search must find pull requests only, so keep `is:pr`.
- `SCRUTINY_WORKSPACE`: the folder every review thread runs in, `~/.scrutiny` by default.
- `SCRUTINY_INTERVAL`: seconds between passes of `loop`, 300 by default.

The models are not settings. `RIGOR` and `CHECK` at the top of `scrutiny.py` name them; `codex debug models` lists the ones your ChatGPT plan offers.

### Slack

For DMs, create a Slack app in your workspace with the bot scopes `chat:write`, `im:history` and `im:read` and the user scope `reactions:write`, and install it. Put its bot token in `SLACK_SCRUTINY_BOT_TOKEN`, its user token in `SLACK_SCRUTINY_USER_TOKEN` and your Slack member ID in `SLACK_CHANNEL`, all in `.env`: the reviewer reads the tokens from that file. With no bot token, scrutiny sends no DM and only prints a line when a review is ready.

## How a review runs

1. GitHub gives the pull requests that `SCRUTINY_SEARCH` finds.
2. `gh` gives each one's head commit. Each review thread is named for its pull request and head, as in "Review cli#15178 at a25c62c7829e". A head that already has a thread, archived or not, is skipped, so a push by the author gets a fresh review and nothing else does.
3. A quick check on `gpt-6.2-sol` at low effort (`prompts/rigor.md`), about ten seconds, judges how much rigor the pull request deserves: normal runs the review on `gpt-6.2-sol` at xhigh, high on `gpt-6.3-astra` at ultra. The check runs in an ephemeral thread, so the app never lists it.
4. scrutiny starts `codex app-server` and a review thread at that rigor in its workspace, with the app's settings: a workspace-write sandbox, with approvals routed to Codex's auto review. The thread's first message is `prompts/review.md`, the brief, which you can read in the app. The brief has the reviewer find out what the pull request is for and check its reach into other repos, cloning what it needs into the workspace's folder for that pull request, such as `reviews/cli/cli-15178`. Follow-ups you type in the thread go to the same reviewer.
5. When the thread's turn completes, scrutiny prints a line and, with Slack set up, DMs you the thread's name, linked to the pull request, then the rigor and the report's decision and its reason. The rest of the report stays in the thread. It reads as the GitHub review you'd post, so posting it changes nothing. It opens with the decision, approve or request changes, and its reason. Each finding is a blocker or a non-blocker: one visible sentence with the failure condition, and the cause, evidence and any fix it proposes in a collapsed section. A fix is a proposal for the author, not a directive. How likely a defect is to cause harm, now or after a change someone would reasonably make, and how much harm it does decide which it is; a non-blocker carries a label such as nitpick. A closing paragraph, only for you, covers the change as a whole, the other repos, and any defects it judged not worth a comment.
6. Each pass deletes the folders of pull requests that were merged or closed.

GitHub stops listing your review as requested once you post one. A pull request comes back to scrutiny when its author asks for your review again.

## Posting the review

Tell the thread to approve, comment or request changes. It posts as you unless you say otherwise. Each finding goes as a review comment of its own, on its lines or its file, so the author can reply to it in its thread and resolve it. An approval carries no message unless you ask for one.

With Slack set up, the reviewer then reacts to the DM as you: ✅ approved, ✅ 💬 approved with findings, 💬 comment, ❌ changes requested, or 🚫 when it finds the pull request closed. A DM with no reaction is still waiting on you. A review of a newer head marks the older DMs that are still waiting with 🚧: they're outdated.

A review whose turn fails still leaves its thread, so it isn't retried every pass. To retry it, rename that thread in the app.

## What it costs

Reviews use your ChatGPT plan's Codex limits. A review at high rigor used 16 to 22 million tokens in the runs measured, sub-agents included.

## Not done yet

- Linux has no ChatGPT desktop app. Threads should continue with `codex resume`, but that is untested.
- The loop stops when its terminal closes.
- A push starts a new thread. The earlier one is not continued.
- The DM has no link that opens the thread in the app.
