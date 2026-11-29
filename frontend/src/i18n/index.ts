import type { UiLang } from '../types/cyelec'
import el from './el.json'
import en from './en.json'

export type I18nDict = typeof en
export type I18nKey = keyof I18nDict

const DICTS: Record<UiLang, I18nDict> = { en, el }

export function getDict(lang: UiLang): I18nDict {
  return DICTS[lang] ?? en
}
