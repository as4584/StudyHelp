# Sandbox: an isolated copy to try to break

`scripts/sandbox up` starts a private copy of the whole product on this computer, with demo data, so an
agent (or a person) can click, type nonsense, fight the rules and report what breaks. Nothing in it can
reach the live site, a real card, a real email address or a real person.

## What is real and what is fake

| Piece | In the sandbox |
| --- | --- |
| Database and sign-in | The local Supabase stack on this machine (the script refuses any other) |
| Payments | Fake: checkout completes without a card; no Stripe |
| Email | Not sent (nothing leaves the machine) |
| AI assistant and translation | Fakes: canned answers, so wording is not a bug |
| Video calls | Fake provider: the call pages load but no real media flows |
| Servers | API `127.0.0.1:8200`, web `localhost:3200`, both bound to this machine only |

## Run it

```
scripts/sandbox up       # seeds fresh data, builds, starts both servers
scripts/sandbox reset    # clean demo data again, servers keep running
scripts/sandbox down     # stop
```

Accounts: `student@`, `tutor@`, `tutor2@`, `applicant@` (a pending tutor), `admin@`, `guardian@`
`demo.gsht`, all with the demo password in `api/scripts/seed.py`. New accounts can be made at `/signup`.

The web build goes in `web/.next` like every other build, so do not run `scripts/check` (the test gate)
while the sandbox is up; run `scripts/sandbox up` again afterwards.

## What to try

- Every role, every page, on a phone-sized window and a desktop one.
- The whole money path: post a task, bid, hire, pay, deliver, release, dispute, refund.
- Things people do by accident: double-click Submit, go Back mid-flow, open two tabs, lose the network,
  paste very long or emoji-filled text, use another person's link while signed in as someone else.
- Things people do on purpose: change an id in a URL or request to reach someone else's task, chat,
  recording or payment; send requests without signing in; replay a request; skip a step.
- The new reset-password and "My questions" flows.

## Rules

- This computer only. Do not point it at `globalstudyhelptutor.com` or any `*.vercel.app` address.
- Never use a real person's data or a real card number.
- Do not touch anything outside the repository's `artifacts/sandbox` folder for logs.

## How to report

One finding per entry:

```
Title:        one line
Where:        page or endpoint
Steps:        numbered, from a fresh `scripts/sandbox reset`
Expected:     what should happen
Actual:       what happened (screenshot or response text)
Seriousness:  can a user lose money or see someone else's data? / blocks a task / cosmetic
```

Logs: `artifacts/sandbox/api.log` and `web.log`.

## Known, not bugs

The fake AI replies are canned; fake payments skip the card form; email is never delivered.
