import { useState } from 'react'
import { ALL_ROOM_TYPES, type AgentCriticPatchOp, type AgentIngestResult, type RoomType, type UiLang } from '../types/cyelec'
import type { AgentReviewViewMode } from '../state/inputPipeline'

interface AgentOverlayReviewModalProps {
  open: boolean
  uiLang: UiLang
  result: AgentIngestResult
  activeFloor: string
  viewMode: AgentReviewViewMode
  isPatching?: boolean
  isSolving?: boolean
  onSelectFloor: (floor: string) => void
  onSelectViewMode: (mode: AgentReviewViewMode) => void
  onApplyPatch: (patches: AgentCriticPatchOp[]) => Promise<void>
  onDownloadCleanDxf: () => void
  onApproveAndSolve: () => void
  onClose: () => void
}

export function AgentOverlayReviewModal({
  open,
  uiLang,
  result,
  activeFloor,
  viewMode,
  isPatching = false,
  isSolving = false,
  onSelectFloor,
  onSelectViewMode,
  onApplyPatch,
  onDownloadCleanDxf,
  onApproveAndSolve,
  onClose,
}: AgentOverlayReviewModalProps) {
  const isEl = uiLang === 'el'
  const [patchError, setPatchError] = useState<string | null>(null)

  if (!open) return null

  const activeOverlay =
    result.overlays.find((ov) => ov.floor === activeFloor) ?? result.overlays[0] ?? null
  const activeSpecFloor =
    result.semantic_spec.floors.find((fl) => fl.floor === (activeOverlay?.floor ?? activeFloor)) ??
    result.semantic_spec.floors[0] ??
    null

  const activeImgSrc =
    viewMode === 'original'
      ? activeOverlay?.original_data_url
      : viewMode === 'clean_cad'
        ? activeOverlay?.clean_cad_data_url || activeOverlay?.overlay_data_url
        : activeOverlay?.overlay_data_url

  const alignPct = activeOverlay?.wall_alignment_pct ?? result.provenance.mean_wall_alignment_pct
  const alignTone = alignPct >= 85 ? '#15803d' : alignPct >= 70 ? '#b45309' : '#b91c1c'

  const handleRoomTypeChange = async (roomId: string, nextType: RoomType) => {
    if (!activeSpecFloor) return
    setPatchError(null)
    try {
      await onApplyPatch([
        {
          op: 'reclassify_room',
          floor: activeSpecFloor.floor,
          room_id: roomId,
          room_type: nextType,
        },
      ])
    } catch (err) {
      setPatchError(err instanceof Error ? err.message : String(err))
    }
  }

  return (
    <div
      className="modal-backdrop"
      id="agentOverlayReviewModal"
      role="dialog"
      aria-modal="true"
      aria-label={isEl ? 'Έλεγχος Ανακατασκευής Κάτοψης AI' : 'AI Plan Reconstruction Visual Diff'}
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 1200,
        background: 'rgba(15, 23, 42, 0.72)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '16px',
      }}
    >
      <div
        className="surface-card"
        style={{
          width: 'min(1220px, 96vw)',
          maxHeight: '92vh',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
          background: '#ffffff',
          borderRadius: '10px',
          boxShadow: '0 24px 60px rgba(15,23,42,0.35)',
        }}
      >
        {/* Top Modal Header */}
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '12px',
            padding: '12px 16px',
            background: '#0f172a',
            color: '#f8fafc',
          }}
        >
          <div>
            <strong style={{ fontSize: '14.5px' }}>
              {isEl
                ? 'Έλεγχος Επικάλυψης Αρχιτεκτονικής Ανακατασκευής (AI + CAD Snap)'
                : 'Hybrid AI Plan-to-CAD Visual Verification Diff'}
            </strong>
            <div style={{ fontSize: '11.5px', opacity: 0.82, marginTop: '2px' }}>
              {result.building.project_name || 'Reconstructed Project'} ·{' '}
              {result.overlays.length} {isEl ? 'όροφ.' : 'floor(s)'} ·{' '}
              {result.building.rooms?.length ?? 0} {isEl ? 'χώροι' : 'rooms'} ·{' '}
              {(result.building.total_floor_area_m2 ?? 0).toFixed(1)} m² ·{' '}
              {result.provenance.models_used.join(' → ') || result.provenance.provider}
              {result.provenance.est_cost_usd > 0
                ? ` · $${result.provenance.est_cost_usd.toFixed(4)}`
                : ''}
            </div>
          </div>
          <button
            type="button"
            className="btn btn-secondary btn-xs"
            onClick={onClose}
            aria-label={isEl ? 'Κλείσιμο' : 'Close'}
          >
            ✕
          </button>
        </div>

        {/* 3-Way View Mode Toggle + Floor Switcher Bar */}
        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '10px',
            padding: '10px 16px',
            borderBottom: '1px solid #e2e8f0',
            background: '#f8fafc',
          }}
        >
          <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }} role="tablist">
            {(
              [
                ['original', isEl ? '1. Αρχική Κάτοψη' : '1. Original Blueprint'],
                ['overlay', isEl ? '2. Επικάλυψη 50% Diff' : '2. 50% Overlay Diff'],
                ['clean_cad', isEl ? '3. Καθαρό CAD' : '3. Clean Recreated CAD'],
              ] as const
            ).map(([modeKey, label]) => (
              <button
                key={modeKey}
                type="button"
                role="tab"
                aria-selected={viewMode === modeKey}
                className={`btn btn-xs ${viewMode === modeKey ? 'btn-primary' : 'btn-secondary'}`}
                onClick={() => onSelectViewMode(modeKey)}
              >
                {label}
              </button>
            ))}
          </div>

          <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
            {result.overlays.length > 1 && (
              <div style={{ display: 'flex', gap: '4px' }}>
                {result.overlays.map((ov) => (
                  <button
                    key={ov.floor}
                    type="button"
                    className={`btn btn-xs ${ov.floor === activeOverlay?.floor ? 'btn-accent' : 'btn-secondary'}`}
                    onClick={() => onSelectFloor(ov.floor)}
                  >
                    {ov.floor} ({ov.room_count})
                  </button>
                ))}
              </div>
            )}
            <span
              style={{
                fontSize: '11.5px',
                fontWeight: 700,
                color: alignTone,
                padding: '3px 8px',
                borderRadius: '999px',
                background: '#ffffff',
                border: `1px solid ${alignTone}`,
              }}
            >
              {isEl ? 'Ευθυγράμμιση Τοίχων:' : 'Wall Alignment:'} {alignPct.toFixed(1)}%
            </span>
            {activeOverlay && (
              <span
                style={{
                  fontSize: '11.5px',
                  color: '#334155',
                  padding: '3px 8px',
                  borderRadius: '999px',
                  background: '#ffffff',
                  border: '1px solid #cbd5e1',
                }}
              >
                {activeOverlay.area_m2.toFixed(1)} m² · {isEl ? 'Σφάλμα κλίμ.:' : 'Scale err:'}{' '}
                {activeOverlay.scale_residual_pct.toFixed(1)}%
              </span>
            )}
          </div>
        </div>

        {/* Main Split Content: Visual Preview Canvas + Room & Flag Sidebar */}
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'minmax(0, 1fr) 300px',
            flex: 1,
            minHeight: 0,
            overflow: 'hidden',
          }}
        >
          <div
            style={{
              background: '#e2e8f0',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              padding: '12px',
              overflow: 'auto',
            }}
          >
            {activeImgSrc ? (
              <img
                src={activeImgSrc}
                alt={`Floor ${activeOverlay?.floor ?? ''} ${viewMode}`}
                style={{
                  maxWidth: '100%',
                  maxHeight: '64vh',
                  objectFit: 'contain',
                  borderRadius: '6px',
                  boxShadow: '0 6px 20px rgba(15,23,42,0.18)',
                  background: '#ffffff',
                }}
              />
            ) : (
              <span style={{ color: '#475569', fontSize: '13px' }}>
                {isEl ? 'Δεν υπάρχει διαθέσιμη προεπισκόπηση.' : 'No preview image available.'}
              </span>
            )}
          </div>

          <aside
            style={{
              borderLeft: '1px solid #e2e8f0',
              padding: '12px',
              overflowY: 'auto',
              display: 'flex',
              flexDirection: 'column',
              gap: '10px',
              background: '#ffffff',
            }}
          >
            {activeOverlay && activeOverlay.low_confidence_rooms.length > 0 && (
              <div className="alert-card alert-warn" style={{ fontSize: '11.5px', padding: '8px' }}>
                <strong>
                  {isEl ? 'Χώροι προς επαλήθευση:' : 'Check low-confidence rooms:'}
                </strong>
                <span>{activeOverlay.low_confidence_rooms.join(', ')}</span>
              </div>
            )}

            {activeOverlay && activeOverlay.critic_defects.length > 0 && (
              <div className="alert-card alert-warn" style={{ fontSize: '11.5px', padding: '8px' }}>
                <strong>{isEl ? 'Παρατηρήσεις Ελέγχου:' : 'Visual Critic Notes:'}</strong>
                <span>{activeOverlay.critic_defects.join(' · ')}</span>
              </div>
            )}

            {patchError && (
              <div className="alert-card alert-err" style={{ fontSize: '11.5px', padding: '8px' }}>
                <span>{patchError}</span>
              </div>
            )}

            <div>
              <strong style={{ fontSize: '12px', color: '#0f172a', display: 'block', marginBottom: '6px' }}>
                {isEl
                  ? `Χώροι Ορόφου ${activeSpecFloor?.floor ?? ''} (${activeSpecFloor?.rooms.length ?? 0})`
                  : `Floor ${activeSpecFloor?.floor ?? ''} Rooms (${activeSpecFloor?.rooms.length ?? 0})`}
              </strong>
              <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                {(activeSpecFloor?.rooms ?? []).map((rm) => (
                  <div
                    key={rm.id}
                    style={{
                      border: `1px solid ${rm.confidence === 'high' ? '#e2e8f0' : '#f59e0b'}`,
                      background: rm.confidence === 'high' ? '#f8fafc' : '#fffbeb',
                      borderRadius: '6px',
                      padding: '6px 8px',
                      fontSize: '11.5px',
                    }}
                  >
                    <div
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                        marginBottom: '4px',
                      }}
                    >
                      <strong style={{ color: '#0f172a' }}>{rm.raw_label}</strong>
                      {rm.confidence !== 'high' && (
                        <span
                          style={{
                            fontSize: '10px',
                            fontWeight: 700,
                            color: '#b45309',
                            textTransform: 'uppercase',
                          }}
                        >
                          {rm.confidence}
                        </span>
                      )}
                    </div>
                    <select
                      className="select"
                      style={{ width: '100%', fontSize: '11px', padding: '2px 4px' }}
                      value={rm.room_type}
                      disabled={isPatching}
                      onChange={(e) => void handleRoomTypeChange(rm.id, e.target.value as RoomType)}
                    >
                      {ALL_ROOM_TYPES.map((rt) => (
                        <option key={rt} value={rt}>
                          {rt.replace(/_/g, ' ')}
                        </option>
                      ))}
                    </select>
                  </div>
                ))}
              </div>
            </div>
          </aside>
        </div>

        {/* Footer Action Bar */}
        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '10px',
            padding: '12px 16px',
            borderTop: '1px solid #e2e8f0',
            background: '#f8fafc',
          }}
        >
          <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
            <button
              id="btnDownloadReconstructedDxf"
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={onDownloadCleanDxf}
              disabled={!result.recreated_dxf_text}
            >
              ⬇ {isEl ? 'Λήψη Καθαρού Αρχιτεκτονικού DXF' : 'Download Clean Arch DXF'}
            </button>
            <button type="button" className="btn btn-secondary btn-sm" onClick={onClose}>
              {isEl ? 'Κλείσιμο' : 'Close'}
            </button>
          </div>
          <button
            id="btnApproveAgentPlan"
            type="button"
            className="btn btn-primary btn-sm"
            disabled={isSolving || isPatching}
            onClick={onApproveAndSolve}
          >
            ⚡{' '}
            {isSolving
              ? isEl
                ? 'Εκτέλεση Ηλεκτρολογικού Υπολογισμού…'
                : 'Solving BS 7671 Electrical Design…'
              : isEl
                ? 'Έγκριση & Δημιουργία Ηλεκτρολογικών Σχεδίων →'
                : 'Approve & Generate Electrical Plans →'}
          </button>
        </div>
      </div>
    </div>
  )
}
