<div align="center">

<img src="docs/logo.png" width="128" alt="TDrive logo">

# TDrive

**Your own encrypted cloud drive, stored in your own Telegram account.**

![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0A84FF?style=for-the-badge)
![Android](https://img.shields.io/badge/Android-8%2B-3DDC84?style=for-the-badge&logo=android&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Encryption](https://img.shields.io/badge/AES--256--GCM-encrypted-7A4DFF?style=for-the-badge)

[Features](#features) · [How it works](#how-it-works) · [What you need](#what-you-need) · [Install](#install) · [Set up](#set-up) · [Build](#build-it-yourself) · [Questions](#questions)

<img src="docs/desktop.png" width="900" alt="TDrive on Windows">

</div>

TDrive looks and works like Google Drive, but your files are encrypted on your device and kept in your own Telegram
**Saved Messages**. There is no TDrive server and no TDrive account. You bring your own free keys, and they stay on your
device.

## Features

| | |
|---|---|
| **Private by default** | Files are encrypted with AES-256-GCM before they leave your device. Only your password opens them. |
| **A real drive in Windows** | TDrive shows up in This PC as **T:**. Open, copy, rename and edit files in File Explorer. |
| **Play without downloading** | Videos and music stream from the cloud and you can skip to any point. |
| **Previews** | Photos, video, music, PDF, Word, Excel and text open inside the app. |
| **Share links** | Send a file or a folder with a link that expires when you choose. People can preview, download one file, or get everything as a ZIP. |
| **Move from other clouds** | Move files out of Google Drive, OneDrive and iCloud. Each file is copied and checked before the original goes to that cloud's trash or your Recycle Bin. |
| **Import from a link** | Paste a Google Drive, OneDrive or iCloud link and tick only the files you want. |
| **Asks before overwriting** | If an imported file already exists, choose Replace, Keep both or Skip. |
| **Phone backup** | The Android app backs up photos and videos automatically, skips ones already saved, and can restore them. |
| **PC and phone together** | Uploads on one device show up on the others. |
| **Picks up where it stopped** | Uploads from the Windows app continue after a crash, restart or lost connection. |
| **Trash, search, stars, categories** | Everything you expect from a cloud drive. |

<div align="center">
<img src="docs/phone-files.png" width="230" alt="Files on Android">
<img src="docs/phone-photos.png" width="230" alt="Photos on Android">
<img src="docs/phone-backup.png" width="230" alt="Phone backup">
</div>

## How it works

```mermaid
flowchart LR
    A[Your file] --> B[Split into 20 MB pieces]
    B --> C[Encrypted on your device]
    C --> D[(Your Telegram<br>Saved Messages)]
    D --> E[Your PC, phone<br>and T: drive]
    E -. only when you share .-> F[Your Cloudflare relay]
    F -.-> G[People with the link]
```

1. **Split.** A file is read in 20 MB pieces, so even very large files need little memory.
2. **Encrypt.** Each piece is locked with a key made from your TDrive password. Telegram only ever stores scrambled data.
3. **Store.** The pieces are sent to your own Saved Messages. An index on your device remembers which pieces make up
   which file, and an encrypted copy of it is kept in Saved Messages so other devices can load it.
4. **Open.** TDrive fetches only the pieces it needs, unlocks them and checks that nothing was changed.

> [!IMPORTANT]
> Your TDrive password cannot be recovered. If you lose it, your files cannot be opened by anyone. Do not delete TDrive's
> messages in Saved Messages either: they are your files.

## What you need

| | What for | Needed? | Cost |
|---|---|:---:|---|
| ![Telegram](https://img.shields.io/badge/Telegram-26A5E4?style=flat-square&logo=telegram&logoColor=white) | [Your own API ID and hash](#telegram-api-key). This is where your files are stored. | **Required** | Free |
| ![Cloudflare](https://img.shields.io/badge/Cloudflare-F38020?style=flat-square&logo=cloudflare&logoColor=white) | [Your own relay](#cloudflare-relay), for share links | Only for sharing | Free plan is enough |
| ![Google Drive](https://img.shields.io/badge/Google%20Drive-4285F4?style=flat-square&logo=googledrive&logoColor=white) | [Your own Google client file](#google-drive), to move files out of your Google Drive | Only for moving | Free |

Importing from public Google Drive, OneDrive and iCloud links needs no keys. Moving from OneDrive or iCloud uses their
normal Windows sync apps.

## Install

**From a release:** when installers are published, they are on the
[Releases page](https://github.com/papa24-afk/TDrive/releases).

- **Windows:** run `TDrive-Setup.exe`. It also installs [WinFsp](https://winfsp.dev), which makes the T: drive work.
  Windows may warn that the publisher is unknown, because the installer is not signed.
- **Android:** open `TDrive.apk` and allow installing from your browser or file manager when asked.

**From source:** see [Build it yourself](#build-it-yourself).

## Set up

### Telegram API key

<img src="docs/sign-in.png" width="380" align="right" alt="TDrive asks for your API key">

1. Open [my.telegram.org/apps](https://my.telegram.org/apps) and sign in with your phone number. The code arrives inside
   Telegram, not by SMS.
2. Fill in any **App title** and **Short name**, choose **Desktop**, and press **Create application**.
3. Copy **App api_id** and **App api_hash** into TDrive.
4. Enter your phone number and the login code.
5. Create your TDrive password. On a second device, enter the **same** password to load your files.

Never share your api_hash or login code with anyone.

<br clear="right">

### Cloudflare relay

Shared links need a public address. The relay is a small program that runs on **your** Cloudflare account and passes files
from your TDrive to the person who opened the link. Skip this if you do not share files.

**The easy way**

1. Create a free account at [dash.cloudflare.com](https://dash.cloudflare.com/sign-up).
2. Press this button and follow the steps:

   [![Deploy to Cloudflare](https://deploy.workers.cloudflare.com/button)](https://deploy.workers.cloudflare.com/?url=https://github.com/papa24-afk/TDrive/tree/main/relay)

3. When it asks for `RELAY_KEY`, make up a long private key of at least 20 letters and numbers, and keep a copy.
4. Copy the address it gives you, like `https://tdrive-relay.yourname.workers.dev`.
5. In TDrive on Windows open **Settings > Sharing**. On Android open **Menu > Sharing setup**. Enter the address and the
   key, then test it.

<img src="docs/settings-sharing.png" width="560" alt="Sharing settings">

<details>
<summary><b>With a terminal instead</b> (needs Node.js)</summary>

```powershell
cd relay
npm install
npx wrangler login
npx wrangler deploy
npx wrangler secret put RELAY_KEY
```

</details>

**Good to know**

- Shares up to 200 MB are also copied to your relay, so the link works while your computer is off. The copy is deleted
  when the link expires or you stop sharing. Bigger shares need TDrive to stay open.
- Shared files are unlocked so that the other person can open them. Your Cloudflare account handles them in readable form;
  everything you do not share stays encrypted.
- Without the right key nobody else can use your relay.
- If your network blocks Cloudflare, you can enter your own proxy in the same place.

### Google Drive

Only needed to **move** files out of your own Google Drive on Windows. TDrive shows the same steps with links when you
press **Move from Google Drive**.

1. Create a project in [Google Cloud](https://console.cloud.google.com/projectcreate).
2. Enable the [Google Drive API](https://console.cloud.google.com/apis/library/drive.googleapis.com).
3. Open the [Google Auth Platform](https://console.cloud.google.com/auth/overview), set it up as **External**, and under
   **Audience** add your own Google address as a test user.
4. Under [Clients](https://console.cloud.google.com/auth/clients) create a client of type **Desktop app** and download its
   JSON file.
5. Choose that file in TDrive and sign in. Google says the app is not verified, because it is your own project. Press
   **Continue**.

In testing mode Google asks you to sign in again every 7 days. After a move, empty Google's trash to get the space back.

To move a very large Drive without leaving your PC on, see [gdrive-migrator](gdrive-migrator/SETUP_GUIDE.md).

### OneDrive and iCloud

Install and sign in to [OneDrive](https://www.microsoft.com/microsoft-365/onedrive/download) or
[iCloud for Windows](https://support.apple.com/103232). TDrive finds their folder on your PC and moves files from it.

## Build it yourself

**Run on Windows from source** (Python 3.11 or newer)

```powershell
git clone https://github.com/papa24-afk/TDrive.git
cd TDrive
pip install -r requirements.txt
python run.py
```

`python run.py --demo` tries the whole app with a local folder instead of Telegram.

**Windows installer** (also needs [Inno Setup 6](https://jrsoftware.org/isdl.php))

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

**Android app** (needs JDK 17, the Android SDK and Python 3.12)

```powershell
cd android
.\gradlew.bat assembleRelease
```

The APK is signed with your local debug key. Use your own signing key if you give the app to others.

**Tests**

```powershell
pip install pytest
python -m pytest tests
```

The relay tests that need a running relay are skipped unless `TDRIVE_TEST_RELAY` and `TDRIVE_TEST_RELAY_KEY` point to one,
for example `npx wrangler dev` in the `relay` folder.

<details>
<summary><b>Commands without the window</b></summary>

```powershell
python run.py upload "C:\file.zip" --to /Backups
python run.py ls /
python run.py get /Backups/file.zip C:\file.zip
python run.py mount T:
python run.py serve
```

</details>

<details>
<summary><b>What is in this repository</b></summary>

| Folder | What it holds |
|---|---|
| `tdrive/` | The engine: encryption, Telegram storage, index, sharing, imports, T: drive, WebDAV |
| `tdrive/ui/` | The Windows app (PySide6) |
| `android/` | The Android app (Kotlin, Jetpack Compose) running the same Python engine |
| `relay/` | The Cloudflare Worker for shared links |
| `gdrive-migrator/` | Moves a Google Drive into TDrive with GitHub Actions |
| `packaging/` | Windows installer |
| `tests/` | Automated tests |

</details>

## Questions

**How much can I store?** TDrive sets no limit of its own. The size shown in the app is only a number you can change in
Settings. Telegram decides what an account may store and could change that, so keep another copy of anything you cannot
lose.

**Can Telegram see my files?** It sees encrypted pieces, not names or contents.

**Can the T: drive be used without WinFsp?** Yes, as a slower network drive over WebDAV. Press the drive icon in the app.

**Where are my keys kept?** On your device: `%APPDATA%\TDrive` on Windows and the app's private storage on Android.

**What syncs between devices?** New files. Renames, moves and deletes reach other devices less directly, so a replaced file
can appear twice on another device.

---

<div align="center">

TDrive is an independent project. It is not made or endorsed by Telegram, Google, Microsoft, Apple or Cloudflare.<br>
Follow Telegram's terms of service when you use it.

</div>
