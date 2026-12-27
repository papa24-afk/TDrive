# Move Google Drive into TDrive with GitHub Actions

This runs on GitHub's computers, so your PC does not need to stay on. Each run:

1. Reads every file the Google service account can see.
2. Downloads one file at a time, checks it against Google's checksum.
3. Encrypts it with your TDrive password and stores it in your Telegram **Saved Messages** in 20 MB pieces,
   the same way the TDrive apps do.
4. Posts an encrypted "added" note. The TDrive desktop app picks these up within a minute (or when you press
   Refresh) and shows the files in a TDrive folder called **Google Drive** (you can pick another name when you
   start a run). Sub-folders keep their Google Drive layout.

Progress is saved in `migrated.json` between runs, so a run that stops (time limit, error) can simply be started
again and it continues where it left off. A file that fails is logged and retried on the next run; it never stops
the whole run.

It does not delete anything from Google Drive. Once you see your files in TDrive, delete them in Google Drive
yourself and empty Google's trash to get the space back.

## Before you start

- The TDrive desktop app must have backed up its index at least once (it does this on its own a few minutes
  after any change; or Settings > Back up index now). The migrator unlocks that backup with your TDrive password.
- Run this from your own **private** copy of this repository, not a fork (forks of public repositories are public).
  Its run logs and saved progress list your file names. To make one: https://github.com/new/import

## 1. Create a Google Cloud project

1. Open https://console.cloud.google.com/projectcreate
2. Name it anything (for example `tdrive-migrator`) and click **Create**.
3. Make sure the new project is selected in the project picker at the top.

## 2. Enable the Google Drive API

1. Open https://console.cloud.google.com/apis/library/drive.googleapis.com
2. Click **Enable**.

## 3. Create a service account and download its key

1. Open https://console.cloud.google.com/iam-admin/serviceaccounts
2. Click **Create service account**, give it a name, click **Create and continue**, skip the optional role
   steps and click **Done**.
3. Click the new service account, open the **Keys** tab, then **Add key > Create new key > JSON**.
   A file such as `tdrive-migrator-1234abcd.json` downloads. Rename it to `service-account.json`.
4. Copy the account's email address (it looks like `name@project.iam.gserviceaccount.com`).

Keep this file private. Do not put it in the repository.

## 4. Share your Google Drive with the service account

A service account has its own empty Drive. It only sees what you share with it.

1. In Google Drive, right-click a folder you want to move (or select several) and choose **Share**.
2. Paste the service account's email address, give it **Viewer** access, untick "Notify people" and click
   **Share**.

Repeat for each folder. Files in shared folders are found automatically, including sub-folders.
To move only one folder in a run, copy its ID from the address bar (`drive.google.com/drive/folders/<ID>`) and
enter it when you start the workflow.

Google Docs, Sheets and Slides are skipped: they do not use your Google storage.

## 5. Base64-encode the service account file

In Windows PowerShell, in the folder that holds the file:

```powershell
[Convert]::ToBase64String([IO.File]::ReadAllBytes("service-account.json")) | Set-Clipboard
```

The encoded text is now on your clipboard, ready to paste as `GDRIVE_CREDENTIALS`.

## 6. Make a Telegram session string

The migrator signs in to Telegram as you, with the same API ID and hash TDrive uses
(from https://my.telegram.org > API development tools).

On your own computer:

```powershell
pip install telethon
python gdrive-migrator\make_session.py
```

Enter the API ID, API hash, phone number, the login code Telegram sends, and your two-step password if you have
one. It prints one long line: that is `TELEGRAM_SESSION`.

That line gives full access to your Telegram account. Only paste it into the GitHub secret; never commit it or send
it to anyone. To revoke it later: Telegram > Settings > Devices, end the session.

## 7. Add the secrets on GitHub

In your repository: **Settings > Secrets and variables > Actions > New repository secret**. Add:

| Name | Value |
| --- | --- |
| `GDRIVE_CREDENTIALS` | the base64 text from step 5 |
| `TELEGRAM_API_ID` | your Telegram API ID (numbers only) |
| `TELEGRAM_API_HASH` | your Telegram API hash |
| `TELEGRAM_SESSION` | the session line from step 6 |
| `TDRIVE_PASSWORD` | your TDrive password (the one that unlocks your files) |

## 8. Start a run

1. Open the **Actions** tab of the repository.
2. Choose **Move Google Drive into TDrive** on the left.
3. Click **Run workflow**. Optionally enter a Google folder ID and a TDrive folder name, then **Run workflow**.

Click the run to watch the log. Each file shows as:

```
[12/340] Downloading: Photos/2023/beach.jpg (4.2 MB)
[12/340] Uploading: Photos/2023/beach.jpg
[12/340] Done: Photos/2023/beach.jpg -> /Google Drive/Photos/2023/beach.jpg (1 part)
[13/340] Skipped (already migrated): Photos/2023/hike.jpg
[14/340] Failed: Videos/clip.mp4: download did not match Google's checksum
```

A run stops starting new files after 300 minutes, so it always finishes inside GitHub's 6-hour limit. If the log
ends with "Stopping: time limit reached", start the workflow again. Each run also attaches `migrated.json` under
**Artifacts**, so you can see exactly what was moved.

## Running the Windows exe

`TDrive-GoogleMigrator.exe` needs no Python and no GitHub. Do steps 1 to 4 above (Google project, Drive API,
service account key, sharing), then double-click the exe. It asks for:

1. The path to the service account JSON file (you can drag the file into the window).
2. A Google folder ID, or Enter for everything shared with the service account.
3. Your Telegram sign-in (phone, code, two-step password) the first time only. It is saved as
   `telegram-session.txt` next to the exe. That file gives access to your Telegram account: keep it private,
   delete it to sign out.
4. Your TDrive password.

`migrated.json` is kept next to the exe, so running it again continues where it stopped. Ctrl+C stops it.

## Running the Python script on your own computer

```powershell
pip install -r gdrive-migrator\requirements.txt
$env:GDRIVE_CREDENTIALS = [Convert]::ToBase64String([IO.File]::ReadAllBytes("service-account.json"))
$env:TELEGRAM_API_ID = "..."
$env:TELEGRAM_API_HASH = "..."
$env:TELEGRAM_SESSION = "..."
$env:TDRIVE_PASSWORD = "..."
python gdrive-migrator\migrate_drive.py
```

Optional settings: `DRIVE_FOLDER_ID` (one folder instead of everything), `TDRIVE_FOLDER` (destination folder
name, default `Google Drive`), `MAX_MINUTES` (stop starting new files after this long), `UPLOAD_WORKERS` (pieces
uploaded at once, default 4).

## Notes

- Large files need no special handling: TDrive splits every file into encrypted 20 MB pieces, so the Telegram
  2 GB limit never applies. `migrated.json` records each file's piece message IDs.
- Telegram "flood wait" limits are handled by waiting the time Telegram asks for, then continuing.
- Temporary downloads are deleted after each file, and the whole temporary folder at the end of the run.
