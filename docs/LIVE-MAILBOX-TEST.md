# QMS OS — The test with one live mailbox

Step by step, for the people who do it. Slice 14c, part 2 (R-131, R-170, R-171); the reasons are in
[SLICE-14C-DECISIONS.md](SLICE-14C-DECISIONS.md).

**Status (2026-12-31): not done yet.** The program was tested against stand-ins on one computer. It was never tried against
Google. This guide describes the first time. Expect something to differ, and stop when it does.

**What happens:** QMS OS reads one test mailbox at Google. The mailbox holds invented messages only. QMS OS can read there and
nothing else. No AI model reads the messages.

**What Claude Code never sees:** the key, the database and the mailbox. It gets counts, states and error texts from you, and
nothing else. Do not start Claude Code with administrator rights, and never under "QMS Test".

## 1. Who does what

| Job | Does |
|---|---|
| **Admin** | Prepares the computer, runs the commands, reports |
| **Manager for Google Workspace** | Creates the mailbox and the Google app; is the organisation admin in QMS OS |
| **IT admin** | Proposes the connection and puts it into use |
| **Person in the position above** | Approves the connection |
| **Mailbox owner** | Agrees, signs in at Google, uploads the messages, presses "Sync now". *Not named yet* |

At least three different people. The IT admin and the person above are never the same one. The organisation admin is neither the
IT admin nor the mailbox owner. The person above may also be the mailbox owner.

**Do not write names, addresses, passwords or codes into this file or into the repository.**

## 2. At Google (manager for Google Workspace)

1. Read Google's rules for mail data and the terms of the service (point 11a of the decisions).
2. Create the test mailbox in an organisational unit of its own. No real mail is ever sent to it.
3. Turn IMAP on for that unit only, and allow Mozilla Thunderbird there.
4. Create a Google Cloud project that belongs to the organisation. Turn on the Gmail API in it.
5. Create the app: type **Internal**, the one scope `gmail.readonly`, client type **Desktop app**. Google shows a *client id* and
   a *client secret*. Keep them in your password manager. Send them to nobody.
6. Limit the app to that unit and that scope.

## 3. The computer (Admin)

All of this is on the one computer that runs the test. Claude Code is closed.

**Type every command of this guide in the Command Prompt (`cmd`), not in PowerShell.** In the Start menu, type `cmd` and open "Command
Prompt". In PowerShell `settings.bat` has no lasting effect and `cd /d` fails.

1. **Drive D:.** Find out whether it is encrypted: in a Command Prompt opened with "Run as administrator", `manage-bde -status D:`. If it is
   not, decide first whether that is good enough for this test.
2. **The second Windows login.** In the same window: `net user "QMS Test" * /add`. Windows asks for a password. The login is a
   standard user. Give it no administrator rights.
3. **The program.** The screens and the program must come from the same version. So first bring your own copy to the merged `main`,
   after pull request #108 is merged. Look first:

   ```
   cd /d D:\QMS-OS
   git status --short
   ```

   It must show nothing. If it shows files, stop. Then:

   ```
   git switch main
   git pull --ff-only
   ```

   If one of them reports an error, stop. Then build the screens:

   ```
   cd /d D:\QMS-OS\apps\admin-web
   pnpm install --frozen-lockfile
   pnpm run build
   ```

   Only when the build has ended without an error, make the clean copy. It holds neither `.env` nor `.private`:

   ```
   mkdir D:\QMS-TEST\code D:\QMS-TEST\data
   cd /d D:\QMS-OS
   git archive --format=zip -o D:\QMS-TEST\code.zip HEAD
   tar -xf D:\QMS-TEST\code.zip -C D:\QMS-TEST\code
   xcopy /e /i apps\admin-web\dist D:\QMS-TEST\code\apps\admin-web\dist
   ```

4. **Only "QMS Test" and administrators may open the folder:**

   ```
   icacls D:\QMS-TEST /inheritance:r /grant:r "QMS Test:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F"
   ```

**From here on, sign in to Windows as "QMS Test".** Every command below runs there.

