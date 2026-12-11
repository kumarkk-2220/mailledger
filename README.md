# MailLedger

Self-hosted, multi-user expense tracker that reads the transaction alerts your bank, card and UPI apps already
email you (Gmail, Outlook/Hotmail, Yahoo or any IMAP mailbox). It turns them into a categorised ledger, with a live
dashboard grouped by week, month, financial quarter or year. Every part is open source, free and configurable,
and nothing leaves your server: the AI model runs locally.

```
Internet ─► Caddy (HTTPS + UI) ─► FastAPI ─► PostgreSQL
                                     ▲  │ SSE live updates
                                     │  ▼
            worker (scheduler + sync + parsing) ──► Ollama (local LLM)
```

| Piece | Choice | Why |
|---|---|---|
| API / worker | Python 3.12, FastAPI, SQLAlchemy 2, Alembic, APScheduler | best email/ML libraries; one image for both |
| Database | PostgreSQL 16 | concurrent writers, JSONB, timezone-aware date bucketing |
| UI | React 18, Vite, Tailwind, Recharts, TanStack Query | fast, light/dark, live refresh over Server-Sent Events |
| LLM | Ollama + **Qwen3-1.7B** (Apache-2.0) by default | small enough for a 2-core ARM server; swappable for any OpenAI-compatible server |
| Embeddings | `BAAI/bge-small-en-v1.5` via fastembed (ONNX) | ~150 MB RAM, works on ARM |
| HTTPS | Caddy + Let's Encrypt | automatic certificates |

---

