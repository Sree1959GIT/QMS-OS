# Slice 14c: decisions before a live test mailbox

**Status (2026-12-30):** no mailbox was opened, no credential used and no Google service called for this list; only Google's and
Microsoft's public documentation was read, on 2026-12-30. The text below is the list as it was written before the order, except
where a line says otherwise.

| Points | State |
|---|---|
| 1, 2, 4 (upload, option B), 5, 6, 7, 9, 10, 11 | **Ordered by the Admin (2026-12-30):** the build follows the recommendations |
| 3 (under which Windows user the key lies) | **Decided by the Admin (2026-12-31): B**, a second Windows login, a standard user named "QMS Test", that runs only QMS-OS for this test |
| 8 (the people) | **Decided by the Admin (2026-12-31):** the IT admin proposes the connection; the person in the position above approves it; the manager who runs Google Workspace creates the mailbox and the *Internal* app and is the organisation admin. **Still open: who owns the mailbox** |

Part 1 is built on `feat/mail-live-part1` (R-170, Accepted, Admin, 2026-12-31): the setting, mode `live` for the one address, the encrypted adapter
with its two hosts, and the correction of "more". It is merged as `9d07515` (pull request #107) and reaches no live mailbox.
**Part 2 is ordered by the Admin (2026-12-31)** and is merged as `9830900` (R-171, Accepted, Admin, 2026-12-31, via pull request #108): the sign-in, the key and the guide
[LIVE-MAILBOX-TEST.md](LIVE-MAILBOX-TEST.md). Nothing in it was tried against Google; the live test is the Admin's.

**Two findings before part 2 (2026-12-31):**

- **Google's certificate.** The Admin found that Gmail's certificate chain also ends at the root "GlobalSign Root CA", which is
  valid until 2028-01-28. Read on this computer, without adding anything: exactly that root is in the Windows store of trusted
  root certificates (subject `CN=GlobalSign Root CA, OU=Root CA, O=GlobalSign nv-sa, C=BE`, valid 1998-09-01 to 2028-01-28,
  SHA-256 `ebd41040e4bb3ec742c9e381d31ef2a41a48b6685c96e7cef3c1df6cd4331c99`), and Windows trusts it for servers. Google's
  own root was not seen there (2026-12-30). So the first connection should be accepted; the command `check-google` shows it before
  any sign-in. This was read under the Admin's login; "QMS Test" uses the same store of the computer, plus its own. From
  2028-01-28 on this root no longer helps.
- **Python (corrected by the Admin, 2026-12-31).** The first report, that a path in the name of an attachment is not refused on
  Python 3.13, was wrong: the reviewer's test computer has a changed `email` library that replaces "/" in such names. With the
  original library of 3.13.17 the name is refused (the reviewer's result), and the `email` package of 3.12.7 and of 3.14.5 hands
  over such a name whole, so it is refused there too (read on this computer). What remains on 3.13, reported by the
  reviewer and not repeated here: three tests in `tests/test_mail.py` fail. In one a message is still refused, but with another
  reason (`parse_defect` instead of `bad_message_id`); the other two are mutation tests whose expected text differs. So no safety
  gap is known, and nothing about attachment names has to be corrected. QMS-OS stays on Python 3.12, because CI tests 3.11 and
  3.12 only; 3.12.7 passes these tests as well.

Slice 14c lets QMS-OS read **one** real Gmail mailbox that holds only invented messages (R-131, R-157). Today the Gmail
adapter reads a stand-in on this computer only (R-161). File names below are relative to `apps/api/qms_os`.

## Where the first recommendations are wrong or not enough

| Point | What does not hold |
|---|---|
| 1 | **A first sync of 200 messages at once gets stuck** on Google's new limits. In stages (1, 50, 200) it does not |
| 3 | **Any program of the same Windows user can read the token**, and Claude Code runs as that user on the Admin's PC |
| 4 | Messages sent with Gmail usually carry an id under one domain that all Gmail users share. Allowing it proves nothing. If the messages are uploaded instead of sent, the messages need **no** opening of the rule, but the mail program used for it must be allowed too |
| 5 | Three Google hosts are needed, one of them only in the Admin's browser. The approved hosts are only displayed today |
| 8 | A fourth role is missing: the organisation admin, who grants the mailbox scope. The IT admin may not do it |
| 9 | QMS-OS cannot delete stored mail, by design. Only deleting the whole test database and store removes it |

The rest holds, with the additions below.

## 1. The mailbox

**Question:** which mailbox is read, and what is in it?

- **A.** A new user in the organisation's Google Workspace, for this test only.
- **B.** An existing mailbox. It would bring real mail into the test, which R-131 does not allow.
- **C.** A free Gmail account. It cannot use an app of type Internal (point 2).

**Recommendation: A**, as proposed. Checked in the code: the owner's QMS account must have exactly the mailbox's address
(`services/mailbox.py`, `grant`). The main address must be used, not an alias, because Google's profile answer is compared
with it before every page (`mail/gmail.py`, `_own`).

**Wrong as it stands: 200 messages at once.** Since 1 May 2026 Google counts in new units: 6,000 a minute for one user, 20 for
the short form of a message and 60 for the whole one ([usage limits](https://developers.google.com/workspace/gmail/api/reference/quota)).
A first sync of 200 messages against the local stand-in made calls worth 16,230 units. In the worst case, where a whole
sync falls within one minute, it never got beyond 100 messages in eight attempts: every new attempt spends its minute on
listing the messages it already has. A slower real connection may get through; that is luck, not a design.

- **1a.** In stages: 1 message, then 50 in all, then 200 in all. A press that Google's limit stops is repeated after a minute.
- **1b.** The adapter keeps its own pace below the limit.

**Recommendation: 1a, without 1b in this slice.** Against the local stand-in, with 6,000 units a minute and no time passing
within a sync, it stored 1 message, then 49 more in one press, then 150 more in three presses one minute apart. It works
because each page of 50 is stored together with the place where the next one begins (the cursor). The first two of the three
presses end with "the mail provider stopped answering; this page is not kept, committed pages are". That is expected here,
not a fault.

The pace (1b) moves to the later slice for a large or real mailbox, together with a first sync that can be continued (point 6).

**Limit:** if Google no longer accepts the cursor during the test, QMS-OS lists the whole mailbox again from the beginning,
and that listing can get stuck as above. It depends on how many messages are already stored, since those cost 20 units
instead of 80. Measured with 200 messages in the mailbox:

| Already stored | What happens |
|---|---|
| 50 | Gets stuck at 150; no progress in six further presses |
| 100 or 150 | Finishes after two or three presses |
| 170 or more | Finishes in one press |

Google keeps the changes typically for at least a week
([syncing](https://developers.google.com/workspace/gmail/api/guides/sync)). So the stages should follow each other within a few
days. Uploading the last 150 messages in parts of 50, with a sync after each, avoids the stuck case: with
the cursor lost at any of these steps, the listing finished in one or two presses.

**What the code needs:** nothing.

## 2. The Google app

**Question:** how does Google know QMS-OS, and what may it read?

- **A.** Type *Internal*, a desktop app, with the one scope `gmail.readonly`.
- **B.** Type *External*, in testing.
- **C.** Access for the whole domain through a service account. It would go past the mailbox owner's own agreement (R-127).

**Recommendation: A**, as proposed. Checked:

- B loses its access seven days after the consent, as written ([audience](https://support.google.com/cloud/answer/15549945)).
- *Internal* needs a Google Cloud project that belongs to the organisation. Google's review is not needed
  ([branding](https://support.google.com/cloud/answer/10311615)).
- `gmail.readonly` is a restricted scope and is enough for all five calls. `gmail.metadata` is narrower but gives no text
  ([scopes](https://developers.google.com/workspace/gmail/api/auth/scopes)).
- The access of an *Internal* app can end too: when it is withdrawn, after six months without use, when the owner changes
  their Google password, or when the Workspace administrator restricts it
  ([expiry](https://developers.google.com/identity/protocols/oauth2#expiration)). QMS-OS then has to say so plainly.

**Add:** the Workspace administrator limits this app to this one scope and to an organisational unit that holds only the
test mailbox ([app access control](https://knowledge.workspace.google.com/admin/apps/control-which-apps-access-google-workspace-data)).
Google itself then refuses every other mailbox. The mail program of point 4 is a second app and is allowed there separately.

**What the code needs:** a sign-in command for the Admin. It opens Google's page in the browser and receives the answer on
`127.0.0.1` with PKCE. Google no longer supports copying a code by hand, and its device sign-in does not cover Gmail
([desktop apps](https://developers.google.com/identity/protocols/oauth2/native-app)).

## 3. The token

**Decided (Admin, 2026-12-31): B**, a standard Windows login named "QMS Test".

**Question:** where is the long-lived key to the mailbox kept?

- **A.** Windows Credential Manager, under the Windows user the Admin works with every day.
- **B.** Windows Credential Manager, under a **separate Windows user** that runs only QMS-OS for this test.
- **C.** A file, encrypted or not.

**Recommendation: B, not A.** The idea is right: QMS-OS stores only the name, and the existing form of the name fits, for
example `gmail-test-secret`. Google's refresh token (up to 512 bytes) fits into an entry (up to 2,560 bytes:
[tokens](https://developers.google.com/identity/protocols/oauth2#size),
[entries](https://learn.microsoft.com/en-us/windows/win32/api/wincred/ns-wincred-credentialw)). But a program
reads the entries of the Windows user it runs as
([reading an entry](https://learn.microsoft.com/en-us/windows/win32/api/wincred/nf-wincred-credreadw)). Claude Code runs as the
Admin's user, so under A only its instructions keep it away from the token. Under B Windows does, as long as Claude Code is
not started with administrator rights.

Two consequences: QMS-OS must run as that second user, because an entry is not visible to other users or inside a
container; and the entry must be kept on this computer only, not carried along to others.

**What the code needs:** reading an entry through Windows itself, without a new dependency; the short-lived access token in
memory only; tests that neither token reaches a log, an answer, an error or the audit trail. The app's *client secret* is
kept the same way, although Google does not treat it as secret for desktop apps.

## 4. The `.example` rule

**Question:** the code takes only addresses and message ids under `.example`. How does it open for exactly one mailbox?

It depends on how the invented messages get into the mailbox:

- **A.** They are **sent** from other mailboxes, as assumed so far. Then senders are real addresses, and an exact list of
  addresses and message-id domains is needed. Messages sent with Gmail usually carry an id under one domain that
  all Gmail users share (general knowledge, not found in Google's documentation), so that entry would fit any Gmail
  message in the world. Only the list of addresses protects.
- **B.** They are **uploaded** as finished files by the mailbox's owner with a mail program over IMAP. They can then keep
  their `.example` addresses and ids, and the rule for messages stays exactly as it is. Google describes the matching call
  of its own service as filing a message directly, without sending it
  ([insert](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/insert)).

**Recommendation: B, with the exact list reduced to one entry:** the mailbox's own address, kept outside the repository.
Everything else that arrives, such as Google's welcome mail, stays refused: QMS-OS records Google's id for it, the folder
and the reason, and stores nothing of the message. With B, the test shows nothing about mail that was really delivered;
that is a limit to state, not to hide.

**The mail program for the upload.** Try **Mozilla Thunderbird** first: Google's own guide names it as a program that signs in
over IMAP in the way Google requires ([OAuth](https://knowledge.workspace.google.com/admin/sync/transition-from-less-secure-apps-to-oauth)).

- **It must be allowed for this mailbox.** The Workspace administrator turns IMAP on for the unit that holds only the test
  mailbox, for any mail program or for named ones by their client id
  ([IMAP](https://knowledge.workspace.google.com/admin/sync/turn-pop-and-imap-on-or-off-for-users)). Google does not publish that id;
  it comes from the program's maker. If apps are restricted in this Workspace, Thunderbird must be allowed there as well.
- **It gets more access than QMS-OS.** IMAP needs Google's scope for the whole mailbox, reading and writing
  ([scope](https://developers.google.com/workspace/gmail/imap/xoauth2-protocol)), and Thunderbird saves that access among its
  passwords (from a search excerpt of Mozilla's help; the page itself could not be opened). So the owner
  uses it under their own Windows user, best on their own computer, never under the Admin's everyday user or the one of
  point 3.
- **Upload by copying.** Messages dragged from a Windows folder straight into an IMAP folder may not arrive
  ([open report](https://bugzilla.mozilla.org/show_bug.cgi?id=1888393)). Drag them into a local folder of Thunderbird first, then
  copy them into the inbox of the test mailbox. Do not open them for editing, forward or send them.
- **It must not rewrite the messages.** Neither Mozilla's nor Google's documentation was found to say whether anything is
  changed on the way. *Confirm with the first message:* it must be one from which the rules take a proposal. After the sync,
  "Stored" is 1 and the SHA-256 in the proposal list is the same as that of the prepared file. If it is stored with another
  SHA-256, something in it was rewritten: stop and report it. If it is refused, an address or the id was probably changed.

If Thunderbird is not allowed or rewrites the message, try another mail program. If none works, A with the exact list is the
way back.

**Every place in the code:**

| Place | What it limits today | Under B | Under A |
|---|---|---|---|
| `connectors/service.py`, `MAILBOX_RE` | The mailbox in a connection proposal | opens for the one address | same |
| `connectors/service.py`, `HOST_RE` | The hosts in a connection proposal | opens for the hosts of point 5 | same |
| `connectors/service.py`, `MODE` | The mode is always `test` | needs `live` | same |
| `services/mailbox.py`, `_ADDRESS` | The mailbox of a scope | opens for the one address | same |
| `mail/parser.py`, `require_synthetic` | Every address and message id in a mail | unchanged | opens for the list |
| `services/mail_sync.py`, `_store` | Calls that rule for each fetched mail; marks it as synthetic | unchanged | passes the list |
| `evidence/service.py`, `check_content` | Calls that rule again before storing | unchanged | passes the list |
| `evidence/service.py`, `store_object`; `ck_evidence_objects_synthetic` in the database | Only objects marked synthetic | unchanged: the mails are invented | same |
| `drafts/service.py`, `ADDRESS_RE` | Sender and recipients of a message draft | unchanged: the test account cannot write drafts | same |
| `auth/service.py`, `DEMO_DOMAIN` | Accounts of the demo command | unchanged: not used | same |

Not limited today: the address of a person's QMS account (`services/org.py`, `_email`). It needs no change.

**What the code needs:** one setting, read at start-up from a file outside the repository, with one address. A file with
more than one address, a wildcard or a domain is a start-up error. Without the file everything is as today.

## 5. The hosts

**Question:** which computers may QMS-OS talk to?

| Host | For what | Who connects |
|---|---|---|
| `gmail.googleapis.com` | Reading mail ([reference](https://developers.google.com/workspace/gmail/api/reference/rest)) | QMS-OS |
| `oauth2.googleapis.com` | Renewing and withdrawing the access ([desktop apps](https://developers.google.com/identity/protocols/oauth2/native-app)) | QMS-OS |
| `accounts.google.com` | The sign-in and consent page, once | The Admin's browser, not QMS-OS |

**Recommendation:** approve exactly the first two, and let the adapter enforce them. Today it does not: the approver sees the
hosts, but nothing compares them with where the adapter connects (R-161, item 11; `connectors/gate.py`, `refusal`).

**What the code needs:** encrypted connections with the certificate checked, no redirect, no proxy from the surroundings;
the host compared with the approval before every connection; a separate live adapter setting, so that the test one still
reaches this computer only (`mail/gmail.py`, `loopback_port`, `check_peer`); `mail/provider.py`, `MailProviderRegistry` and
`default_mail_registry`, which refuse a live provider today and have no setting for one.

## 6. The 5,000-message limit

**Question:** does the limit of one sync (100 pages of 50) stay?

**Recommendation: yes, as proposed.** 50 or 200 messages are far below it. But with Google's new units, 5,000 messages would
take over an hour even at the best pace, and a first sync that is stopped begins again from the start. A large or real
mailbox therefore needs more than a higher number: a pace in the adapter (point 1) **and** a first sync that can be continued
where it stopped. Both belong in the later slice, before such a mailbox (point 10).

**What the code needs:** nothing in this slice.

## 7. Database and evidence store

**Question:** where do the fetched messages go?

- **A.** A separate database and a separate evidence store, on drive D:, outside the repository.
- **B.** The existing ones.

**Recommendation: A**, as proposed; point 9 depends on it. Three additions:

- **Not in `test` mode.** In that mode the server has a route that creates accounts for the browser tests
  (`api/test_bootstrap_routes.py`). Use `demo` mode, on this computer only. `operational` mode refuses the store (R-54).
- `scripts\backup-db.bat` writes copies into the `backups` folder of the project. Do not run it on this database.
- The database holds the names and addresses of the people in point 8. It is never sent to GitHub or used in a screenshot.

**What the code needs:** `demo` mode offers only the simulated mail provider today. The live one is added by the setting of
point 5, never by default.

## 8. The people

**Decided (Admin, 2026-12-31):** the IT admin proposes; the person in the position above approves; the manager who runs Google
Workspace creates the mailbox and the app and is the organisation admin. The mailbox's owner is still open.

**Question:** who does what?

| Step | Who | What the code checks |
|---|---|---|
| Propose the connection, and switch it on after the approval | IT admin, in a position that may propose | Not the Quality Manager (R-155) |
| Approve it | A different person, in a position above, for example the managing director | Never the proposer, nor somebody below them |
| Grant the mailbox scope | **Organisation admin (missing so far)** | Not the IT admin (R-40), and not for their own mailbox (R-142) |
| Agree to the scope, and press "Sync now" | The mailbox's owner | Only their own mailbox |

**Recommendation: at least three real people; four are clearer.** The approver may also be the mailbox's owner: no rule
forbids it. One real person with two accounts would pass every check (R-57), so this stays a rule for people, not for the
program.

Also needed before: the first structure, set up on the computer by the Admin, with the time limits; and accounts for all.
While there is only one IT admin, they alone can invite the others, and the record says so.

**What the code needs:** nothing new.

## 9. Afterwards

**Question:** how does the access end, and how does the data go?

**Recommendation, in this order:**

1. The IT admin or the approver revokes the connection in QMS-OS. No further mail is fetched.
2. The mailbox's owner withdraws from the scope. The messages can no longer be read in QMS-OS.
3. The owner removes the app **and the mail program of point 4** in their Google account ([linked apps](https://support.google.com/accounts/answer/13533235)). An
   administrator's removal alone does not last if the owner signs in to the app again
   ([user security](https://knowledge.workspace.google.com/admin/security/manage-a-users-security-settings)).
4. The Admin deletes the entry in Credential Manager and the app in the Google Cloud project. The owner removes the account
   from the mail program, with the saved password and the local copies of the messages.
5. The Admin deletes the whole test database, evidence store and every copy of them.
6. The Workspace administrator deletes the mailbox. Google keeps it restorable for 20 days
   ([restore a user](https://knowledge.workspace.google.com/admin/users/restore-a-recently-deleted-user)).

Step 5 has to be the whole store, because QMS-OS has no way to delete single mails (R-52). That is right for evidence and
the reason for point 7. Before a **real** mailbox, deleting single mails needs a decision of its own.

**What the code needs:** a command that withdraws the access at Google and removes the entry. Everything else is done by hand.

## 10. Lists in pages

**Decided by the Admin (2026-12-30): a separate slice, before a large or real mailbox.** Checked: it is not needed here. The
two lists read every stored mail at each opening, about 21 milliseconds for a short one (R-167), so about four seconds
for 200. The point stands in `docs/HANDOFF.md`. **Built after slice 14c (2026-12-31):** R-172, Accepted, Admin, 2027-01-01, via pull request #109.

## 11. What was missing

- **a. What Google's rules ask.** Its policy for mail data forbids training general AI models on it and wants the data and
  tokens encrypted where they are kept ([policy](https://developers.google.com/workspace/workspace-api-user-data-developer-policy)).
  It eases the extra rules for apps used only inside the organisation, but does not say clearly how far. *Recommendation:* the
  Admin reads it (R-131 asks for that); drive D: is encrypted (check first
  whether this edition of Windows offers that); and no AI model reads the fetched mail in this slice.
- **b. The mode's name.** This would be the first `live` connection of QMS-OS. The button's text knows `simulated` and `test`
  in plain words and shows any other mode by name only. *Recommendation:* "live test mailbox (invented messages only)".
- **c. Opening the view asks Google.** "Open proposals" reads whether the provider answers. With a live provider that is one
  small call to Google, only while an approval is in use. *Recommendation:* accept it and say so on the screen.
- **d. The answer "more".** It is wrong in two cases (R-169). *First:* a sync that finds nothing new answers `more: true`, as if
  there were more. The screen does not repeat it. *Second, rare, found in review:* a page that brought something and announces
  another page, followed by an empty page with an unchanged cursor, also ends with `more: true`. The screen then says "stopped
  at its limit" although everything was read. Nothing is lost, and a second press says "nothing new". *Recommendation:* correct
  both in `services/mail_sync.py` at the start of slice 14c, each with a test.
- **e. Several presses.** Without a pace in the adapter, the last stage ends with an error once Google's limit for the minute
  is used up. Pages already stored are kept. The screen loads nothing again after an error, so the new counts appear only
  after "Read again". *Recommendation:* accept it for this test: wait a minute and press again.
- **f. The first real answers.** The adapter was built from documentation. The first difference from the real service is
  likely to be a refusal. *Recommendation:* the stages of point 1, beginning with **one** message, and record what differs.
- **g. What Claude Code sees.** It must not see the token, and during the test it needs neither the database nor the mailbox.
  *Recommendation:* the Admin runs the test and reports counts, states and error texts only.

## The Admin's steps, in order

The detailed steps are in [LIVE-MAILBOX-TEST.md](LIVE-MAILBOX-TEST.md) (2026-12-31); where the two differ, the guide holds.

1. Decide points 1 to 9 and 11 and say that slice 14c may start.
2. Name the people of point 8. Ask the mailbox's owner for their agreement.
3. Read Google's policy (11a) and its terms for the service.
4. *After Claude Code's part is merged:* have the Workspace administrator create the mailbox in its own organisational unit,
   allow IMAP for it, and allow the mail program of point 4 (Thunderbird first) for that unit only.
5. Create the Google Cloud project in the organisation, the *Internal* app with `gmail.readonly` and the desktop client. Have
   the Workspace administrator limit the app to that unit and that scope.
6. Create the second Windows user, the folders on D: and the settings file with the one address.
7. Create the database and the evidence store, the accounts, the structure and its time limits.
8. Let the IT admin propose the connection, the person above approve it, the organisation admin grant the scope, and the
   owner agree to it.
9. Only then run the sign-in command as the second Windows user. The mailbox's owner signs in at Google and agrees there.
   The IT admin switches the connection on.
10. Let the owner set up the mail program under their own Windows user and upload **one** message, then press "Sync now".
    Compare the SHA-256 in the proposal list with that of the prepared file. Go on only if they are the same.
11. Let the owner upload 49 more and press; then 150 more, all within a few days. If a press ends with "the mail provider
    stopped answering" or "is unavailable", wait a minute and press again; three presses are expected for the last 150. If the number stored no
    longer grows, stop and report it (the limit in point 1). At the end press once more: nothing new may appear.
12. Pause or revoke the approval once and check that a sync is refused.
13. Report the counts, states and error texts to Claude Code. Then end the test as in point 9.

## What Claude Code builds in slice 14c

All of it is tested against the local stand-in; none of it calls Google. **Part 1 (R-170, Accepted, Admin, 2026-12-31)** holds items 1, 2 and 4, and
of item 7 everything but the renewal of the access. **Part 2 (R-171, Accepted, Admin, 2026-12-31)** holds items 3, 5, 6 and 8, and the renewal of item 7. One place was missing in
the table of point 4: the filing of a message (`services/mailbox.py`, `file_message`) also took only `.example` mailboxes.

1. The correction of "more" for both cases, each with a test (11d).
2. The live setting of the adapter: encrypted, the two approved hosts only, checked before each connection (5).
3. The sign-in and the withdrawal command, the entry in Credential Manager, the renewal of the access (2, 3, 9).
4. The settings file with the one address, and the four openings of point 4.
5. The files with the invented messages for the upload, all under `.example`, in three sets (1, 49 and 150) with their SHA-256
   values. The first one gives a proposal.
6. The mode's words on the screen (11b, 11c) and plain messages when the access has ended.
7. A test for every refusal: another host, another address, another scope, a second address in the file, no approval, an
   ended access; and that no token appears anywhere.
8. A guide for the Admin's and the owner's steps, with the mail program, and an R-entry, Proposed.

Not in slice 14c: a pace in the adapter, a first sync that can be continued, lists in pages, a larger or real mailbox,
sending mail, any AI model.