5. **Python 3.12.10**, from python.org, for "QMS Test" only. So the Admin's own Python stays as it is. In the installer's first window,
   remove the tick at the launcher for all users ("Use admin privileges when installing py.exe"). Then choose "Install Now". If
   Windows asks for an administrator's password, cancel: something was ticked that should not be. Not Python 3.13: the automatic
   checks on GitHub cover 3.11 and 3.12 only.
6. Write the file `D:\QMS-TEST\mailbox.txt` in Notepad: the address of the test mailbox, in small letters, on one line, and nothing
   else. Save it with the encoding *UTF-8* (not *with BOM*).
7. Write the file `D:\QMS-TEST\settings.bat`:

   ```
   @echo off
   set QMS_MODE=demo
   set QMS_DATABASE_URL=sqlite:///D:/QMS-TEST/data/test.db
   set QMS_AUTH_KEY_FILE=D:\QMS-TEST\data\auth.key
   set QMS_EVIDENCE_DIR=D:\QMS-TEST\data\evidence
   set QMS_LIVE_MAILBOX_FILE=D:\QMS-TEST\mailbox.txt
   set QMS_LIVE_MAIL_PROVIDER=on
   set PATH=D:\QMS-TEST\venv\Scripts;%PATH%
   cd /d D:\QMS-TEST\code\apps\api
   ```

8. Install the program. This fetches its packages from the internet:

   ```
   "%LocalAppData%\Programs\Python\Python312\python.exe" -m venv D:\QMS-TEST\venv
   D:\QMS-TEST\settings.bat
   python -m pip install -c constraints-ci.txt -e .
   ```

**In every new Command Prompt, run `D:\QMS-TEST\settings.bat` first.**

9. **Check Google's certificates.** This sends nothing and needs no key:

   ```
   python -m qms_os.mail check-google
   ```

   It must say twice "certificate and host name are in order". If not, go to section 8.
10. Make the key file, the invented organisation and the evidence store:

    ```
    python -m qms_os.auth generate-key --out D:\QMS-TEST\data\auth.key
    python -m qms_os.seed
    python -m qms_os.evidence init-store D:\QMS-TEST\data\evidence
    ```

## 4. The accounts (Admin, with each person)

Each person uses the account of an invented person. So no real name gets into the database.

If the person above is also the mailbox owner, they use both accounts, one for each job: `md` to approve, `eng_pm` for the mailbox.

| Job | Account |
|---|---|
| Manager for Google Workspace | `viewer@fixture-org.example` |
| IT admin | `it_head@fixture-org.example` |
| Person in the position above | `md@fixture-org.example` |
| Mailbox owner | `eng_pm@fixture-org.example`, changed in step 4 |

1. For each account, one after the other: `python -m qms_os.auth demo-account ADDRESS`. **The person** types their own password and
   adds the account to their own authenticator app. They write down the recovery codes.
2. Give the two rights. Each command asks for the address again:

   ```
   python -m qms_os.auth grant-org-admin viewer@fixture-org.example
   python -m qms_os.auth grant-account-admin it_head@fixture-org.example
   ```

3. Write the file `D:\QMS-TEST\structure.json`. Change `time_zone` to yours. `working_week` begins on Monday; 1 is a working day.

   ```json
   {
     "positions": [
       {"key": "above", "title": "Position above (test)", "department": null, "above": null,
        "step_limit_days": null, "holder": "md@fixture-org.example", "powers": ["approve technical_connection"]},
       {"key": "it", "title": "IT admin (test)", "department": null, "above": "above",
        "step_limit_days": null, "holder": "it_head@fixture-org.example", "powers": ["propose technical_connection"]}
     ],
     "limits": {"step_limit_days": 3, "use_limit_days": 7, "working_week": "1111100", "time_zone": "Europe/Paris"}
   }
   ```

   Then: `python -m qms_os.structure first-structure --file D:\QMS-TEST\structure.json`. Type `yes`.
4. Start QMS OS and leave this window open for the whole test:

   ```
   python -m uvicorn qms_os.main:create_app --factory --host 127.0.0.1 --port 8010
   ```

   It is port 8010, because another program on this computer may use 8000.
   Everybody opens `http://127.0.0.1:8010` in a browser **on this computer**, in a private window.
   The **manager** signs in, opens "People", and changes the address of "Fixture Project Manager" to the address of the test mailbox.
   From now on the mailbox owner signs in to QMS OS with that address.

