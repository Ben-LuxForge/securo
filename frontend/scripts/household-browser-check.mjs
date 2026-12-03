#!/usr/bin/env node
/**
 * Scripted browser check for the household month page (proposal Wave 8):
 *
 *  1. On a 390-pixel-wide screen, every person card's 11.2 lines (transfer,
 *     already paid, share, still to pay) are visible without scrolling, and
 *     the page never scrolls sideways.
 *  2. Every figure opens to its breakdown.
 *  3. The happy path (approve, record a transfer, undo it, close the month)
 *     never shows a blocking dialog.
 *
 * It loads src/household/e2e/harness.html from a running Vite dev server and
 * answers the API itself with the proposal's V1 household, so it needs no
 * server or data. Usage: BASE_URL=http://127.0.0.1:5199 node household-browser-check.mjs [shot.png]
 */
import { chromium } from 'playwright'

const BASE = process.env.BASE_URL ?? 'http://127.0.0.1:5199'
const SHOT = process.argv[2]
const W = 390
const H = 844

const line = (id, responsibility, direct, remaining) => ({
  participant_id: id, basis_pence: 300000, responsibility_pence: responsibility, direct_pence: direct,
  transferred_pence: 0, pool_paid_personal_pence: 0, carry_forward_in_pence: 0, remaining_pence: remaining,
  carry_forward_out_pence: null,
})

function person(id, name, l, transferred = 0) {
  const remaining = l.remaining_pence - transferred
  return {
    id, name, current: l, agreed: null, variance: null,
    actual: { transferred, pool_paid_personal: 0, reimbursed: 0 },
    outstanding: { transfer_pence: Math.max(remaining, 0), reimbursement_pence: Math.max(-remaining, 0),
      remaining_pence: remaining },
  }
}

// The server's answer for the month, changed by the writes the page makes.
const state = { status: 'draft', settlements: [] }

function plan() {
  const transferred = (pid) => state.settlements.filter((s) => s.participant_id === pid)
    .reduce((sum, s) => sum + s.amount_pence, 0)
  const live = state.status === 'draft' || state.status === 'revised'
  return {
    month: 'any', status: state.status,
    period: { id: 'p1', status: state.status, row_version: 1 },
    changed_since_agreed: false,
    revisions: state.status === 'draft' ? [] : [{ id: 'r1', revision: 1, kind: 'agreed', reason: null, created_at: null }],
    people: [person('a', 'A', line('a', 165000, 40000, 125000), transferred('a')),
      person('b', 'B', line('b', 135000, 0, 135000), transferred('b'))],
    bills: [{ id: 'rent', name: 'Rent', due_pence: 200000, paid_pence: 0, outstanding_pence: 200000 }],
    settlements: state.settlements,
    calculation: {
      month: 'any',
      policy: { method: 'A', source: 'household', shares: { a: 5500, b: 4500 }, fixed: {}, personal_in_basis: false },
      inputs: { household_requirement_pence: 300000, funds_pence: 0, unallocated_pence: 0, payroll_variances: [],
        people: [], lines: [
          { kind: 'commitment', id: 'rent', name: 'Rent', amount_pence: 200000, funding: 'pool', paid_directly_by: null },
          { kind: 'commitment', id: 'bills', name: 'Bills', amount_pence: 60000, funding: 'pool', paid_directly_by: null },
          { kind: 'commitment', id: 'car', name: 'Car', amount_pence: 40000, funding: 'direct', paid_directly_by: 'payroll' },
        ] },
      result: { method: 'A', funds_used: 0, target: 300000, pool_requirement: 260000, difference: 0, blocked: false,
        checks: { I1: true, I2: true, I3: true }, people: [] },
    },
    ...(live ? { inputs_hash: 'h'.repeat(64), exceptions: [], approvals: [] } : {}),
  }
}

const json = (route, body, status = 200) =>
  route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })

const failures = []
const check = (ok, what) => { console.log(`${ok ? 'PASS' : 'FAIL'} ${what}`); if (!ok) failures.push(what) }

const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: W, height: H }, deviceScaleFactor: 1 })
let dialogs = 0
page.on('dialog', async (d) => { dialogs += 1; await d.dismiss() })  // native alert/confirm

