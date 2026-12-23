import { useState } from 'react'

interface EditableLabelInputProps {
  id?: string
  className?: string
  maxLength?: number
  overrideValue: string | undefined | null
  defaultValue: string
  placeholder?: string
  onCommit: (nextValue: string | null) => void
}

/**
 * Pre-filled inline text editor: displays the effective label (so engineers can fix 1 typo
 * without retyping from blank), permits clearing to "" while typing/backspacing, and stores
 * `null` when cleared or matching `defaultValue`.
 */
export function EditableLabelInput({
  id,
  className = 'input',
  maxLength = 64,
  overrideValue,
  defaultValue,
  placeholder,
  onCommit,
}: EditableLabelInputProps) {
  const [focused, setFocused] = useState(false)
  const [draft, setDraft] = useState('')
  const effective = overrideValue && overrideValue.length > 0 ? overrideValue : defaultValue

  return (
    <input
      id={id}
      type="text"
      className={className}
      maxLength={maxLength}
      placeholder={placeholder ?? defaultValue}
      value={focused ? draft : effective}
      onFocus={() => {
        setDraft(effective)
        setFocused(true)
      }}
      onBlur={() => setFocused(false)}
      onChange={(e) => {
        const next = e.target.value
        setDraft(next)
        if (!next.trim() || next === defaultValue) {
          onCommit(null)
        } else {
          onCommit(next)
        }
      }}
    />
  )
}

interface NumericDraftInputProps {
  id?: string
  className?: string
  min?: number
  max?: number
  step?: number
  integer?: boolean
  value: number
  onCommit: (val: number) => void
}

/**
 * Backspace-friendly numeric input: keeps local string draft while focused so engineers can
 * clear digits freely before typing a new number, committing only valid numbers within bounds.
 */
export function NumericDraftInput({
  id,
  className = 'input mono',
  min,
  max,
  step,
  integer = false,
  value,
  onCommit,
}: NumericDraftInputProps) {
  const [focused, setFocused] = useState(false)
  const [draft, setDraft] = useState('')

  return (
    <input
      id={id}
      type="number"
      className={className}
      min={min}
      max={max}
      step={step}
      value={focused ? draft : String(value)}
      onFocus={() => {
        setDraft(String(value))
        setFocused(true)
      }}
      onBlur={() => setFocused(false)}
      onChange={(e) => {
        const raw = e.target.value
        setDraft(raw)
        if (raw.trim() === '') return
        const parsed = integer ? Number.parseInt(raw, 10) : Number.parseFloat(raw)
        if (!Number.isFinite(parsed)) return
        if (min !== undefined && parsed < min) return
        if (max !== undefined && parsed > max) return
        onCommit(parsed)
      }}
    />
  )
}
