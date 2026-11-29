import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  DIRECT_UPLOAD_THRESHOLD_BYTES,
  pdfAutoDetectApi,
  pdfPageImageApi,
  pdfPreflightApi,
  releaseStagedUploadApi,
} from '../api/client'
import type { AuthSession } from '../types/cyelec'

const SESSION: AuthSession = {
  tenantId: 'cyprus-eng-firm',
  apiKey: '',
  token: 'jwt-test-token',
  user: null,
}

function makeLargeMockFile(name: string, sizeBytes: number, type = 'application/pdf'): File {
  const f = new File(['%PDF-1.4\n'], name, { type })
  Object.defineProperty(f, 'size', { value: sizeBytes })
  return f
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('Large-file staged upload (>20 MiB Cloud Run 32 MiB bypass)', () => {
  it('stages a 38 MiB PDF once via V4 GCS signed PUT and reuses upload_id across preflight, OCR & page-image', async () => {
    const calls: Array<{ url: string; method: string; hasFile: boolean; uploadId: string | null }> =
      []
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input.toString()
      const method = init?.method ?? 'GET'
      const fd = init?.body instanceof FormData ? init.body : null
      calls.push({
        url,
        method,
        hasFile: fd ? fd.has('file') : false,
        uploadId: fd ? (fd.get('upload_id') as string | null) : null,
      })

      if (url === '/v1/uploads/init') {
        return new Response(
          JSON.stringify({
            upload_id: 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
            tenant_id: 'cyprus-eng-firm',
            filename: 'abraj130.pdf',
            mode: 'gcs_signed_put',
            upload_url: 'https://storage.googleapis.com/cyelec-bucket/uploads/abc/payload.pdf?X-Goog-Signature=sig',
            method: 'PUT',
            headers: { 'Content-Type': 'application/pdf' },
            chunk_size_bytes: null,
            max_bytes: 100 * 1024 * 1024,
            expires_in_seconds: 900,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url.startsWith('https://storage.googleapis.com/')) {
        return new Response('', { status: 200 })
      }
      if (url === '/v1/pdf/preflight') {
        return new Response(
          JSON.stringify({
            filename: 'abraj130.pdf',
            page_count: 37,
            inspected_pages: 20,
            classification: 'scanned_raster',
            vector_floor_pages: [],
            scanned_floor_pages: [21],
            ocr_available: true,
            pages: [],
            recommended_action: 'Open Blueprint Review',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url === '/v1/pdf/auto-detect') {
        return new Response(
          JSON.stringify({
            ocr_available: true,
            detected_floors: [],
            overall_coverage_pct: 95.0,
            cross_check_status: 'pass',
            detected_features: [],
            cross_check_notes: [],
            summary: 'ok',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url === '/v1/pdf/page-image') {
        return new Response(
          JSON.stringify({
            page_no: 21,
            width_px: 1200,
            height_px: 800,
            image_data_url: 'data:image/jpeg;base64,AAAA',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url.startsWith('/v1/uploads/')) {
        return new Response(JSON.stringify({ upload_id: 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', deleted: true }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      return new Response('Not found', { status: 404 })
    })
    vi.stubGlobal('fetch', fetchMock)

    const bigPdf = makeLargeMockFile('abraj130.pdf', 38 * 1024 * 1024)
    await pdfPreflightApi(bigPdf, SESSION)
    await pdfAutoDetectApi(bigPdf, SESSION, [21])
    await pdfPageImageApi(bigPdf, 21, SESSION)

    // Init + GCS PUT happened ONCE despite 3 downstream PDF API calls
    expect(calls.filter((c) => c.url === '/v1/uploads/init')).toHaveLength(1)
    expect(calls.filter((c) => c.url.startsWith('https://storage.googleapis.com/'))).toHaveLength(1)

    for (const ep of ['/v1/pdf/preflight', '/v1/pdf/auto-detect', '/v1/pdf/page-image']) {
      const hit = calls.find((c) => c.url === ep)
      expect(hit).toBeDefined()
      expect(hit?.hasFile).toBe(false)
      expect(hit?.uploadId).toBe('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa')
    }

    releaseStagedUploadApi(bigPdf, SESSION)
    await Promise.resolve()
    await Promise.resolve()
    expect(calls.some((c) => c.method === 'DELETE' && c.url.includes('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'))).toBe(
      true,
    )
  })

  it('keeps small PDFs (<=20 MiB) on zero-overhead direct multipart upload', async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      const fd = init?.body as FormData
      expect(fd.has('file')).toBe(true)
      expect(fd.has('upload_id')).toBe(false)
      return new Response(
        JSON.stringify({
          filename: 'small.pdf',
          page_count: 1,
          inspected_pages: 1,
          classification: 'vector_single',
          vector_floor_pages: [1],
          scanned_floor_pages: [],
          ocr_available: true,
          pages: [],
          recommended_action: 'ok',
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      )
    })
    vi.stubGlobal('fetch', fetchMock)

    const smallPdf = makeLargeMockFile('small.pdf', DIRECT_UPLOAD_THRESHOLD_BYTES - 1024)
    await pdfPreflightApi(smallPdf, SESSION)
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})
