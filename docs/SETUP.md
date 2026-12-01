# Job Scout: one-time setup

This guide takes you from zero to a scout that runs twice a day by itself. It takes about 45 minutes.
You need five secret values at the end:

| Name | What it is |
|---|---|
| `GOOGLE_SERVICE_ACCOUNT_JSON` | The key file of a Google "robot" account that can edit your sheet |
| `SHEET_ID` | The id of your Google Sheet |
| `SERPAPI_KEY` | The key for the Google Jobs search API |
| `TELEGRAM_BOT_TOKEN` | Your Telegram bot's token |
| `TELEGRAM_CHAT_ID` | The id of your chat with that bot |

Keep a scratch note open (not in the project folder) to collect them as you go. Never commit them,
never paste them in a chat or an issue.

---

## 1. A private GitHub repo

1. Go to <https://github.com/new>.
2. **Repository name:** `job-scout`. Choose **Private**. Leave "Add a README" unticked. Click **Create repository**.
3. In a terminal, in the project folder, run the commands GitHub shows under
   "…or push an existing repository from the command line". They look like:

   ```bash
   git remote add origin https://github.com/<your-user>/job-scout.git
   git push -u origin main
   ```

   (Use the name of the branch you are on if it is not `main`.)
4. Refresh the GitHub page. You should see the code, and a folder `.github/workflows`.
   Check that there is **no `.env` file** in the list. It is ignored on purpose.

## 2. Google Cloud: service account and the sheet

The scout writes to your sheet through a *service account*: a robot Google account with its own email address.
You share the sheet with it, the same way you would share it with a friend.

### 2a. Create a project

1. Go to <https://console.cloud.google.com/> and sign in.
2. At the top left, click the project picker (it may say "Select a project"), then **New project**.
3. **Project name:** `job-scout`. Click **Create**. Wait for the notification, then pick the project in the picker.

### 2b. Turn on the Sheets API

1. Open <https://console.cloud.google.com/apis/library/sheets.googleapis.com>
   (check that `job-scout` is selected at the top).
2. Click **Enable**.

### 2c. Create the service account and its key

1. Left menu (☰) → **IAM & Admin** → **Service Accounts** → **+ Create service account**.
2. **Service account name:** `job-scout`. Click **Create and continue**.
3. Skip "Grant this service account access" (no role needed). Click **Continue**, then **Done**.
4. You are back at the list. **Copy the email** of the new account. It looks like
   `job-scout@job-scout-123456.iam.gserviceaccount.com`. You need it in 2d.
5. Click that email → the **Keys** tab → **Add key** → **Create new key** → **JSON** → **Create**.
   A `.json` file downloads. This file *is* the password of the robot account. Keep it private.

> If Google says "Service account key creation is disabled", your account is under an organisation
> policy. Use a personal Gmail account for this project instead.

### 2d. Create the spreadsheet and share it

1. Go to <https://sheets.new>. Name it `Job Scout` (click "Untitled spreadsheet" at the top left).
2. Click **Share** (top right). Paste the service-account email from 2c, step 4.
   Set the role to **Editor**. Untick "Notify people". Click **Share** (or "Share anyway").
3. Copy the **sheet id** from the address bar. In
   `https://docs.google.com/spreadsheets/d/1AbC...xyz/edit#gid=0`
   the id is the part between `/d/` and `/edit`: `1AbC...xyz`. That is your `SHEET_ID`.

You don't need to create any tabs. On its first real run the scout adds **Jobs**, **Unverified**, **Runs**,
and two hidden tabs, **State** and **Sources**, which it uses as its memory.

## 3. SerpAPI (Google Jobs search)

1. Go to <https://serpapi.com/users/sign_up> and create a free account (verify your email and phone if asked).
2. Open <https://serpapi.com/manage-api-key> and copy **Your Private API Key**. That is your `SERPAPI_KEY`.