await page.route('**/api/**', async (route) => {
  const req = route.request()
  const url = new URL(req.url())
  const path = url.pathname
  if (req.method() === 'GET' && /\/api\/household\/plan\/[^/]+$/.test(path)) return json(route, plan())
  if (req.method() === 'POST' && path.endsWith('/approve')) { state.status = 'approved'; return json(route, plan(), 201) }
  if (req.method() === 'POST' && path.endsWith('/close')) { state.status = 'closed'; return json(route, plan()) }
  if (req.method() === 'POST' && path.endsWith('/settlements')) {
    const body = req.postDataJSON()
    const row = { id: `s${state.settlements.length + 1}`, commitment_id: null, reverses_settlement_id: null, note: null,
      created_at: null, ...body }
    state.settlements.push(row)
    return json(route, row, 201)
  }
  if (req.method() === 'POST' && /\/api\/household\/settlements\/[^/]+\/reverse$/.test(path)) {
    const id = path.split('/').at(-2)
    const orig = state.settlements.find((s) => s.id === id)
    const row = { ...orig, id: `s${state.settlements.length + 1}`, amount_pence: -orig.amount_pence,
      reverses_settlement_id: id }
    state.settlements.push(row)
    return json(route, row, 201)
  }
  if (path === '/api/household/income') return json(route, [])
  if (path === '/api/transactions') {
    return json(route, { items: [{ id: 't1', description: 'Transfer from B', amount: 1350, date: '2026-12-02',
      type: 'credit' }], total: 1, page: 1, limit: 50 })
  }
  return json(route, {})
})

await page.goto(`${BASE}/src/household/e2e/harness.html`)
await page.getByTestId('person-card').first().waitFor()

// 1. The 11.2 lines without scrolling, and nothing wider than the screen.
const scroll = await page.evaluate(() => ({ y: window.scrollY, width: document.documentElement.scrollWidth }))
check(scroll.y === 0, 'the page starts at the top')
check(scroll.width <= W, `no sideways scrolling (page is ${scroll.width}px wide)`)
const cards = page.getByTestId('person-card')
const count = await cards.count()
check(count === 2, `a card for each person (${count})`)
for (let i = 0; i < count; i += 1) {
  for (const id of ['figure-transfer', 'figure-contributed', 'figure-responsibility', 'figure-remaining']) {
    const box = await cards.nth(i).getByTestId(id).locator('summary').boundingBox()
    check(Boolean(box) && box.y >= 0 && box.y + box.height <= H && box.x >= 0 && box.x + box.width <= W,
      `card ${i + 1}: ${id} visible without scrolling (bottom at ${box ? Math.round(box.y + box.height) : '?'}px)`)
  }
}
if (SHOT) await page.screenshot({ path: SHOT })

// 2. Every figure opens to its breakdown.
const figures = page.locator('details')
const figureCount = await figures.count()
for (let i = 0; i < figureCount; i += 1) {
  const fig = figures.nth(i)
  await fig.locator('summary').click()
  const open = await fig.evaluate((el) => el.open)
  const rows = await fig.getByTestId('breakdown').locator('tr').count()
  const visible = await fig.getByTestId('breakdown').isVisible()
  check(open && rows > 0 && visible, `figure ${i + 1} opens to a breakdown of ${rows} lines`)
  await fig.locator('summary').click()
}

// 3. The happy path, with no blocking dialog at any point.
const noDialog = async (when) => {
  const modal = await page.locator('[role="dialog"], [role="alertdialog"]').count()
  check(modal === 0 && dialogs === 0, `no dialog ${when}`)
}
await page.getByRole('button', { name: 'Approve this month' }).click()
await page.getByTestId('record-form').waitFor()
await noDialog('after approving')
const form = page.getByTestId('record-form')
await form.getByLabel('Person').selectOption('b')
await form.getByLabel('Transaction').selectOption('t1')
await form.getByRole('button', { name: 'Record' }).click()
await page.getByTestId('settlement').first().waitFor()
await noDialog('after recording a transfer')
const stillToPay = await cards.nth(1).getByTestId('figure-transfer').locator('summary').innerText()
check(stillToPay.includes('£0.00'), `B's transfer is now £0.00 (${stillToPay.replace(/\s+/g, ' ')})`)
await page.getByRole('button', { name: 'Undo' }).click()
await page.getByText('undone').first().waitFor()
await noDialog('after undo')
await page.getByRole('button', { name: 'Close the month' }).click()
await page.getByText('This month is closed.', { exact: false }).waitFor()
await noDialog('after closing the month')

await browser.close()
console.log(failures.length ? `${failures.length} check(s) failed` : 'all checks passed')
process.exit(failures.length ? 1 : 0)
