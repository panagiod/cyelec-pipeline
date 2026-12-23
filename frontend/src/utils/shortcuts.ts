/**
 * Resolve a physical Latin key shortcut regardless of active OS keyboard layout (e.g., Greek EL),
 * falling back to `e.key.toLowerCase()` when `e.code` is empty (synthetic tests / mobile).
 */
export function resolveShortcutKey(e: Pick<KeyboardEvent, 'code' | 'key'>): string {
  const code = e.code
  if (code) {
    if (code.startsWith('Key') && code.length === 4) {
      return code.slice(3, 4).toLowerCase()
    }
    if (code === 'BracketLeft') return '['
    if (code === 'BracketRight') return ']'
  }
  return e.key.toLowerCase()
}
