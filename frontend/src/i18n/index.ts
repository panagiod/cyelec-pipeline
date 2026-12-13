import type { UiLang } from '../types/cyelec'
import en from './en.json'

export type I18nDict = typeof en
export type I18nKey = keyof I18nDict

const LOADED_DICTS: Partial<Record<UiLang, I18nDict>> = { en }

export function getDict(lang: UiLang): I18nDict {
  return LOADED_DICTS[lang] ?? en
}

export function isDictLoaded(lang: UiLang): boolean {
  return Boolean(LOADED_DICTS[lang])
}

/** Dynamically load inactive locale JSON so English sessions skip downloading Greek strings (P2-F6). */
export async function loadDict(lang: UiLang): Promise<I18nDict> {
  const existing = LOADED_DICTS[lang]
  if (existing) return existing
  if (lang === 'el') {
    const mod = await import('./el.json')
    LOADED_DICTS.el = mod.default
    return mod.default
  }
  return en
}
