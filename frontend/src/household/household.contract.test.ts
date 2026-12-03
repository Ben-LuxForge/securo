/**
 * Household pages and components sit outside the folders Securo's own
 * contract tests glob, so this does the same for them: every module imports
 * cleanly, and every household string the code asks for exists in the
 * English bundle (and none is left unused).
 */
import { describe, expect, it } from 'vitest'
import en from './locales/en.json'

const modules = import.meta.glob(['./**/*.{ts,tsx}', '!./**/*.test.{ts,tsx}'])
const sources = import.meta.glob(['./**/*.{ts,tsx}', '!./**/*.test.{ts,tsx}'], {
  query: '?raw', import: 'default', eager: true,
}) as Record<string, string>

function flatten(obj: Record<string, unknown>, prefix = ''): string[] {
  return Object.entries(obj).flatMap(([k, v]) =>
    v && typeof v === 'object' ? flatten(v as Record<string, unknown>, `${prefix}${k}.`) : [`${prefix}${k}`])
}

describe('household modules', () => {
  it.each(Object.keys(modules))('%s imports', async (path) => {
    await expect(modules[path]()).resolves.toBeDefined()
  })
})

describe('household strings', () => {
  const defined = new Set(flatten(en))
  const used = new Set<string>()
  const families = new Set<string>()
  for (const text of Object.values(sources)) {
    for (const m of text.matchAll(/\bt\(\s*['"`]([a-zA-Z_.]+)['"`]/g)) used.add(m[1])
    for (const m of text.matchAll(/['"`](commitments\.[a-zA-Z_]+)['"`]/g)) used.add(m[1])
    for (const m of text.matchAll(/`commitments\.kind_\$\{/g)) {
      void m
      for (const kind of ['bill', 'allocation', 'debt_payment']) used.add(`commitments.kind_${kind}`)
    }
    // Families looked up by a computed suffix, like t(`month.status_${status}`): every key
    // with that prefix counts as used, and the family must have at least one key.
    for (const m of text.matchAll(/`([a-zA-Z_.]+_)\$\{/g)) families.add(m[1])
    // Keys held in data rather than passed to t() directly, like { key: 'nav.month' }.
    for (const m of text.matchAll(/key: ['"]([a-zA-Z_.]+)['"]/g)) used.add(m[1])
  }
  for (const prefix of families) {
    for (const k of defined) if (k.startsWith(prefix)) used.add(k)
  }

  it('has keys for every family the code looks up', () => {
    expect([...families].filter((p) => ![...defined].some((k) => k.startsWith(p)))).toEqual([])
  })

  it('defines every key the code uses', () => {
    expect([...used].filter((k) => !defined.has(k))).toEqual([])
  })

  it('uses every key it defines', () => {
    expect([...defined].filter((k) => !used.has(k))).toEqual([])
  })
})
