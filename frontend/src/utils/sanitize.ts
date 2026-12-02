import DOMPurify from 'dompurify'

/**
 * Defense-in-depth DOMPurify SVG sanitizer for server-generated engineering sheets.
 * Preserves vector geometry, inline `<style>` sheets, and `data-*` CAD metadata
 * attributes while stripping executable scripts, event handlers, and foreignObject/embed payloads.
 */
export function sanitizeSvgMarkup(svg: string): string {
  if (!svg) return ''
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
