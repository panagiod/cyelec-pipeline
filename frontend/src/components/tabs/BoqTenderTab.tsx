import { useMemo, useState } from 'react'
import type { I18nDict } from '../../i18n'
import { formatBoqUnit } from '../../i18n/labels'
import type { EngineeringFormState, SolvePreviewEnvelope } from '../../types/cyelec'
import { RichTooltip } from '../RichTooltip'

type DesignModel = SolvePreviewEnvelope['result']['design']

const BOQ_VIRTUAL_THRESHOLD = 100
const BOQ_ROW_HEIGHT_PX = 34
const BOQ_VIEWPORT_HEIGHT_PX = 540

const BOQ_SEC_KEYS: Record<string, keyof I18nDict> = {
  '01': 'boqSec01',
  '02': 'boqSec02',
  '03': 'boqSec03',
  '04': 'boqSec04',
  '05': 'boqSec05',
  '06': 'boqSec06',
  '07': 'boqSec07',
  '08': 'boqSec08',
  '09': 'boqSec09',
  '10': 'boqSec10',
  '11': 'boqSec11',
}

function mapBoqItemSection(catRaw: string, descRaw: string): string {
  const cat = catRaw.toLowerCase()
  const desc = descRaw.toLowerCase()
  if (cat.includes('builder') || cat.includes('bwic') || desc.includes('chasing') || desc.includes('preliminar')) {
    return '11'
  }
  if (cat.includes('testing') || cat.includes('commissioning')) return '10'
  if (cat.includes('knx')) return '09'
  if (cat.includes('switchgear') || cat.includes('board')) return '01'
  if (cat.includes('cable') || cat.includes('containment') || cat.includes('conduit')) return '02'
  if (
    cat.includes('lighting') ||
    ['luminaire', 'switch', 'mirror light', 'dimmer', 'pendant', 'emergency', 'exhaust fan'].some(
      (k) => desc.includes(k),
    )
  ) {
    if (desc.includes('water heater') || desc.includes('cooker') || desc.includes('shutter')) {
      return desc.includes('shutter') ? '05' : '04'
    }
    return '03'
  }
  if (
    cat.includes('mechanical') ||
    cat.includes('plant') ||
    [
      'split a/c',
      'shutter',
      'heat pump',
      'vrv',
      'pump',
      'gate',
      'pool',
      'ev charger',
      'pv ac',
    ].some((k) => desc.includes(k))
  ) {
    return '05'
  }
  if (
    cat.includes('elv') ||
    cat.includes('data') ||
    cat.includes('fire') ||
    ['cat6', 'rj45', 'tv', 'wi-fi', 'smoke', 'alarm', 'knx', 'intercom', 'patch'].some((k) =>
      desc.includes(k),
    )
  ) {
    return '06'
  }
  if (
    cat.includes('earthing') ||
    cat.includes('lightning') ||
    cat.includes('site') ||
    ['earth', 'rod', 'spd', 'lps', 'trench', 'manhole', 'meter'].some((k) => desc.includes(k))
  ) {
    return '07'
  }
  if (cat.includes('power') || cat.includes('socket') || cat.includes('accessory')) return '04'
  return '08'
}

export interface BoqTenderTabProps {
  design: DesignModel
  dict: I18nDict
  isEl: boolean
  form: EngineeringFormState
  isDirty: boolean
  isSolving: boolean
  onFormChange: <K extends keyof EngineeringFormState>(key: K, value: EngineeringFormState[K]) => void
  onApplyOverrides: () => void
}