The free plan allows a limited number of searches per month (somewhere between 100 and 250 at the time of writing;
**check current limits** on <https://serpapi.com/pricing>). The scout uses at most 6 searches a day,
only on the morning run. That is about 180 a month, so on a small free plan you may run out
before the month ends. When fewer than 20 searches are left you get a Telegram warning.
Then the morning search stops working until the quota resets, but the company feeds keep running.
To use fewer searches, delete some lines under `queries:` in `config/settings.yaml`.

## 4. Telegram bot (optional)

You can skip this step. Without `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` the tool still runs and fills the
sheet; alerts and health warnings are only written to the run log (GitHub → Actions → the run → its log).
Set both later to turn alerts on. Setting only one of them is an error.

1. In Telegram, search for **@BotFather** (blue tick) and open the chat.
2. Send `/newbot`. Give it a display name (e.g. `Job Scout`), then a username ending in `bot`
   (e.g. `myname_jobscout_bot`).
3. BotFather replies with a token like `123456789:AAH...`. That is your `TELEGRAM_BOT_TOKEN`.
4. Tap the link to your new bot (`t.me/<username>`), press **Start**, and send it any message, e.g. `hi`.
   (A bot can't message you until you have messaged it first.)
5. In a browser, open (replace `<token>` with your token, keep the word `bot` in front):

   ```
   https://api.telegram.org/bot<token>/getUpdates
   ```

   Look for `"chat":{"id":123456789,...`. That number is your `TELEGRAM_CHAT_ID`.
   If you see `"result":[]`, send the bot another message and refresh.

## 5. Put the five values in `.env` and in GitHub

### 5a. Local `.env` file

In the project folder:

```bash
cp .env.example .env
```

Open `.env` in your editor and fill in the values after the `=` signs, with no spaces and no quotes, except for the JSON (see below).

The JSON key file has many lines, but an env value should be one line. Two ways to do it:

- **One line (simplest).** Turn the file into a single line with:

  ```bash
  python3 -c "import json,sys; print(json.dumps(json.load(open(sys.argv[1]))))" ~/Downloads/job-scout-*.json
  ```

  Copy the whole output (it starts with `{"type": "service_account"` and ends with `}`) and paste it
  in single quotes:

  ```
  GOOGLE_SERVICE_ACCOUNT_JSON='{"type": "service_account", "project_id": "...", ...}'
  ```

  The `\n` sequences inside `private_key` must stay exactly as they are.
- **Multi-line.** python-dotenv also accepts the raw file contents in single quotes across several lines:

  ```
  GOOGLE_SERVICE_ACCOUNT_JSON='{
    "type": "service_account",
    ...
  }'
  ```

Then move the downloaded `.json` file somewhere safe outside the project (or delete it once the scout works).
`.env` is in `.gitignore`, so git will not pick it up. Run `git status` to make sure it is not listed.

### 5b. GitHub Actions secrets

1. On your repo page: **Settings** → **Secrets and variables** → **Actions** → **New repository secret**.
2. Add five secrets, one at a time, with exactly these names:
   `GOOGLE_SERVICE_ACCOUNT_JSON`, `SHEET_ID`, `SERPAPI_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
3. For `GOOGLE_SERVICE_ACCOUNT_JSON` you can paste either the one-line JSON (**without** the single quotes)
   or the whole file contents as they are. GitHub keeps multi-line secrets intact.
   For the others, paste just the value.

GitHub hides secret values: you can't read them back, and if one ever appears in a run log it is
shown as `***`.

## 6. First local run

You need Python 3.13. In the project folder:

```bash
python3.13 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m jobscout check-companies
```

`check-companies` fetches every company feed and prints a table. Rows with `ats: none` show `none`
(they have no feed). Any `ERROR` row means that company's feed id is wrong or the site is down.

Now a **dry run**. It reads your sheet and searches, but writes nothing and sends no Telegram message:

```bash
.venv/bin/python -m jobscout run --search --dry-run
```

The first time, the sheet has no tabs yet, so the dry run stops with
"The sheet has no Job Scout tabs yet". That is expected: run once for real.

```bash
.venv/bin/python -m jobscout run --search
```

Open the sheet: you should see the **Jobs**, **Unverified** and **Runs** tabs, and in Telegram one summary message
("Found N verified jobs…"). The first run never sends one alert per job. Those start from the second run, for new jobs only.

If the command stops with `Missing environment variables: ...`, the names it lists are empty in `.env`.

## 7. First run on GitHub

1. Repo page → **Actions** tab. If GitHub asks, click **I understand my workflows, go ahead and enable them**.
2. Click **Job Scout** in the left list → **Run workflow** (right side) → leave **search** unticked → **Run workflow**.
3. Click the run that appears and then the `scout` job to watch the log. A green tick means it worked.

From now on it runs by itself every day at **09:00 IST** (company feeds + Google Jobs search) and
**18:00 IST** (company feeds only). GitHub may start scheduled runs a few minutes late.
In a repo with no activity for 60 days GitHub pauses scheduled workflows and emails you; click **Enable workflow** to restart.

**To pause the scout:** Actions tab → **Job Scout** → **⋯** (top right) → **Disable workflow**. Use **Enable workflow** to resume.

## 8. Tuning

### `config/settings.yaml`

- `alert_threshold` (default `70`): the minimum score for a Telegram alert. Raise it for fewer, stronger alerts.
- `weights`: how many points each factor gives. The five numbers (`pay`, `exp`, `stack`, `fresh`, `company`)
  **must add up to 100**, or the scout refuses to start.
- `queries`: the Google Jobs searches (morning run only). Each line costs one SerpAPI search per day.
- `role_keywords`, `seniority_blocklist`, `city_keywords`: which titles and places count.

### `config/companies.yaml`

Each company looks like this:

```yaml
- name: CRED
  ats: lever            # greenhouse | lever | ashby | workday | none
  ats_id: cred          # the id from the company's job-board link
  pay_tier: A           # A: usually 15+ LPA at SDE-1, B: often, C: sometimes
  type: product         # product | service
  careers_url: https://careers.cred.club/
  domains: [cred.club]  # the company's own websites
```

- **Finding `ats` and `ats_id`:** open the company's careers page and click a job. The link tells you:
  - `jobs.lever.co/<id>/...` → `ats: lever`, `ats_id: <id>`
  - `boards.greenhouse.io/<id>` or `job-boards.greenhouse.io/<id>` → `ats: greenhouse`
  - `jobs.ashbyhq.com/<id>` → `ats: ashby`
  - `<tenant>.wd<n>.myworkdayjobs.com/<site>` → `ats: workday`, `ats_id: <tenant>`, `workday_wd: <n>`, `workday_site: <site>`
  - anything else → `ats: none` with `careers_url` and `domains`.
- **Always fill `domains`.** A job found through search counts as verified only when its apply link
  is on one of these domains (or on a known ATS host).
- After editing, run `.venv/bin/python -m jobscout check-companies` and fix any `ERROR` row.
  Then commit and push. The next scheduled run uses the new list.

## Troubleshooting

- **Telegram says "Jobs tab loaded empty but N jobs were expected".** The scout found an empty Jobs tab while its
  memory says there should be jobs, so it skipped writing to protect your data. If you deleted every row
  on purpose, also clear the hidden **State** tab: in the sheet, **View → Hidden sheets → State**
  (or right-click the tab bar), delete every row below the header, then hide it again. Deleting single rows
  is fine: a deleted job is hidden forever and never re-added.
- **Telegram keeps saying "`lever:somecompany` returned 0 jobs (had N)".** The company's feed suddenly went empty.
  Usually it's a glitch or a changed board id (run `check-companies`). If the company has really stopped hiring,
  silence it: unhide the **Sources** tab and set that row's `last_count` to `0`.
- **The workflow failed (red cross).** Open the run's log. `Missing environment variables` means a
  secret is missing or misnamed. A Google `PERMISSION_DENIED` / `SpreadsheetNotFound` means the sheet is not
  shared with the service-account email, or `SHEET_ID` is wrong.
- **No Telegram messages at all.** Check that you pressed **Start** in the bot chat and that `TELEGRAM_CHAT_ID`
  is the number from `getUpdates` (it can start with `-` for groups).
- **Secrets in logs.** GitHub masks secret values in Actions logs as `***`. Still, never paste your `.env`
  or the JSON key anywhere public. If a key leaks, delete it (Google Cloud → service account → Keys;
  BotFather `/revoke`; SerpAPI dashboard) and create a new one.
