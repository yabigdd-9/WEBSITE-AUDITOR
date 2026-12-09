# Owner-reviewed Gmail pilot

The cloud worker remains draft-only. This local command handles one individually
reviewed customer email from the Catalyx Gmail account; it has no scheduler, bulk
mode, prospect discovery, paid model calls, or legacy sender change. It requires
an interactive terminal and a Gmail app password entered privately when sending.
Do not put credentials, messages, permission evidence or the send ledger in Git.

## Test the Catalyx inbox first

This test sends a fixed, noncommercial message only to the Catalyx inbox.
It needs neither a prospect record nor permission evidence. Use a fresh,
dedicated self-test ledger so the test does not count as customer outreach.

```sh
PRIVATE="$HOME/.website-auditor-private"
mkdir -p -m 700 "$PRIVATE"
python -m scripts.send_reviewed_outreach --ledger "$PRIVATE/self-test.sqlite3" --init-ledger
python -m scripts.send_reviewed_outreach --ledger "$PRIVATE/self-test.sqlite3" --self-test
```

Confirm the exact message when prompted. Enter the Catalyx [Google app password](https://support.google.com/accounts/answer/185833)
only into the hidden Terminal prompt, never into chat or GitHub. Verify the
message in Catalyx Gmail and do not rerun an uncertain attempt.

On a Mac with the existing `catalyx_gmail_app_pw` Keychain entry, add
`--use-keychain` to the self-test (or reviewed send) command. macOS may ask
you to allow access. Nothing is read until after exact confirmation. If the
entry isn't available, omit the flag and use the hidden prompt.

## Review and release a customer email

Use one owner-only directory (mode 700) and files (mode 600). Use the existing
private prospect record containing its current proposal and version history,
a plain-text message, and a private note documenting permission to email this
specific address. Check the Gmail inbox and the business suppression list before
approval and again before delivery. The permission note is kept locally; the
approval record stores its hash. Do not authorize an address that opted out.
The monitored Gmail reply address is the opt-out channel.

After installing the repo, initialize the ledger **once** and keep it across runs
and restarts. Do not recreate it to clear restrictions. Use one operator and one
ledger per account, not copies on multiple machines.

```sh
python -m scripts.send_reviewed_outreach --ledger "$PRIVATE/ledger.sqlite3" --init-ledger

python -m scripts.send_reviewed_outreach --ledger "$PRIVATE/ledger.sqlite3" --approve \
  --prospect "$PRIVATE/prospect.json" --body-file "$PRIVATE/body.txt" \
  --consent-evidence "$PRIVATE/permission.txt" --to 'recipient@example.com' \
  --subject 'Your reviewed subject'
```

Check the actual address, subject and body displayed before confirming. The
command saves the approved version in the private prospect file and sends
nothing. Use that version and the same recipient and subject to preview or
send. Omit `--send` for a preview.

```sh
python -m scripts.send_reviewed_outreach --ledger "$PRIVATE/ledger.sqlite3" --send \
  --prospect "$PRIVATE/prospect.json" --version "$APPROVED_VERSION" \
  --to 'recipient@example.com' --subject 'Your reviewed subject'
```

The pilot reserves at most one attempt per UTC day and one per recipient for
the life of the ledger. It records the reservation before calling Gmail.
An interrupted or uncertain attempt stays reserved; inspect Gmail Sent without
resending. Gmail acceptance is not a delivery receipt. Do not send an earlier
manual offer again just because it isn't in this new local ledger.