## 5. The approval

1. **IT admin:** "Connectors", kind "Mailbox". Mode: "live test mailbox (invented messages only)". Mailbox: the address. Name of the
   secret: `gmail-test-secret`. Press "Propose".
2. **Person above:** "Waiting for me". Read the address, the scope `gmail.readonly` and the two hosts. Press "Approve". There are three
   working days for this.
3. **Manager:** "Mailbox scopes". Owner: "Fixture Project Manager". Mailbox: the address. Covers: "the whole mailbox". Press "Grant
   mailbox scope".
4. **Mailbox owner:** "My mailbox scopes". Press "Opt in".

## 6. The sign-in at Google

The approval lapses if it is not put into use within seven calendar days.

1. **Admin:** open a second Command Prompt as "QMS Test", run `D:\QMS-TEST\settings.bat`, then:

   ```
   python -m qms_os.mail sign-in
   ```

2. **Manager:** type or paste the client id, then the client secret. The window does not show them.
3. **Mailbox owner:** Google's page opens in the browser. Sign in to the **test mailbox** and agree. You have five minutes. The page
   then says that QMS OS has received the answer.
4. The window must say: "The access is stored in Windows Credential Manager under gmail-test-secret". If it says "Refused", read the
   reason. Nothing was stored. Try again, or report it.
5. **Mailbox owner:** in that browser, sign out of Google and delete the browsing data.
6. **IT admin:** "Connectors". Press "Put into use" on the approved version.

## 7. The messages

**Prepare (Admin):** `python -m qms_os.mail write-upload D:\QMS-TEST\upload`. It makes the folders `stage-1` (1 message), `stage-2` (49),
`stage-3a`, `stage-3b` and `stage-3c` (50 each) and the list `SHA256.txt`. The messages are the same every time. Take the whole
folder to the mailbox owner, for example on a USB stick.

**Thunderbird (mailbox owner):** use it **under your own Windows login**, best on your own computer. Never under "QMS Test" or the
Admin's login: Thunderbird can read and write the whole mailbox and keeps that access. Set up only the test mailbox in it.

**For every stage:**

1. Drag the files of the folder into a folder under "Local Folders" in Thunderbird. Do not open, edit, forward or send them.
2. Mark them there, and **copy** them into the inbox of the test mailbox.
3. In QMS OS: "My mailbox scopes", "Open proposals". Opening asks Google whether the mailbox answers. Then press **"Sync now"**.
4. Write down the counts.

| Stage | Folder | "Stored" together | Go on when |
|---|---|---|---|
| 1 | `stage-1` | 1 | the SHA-256 is the same, see below |
| 2 | `stage-2` | 50 | "refused" has not grown |
| 3 | `stage-3a` | 100 | the same |
| 4 | `stage-3b` | 150 | the same |
| 5 | `stage-3c` | 200 | a further press says "nothing new" |

Do all five stages **within a few days**. Google keeps the place where the next sync goes on for about a week.

**After stage 1, compare.** The list of proposals shows one proposal, "complaint", with a long number under "Message (SHA-256)". It
must be the number of `stage-1/0001.eml` in `SHA256.txt`. If it is another one, stop and go to section 8.

The list shows 20 proposals at a time, the newest first. The other 199 messages give no proposal, so in this test there is one
page only, without the buttons "Newer" and "Older".

Google's own messages, for example a welcome mail, are counted under "refused". That is right: nothing of them is stored.

**One more check (IT admin):** after stage 5, press "Revoke" on the connection. "Sync now" must then be refused.

## 8. When something is not as expected

