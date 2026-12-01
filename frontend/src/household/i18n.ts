/**
 * The household strings live in their own namespace, outside Securo's
 * locale files (so Securo's locale parity test is untouched). English is the
 * only language for now; other languages fall back to it (G7).
 */
import i18n from '@/lib/i18n'
import en from './locales/en.json'

export const HOUSEHOLD_NS = 'household'

if (!i18n.hasResourceBundle('en', HOUSEHOLD_NS)) {
  i18n.addResourceBundle('en', HOUSEHOLD_NS, en, true, true)
}

export default i18n
