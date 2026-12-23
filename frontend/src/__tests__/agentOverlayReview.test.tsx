import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { AgentOverlayReviewModal } from '../components/AgentOverlayReviewModal'
import type { AgentIngestResult } from '../types/cyelec'

const SAMPLE_RESULT: AgentIngestResult = {
  building: {
    project_name: 'Limassol Villa',
    total_floor_area_m2: 186.4,
    rooms: [
      { id: 'R1', raw_label: 'LIVING ROOM', normalized_type: 'living_room', floor: 'GF', area_m2: 42 },
      { id: 'R2', raw_label: 'BATHROOM', normalized_type: 'bathroom', floor: 'GF', area_m2: 8.5 },
    ],
  },
  semantic_spec: {
    project_name: 'Limassol Villa',
    building_type: 'independent_house',
    floors: [
      {
        floor: 'GF',
        page_index: 0,
        crop_norm: [0, 0, 1000, 1000],
        rooms: [
          {
            id: 'R1',
            raw_label: 'LIVING ROOM',
            room_type: 'living_room',
            poly: [
              [100, 100],
              [500, 100],
              [500, 500],
              [100, 500],
            ],
            confidence: 'high',
          },
          {
            id: 'R2',
            raw_label: 'BATHROOM',
            room_type: 'bathroom',
            poly: [
              [500, 100],
              [800, 100],
              [800, 500],
              [500, 500],
            ],
            confidence: 'medium',
          },
        ],
      },
      {
        floor: '1F',
        page_index: 1,
        crop_norm: [0, 0, 1000, 1000],
        rooms: [
          {
            id: 'R3',
            raw_label: 'MASTER BEDROOM',
            room_type: 'master_bedroom',
            poly: [
              [100, 100],
              [600, 100],
              [600, 600],
              [100, 600],
            ],
            confidence: 'high',
          },
        ],
      },
    ],
  },
  flags: [],
  overlays: [
    {
      floor: 'GF',
      page_index: 0,
      original_data_url: 'data:image/jpeg;base64,ORIG_GF',
      overlay_data_url: 'data:image/jpeg;base64,OVER_GF',
      clean_cad_data_url: 'data:image/jpeg;base64,CAD_GF',
      room_count: 2,
      area_m2: 96.4,
      wall_alignment_pct: 91.2,
      scale_residual_pct: 1.8,
      low_confidence_rooms: ['BATHROOM'],
      critic_defects: [],
    },
    {
      floor: '1F',
      page_index: 1,
      original_data_url: 'data:image/jpeg;base64,ORIG_1F',
      overlay_data_url: 'data:image/jpeg;base64,OVER_1F',
      clean_cad_data_url: 'data:image/jpeg;base64,CAD_1F',
      room_count: 1,
      area_m2: 90.0,
      wall_alignment_pct: 88.5,
      scale_residual_pct: 2.1,
      low_confidence_rooms: [],
      critic_defects: [],
    },
  ],
  recreated_dxf_text: '0\nSECTION\n2\nEOF\n',
  recreated_dxf_filename: 'Limassol_Villa_arch_clean.dxf',
  needs_review: true,
  provenance: {
    provider: 'vertex_ai:europe-west1',
    models_used: ['gemini-2.5-flash'],
    escalated: false,
    critic_rounds_run: 1,
    mean_wall_alignment_pct: 89.8,
    total_input_tokens: 9200,
    total_output_tokens: 1400,
    est_cost_usd: 0.0063,
    elapsed_ms: 4800,
    usage: [],
    rejected_views: ['North Elevation'],
  },
}

describe('AgentOverlayReviewModal', () => {
  it('switches 3-way view modes, switches floors, emits deterministic room patch, downloads DXF, and approves', async () => {
    const onSelectFloor = vi.fn()
    const onSelectViewMode = vi.fn()
    const onApplyPatch = vi.fn().mockResolvedValue(undefined)
    const onDownloadCleanDxf = vi.fn()
    const onApproveAndSolve = vi.fn()
    const onClose = vi.fn()

    render(
      <AgentOverlayReviewModal
        open
        uiLang="en"
        result={SAMPLE_RESULT}
        activeFloor="GF"
        viewMode="overlay"
        onSelectFloor={onSelectFloor}
        onSelectViewMode={onSelectViewMode}
        onApplyPatch={onApplyPatch}
        onDownloadCleanDxf={onDownloadCleanDxf}
        onApproveAndSolve={onApproveAndSolve}
        onClose={onClose}
      />,
    )

    // Overlay diff image is displayed by default + wall alignment metric visible
    const img = screen.getByRole('img') as HTMLImageElement
    expect(img.src).toContain('OVER_GF')
    expect(screen.getByText(/91\.2%/)).toBeTruthy()
    expect(screen.getByText(/Check low-confidence rooms/)).toBeTruthy()

    // 3-way view mode toggle
    fireEvent.click(screen.getByRole('tab', { name: /Original Blueprint/i }))
    expect(onSelectViewMode).toHaveBeenCalledWith('original')
    fireEvent.click(screen.getByRole('tab', { name: /Clean Recreated CAD/i }))
    expect(onSelectViewMode).toHaveBeenCalledWith('clean_cad')

    // Floor switcher
    fireEvent.click(screen.getByRole('button', { name: /1F \(1\)/i }))
    expect(onSelectFloor).toHaveBeenCalledWith('1F')

    // Deterministic room-type reclassification emits CriticPatchOp
    const selects = screen.getAllByRole('combobox')
    const secondSelect = selects[1]
    expect(secondSelect).toBeDefined()
    if (secondSelect) fireEvent.change(secondSelect, { target: { value: 'ensuite' } })
    await waitFor(() => {
      expect(onApplyPatch).toHaveBeenCalledWith([
        {
          op: 'reclassify_room',
          floor: 'GF',
          room_id: 'R2',
          room_type: 'ensuite',
        },
      ])
    })

    // Download Clean DXF & Approve & Generate Electrical Plans buttons
    fireEvent.click(screen.getByRole('button', { name: /Download Clean Arch DXF/i }))
    expect(onDownloadCleanDxf).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: /Approve & Generate Electrical Plans/i }))
    expect(onApproveAndSolve).toHaveBeenCalledTimes(1)
  })

  it('renders cleanly in Cyprus Greek (EL) locale', () => {
    render(
      <AgentOverlayReviewModal
        open
        uiLang="el"
        result={SAMPLE_RESULT}
        activeFloor="GF"
        viewMode="clean_cad"
        onSelectFloor={vi.fn()}
        onSelectViewMode={vi.fn()}
        onApplyPatch={vi.fn().mockResolvedValue(undefined)}
        onDownloadCleanDxf={vi.fn()}
        onApproveAndSolve={vi.fn()}
        onClose={vi.fn()}
      />,
    )
    const img = screen.getByRole('img') as HTMLImageElement
    expect(img.src).toContain('CAD_GF')
    expect(screen.getByText(/Έγκριση & Δημιουργία Ηλεκτρολογικών Σχεδίων/)).toBeTruthy()
  })
})