## Contents
1. [Quick start (local)](#1-quick-start-local)
2. [Connecting mailboxes: which method to use](#2-connecting-mailboxes)
3. [How sync works](#3-how-sync-works)
4. [Only your own emails: the ownership filter](#4-only-your-own-emails)
5. [Importing bank statements (PDF, CSV, Excel)](#5-importing-bank-statements)
6. [Categorisation and choosing the LLM](#6-categorisation-and-the-llm)
7. [Configuration](#7-configuration)
8. [Deploy free on Oracle Cloud Always Free](#8-deploy-on-oracle-cloud-always-free)
9. [Backups](#9-backups)
10. [Development and tests](#10-development-and-tests)
11. [Security notes and limitations](#11-security-notes-and-limitations)

---

## 1. Quick start (local)

Requires Docker with Compose v2.

```bash
make up              # generates ./secrets, creates .env from .env.example, builds and starts everything
# edit .env first if you like (at least POSTGRES_PASSWORD), then `make up` again
```

Open **http://localhost:8080** and create the first account (it becomes the admin). The first start also downloads
the LLM (~1.4 GB) in the background.

Want to look around before connecting a real mailbox?

```bash
make demo            # ~6 months of synthetic alerts -> sign in as demo@example.com / demo-password-123
```

## 2. Connecting mailboxes

**Recommendation: use OAuth (sign in with Google or Microsoft) wherever it's available, and an app password only
where it isn't.** OAuth gives read-only access, never exposes your password, and can be revoked from your account
at any time. App passwords are a solid fallback, and the app only ever reads mail (`BODY.PEEK`, read-only folders).

| Provider | Method | Notes |
|---|---|---|
| Gmail | **OAuth → Gmail API** (`gmail.readonly`) | or IMAP + app password if you'd rather not create a Google Cloud project |
| Outlook.com / Hotmail / Microsoft 365 | **OAuth → Microsoft Graph** (`Mail.Read`) | Microsoft has turned off app passwords for Outlook.com IMAP, so OAuth is the only way |
| Yahoo, AOL, Zoho, iCloud, any IMAP | **IMAP + app password** | Yahoo's mail OAuth needs partner approval |

All credentials (OAuth refresh tokens, app passwords) are encrypted at rest with Fernet. The key lives in
`secrets/fernet_keys`, never in the database.

### Gmail OAuth setup (free, ~10 minutes)
1. Go to <https://console.cloud.google.com> → create a project → **APIs & Services → Library** → enable **Gmail API**.
2. **OAuth consent screen** → *External* → add scope `.../auth/gmail.readonly` → add your family's Gmail addresses as test users.
3. **Publish the app** (status *In production*). You don't need verification for personal use. Users see a
   "Google hasn't verified this app" screen (choose *Advanced → Continue*), and there's a 100-user cap.
   ⚠️ If you leave it in *Testing*, refresh tokens **expire after 7 days** and mailboxes need reconnecting every week.
4. **Credentials → Create OAuth client ID → Web application**. Authorised redirect URI:
   `https://<your-domain>/api/oauth/gmail/callback` (locally: `http://localhost:8080/api/oauth/gmail/callback`).
5. Put the client ID and secret into `.env` (`MAILLEDGER__PROVIDERS__GMAIL__CLIENT_ID/SECRET`) and run `docker compose up -d`.

### Outlook / Hotmail OAuth setup
1. <https://entra.microsoft.com> → **App registrations → New registration** → supported account types:
   *Accounts in any organizational directory and personal Microsoft accounts*.
2. Redirect URI (Web): `https://<your-domain>/api/oauth/outlook/callback`.
3. **Certificates & secrets** → new client secret (note its expiry date; renew it before then).
4. **API permissions** → Microsoft Graph → Delegated: `Mail.Read`, `offline_access`, `User.Read`.
5. Put the ID and secret into `.env` (`MAILLEDGER__PROVIDERS__OUTLOOK__CLIENT_ID/SECRET`).

### App passwords (Yahoo, Gmail-IMAP, others)
Turn on 2-step verification, then create an app password (Yahoo: *Account security → Generate app password*;
Gmail: <https://myaccount.google.com/apppasswords>). In MailLedger go to **Settings → Mailboxes → Use an app
password**. The connection is tested before it's saved.

## 3. How sync works

* **Incremental:** every mailbox keeps a cursor (Gmail `historyId`, Graph delta link, IMAP UID per folder). A
  payment at 4 PM after a noon sync is added on the next run, and only that email is downloaded.
* **Schedule:** every 30 minutes by default (`sync.interval_minutes`, overridable per user). Syncs also run
  **on every login** and when you press **Sync now**.
* **Reconciliation:** every run also re-lists the last **30 days** (`sync.lookback_days`) and ingests anything it
  hasn't seen, so delayed or out-of-order mail isn't missed. Only message IDs are listed, so this stays cheap.
* **Trash included:** Trash/Deleted Items are scanned too (`sync.include_trash`), so alerts you deleted still
  count. A mail moved to Trash is recognised by its `Message-ID` and never counted twice.
* **Duplicates merged:** if your bank *and* Google Pay both email about one payment, the two are merged using the
  UPI/RRN reference (or the same amount and card within 15 minutes from a different sender).
* **Job log:** every run is recorded per mailbox: emails listed and matched, new transactions, merged, *not
  yours*, failures, cursor before and after. See the **Sync activity** page.
* **Pre-filter:** only senders listed in `config/senders.yaml` (≈35 Indian banks, card issuers and UPI apps) are
  downloaded. OTPs, statements, offers and "will be debited" reminders are ignored (`filters.ignore_patterns`).

**What's stored per transaction:** date and time, amount, debit/credit, payment type (credit card / debit card /
UPI / net banking / wallet), bank, card or account last 4 digits, card network, UPI ID and app, reference number,
merchant, balance after, the email's subject and sender, **the full cleaned email body**, the extracted
**description sentence**, your notes, the category and how it was decided, the parser used and its confidence,
and ownership status.

## 4. Only your own emails

Under **Settings → Profile & name**, enter your full name as banks write it, plus any variants. Each alert's
addressee is read from "Dear …", "Hi …", "Card holder name: …" and the To: header. It's matched while allowing
for initials, word order, small typos and truncation. For example, *Kambaloori Prasanna Kumar* matches *Prasanna*,
*K Prasanna Kumar*, *Prasanna Kumar K*, *K.PRASANNA KUMAR*, *PRASANNA KUMAR KAMBAL* and *PRASANNAKUMAR*. A common
surname alone ("Dear Kumar") never counts as proof.

* Addressed to someone else → skipped, counted as *Not yours*, listed under **Review → Someone else's** where you
  can claim it (and optionally save that name as an alias).
* "Dear Customer" → verified if the card or account is one you own; otherwise handled by `ownership.when_no_name`:
  `accept` (default, marked *unverified*), `review` or `reject`.

## 5. Importing bank statements

Some accounts and cards don't send email alerts. For those, open **Statements** (or **Import statement** in the top
bar) and upload the monthly statement. Imports only run when you start one; nothing about statements is
scheduled.

* **Formats.** PDF (text PDFs as downloaded from net banking), CSV, XLS and XLSX. Some banks' ".xls" downloads
  are really HTML tables; those work too.
* **Password-protected files.** Locked PDFs (RC4 or AES) and locked Excel files are supported. If the file is
  locked, you're asked for its password. The password is used once, in memory, to open the file. Neither the
  password nor the file is stored; only the file's SHA-256 is kept, so a repeat upload can be recognised.
* **Reading.** For bordered tables, MailLedger uses the PDF's own table lines. For tables without lines, it finds
  the header row ("Date / Narration / Withdrawal / Deposit / Balance", or synonyms) and places every word in a
  column. Numbers are placed by their right edge, text by its left edge, and wrapped narrations are joined
  together. If no header is recognised, it falls back to reading "date … amount [Cr]" lines.
* **Running-balance check.** Where the statement has a running balance, it's used to check each row and to work
  out debit/credit when the file doesn't say. Rows that don't add up are flagged.
* **Narrations.** These give the payment type (UPI / debit card / net banking), the payee, the UPI ID, the
  12-digit UPI reference and the debit-card last 4 digits.
* **Review first.** Nothing is saved until you press **Import**. The review screen shows:
  * the detected bank and account/card (you can correct either);
  * whether the name on the statement is yours;
  * what will happen to each row. You can untick rows.

**De-duplication (upsert).** Each statement row is matched one-to-one against what MailLedger already has:

| The row… | Result |
|---|---|
| was imported before (same account, date, amount, balance/narration, Nth occurrence) | *Already in MailLedger*: nothing written |
| matches an **email alert**: same amount and direction, date within `statements.match_window_days` (default 3), compatible account/card and bank, and the same UPI reference when both have one | *Linked*: the alert's row gains the reference, balance and account, and is marked statement-verified. No second row is added. |
| matches a row from an **earlier statement** (exact date, same balance) | *Already in MailLedger* (overlapping statement periods are safe) |
| anything else | *New*: added with the date only (statements have no time of day), then categorised by the usual chain |

If an email alert arrives later for a row that came from a statement, it merges into that row (adding the real
time and the email) instead of creating a duplicate. **Undo import** removes the rows an import added and unlinks
the alerts it confirmed. Each import is recorded under **Sync activity → Statements**.

Column names, date formats, narration rules and bank detection are in `config/statements.yaml`. To support another
bank's layout, add its column headings there; no code change is needed. Scanned (image-only) PDFs are reported
as such rather than OCR'd.

## 6. Categorisation and the LLM

Steps run in order; the first confident answer wins:

1. **Rules:** yours, plus starter rules from `config/categories.yaml` (e.g. *Swiggy → Food & Dining*).
2. **Your history:** the category you last chose for the same merchant or UPI ID.
3. **Similar transactions:** an embedding nearest-neighbour vote over transactions you've labelled.
4. **Local LLM:** zero-shot classification restricted to your category list (runs in the background).
5. Otherwise **Unassigned**, flagged on the dashboard and in Review.

Changing a category in the UI saves it as *your* category (audited in `category_changes`). Future transactions
from that merchant follow it through history. Tick **all** to also create a rule and re-categorise past ones.

**Choosing the model.** Defaults are sized for a 2-core ARM server:

| Model (Ollama tag) | Licence | RAM | Use |
|---|---|---|---|
| `qwen3:1.7b` (default) | Apache-2.0 | ~1.4 GB | good structured-JSON output, fast on 2 cores |
| `qwen3:4b-instruct-2507-q4_K_M` | Apache-2.0 | ~3 GB | more accurate, ~3–4× slower |
| `gemma3:1b` / `gemma3:4b` | Gemma terms | 1–3 GB | alternatives |
| `phi4-mini` | MIT | ~2.5 GB | alternative |

Measure on **your** data instead of trusting a leaderboard:

```bash
make pull-model MODEL=qwen3:4b-instruct-2507-q4_K_M
make eval-llm MODELS="qwen3:1.7b qwen3:4b-instruct-2507-q4_K_M"
#  model            cat acc  extract   p50 s   p95 s  errors
```

Add anonymised examples to `backend/tests/fixtures/llm_eval.yaml` to make the comparison meaningful. Any
OpenAI-compatible server works (llama.cpp server, LocalAI, vLLM): set `llm.base_url` and `llm.model`. Set
`MAILLEDGER__LLM__ENABLED=false` to run with rules, history and embeddings only.

## 7. Configuration

Settings are layered; later layers win:

1. `config/defaults.yaml`: every setting, documented. Don't edit this file.
2. `config/settings.yaml`: your server's overrides.
3. Environment variables `MAILLEDGER__SECTION__KEY`, e.g. `MAILLEDGER__SYNC__LOOKBACK_DAYS=45`.
4. Per-user preferences in **Settings → Preferences**: sync interval, look-back, trash, ownership policy, AI
   on/off, time zone, currency, financial-year start, refresh.

Other places to extend without code: bank parsers in `config/parsers/*.yaml` (see `config/parsers/README.md`),
senders in `config/senders.yaml`, default categories and starter rules in `config/categories.yaml`.

## 8. Deploy on Oracle Cloud Always Free

Feasible at **₹0**. Oracle's current Always Free Ampere allowance is **2 OCPU / 12 GB RAM** (older guides quote
4/24 GB; instances above the new limit were reported disabled in 2026). MailLedger needs about 7.5 GB with the
default model.

1. Create a **VM.Standard.A1.Flex** instance: 2 OCPU, 12 GB, Ubuntu 24.04 (aarch64). Reserve its public IP. In the
   VCN security list, add ingress for TCP 80 and 443.
2. Get a free domain at <https://www.duckdns.org> (e.g. `myledger.duckdns.org`) pointing at that IP.
3. On the VM:
   ```bash
   git clone <this repo> mailledger && cd mailledger
   sudo bash deploy/oci/setup.sh myledger.duckdns.org   # Docker, firewall (incl. Oracle's iptables), SSH hardening,
                                                         # auto-updates, fail2ban, swap, secrets, .env for HTTPS
   # log out / in, then:
   make up-oci
   ```
4. Open `https://myledger.duckdns.org`, create your account, turn on **two-factor sign-in** (Settings → Security),
   then set `MAILLEDGER__SECURITY__ALLOW_REGISTRATION=false` once your family has registered.

**Idle reclamation:** Oracle may reclaim an Always Free A1 VM whose CPU, network *and* memory all stay under 20%
for 7 days. With the model kept loaded (`OLLAMA_KEEP_ALIVE=-1`, the default) memory use stays well above 20%.
Upgrading the account to Pay-As-You-Go is optional: Always Free resources stay free there too, but set a budget
alert in case something exceeds the limits.

Because Oracle has changed the free limits before, the project uses nothing Oracle-specific. The same
`docker compose up` runs on a home PC or a Raspberry Pi 5, and moving is just a backup restore.

## 9. Backups

`deploy/oci/backup.sh` writes an `age`-encrypted `pg_dump`, keeps 14 days, and can upload to OCI Object Storage
(20 GB free, S3-compatible via `rclone`). Setup instructions are in the script header; add it to cron.
`deploy/oci/restore.sh` restores a dump. **Keep `secrets/fernet_keys` and the age private key in your password
manager.** Without the Fernet key, a restored database works but its mailboxes must be reconnected.

## 10. Development and tests

```bash
cd backend && python -m venv .venv && .venv/Scripts/pip install -e ".[embeddings,dev]"   # (bin/ on Linux/macOS)
.venv/Scripts/python -m pytest -q        # 57 tests: parsing golden cases, ownership matching, full sync
                                         # against real Postgres (pip-installed, no Docker), LLM queue, API
cd ../frontend && npm ci && npm run build
```

`make dev-api`, `make dev-worker` and `make dev-ui` run the pieces from source (the UI proxies `/api` to `:8000`).
`python -m app.tools.demo` seeds demo data into whatever `MAILLEDGER__DATABASE__URL` points to.

The sync tests cover the scenarios that matter: a noon sync then a 4 PM mail adds exactly one row; re-runs add
nothing; mail deleted to Trash isn't double-counted; the 30-day look-back recovers mail the cursor skipped;
someone else's alerts are skipped and can be claimed; bank + Google Pay alerts merge; category overrides are
learned; analytics bucket correctly by fiscal quarter.

## 11. Security notes and limitations

* Read-only mailbox scopes; credentials Fernet-encrypted (key rotation: put a new key *first* in
  `secrets/fernet_keys`, keep the old one after it); Argon2 password hashes; httpOnly SameSite cookies; JSON-only
  mutating API; login rate limit; optional TOTP; strict CSP and security headers from Caddy; Postgres and Ollama
  are never exposed to the internet; only card/account **last 4 digits** are stored.
* Email bodies are stored (you asked for the full description). They contain financial data, so treat the server
  and its backups accordingly.
* Bank templates in `config/parsers/banks.yaml` are starting points based on typical alert wording. Banks change
  their formats; anything unparsed lands in **Review**. Add a fixture and a template when that happens.
* App login is email + password (+ TOTP). "Sign in with Google" for the app itself (as opposed to mailbox access)
  isn't implemented yet.
