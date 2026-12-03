# L0007. Household screens: the month, money and settings

- Status: Accepted (LuxForge fork)
- Date: 2026-12-03
- Builds on: [L0002](0002-periods-and-commitments.md), [L0005](0005-planner-and-reconciliation.md),
  [L0006](0006-debt-and-interest.md)

## Context

Waves 2 to 7 built the household's rules and API. The household now needs screens. Proposal
section 11 sets the bar:

- one month on one page, in six steps;
- a card per person showing what to transfer, what is already paid, their share and what remains;
- every figure opening to its breakdown;
- plain words;
- no confirmation dialogs in normal use;
- the person cards first on a phone.

## Decision

- **Pages** (`frontend/src/household/pages/`), each reachable only when the workspace has the
  module on. The routes go through upstream hook 10 and the sidebar links through hook 9; no other
  upstream file changes.
  - `/household`, the month:
    - person cards first;
    - "Everything adds up" (green), or the failing check;
    - a step bar for the six steps of 11.1: open the month, confirm wages, review changes,
      contributions, approve, record and reconcile;
    - the badges "Draft", "Agreed", "Being changed", "Closed" and "Changed since agreed".
  - `/household/money`:
    - free cash, with its breakdown: cash, less pots, less bills agreed but not paid;
    - findings;
    - the pots;
    - each card or loan, with the lender's last statement labelled "Charged" and the forecast
      labelled "Estimate" with its method, kept apart (7.5).
  - `/household/settings`:
    - the people who contribute;
    - the default split, who approves a month, and the personal-bills setting (G3, G4, G6);
    - the plain statement that everyone in the workspace sees everything (3.7).
  - `/household/commitments` is unchanged from Wave 3.
- **Every figure opens to its breakdown.** The `Figure` component is a native `<details>`. It
  works with the keyboard and a screen reader, needs no script to open, and never covers the page.
- **No dialogs.** Each decision is a button beside the thing it decides:
  - accept an exception;
  - approve;
  - record a payment;
  - undo;
  - close the month;
  - change an agreed month, with its reason typed inline.
  The proposal allows one dialog listing unresolved warnings before approval. It isn't needed:
  approval stays disabled until each item in Review has a decision.
- **Recording a payment** picks a real transaction from this month's list in Securo and what it
  settles, so nothing is typed as an id. A transaction's amount fills in the amount.
- **Strings** live in the household namespace (`frontend/src/household/locales/en.json`), in
  English only for now (G7). Securo's own locale files and their parity test are untouched. The
  household's own parity test checks that every key the code uses exists, that every key is used,
  and that every family of keys looked up by a computed suffix (such as `month.status_*`) has keys.
- **The scripted browser check** (`frontend/scripts/household-browser-check.mjs`) is Playwright
  with Chromium.
  - It loads a development-only page (`src/household/e2e/harness.html`, which is not in the
    production build) from the Vite dev server: the month page with the real stylesheet, router,
    query client and strings, under a header as tall as Securo's mobile header.
  - The script answers the API itself with the proposal's V1 household.
  - At 390 by 844 pixels it checks that:
    - every card's four 11.2 lines are on screen without scrolling;
    - nothing scrolls sideways;
    - every figure opens to a breakdown;
    - approving, recording a transfer, undoing it and closing the month never show a dialog.

## Consequences

- The browser check runs against the month page with a scripted API, not the whole application
  with a database. The flow through the real API is covered by the backend suites (L0005). An
  end-to-end run against the LuxRail dev deployment belongs with the 24-hour soak, after the
  module is deployed.
- There is no transaction auto-matching yet (11.3). The record step lists this month's
  transactions to choose from.
- Pots, income and debts are set up through the API for now. The screens show them and record a
  month's wages, but adding a pot, an income or a debt from the screen comes later.
- The month page loads the plan on every change. Figures are always the server's, never worked out
  in the browser.

## Enforced by

- `frontend/src/household/pages/month.test.tsx`:
  - the 11.2 lines on each card;
  - figures opening;
  - approving the figures shown (with their hash) without a dialog;
  - a decision before approval;
  - recording, undoing and closing;
  - opening a month.
- `frontend/src/household/pages/money.test.tsx`: free cash and its parts, pots, "Charged" beside
  "Estimate", and settings saved with the row version read.
- `frontend/src/household/household.contract.test.ts`: every household module imports; the
  string parity checks above.
- `frontend/scripts/household-browser-check.mjs`: the 390-pixel checks above. It runs on Kemel
  in `mcr.microsoft.com/playwright:v1.52.0-noble`.