| What you read | What it means | What to do |
|---|---|---|
| "leads to no root certificate that this computer trusts" | This computer does not know who vouches for Google | **Install nothing.** See below |
| "the certificate is for another host name" or "has ended" | Something between this computer and Google answers in its place, or the clock is wrong | Check date and time. Ask the IT admin about a filter or virus scanner that opens encrypted connections. Report it |
| "no encrypted connection" | No network, or a firewall | Allow `gmail.googleapis.com` and `oauth2.googleapis.com`, port 443 |
| "the certificate of the mail provider is not trusted" | The same, during a sync. Nothing was sent | Run `check-google` |
| "the access to the mailbox has ended or is refused" | Google no longer accepts the key, or the entry is missing | Run `withdraw`, then `sign-in` again. Did the owner change their Google password? |
| "stopped answering" or "is unavailable" | Usually Google's limit for one minute | Wait one minute and press again. Three presses for one stage are normal. If "Stored" no longer grows, stop and report |
| "no approval in use" | The connection is paused, revoked or not put into use | Look under "Connectors" |

**A certificate is missing.** Do not download or install one, whoever offers it. Run `check-google` once more under your own login:
does it work there? Report both answers. Which certificate may be added, and by whom, is a decision of its own.

**The SHA-256 differs.** Something changed the message on its way. Upload nothing more.

1. In the evidence store, find the message that arrived: `D:\QMS-TEST\data\evidence\sha256\`, then the folder with the first two
   characters of the number shown, then the file with that number as its name.
2. Compare the **line endings**. As "QMS Test", with both paths in place of A and B:

   ```
   python -c "import sys; [print(len(b), 'bytes', b.count(b'\r\n'), 'CRLF', b.count(b'\n'), 'LF') for b in (open(p,'rb').read() for p in sys.argv[1:])]" A B
   ```

   If CRLF and LF are not the same number in a line, the line endings were changed.
3. Compare the **headers**: `fc /n A B`. It shows the lines that differ. Often a program adds lines at the top, for example some that begin
   with `X-`.
4. Report: the three numbers of both files, and the **names** of the headers that were added, missing or changed. The messages are
   invented; still, do not send the address of the test mailbox.

**Stage 1 is refused** instead of stored: an address or the message id was probably changed. Report the reason shown.

## 9. The end

1. **IT admin** or **person above:** if not done yet, press "Revoke" on the connection. No more mail is fetched.
2. **Mailbox owner:** "My mailbox scopes", "Withdraw (final)".
3. **Admin**, as "QMS Test": `python -m qms_os.mail withdraw`. It ends the access at Google and deletes the entry. If it says that Google
   could not be reached, try again later. The entry is kept until then.
4. **Mailbox owner:** in the Google account, under Security, look at the connections to other apps. Remove the app if it is still there,
   and remove Thunderbird. In Thunderbird, remove the account with its saved password and the local copies.
5. **Admin:** stop the server. Control Panel, Credential Manager, Windows Credentials: `gmail-test-secret` must be gone. Then delete
   `D:\QMS-TEST` and every copy of it, and the USB stick's folder.
6. **Manager:** delete the app in the Google Cloud project, and the mailbox. Google can restore a mailbox for 20 days.
7. **Admin:** delete the Windows login "QMS Test" with its files.

## 10. The report

Send Claude Code only this: for each stage the counts and the state in words; every error text; whether the SHA-256 was the same;
what `check-google`, `sign-in` and `withdraw` said. No address, no name, no key, no screenshot of the mailbox.

## What was checked for this guide

On 2026-12-31 the whole way from section 3, step 9, to section 9, step 3, was run once on the development computer: with the
settings, accounts, structure and messages of this guide, the real commands, a stand-in for Google and for the browser, and an
invented address. All five stages stored 1, 50, 100, 150 and 200 messages, the SHA-256 was the same, and a sync after "Revoke" was
refused. The entry in Credential Manager was made and deleted under an invented name. The steps in QMS OS went through its
routes; the buttons are covered by the browser tests.

**Not checked:** everything at Google; Thunderbird; the second Windows login with its folder rights; the installation from a clean
copy; Python 3.12.10 on this computer (3.12.7 was used; the automatic checks on GitHub use 3.12.10).

**Changed after that run (2026-12-31) and not tried:** in section 3 the note on the Command Prompt, the order of updating, building
and copying (step 3), and Python for "QMS Test" only with its new path (steps 5 and 8); in section 4 port 8010, and one person with
two accounts. The names in Python's installer are from memory; its window may say it a little differently.
