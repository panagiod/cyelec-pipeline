import type { I18nDict } from '../i18n'
import type { EngineeringFormState } from '../types/cyelec'

interface EngineeringSidebarProps {
  dict: I18nDict
  form: EngineeringFormState
  onChange: <K extends keyof EngineeringFormState>(key: K, value: EngineeringFormState[K]) => void
}

export function EngineeringSidebar({ dict, form, onChange }: EngineeringSidebarProps) {
  return (
    <>
      <section aria-label={dict.secOverrides}>
        <div className="sec-hdr">{dict.secOverrides}</div>

        <label className="field-label" htmlFor="eacProfileSel">
          {dict.eacProfileLabel}
        </label>
        <select
          id="eacProfileSel"
          className="select"
          value={form.eacProfile}
          onChange={(e) =>
            onChange('eacProfile', e.target.value as EngineeringFormState['eacProfile'])
          }
        >
          <option value="cyprus_eac_17th_a3">{dict.profile17}</option>
          <option value="cyprus_eac_18th_a2">{dict.profile18}</option>
        </select>

        <label className="field-label" htmlFor="earthingSel">
          {dict.earthingLabel}
        </label>
        <select
          id="earthingSel"
          className="select"
          value={form.earthingSystem}
          onChange={(e) =>
            onChange('earthingSystem', e.target.value as EngineeringFormState['earthingSystem'])
          }
        >
          <option value="TT">{dict.earthingTT}</option>
          <option value="TN-S">{dict.earthingTNS}</option>
          <option value="TN-C-S">{dict.earthingTNCS}</option>
        </select>

        <div className="row2">
          <div>
            <label className="field-label" htmlFor="reportLangSel">
              {dict.reportLangLabel}
            </label>
            <select
              id="reportLangSel"
              className="select"
              value={form.reportLanguage}
              onChange={(e) =>
                onChange('reportLanguage', e.target.value as EngineeringFormState['reportLanguage'])
              }
            >
              <option value="en">English (EN)</option>
              <option value="el">Ελληνικά (EL)</option>
              <option value="bilingual">Bilingual (EN+EL)</option>
            </select>
          </div>
          <div>
            <label className="field-label" htmlFor="pvKvaInput">
              {dict.pvLabel}
            </label>
            <input
              id="pvKvaInput"
              className="input"
              type="number"
              step="0.5"
              min="0"
              value={form.pvKva}
              onChange={(e) => onChange('pvKva', e.target.value)}
            />
          </div>
        </div>

        <label className="field-label" htmlFor="supplyHeadroomSel">
          {dict.headroomLabel}
        </label>
        <select
          id="supplyHeadroomSel"
          className="select"
          value={form.supplyHeadroomPct}
          onChange={(e) => onChange('supplyHeadroomPct', e.target.value)}
        >
          <option value="0">Standard (0% reserve)</option>
          <option value="15">Recommended (+15% expansion)</option>
          <option value="25">Luxury / Future EV+PV (+25%)</option>
        </select>

        <details id="advOverridesBox" className="collapsible-box" style={{ marginTop: '8px' }}>
          <summary>{dict.advOverridesHdr}</summary>
          <div className="row2" style={{ marginTop: '6px' }}>
            <div>
              <label className="field-label" htmlFor="zeInput">
                {dict.zeLabel}
              </label>
              <input
                id="zeInput"
                className="input"
                placeholder="TT=80, TN-S=0.8"
                value={form.zeOhm}
                onChange={(e) => onChange('zeOhm', e.target.value)}
              />
            </div>
            <div>
              <label className="field-label" htmlFor="ambInput">
                {dict.ambLabel}
              </label>
              <input
                id="ambInput"
                className="input"
                placeholder="40°C / 45°C"
                value={form.ambientC}
                onChange={(e) => onChange('ambientC', e.target.value)}
              />
            </div>
          </div>

          <label className="chk-item" style={{ marginTop: '6px' }}>
            <input
              id="corridorCgChk"
              type="checkbox"
              checked={form.applyCorridorCg}
              onChange={(e) => onChange('applyCorridorCg', e.target.checked)}
            />
            {dict.corridorCgLabel}
          </label>

          <label className="chk-item" style={{ marginTop: '4px' }}>
            <input
              id="ttMainRcdChk"
              type="checkbox"
              checked={form.includeTtMainRcdS}
              onChange={(e) => onChange('includeTtMainRcdS', e.target.checked)}
            />
            {dict.ttMainRcdLabel}
          </label>
        </details>
      </section>

      <details id="briefBox" className="collapsible-box" open>
        <summary>{dict.secBrief}</summary>

        <label className="field-label" htmlFor="boardProtMode">
          {dict.boardProtLabel}
        </label>
        <select
          id="boardProtMode"
          className="select"
          value={form.finalCircuitProtection}
          onChange={(e) =>
            onChange(
              'finalCircuitProtection',
              e.target.value as EngineeringFormState['finalCircuitProtection'],
            )
          }
        >
          <option value="rcbo">{dict.protRcbo}</option>
          <option value="rccb_mcb">{dict.protRccbMcb}</option>
        </select>

        <label className="field-label" htmlFor="hvacModeSel">
          {dict.hvacModeLabel}
        </label>
        <select
          id="hvacModeSel"
          className="select"
          value={form.hvacMode}
          onChange={(e) =>
            onChange('hvacMode', e.target.value as EngineeringFormState['hvacMode'])
          }
        >
          <option value="split_ac">Split A/C Units per Room</option>
          <option value="vrv">VRV / VRF 3-Phase Central System</option>
          <option value="heat_pump_ufh">Air-to-Water Heat Pump</option>
        </select>

        <div className="row2">
          <div>
            <label className="field-label" htmlFor="briefVrvKw">
              {dict.vrvKwLabel}
            </label>
            <input
              id="briefVrvKw"
              className="input"
              type="number"
              step="0.5"
              min="0"
              value={form.vrvOutdoorKw}
              onChange={(e) => onChange('vrvOutdoorKw', e.target.value)}
            />
          </div>
          <div>
            <label className="field-label" htmlFor="briefEvKw">
              {dict.evKwLabel}
            </label>
            <input
              id="briefEvKw"
              className="input"
              type="number"
              step="0.1"
              min="0"
              value={form.evChargerKw}
              onChange={(e) => onChange('evChargerKw', e.target.value)}
            />
          </div>
        </div>

        <div className="row2">
          <div>
            <label className="field-label" htmlFor="briefBatteryKwh">
              {dict.bessKwhLabel}
            </label>
            <input
              id="briefBatteryKwh"
              className="input"
              type="number"
              step="1"
              min="0"
              value={form.batteryStorageKwh}
              onChange={(e) => onChange('batteryStorageKwh', e.target.value)}
            />
          </div>
          <div>
            <label className="field-label" htmlFor="briefHeightM">
              {dict.heightLabel}
            </label>
            <input
              id="briefHeightM"
              className="input"
              type="number"
              step="0.5"
              min="3"
              value={form.buildingHeightM}
              onChange={(e) => onChange('buildingHeightM', e.target.value)}
            />
          </div>
        </div>

        <div className="chk-grid">
          <label className="chk-item">
            <input
              id="briefEpsBackup"
              type="checkbox"
              checked={form.includeEpsBackup}
              onChange={(e) => onChange('includeEpsBackup', e.target.checked)}
            />
            EPS Backup DB
          </label>
          <label className="chk-item">
            <input
              id="briefPool"
              type="checkbox"
              checked={form.includePool}
              onChange={(e) => onChange('includePool', e.target.checked)}
            />
            Swimming Pool IP65
          </label>
          <label className="chk-item">
            <input
              id="briefKnx"
              type="checkbox"
              checked={form.includeKnx}
              onChange={(e) => onChange('includeKnx', e.target.checked)}
            />
            KNX Smart Home
          </label>
          <label className="chk-item">
            <input
              id="briefShutters"
              type="checkbox"
              checked={form.includeElectricShutters}
              onChange={(e) => onChange('includeElectricShutters', e.target.checked)}
            />
            Motorized Shutters
          </label>
          <label className="chk-item">
            <input
              id="briefElv"
              type="checkbox"
              checked={form.includeElv}
              onChange={(e) => onChange('includeElv', e.target.checked)}
            />
            ELV / Data / CCTV
          </label>
          <label className="chk-item">
            <input
              id="briefSmoke"
              type="checkbox"
              checked={form.includeSmokeDetectors}
              onChange={(e) => onChange('includeSmokeDetectors', e.target.checked)}
            />
            Smoke / Heat Grade D1
          </label>
          <label className="chk-item">
            <input
              id="briefKitchenFcus"
              type="checkbox"
              checked={form.includeKitchenFcus}
              onChange={(e) => onChange('includeKitchenFcus', e.target.checked)}
            />
            Kitchen FCUs
          </label>
          <label className="chk-item">
            <input
              id="briefWaterPumps"
              type="checkbox"
              checked={form.includeWaterPumps}
              onChange={(e) => onChange('includeWaterPumps', e.target.checked)}
            />
            Water Pumps
          </label>
          <label className="chk-item">
            <input
              id="briefGate"
              type="checkbox"
              checked={form.includeGateMotor}
              onChange={(e) => onChange('includeGateMotor', e.target.checked)}
            />
            Gate Motor
          </label>
          <label className="chk-item">
            <input
              id="briefWallSconces"
              type="checkbox"
              checked={form.includeWallSconces}
              onChange={(e) => onChange('includeWallSconces', e.target.checked)}
            />
            Wall Sconces
          </label>
        </div>
      </details>

      <details id="eacMetaBox" className="collapsible-box">
        <summary>{dict.secMeta}</summary>
        <div className="row2">
          <div>
            <label className="field-label" htmlFor="eacDistrict">
              District
            </label>
            <input
              id="eacDistrict"
              className="input"
              placeholder="Paphos / Limassol"
              value={form.eacDistrict}
              onChange={(e) => onChange('eacDistrict', e.target.value)}
            />
          </div>
          <div>
            <label className="field-label" htmlFor="eacMunicipality">
              Municipality
            </label>
            <input
              id="eacMunicipality"
              className="input"
              placeholder="Peyia / Strovolos"
              value={form.eacMunicipality}
              onChange={(e) => onChange('eacMunicipality', e.target.value)}
            />
          </div>
        </div>
        <div className="row2">
          <div>
            <label className="field-label" htmlFor="eacPremisesNo">
              EAC Premises No.
            </label>
            <input
              id="eacPremisesNo"
              className="input"
              value={form.eacPremisesNo}
              onChange={(e) => onChange('eacPremisesNo', e.target.value)}
            />
          </div>
          <div>
            <label className="field-label" htmlFor="eacSupplyConn">
              Supply Feed Type
            </label>
            <select
              id="eacSupplyConn"
              className="select"
              value={form.eacSupplyConn}
              onChange={(e) =>
                onChange('eacSupplyConn', e.target.value as EngineeringFormState['eacSupplyConn'])
              }
            >
              <option value="underground">Underground Cable</option>
              <option value="overhead">Overhead Service (Type 1+2 SPD)</option>
            </select>
          </div>
        </div>
        <div className="row2">
          <div>
            <label className="field-label" htmlFor="measMainBond">
              Main Bonding (Ω)
            </label>
            <input
              id="measMainBond"
              className="input"
              placeholder="0.05"
              value={form.measMainBond}
              onChange={(e) => onChange('measMainBond', e.target.value)}
            />
          </div>
          <div>
            <label className="field-label" htmlFor="measRcd5x">
              RCD 5×IΔn (ms)
            </label>
            <input
              id="measRcd5x"
              className="input"
              placeholder="18"
              value={form.measRcd5x}
              onChange={(e) => onChange('measRcd5x', e.target.value)}
            />
          </div>
        </div>
        <label className="field-label" htmlFor="firmNameInput">
          ETEK Consulting Firm
        </label>
        <input
          id="firmNameInput"
          className="input"
          value={form.firmName}
          onChange={(e) => onChange('firmName', e.target.value)}
        />
        <div className="row2">
          <div>
            <label className="field-label" htmlFor="engNameInput">
              Lead Engineer
            </label>
            <input
              id="engNameInput"
              className="input"
              value={form.engineerName}
              onChange={(e) => onChange('engineerName', e.target.value)}
            />
          </div>
          <div>
            <label className="field-label" htmlFor="etekRegInput">
              ETEK Reg. No.
            </label>
            <input
              id="etekRegInput"
              className="input"
              value={form.etekRegNo}
              onChange={(e) => onChange('etekRegNo', e.target.value)}
            />
          </div>
        </div>
      </details>
    </>
  )
}
