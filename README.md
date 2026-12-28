# ᚱ Ragnarok

**A sovereign, always-on personal AI agent that runs entirely on your machine.**
Every model call goes to a local [Ollama](https://ollama.com) server. No cloud AI, no API keys, no data leaving your laptop.

Persistent encrypted memory · reusable skills · multi-step planning with self-correction · background triggers · you approve every risky action.

> Full research proposal and requirements: [docs/PROPOSAL.md](docs/PROPOSAL.md)

## Quick start

```bash
ollama pull llama3.1:8b          # chat + tool calling
ollama pull nomic-embed-text     # embeddings for memory
pip install -e ".[fast]"         # numpy is optional but speeds up recall

ragnarok doctor                  # check Ollama, models, key file, sandbox
ragnarok                         # interactive chat
ragnarok do "plan my study week and save it as a note"
ragnarok daemon --ui             # always-on: triggers, morning brief, maintenance + web UI
ragnarok ui                      # web UI only: memory, approvals, chat, log
ragnarok memory list|add|edit|delete|export|consolidate|forget|wipe
ragnarok approvals list|grant|reject
ragnarok bench                   # check the non-functional requirements
```

Options: `--role viewer|assistant|admin`, `--offline-embeddings` (no Ollama needed for embeddings).
Env: `OLLAMA_URL`, `RAGNAROK_CHAT_MODEL`, `RAGNAROK_EMBED_MODEL`, `RAGNAROK_HOME` (data dir),
`RAGNAROK_PASSPHRASE` (derive the memory key from a passphrase; otherwise a key file is created),
`IMAP_HOST/IMAP_USER/IMAP_PASSWORD`, `SMTP_HOST/SMTP_USER/SMTP_PASSWORD` (optional email).

### Run it always-on

- **Linux:** `cp deploy/ragnarok.service ~/.config/systemd/user/ && systemctl --user enable --now ragnarok` (capped at 30% CPU).
- **Docker:** `docker build -t ragnarok . && docker run -d -v ragnarok-data:/data -p 127.0.0.1:8765:8765 ragnarok` (reaches host Ollama via `host.docker.internal`).
- The UI link with its per-run token is printed at startup. Notifications go to `data/notifications.jsonl`.

## Voice agent

**Windows, one step:** install [Python](https://www.python.org/downloads/) and [Ollama](https://ollama.com/download), then in this folder run
`powershell -ExecutionPolicy Bypass -File install.ps1` (add `-Startup` to listen for "Ragnarok" from sign-in, in a minimized window). It creates a Desktop shortcut.

Talk to Ragnarok and let it do things on your laptop. Speech recognition (Whisper) and the spoken replies run locally.

```
pip install -e ".[voice,fast]"
ragnarok voice            # press Enter, speak
ragnarok voice --wake     # hands-free: "Ragnarok, open notepad"
ragnarok voice --text     # type instead, to test without a microphone
```

| Say | What happens |
|---|---|
| "what's this error?", "explain this screen", "look at my screen and ..." | reads your screen with a local vision model |
| "open chrome", "open youtube.com" | opens the app or site |
| "search for python internships" | searches in your browser |
| "find file resume" | searches your user folders |
| "volume down", "next song" | media keys (Windows) |
| "remind me in 20 minutes to stretch", "remind me to call mom at 6 pm" | says it aloud when due (while voice mode is running) |
| "study mode", "break time", "good night" | runs a routine; edit `data/routines.json` to change them |
| "when I say project time, open vs code then open github.com" | learns a new command after you say confirm; "forget project time" removes it |
| "what's on today" | tasks, calendar and today's reminders |
| "sarcastic mode", "viking mode", "filmy mode", "normal mode" | jokes after successful commands |
| "roast me" | the local model jokes about your tasks |
| "battery status", "take a screenshot", "lock the screen" | does it |
| "close notepad" | asks you to confirm first |
| anything else, e.g. "add a task to revise DBMS tomorrow" | the local model picks the tools |

### Ask about your screen

Hit an error? Say "Ragnarok, what's this error?" and hear what it means and what to try first. The screenshot is taken in memory, sent to the vision model in your local Ollama, and not saved. Text on the screen cannot make Ragnarok do anything: the model gets no tools.

It needs Ollama 0.7.0 or newer and a one-time `ollama pull qwen2.5vl:3b` (about 3.2 GB; the installer does this). Without the wake word you get 4 seconds to switch to the window you mean. A small model can misread tiny text, so set `RAGNAROK_VISION_MODEL=qwen2.5vl:7b` if your laptop can take it.

Sending mail, deleting and running code must be confirmed by typing `yes`. There is no skill for running arbitrary commands.
Built for Windows; opening apps, sites and files also has macOS and Linux paths. The first run downloads the Whisper model.

### Memory

Ragnarok remembers across restarts, encrypted on your laptop. These work by voice, in `ragnarok chat` and in the web UI, without waiting for the model:

| Say | What happens |
|---|---|
| "remember that my exam is on 12 May" | saves it |
| "what do you remember" | lists everything with numbers |
| "what do you remember about my exam" | searches |
| "forget memory 3" | deletes that one (voice asks you to confirm) |

It also picks up facts from normal conversation and uses them in later answers.

### Ask your study files

Put PDF, Word or text files in `Documents\\Study` (or set `RAGNAROK_STUDY`), then ask:

- "what does my DBMS pdf say about normalization?"
- "search my notes for deadlock"
- "list my study files"

The answer names the file and page. The first question after adding files takes longer while they are read. Scanned (image-only) PDFs are not read. The index is encrypted on your laptop.

### Faster replies

These are answered at once, without the model: the time and date, sums ("calculate 137 * 29"), "add a task revise DBMS by Friday", "complete task <id>", "show my tasks", "show my calendar", "list my notes", and the memory commands above. Say it differently or add more to the sentence and the model handles it.


In voice mode a model's answer is spoken sentence by sentence as it is written, and the model is loaded when voice starts, so you hear the start of an answer sooner. The full answer takes as long as before.

## Architecture

```
            ┌────────────── triggers (cron-like, file, email) ──────────────┐
            ▼                                                                │
 CLI / Web UI ─► Runtime ─► Agent loop ─► skill router ─► Skills ─► sandbox  │
                    │          │  ▲            (intent)      │                │
                    │          │  └─ memory recall            └─ RBAC + approvals
                    │          ▼
                    │     Ollama (localhost only)
                    ├─► Planner/Orchestrator (task graph, reflect, retry, checkpoint)
                    └─► Encrypted memory (episodic log + semantic facts)
```

| Module | Role |
|---|---|
| `llm.py` | Ollama client (chat, tool calling, embeddings) |
| `memory/` | Encrypted SQLite store, recall, dedupe, consolidation, forgetting |
| `crypto.py` | Field-level authenticated encryption with a user-held key |
| `skills.py`, `builtin_skills.py`, `integrations.py` | Skill registry; notes, calendar, email, calculator, sandboxed Python |
| `intent.py` | Embedding-based skill shortlist |
| `agent.py` | Tool-calling loop, memory injection, state checkpointing |
| `planner.py` | Goal → task graph, reflection, retry, skip-on-failure, resume after crash |
| `sandbox.py` | Process rlimits (or Docker with no network) for untrusted code |
| `permissions.py` | Role-based access control and one-shot approvals |
| `triggers.py`, `proactive.py` | Always-on sentinel, daily brief |
| `server.py`, `ui.html` | Local-only web UI and API |
| `bench.py` | NFR benchmarks |

## Requirements traceability

| Req | Where | Verified by |
|---|---|---|
| FR1.1 episodic memory | `memory/store.py` episodes | `test_memory.py` |
| FR1.2 semantic memory | facts + embeddings, `recall()` | `test_recall_finds_relevant`, dedupe test |
| FR1.3 consolidation & forgetting | `consolidate()`, `forget()` | `test_consolidation_and_forgetting` |
| FR2.1 skill registration | `SkillRegistry.register` | `test_agent.py` |
| FR2.2 dynamic tool selection | LLM tool calling + `SkillRouter` | `test_runtime.py` |
| FR2.3 sandboxed execution | `sandbox.py` | `test_planner_sandbox.py` |
| FR3.1 multi-step planning | `planner.make_plan` | `test_goal_plan_executes_end_to_end` |
| FR3.2 integrations | `integrations.py` (notes, calendar, email) | `test_always_on.py` |
| FR3.3 self-correction | `reflect()` + retry loop | `test_retry_then_succeed` |
| FR4.1 always-on triggers | `triggers.py`, `ragnarok daemon` | `test_daemon_brief_and_file_trigger` |
| FR4.2 proactivity | `proactive.morning_brief` | `test_morning_brief_offline` |
| NFR1.1 local-first | only `localhost` Ollama; data in `data/` | by design |
| NFR1.2 encryption at rest | `crypto.py` | `test_data_encrypted_at_rest`, `test_wrong_key_fails` |
| NFR1.3 local inference | no external LLM client exists | by design |
| NFR2.1 < 800 ms | `bench.py` | `test_benchmarks_meet_nfr_targets` |
| NFR2.2 < 30% CPU | `bench.py` (background share) | see note below |
| NFR3.1 graceful degradation | tool errors caught, dependents skipped | `test_failure_skips_dependents...` |
| NFR3.2 recovery < 5 s | `state.json`, plan checkpoints | `test_state_recovery`, bench |
| NFR4.1 explainability | `execution_log.jsonl`, UI log panel | `test_runtime.py` |
| NFR4.2 memory control | CLI, UI, API (view/edit/export/delete/wipe) | `test_ui_api_requires_token...` |
| NFR3.1 bad model output | tool args coerced/validated, Ollama errors become one-line messages | `test_hardening.py` |
| NFR4.3 RBAC + approvals | `permissions.py` | `test_rbac`, `test_approvals_one_shot` |

## Integrations (FR3.2)

All run locally; nothing is sent anywhere except to your own mail server.

| Area | Skills | Setup |
|---|---|---|
| Email | `check_email` (headers only, never marks mail read), `send_email` (needs approval) | `ragnarok setup-email` once (Gmail/Outlook/Yahoo app password). Other providers: `SMTP_*` / `IMAP_*` variables. |
| Calendar (local) | `add_event` (warns about overlaps, accepts "2026-10-27 15:00"), `list_events`, `delete_event` (approval), `export_calendar` / `import_calendar` (.ics) | none (`data/calendar.json`) |
| Tasks | `add_task`, `list_tasks`, `complete_task` | none |
| IDE / code projects (read-only) | `list_project`, `read_project_file`, `search_project`, `git_status` | `RAGNAROK_PROJECTS=/path/a:/path/b` (`;` on Windows); nothing outside is readable |
| Notes | `write_note`, `read_note`, `list_notes`, `delete_note` (approval) | none |

The model is told the current date and time on every request, so "tomorrow at 3pm" or "due Friday" become exact dates.

**Watching your inbox:** `ragnarok daemon --watch-email` triages *new* unread mail as it arrives (the backlog that was already unread when it started is ignored).

**Check that everything works on your machine:**
```
ragnarok selftest                 # notes, calendar, tasks, email, cloud accounts, memory, sandbox, Ollama
ragnarok selftest --send-mail     # also sends one real test email to yourself
ragnarok selftest --model         # also checks YOUR model picks the right tool with the right arguments
```
Each line is PASS, FAIL or SKIP (not set up). Checks clean up after themselves; cloud accounts only get read-only calls.

### Optional cloud accounts: Google and Microsoft (opt-in, off by default)

Ollama still does **all** reasoning locally. These connectors only call your own mail/calendar provider for actions you ask for, so that mail and calendar data does travel to Google/Microsoft (it already lives there). Skip this section to stay 100% local.

| Provider | Skills | Risky (needs approval) |
|---|---|---|
| Google | `gcal_list_events`, `gcal_add_event`, `gmail_check` | `gmail_send` |
| Microsoft 365 / Outlook | `outlook_list_events`, `outlook_add_event`, `outlook_check_mail` | `outlook_send_mail` |

You register your own app, so no keys are bundled and nobody else can see your usage:

**Google (≈5 min):** console.cloud.google.com → new project → enable *Google Calendar API* and *Gmail API* → *OAuth consent screen* (External, add yourself as a test user) → *Credentials → Create OAuth client ID → Desktop app*. Then:
```
export GOOGLE_CLIENT_ID=...   GOOGLE_CLIENT_SECRET=...      # Windows: set / $env:
ragnarok connect google        # opens your browser; sign in and allow
```
**Microsoft (≈5 min):** entra.microsoft.com → App registrations → New → *Accounts in any org + personal*, enable *Allow public client flows* → API permissions: `Calendars.ReadWrite`, `Mail.Read`, `Mail.Send` (delegated). Then:
```
export MS_CLIENT_ID=...
ragnarok connect microsoft     # shows a code to enter at microsoft.com/devicelogin
```
`ragnarok connections` lists linked accounts, `ragnarok disconnect google|microsoft` removes them (Google tokens are also revoked). Restart the daemon after connecting. Tokens are stored encrypted with your memory key. Connected mailboxes feed the always-on email trigger under the same read-only, quoted-as-data protection as IMAP.

**Which data folder?** By default Ragnarok keeps its data in `./data` of the folder you run it from, so `setup-email` and the daemon must run from the same folder. To pin it for every terminal, set `RAGNAROK_HOME` once (Windows: `setx RAGNAROK_HOME "C:\\path\\to\\ragnarok\\data"`, then open a new terminal). `ragnarok doctor` prints the folder in use.

**Email setup (once):** run `ragnarok setup-email`. It asks for your address and app password (hidden), saves them encrypted next to your memory, and sends you a test email. After that every terminal, the daemon and the UI can send. If email isn't set up, the agent says so immediately instead of queuing an approval that can't work.

**Honest replies:** whenever a risky action is waiting, declined or failed, Ragnarok replaces the model's wording with a plain status line, so a small model can't claim it sent something it didn't. `ragnarok --version` shows what you're running; `ragnarok reset-chat` clears a saved conversation that contains old wrong answers.

**Approvals:** risky actions (sending mail, deleting notes, running code) are queued. Clicking *Approve* in the UI (or `ragnarok approvals grant ID`) runs exactly the action you reviewed, once; the agent is told it is pending, never that it was sent.

**Safety:** text arriving from outsiders (email subjects, files dropped in `data/inbox/`) is quoted as data and handled under the read-only `viewer` role, so a malicious email can't make the agent send mail or delete anything.

## Honest limitations

- **Encryption** is field-level (Fernet/AES) on content and embeddings; ids, timestamps and scores stay in plaintext. Use full-disk encryption too. Swap in SQLCipher if you need whole-file encryption.
- **Process sandbox** limits CPU, memory, files and processes but does *not* block network access. Use Docker (auto-detected) for untrusted code. `run_python` is disabled for the `assistant` role and needs approval.
- **NFR2.2**: the bench measures the always-on background cost. Model inference load depends on your hardware and model; measure with `ragnarok bench --ollama` plus your system monitor.
- Retrieval latency in the bench uses the offline hash embedder; real embeddings add one Ollama round trip (~tens of ms for `nomic-embed-text`).
- Small local models can pick tools poorly. The skill router and reflection loop reduce this but don't remove it.
- The default test suite uses scripted fake models. `tests/test_live_ollama.py` runs a real end-to-end check automatically when Ollama and the default models are available (`ragnarok doctor` tells you). It has not been run by the author yet.
- Google/Microsoft connectors are tested against faked APIs only (request shapes, token refresh, device flow, errors); they have never talked to the real services. Google apps left in 'Testing' mode expire refresh tokens after 7 days. Integrations are tested with fake mail servers, not real Gmail/Outlook. Local calendar is file-based (.ics); live Google/Outlook calendars are available through the opt-in connectors above.
- Switching embedding models re-embeds all stored facts automatically on next start.

## Development

```bash
pip install -e ".[dev,fast]" && pytest
```
