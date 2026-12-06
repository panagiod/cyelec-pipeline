import DOMPurify from 'dompurify'

const SVG_CACHE_MAX_ENTRIES = 32
const SVG_CACHE_MAX_BYTES = 8 * 1024 * 1024

interface SvgCacheEntry {
  value: string
  bytes: number
}

const svgSanitizeCache = new Map<string, SvgCacheEntry>()
let svgSanitizeCacheBytes = 0

/** Clear cached sanitized SVG strings (used for deterministic test isolation). */
export function clearSanitizeSvgCache(): void {
  svgSanitizeCache.clear()
  svgSanitizeCacheBytes = 0
}

function runSvgPurify(svg: string): string {
  return DOMPurify.sanitize(svg, {
    USE_PROFILES: { svg: true, svgFilters: true },
    ADD_TAGS: ['style'],
    ALLOW_DATA_ATTR: true,
    FORBID_TAGS: ['script', 'foreignObject', 'iframe', 'object', 'embed'],
    FORBID_ATTR: [
      'onerror',
      'onload',
      'onclick',
      'onmouseover',
      'onmouseenter',
      'onfocus',
      'onanimationstart',
    ],
  })
}

/**
 * Defense-in-depth DOMPurify SVG sanitizer for server-generated engineering sheets.
 * Preserves vector geometry, inline `<style>` sheets, and `data-*` CAD metadata
 * attributes while stripping executable scripts, event handlers, and foreignObject/embed payloads.
 * Uses a bounded exact-string-keyed LRU cache (max 32 entries, 8 MiB UTF-16 bytes).
 */
export function sanitizeSvgMarkup(svg: string): string {
  if (!svg) return ''
  const rawBytes = svg.length * 2
  if (rawBytes > SVG_CACHE_MAX_BYTES) {
    return runSvgPurify(svg)
  }
  const hit = svgSanitizeCache.get(svg)
  if (hit !== undefined) {
    svgSanitizeCache.delete(svg)
    svgSanitizeCache.set(svg, hit)
    return hit.value
  }
  const clean = runSvgPurify(svg)
  const entryBytes = rawBytes + clean.length * 2
  if (entryBytes > SVG_CACHE_MAX_BYTES) {
    return clean
  }
  const existing = svgSanitizeCache.get(svg)
  if (existing !== undefined) {
    svgSanitizeCache.delete(svg)
    svgSanitizeCacheBytes -= existing.bytes
  }
  while (
    svgSanitizeCache.size >= SVG_CACHE_MAX_ENTRIES ||
    svgSanitizeCacheBytes + entryBytes > SVG_CACHE_MAX_BYTES
  ) {
    const oldest = svgSanitizeCache.entries().next()
    if (oldest.done) break
    const [oldKey, oldEntry] = oldest.value
    svgSanitizeCache.delete(oldKey)
    svgSanitizeCacheBytes -= oldEntry.bytes
  }
  svgSanitizeCache.set(svg, { value: clean, bytes: entryBytes })
  svgSanitizeCacheBytes += entryBytes
  return clean
}

/**
 * Defense-in-depth DOMPurify HTML sanitizer for server-rendered guide HTML snippets.
 */
export function sanitizeHtmlMarkup(htmlMarkup: string): string {
  if (!htmlMarkup) return ''
  return DOMPurify.sanitize(htmlMarkup, {
    USE_PROFILES: { html: true },
    FORBID_TAGS: ['script', 'iframe', 'object', 'embed', 'form'],
    FORBID_ATTR: ['onerror', 'onload', 'onclick', 'onmouseover', 'onfocus'],
  })
}

/**
 * Escape arbitrary strings for safe interpolation inside double-quoted CSS attribute
 * selectors (`[data-id="..."]`) embedded in `<style>` blocks.
 * Strips control/newline chars and escapes backslashes, quotes, slashes, and angle brackets
 * so values cannot break out of the CSS string or close a `<style>` tag.
 */
export function escapeCssAttrValue(val: string): string {
  let cleaned = ''
  for (let i = 0; i < val.length; i += 1) {
    const code = val.charCodeAt(i)
    if (code >= 0x20 && code !== 0x7f) {
      cleaned += val[i]
    }
  }
  return cleaned.replace(/[\\"'<>/]/g, '\\$&')
}

export function safeStorageGet(key: string): string | null {
  try {
    return window.localStorage.getItem(key)
  } catch {
    return null
  }
}

export function safeStorageSet(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value)
  } catch {
    // Ignore storage quota or private-browsing SecurityError
  }
}

export function safeStorageRemove(key: string): void {
  try {
    window.localStorage.removeItem(key)
  } catch {
    // Ignore storage quota or private-browsing SecurityError
  }
}