export function BoqTenderTab({
  design,
  dict,
  isEl,
  form,
  isDirty,
  isSolving,
  onFormChange,
  onApplyOverrides,
}: BoqTenderTabProps) {
  const [boqScrollTop, setBoqScrollTop] = useState<number>(0)

  const boqGrouped = useMemo(() => {
    const items = design.boq?.items ?? []
    const map = new Map<string, typeof items>()
    for (const item of items) {
      const sec = mapBoqItemSection(item.category, item.description_en)
      const list = map.get(sec) ?? []
      list.push(item)
      map.set(sec, list)
    }
    if (!map.has('10') && items.length > 0) {
      map.set('10', [
        {
          item_no: 'BOQ-T1',
          category: 'Testing & Commissioning',
          description_en:
            'BS 7671 Part 6 Initial Verification, Test Certificates & EAC Form HMY 58.18-1',
          description_el:
            'Αρχική Επιθεώρηση BS 7671 Μέρος 6, Πιστοποιητικά & Έντυπο Η.Μ.Υ. 58.18-1',
          unit: 'lot',
          quantity: 1,
          unit_rate_eur: 0,
          total_eur: 0,
        },
      ])
    }
    return Array.from(map.entries()).sort(([a], [b]) => a.localeCompare(b))
  }, [design.boq?.items])

  const flatBoqRows = useMemo(() => {
    type BoqFlatRow =
      | { kind: 'sec'; key: string; title: string }
      | {
          kind: 'item'
          key: string
          item: NonNullable<DesignModel['boq']>['items'][number]
        }
    const rows: BoqFlatRow[] = []
    for (const [sec, items] of boqGrouped) {
      const secTitleKey = BOQ_SEC_KEYS[sec]
      const secTitle = secTitleKey
        ? dict[secTitleKey]
        : isEl
          ? `ΕΝΟΤΗΤΑ ${sec}`
          : `SEC ${sec}`
      rows.push({ kind: 'sec', key: `sec-${sec}`, title: secTitle })
      for (const it of items) {
        rows.push({ kind: 'item', key: `${sec}-${it.item_no}`, item: it })
      }
    }
    return rows
  }, [boqGrouped, dict, isEl])

  const useVirtual = flatBoqRows.length > BOQ_VIRTUAL_THRESHOLD
  const overscan = 10
  const startIdx = useVirtual
    ? Math.max(0, Math.floor(boqScrollTop / BOQ_ROW_HEIGHT_PX) - overscan)
    : 0
  const visibleCount = useVirtual
    ? Math.ceil(BOQ_VIEWPORT_HEIGHT_PX / BOQ_ROW_HEIGHT_PX) + overscan * 2
    : flatBoqRows.length
  const endIdx = useVirtual ? Math.min(flatBoqRows.length, startIdx + visibleCount) : flatBoqRows.length
  const slice = useVirtual ? flatBoqRows.slice(startIdx, endIdx) : flatBoqRows
  const topPadPx = useVirtual ? startIdx * BOQ_ROW_HEIGHT_PX : 0
  const bottomPadPx = useVirtual
    ? Math.max(0, flatBoqRows.length - endIdx) * BOQ_ROW_HEIGHT_PX
    : 0

  return (
    <div>
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: '10px',
          flexWrap: 'wrap',
          marginBottom: '10px',
        }}
      >
        <RichTooltip
          title={isEl ? 'Κενές Τιμές Μονάδας (Για Προσφορές)' : 'Blank-Rate Contractor Tender Mode'}
          badge={isEl ? 'ΠΡΟΣΦΟΡΑ' : 'TENDER'}
          description={
            isEl
              ? 'Αφαιρεί τις εκτιμώμενες τιμές EUR ώστε οι ηλεκτρολόγοι εργολάβοι να συμπληρώσουν τις δικές τους προσφορές στο Excel BOQ.'
              : 'Clears estimated unit rates in the BOQ and Excel workbook so bidding electrical contractors can price their own tender.'
          }
        >
          <label className="chk-item">
            <input
              id="tenderBlankChk"
              type="checkbox"
              checked={form.tenderBlankRates}
              onChange={(e) => onFormChange('tenderBlankRates', e.target.checked)}
            />
            {dict.tenderBlankLabel}
          </label>
        </RichTooltip>
        <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
            <label htmlFor="boqPricingModeSel" style={{ fontSize: '11.5px', fontWeight: 600 }}>
              {dict.boqPricingModeLabel}:
            </label>
            <select
              id="boqPricingModeSel"
              className="select"
              style={{ width: 'auto' }}
              value={form.boqPricingMode}
              onChange={(e) =>
                onFormChange('boqPricingMode', e.target.value as 'itemized' | 'cyprus_per_point')
              }
            >
              <option value="itemized">
                {isEl ? 'Αναλυτική (Μέτρα Καλωδίου + Υλικά)' : 'Itemized (Cable m + Accessory)'}
              </option>
              <option value="cyprus_per_point">
                {isEl
                  ? 'Ανά Σημείο Κύπρου (τιμή ανά σημείο + Οικοδομικά)'
                  : 'Cyprus Per-Point (τιμή ανά σημείο + BWIC)'}
              </option>
            </select>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
            <label htmlFor="vatRateSel" style={{ fontSize: '11.5px', fontWeight: 600 }}>
              {dict.vatRateLabel}:
            </label>
            <select
              id="vatRateSel"
              className="select"
              style={{ width: 'auto' }}
              value={String(form.vatRate)}
              onChange={(e) => onFormChange('vatRate', Number.parseFloat(e.target.value))}
            >
              <option value="0.19">
                {isEl ? '19% (Κανονικός ΦΠΑ Κύπρου)' : '19% (Standard Cyprus VAT)'}
              </option>
              <option value="0.05">
                {isEl ? '5% (Μειωμένος — Κύρια Κατοικία)' : '5% (Reduced Primary Residence)'}
              </option>
              <option value="0">{isEl ? '0% (Χωρίς ΦΠΑ)' : '0% (Excl. VAT)'}</option>
            </select>
          </div>
          {isDirty && (
            <button
              id="btnBoqRecalcInline"
              type="button"
              className="btn btn-primary btn-xs"
              disabled={isSolving}
              onClick={onApplyOverrides}
            >
              {isSolving
                ? isEl
                  ? 'Υπολογισμός…'
                  : 'Updating…'
                : isEl
                  ? 'Εφαρμογή & Επανυπολογισμός BOQ'
                  : 'Apply & Recalculate BOQ'}
            </button>
          )}
        </div>
      </div>

      <div
        className="data-table-wrap"
        style={useVirtual ? { maxHeight: `${BOQ_VIEWPORT_HEIGHT_PX}px`, overflowY: 'auto' } : undefined}
        onScroll={useVirtual ? (e) => setBoqScrollTop(e.currentTarget.scrollTop) : undefined}
      >
        <table className="data-table">
          <thead>
            <tr>
              <th>{isEl ? 'Κωδ.' : 'Code'}</th>
              <th>{isEl ? 'Περιγραφή' : 'Description'}</th>
              <th>{isEl ? 'Μον.' : 'Unit'}</th>
              <th>{isEl ? 'Ποσ.' : 'Qty'}</th>
              <th>{isEl ? 'Τιμή (€)' : 'Rate (€)'}</th>
              <th>{isEl ? 'Σύνολο (€)' : 'Total (€)'}</th>
            </tr>
          </thead>
          <tbody id="boqBody">
            {topPadPx > 0 && (
              <tr aria-hidden="true" style={{ height: `${topPadPx}px` }}>
                <td colSpan={6} style={{ padding: 0, border: 'none' }} />
              </tr>
            )}
            {slice.map((row) =>
              row.kind === 'sec' ? (
                <tr key={row.key} className="boq-sec-row">
                  <td colSpan={6}>{row.title}</td>
                </tr>
              ) : (
                <tr key={row.key}>
                  <td className="mono">{row.item.item_no}</td>
                  <td>
                    {(isEl || form.reportLanguage === 'el') && row.item.description_el
                      ? row.item.description_el
                      : row.item.description_en}
                  </td>
                  <td>{formatBoqUnit(row.item.unit, isEl)}</td>
                  <td className="mono">{row.item.quantity}</td>
                  <td className="mono">{row.item.unit_rate_eur.toFixed(2)}</td>
                  <td className="mono">{row.item.total_eur.toFixed(2)}</td>
                </tr>
              ),
            )}
            {bottomPadPx > 0 && (
              <tr aria-hidden="true" style={{ height: `${bottomPadPx}px` }}>
                <td colSpan={6} style={{ padding: 0, border: 'none' }} />
              </tr>
            )}
            <tr className="boq-total-row">
              <td colSpan={5} style={{ textAlign: 'right', fontWeight: 700 }}>
                {isEl ? 'Υποσύνολο (χωρίς ΦΠΑ)' : 'Subtotal (excl. VAT)'}
              </td>
              <td className="mono" style={{ fontWeight: 700 }}>
                €{(design.boq?.subtotal_eur ?? 0).toFixed(2)}
              </td>
            </tr>
            <tr className="boq-total-row">
              <td colSpan={5} style={{ textAlign: 'right', fontWeight: 700 }}>
                {isEl ? 'ΦΠΑ' : 'VAT'} ({Math.round((design.boq?.vat_rate ?? 0.19) * 100)}%)
              </td>
              <td className="mono" style={{ fontWeight: 700 }}>
                €{(design.boq?.vat_eur ?? 0).toFixed(2)}
              </td>
            </tr>
            <tr className="boq-total-row">
              <td colSpan={5} style={{ textAlign: 'right', fontWeight: 700 }}>
                {isEl ? 'Γενικό Σύνολο' : 'Grand Total'}
              </td>
              <td className="mono" style={{ fontWeight: 700 }}>
                €{(design.boq?.grand_total_eur ?? 0).toFixed(2)}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  )
}
