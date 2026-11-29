    // =========================================================================
    // PDF Preflight, Multi-Page Vector Floor Picker & Scanned Blueprint Tracer
    // =========================================================================
    let pdfPreflightState = null;
    let pdfUploadedFile = null;
    let pdfPreflightSeq = 0;
    const tracerState = {
      activePageNo: 1,
      mode: 'calibrate',
      zoom: 1.0,
      imgObj: null,
      imgW: 0,
      imgH: 0,
      calPt1: null,
      dragStart: null,
      dragCur: null,
      floors: {},
    };

    function getOrInitTracerFloor(pageNo) {
      if (!tracerState.floors[pageNo]) {
        const pg = pdfPreflightState
          ? pdfPreflightState.pages.find(p => p.page_no === pageNo)
          : null;
        tracerState.floors[pageNo] = {
          pageNo,
          floor: pg ? (pg.suggested_floor || 'GF') : 'GF',
          submainM: pageNo === 1 ? 8 : 12,
          mmPerPx: null,
          calLine: null,
          dbPx: null,
          rooms: [],
          widthPt: pg ? pg.width_pt : 1735.0,
        };
      }
      return tracerState.floors[pageNo];
    }

    function clearPdfPreflightUi() {
      pdfPreflightSeq += 1;
      pdfPreflightState = null;
      pdfUploadedFile = null;
      const al = document.getElementById('cadPreflightAlert');
      if (al) { al.style.display = 'none'; al.innerHTML = ''; }
    }

    async function runPdfPreflight(file) {
      const al = document.getElementById('cadPreflightAlert');
      if (!al || !file) return;
      const seq = ++pdfPreflightSeq;
      pdfUploadedFile = file;
      al.style.display = 'block';
      al.style.borderColor = '#93c5fd';
      al.style.background = '#eff6ff';
      al.style.color = '#1e3a8a';
      al.textContent = T.pdfInspecting || 'Inspecting architectural PDF pages...';

      const fd = new FormData();
      fd.append('file', file);
      try {
        const resp = await fetch('/v1/pdf/preflight', {
          method: 'POST',
          headers: authHeaders(false),
          body: fd,
        });
        if (seq !== pdfPreflightSeq) return;
        if (!resp.ok) {
          al.style.display = 'block';
          al.style.borderColor = '#ef4444';
          al.style.background = '#fef2f2';
          al.style.color = '#991b1b';
          al.textContent = `${T.pdfInspectFail || 'PDF inspection failed'}: ${await resp.text()}`;
          return;
        }
        const pre = await resp.json();
        if (seq !== pdfPreflightSeq) return;
        pdfPreflightState = pre;
        tracerState.floors = {};
        renderPdfPreflightBanner(pre);
      } catch (err) {
        if (seq !== pdfPreflightSeq) return;
        al.style.display = 'block';
        al.textContent = `${T.pdfInspectFail || 'PDF inspection failed'}: ${err.message}`;
      }
    }

    function renderPdfPreflightBanner(pre) {
      const al = document.getElementById('cadPreflightAlert');
      if (!al) return;
      al.style.display = 'block';
      if (pre.classification === 'vector_single') {
        al.style.borderColor = '#22c55e';
        al.style.background = '#f0fdf4';
        al.style.color = '#166534';
        const p0 = pre.pages.find(p => p.is_vector) || pre.pages[0];
        const scTxt = p0 && p0.detected_scale ? `1:${p0.detected_scale}` : 'auto';
        al.innerHTML = `<strong>${escapeHtml(T.pdfVectorReady || 'CAD Vector PDF Ready')}</strong> `
          + `(${pre.page_count}p · ${p0 ? p0.vector_segments : 0} vectors · ${scTxt}). `
          + `${escapeHtml(T.pdfClickSolve || 'Click Run Solve to generate BS 7671 / EAC sheets.')}`;
        return;
      }

      if (pre.classification === 'vector_multipage') {
        al.style.borderColor = '#3b82f6';
        al.style.background = '#eff6ff';
        al.style.color = '#1e3a8a';
        const cards = pre.pages.map(pg => {
          const chk = pre.vector_floor_pages.includes(pg.page_no) ? 'checked' : '';
          return `<div class="pdf-pre-card">
            <img src="${pg.thumbnail_data_url}" alt="p${pg.page_no}" />
            <label style="display:flex;align-items:center;gap:4px;margin:0;font-weight:700;">
              <input type="checkbox" class="pdf-vf-chk" data-pno="${pg.page_no}" ${chk}
                style="width:auto;" /> P${pg.page_no} (${pg.vector_segments}v)
            </label>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:3px;">
              <input class="pdf-vf-lbl" data-pno="${pg.page_no}" value="${escapeHtml(pg.suggested_floor)}"
                style="padding:2px 4px;font-size:10px;" title="Floor" />
              <input class="pdf-vf-len" data-pno="${pg.page_no}" type="number" min="1" value="10"
                style="padding:2px 4px;font-size:10px;" title="Sub-main m" />
            </div>
          </div>`;
        }).join('');
        al.innerHTML = `<strong>${escapeHtml(T.pdfMultiVectorHdr || 'Multi-Page Vector CAD PDF Detected')}</strong>`
          + ` (${pre.page_count} pages). ${escapeHtml(T.pdfMultiVectorSub || 'Select floor pages to combine into MDB -> Sub-DBs:')}`
          + `<div class="pdf-pre-pages">${cards}</div>`
          + `<div style="display:flex;gap:6px;margin-top:6px;">`
          + `<button type="button" class="btn btn-primary btn-xs" style="margin:0;flex:1;" `
          + `onclick="extractVectorPdfFloorsAndSolve()">${escapeHtml(T.pdfExtractBtn || 'Extract Floors & Solve')}</button>`
          + `<button type="button" class="btn btn-secondary btn-xs" style="margin:0;width:auto;" `
          + `onclick="openPdfTracerModal()">${escapeHtml(T.pdfTraceBtn || 'Trace Mode')}</button>`
          + `</div>`;
        return;
      }

      // Scanned raster PDF (e.g., stamped Cyprus municipality blueprint scans)
      al.style.borderColor = '#f59e0b';
      al.style.background = '#fffbeb';
      al.style.color = '#92400e';
      al.innerHTML = `<strong>${escapeHtml(T.pdfScannedHdr || 'Scanned Raster PDF Detected')}</strong> `
        + `(${pre.page_count} pages · 0 CAD vectors).<br/>`
        + `${escapeHtml(T.pdfScannedBody || 'Stamped paper scans have no CAD vectors. Either request the architect\'s .dwg/.dxf or trace floor rooms directly over the scan:')}`
        + `<div style="display:flex;flex-direction:column;gap:5px;margin-top:7px;">`
        + `<button id="btnOpenPdfTracer" type="button" class="btn btn-primary btn-xs" style="margin:0;" `
        + `onclick="openPdfTracerModal()">${escapeHtml(T.pdfOpenTracerBtn || 'Open Blueprint Scale & Room Tracer')}</button>`
        + `<button id="btnCopyCadReq" type="button" class="btn btn-secondary btn-xs" style="margin:0;" `
        + `onclick="copyArchitectCadRequest()">${escapeHtml(T.pdfCopyEmailBtn || 'Copy Architect .DWG/.DXF Request Email')}</button>`
        + `</div>`;
    }

    async function copyArchitectCadRequest() {
      const fname = pdfUploadedFile ? pdfUploadedFile.name : 'architectural_plans.pdf';
      const txt = UI_LANG === 'el'
        ? `Καλημέρα σας,\n\nΣχετικά με τα αρχιτεκτονικά σχέδια (${fname}), το αρχείο PDF είναι σαρωμένη εικόνα (raster) χωρίς διανυσματική γεωμετρία CAD. Για την ακριβή εκπόνηση της ηλεκτρολογικής μελέτης (BS 7671 / ΑΗΚ) και των σχεδίων E-101..E-301, θα μπορούσατε να μας αποστείλετε τα πρωτότυπα αρχεία AutoCAD (.dwg / .dxf) ή διανυσματικό PDF κατόψεων;\n\nΕυχαριστούμε εκ των προτέρων.`
        : `Hello,\n\nRegarding the architectural drawings (${fname}), the PDF contains scanned raster images rather than vector CAD linework. To produce an exact BS 7671 / Cyprus EAC electrical design and E-101..E-301 sheets, could you please share the original AutoCAD (.dwg / .dxf) or vector PDF floor plans?\n\nThank you in advance.`;
      try {
        await navigator.clipboard.writeText(txt);
        setStatus(T.pdfEmailCopied || 'Architect CAD request email copied to clipboard.', 'ok');
      } catch (_) {
        setStatus(txt, '');
      }
    }

    async function loadExportedDxfsIntoWorkbench(floorsList, autoSolve) {
      if (!floorsList || !floorsList.length) return;
      if (!autoSolve) {
        for (const fl of floorsList) {
          const blob = new Blob([fl.dxf_text], { type: 'application/dxf' });
          const url = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = url;
          a.download = fl.filename;
          document.body.appendChild(a);
          a.click();
          a.remove();
          URL.revokeObjectURL(url);
        }
        setStatus(T.pdfDxfDownloaded || 'Downloaded traced CAD .DXF floor file(s).', 'ok');
        return;
      }

      const dt = new DataTransfer();
      for (const fl of floorsList) {
        dt.items.add(new File([fl.dxf_text], fl.filename, { type: 'application/dxf' }));
      }
      const fi = document.getElementById('dxfFile');
      fi.files = dt.files;
      clearPdfPreflightUi();
      fi.dispatchEvent(new Event('change'));
      // Synchronize exact floor labels and sub-main lengths into multiFloorRows if >1 floor
      setTimeout(() => {
        if (floorsList.length > 1) {
          floorsList.forEach((fl, i) => {
            const lEl = document.querySelector(`input[data-mf-lbl="${i}"]`);
            const mEl = document.querySelector(`input[data-mf-len="${i}"]`);
            if (lEl) lEl.value = fl.floor;
            if (mEl) mEl.value = String(fl.submain_m || 10);
          });
        }
        const fire = (tries) => {
          if (typeof isSolving !== 'undefined' && isSolving && tries > 0) {
            setTimeout(() => fire(tries - 1), 100);
            return;
          }
          runSolve();
        };
        fire(50);
      }, 150);
    }

    async function extractVectorPdfFloorsAndSolve() {
      if (!pdfUploadedFile) return;
      const chks = Array.from(document.querySelectorAll('.pdf-vf-chk:checked'));
      if (!chks.length) {
        setStatus(T.pdfSelectOnePage || 'Select at least one floor page.', 'err');
        return;
      }
      const specs = chks.map((c, idx) => {
        const pno = parseInt(c.dataset.pno, 10);
        const lEl = document.querySelector(`.pdf-vf-lbl[data-pno="${pno}"]`);
        const mEl = document.querySelector(`.pdf-vf-len[data-pno="${pno}"]`);
        return {
          page_no: pno,
          floor: (lEl && lEl.value.trim()) || (idx === 0 ? 'GF' : `${idx}F`),
          submain_m: parseFloat((mEl && mEl.value) || '10') || 10,
        };
      });
      setStatus(T.pdfExtracting || 'Extracting vector PDF floors into layered CAD .DXF...', '');
      const fd = new FormData();
      fd.append('file', pdfUploadedFile);
      fd.append('pages_json', JSON.stringify(specs));
      try {
        const resp = await fetch('/v1/pdf/extract-floors-dxf', {
          method: 'POST',
          headers: authHeaders(false),
          body: fd,
        });
        if (!resp.ok) throw new Error(await resp.text());
        const body = await resp.json();
        await loadExportedDxfsIntoWorkbench(body.floors, true);
      } catch (err) {
        setStatus(`${T.pdfExtractFail || 'Floor extraction failed'}: ${err.message}`, 'err');
      }
    }

    async function openPdfTracerModal() {
      if (!pdfPreflightState || !pdfUploadedFile) return;
      const modal = document.getElementById('pdfTracerModal');
      if (!modal) return;
      modal.classList.add('open');
      renderTracerPageThumbs();
      const firstPage = pdfPreflightState.pages.length >= 2 ? 2 : 1;
      await selectTracerPage(firstPage);
    }

    function closePdfTracerModal() {
      const modal = document.getElementById('pdfTracerModal');
      if (modal) modal.classList.remove('open');
    }

    function renderTracerPageThumbs() {
      const el = document.getElementById('tracerPageList');
      if (!el || !pdfPreflightState) return;
      el.innerHTML = pdfPreflightState.pages.map(pg => {
        const fl = tracerState.floors[pg.page_no];
        const rCnt = fl ? fl.rooms.length : 0;
        const activeCls = pg.page_no === tracerState.activePageNo ? ' active' : '';
        const badge = rCnt > 0
          ? `<span class="badge b-pass" style="margin-left:auto;">${escapeHtml(fl.floor)} · ${rCnt}</span>`
          : '';
        return `<div class="tracer-thumb${activeCls}" onclick="selectTracerPage(${pg.page_no})">
          <img src="${pg.thumbnail_data_url}" alt="Page ${pg.page_no}" />
          <div style="display:flex;align-items:center;gap:4px;margin-top:3px;font-size:10px;font-weight:600;">
            <span>P${pg.page_no}</span>${badge}
          </div>
        </div>`;
      }).join('');
    }

    async function selectTracerPage(pageNo) {
      if (!pdfUploadedFile) return;
      tracerState.activePageNo = pageNo;
      tracerState.calPt1 = null;
      tracerState.dragStart = null;
      tracerState.dragCur = null;
      const fl = getOrInitTracerFloor(pageNo);
      document.getElementById('tracerFloorLbl').value = fl.floor;
      document.getElementById('tracerSubmainM').value = String(fl.submainM);
      renderTracerPageThumbs();
      renderTracerRoomList();
      updateTracerScaleBadge();

      const st = document.getElementById('tracerStatus');
      if (st) st.textContent = `${T.pdfLoadingPage || 'Loading high-res page'} ${pageNo}...`;
      const fd = new FormData();
      fd.append('file', pdfUploadedFile);
      fd.append('page_no', String(pageNo));
      try {
        const resp = await fetch('/v1/pdf/page-image', {
          method: 'POST',
          headers: authHeaders(false),
          body: fd,
        });
        if (!resp.ok) throw new Error(await resp.text());
        const body = await resp.json();
        const img = new Image();
        img.onload = () => {
          tracerState.imgObj = img;
          tracerState.imgW = img.naturalWidth || body.width_px;
          tracerState.imgH = img.naturalHeight || body.height_px;
          const wrap = document.querySelector('.tracer-canvas-wrap');
          const fitZ = wrap ? Math.min(1.0, (wrap.clientWidth - 28) / tracerState.imgW) : 0.75;
          tracerState.zoom = Math.max(0.35, Math.round(fitZ * 20) / 20);
          redrawTracerCanvas();
          if (st) {
            st.textContent = fl.mmPerPx
              ? (T.pdfReadyTrace || 'Scale calibrated — drag rectangles over rooms.')
              : (T.pdfCalPrompt || 'Click 2 points on a printed dimension line (or click 1:100).');
          }
        };
        img.src = body.image_data_url;
      } catch (err) {
        if (st) st.textContent = `Error: ${err.message}`;
      }
    }

    function syncActiveFloorMeta() {
      const fl = getOrInitTracerFloor(tracerState.activePageNo);
      fl.floor = (document.getElementById('tracerFloorLbl').value || 'GF').trim().toUpperCase() || 'GF';
      fl.submainM = parseFloat(document.getElementById('tracerSubmainM').value || '10') || 10;
      renderTracerPageThumbs();
    }

    function setTracerMode(mode) {
      tracerState.mode = mode;
      tracerState.calPt1 = null;
      tracerState.dragStart = null;
      const map = { calibrate: 'btnModeCal', room: 'btnModeRoom', db: 'btnModeDb' };
      for (const [m, id] of Object.entries(map)) {
        const el = document.getElementById(id);
        if (el) el.className = m === mode ? 'btn btn-active btn-xs' : 'btn btn-secondary btn-xs';
      }
      redrawTracerCanvas();
    }

    function zoomTracer(delta) {
      tracerState.zoom = Math.max(0.3, Math.min(2.4, Math.round((tracerState.zoom + delta) * 20) / 20));
      redrawTracerCanvas();
    }

    function applyPresetScale100() {
      const fl = getOrInitTracerFloor(tracerState.activePageNo);
      if (!tracerState.imgW) return;
      // 1:100 architectural print scale from PDF page point width (1 pt = 25.4/72 mm paper)
      const paperWmm = (fl.widthPt || 1735.0) * (25.4 / 72.0);
      fl.mmPerPx = (paperWmm * 100.0) / tracerState.imgW;
      updateTracerScaleBadge();
      setTracerMode('room');
      const st = document.getElementById('tracerStatus');
      if (st) st.textContent = T.pdfScalePresetOk || 'Applied 1:100 print scale. Drag rectangles over rooms.';
    }

    function updateTracerScaleBadge() {
      const fl = getOrInitTracerFloor(tracerState.activePageNo);
      const b = document.getElementById('tracerScaleBadge');
      if (!b) return;
      if (fl.mmPerPx) {
        b.className = 'badge b-pass';
        b.textContent = `Scale OK (${fl.mmPerPx.toFixed(1)} mm/px)`;
      } else {
        b.className = 'badge b-warn';
        b.textContent = T.pdfNotCal || 'Not Calibrated — Click 2 points on a known dimension';
      }
    }

    function _canvasEventToImgPx(ev) {
      const c = document.getElementById('tracerCanvas');
      const rect = c.getBoundingClientRect();
      return {
        x: (ev.clientX - rect.left) / tracerState.zoom,
        y: (ev.clientY - rect.top) / tracerState.zoom,
      };
    }

    function redrawTracerCanvas() {
      const c = document.getElementById('tracerCanvas');
      if (!c || !tracerState.imgObj) return;
      const z = tracerState.zoom;
      c.width = Math.max(100, Math.round(tracerState.imgW * z));
      c.height = Math.max(100, Math.round(tracerState.imgH * z));
      const zLbl = document.getElementById('tracerZoomLbl');
      if (zLbl) zLbl.textContent = `${Math.round(z * 100)}%`;

      const ctx = c.getContext('2d');
      ctx.clearRect(0, 0, c.width, c.height);
      ctx.drawImage(tracerState.imgObj, 0, 0, c.width, c.height);

      const fl = getOrInitTracerFloor(tracerState.activePageNo);
      // Draw calibration line if present
      if (fl.calLine) {
        ctx.strokeStyle = '#dc2626';
        ctx.lineWidth = 2.5;
        ctx.beginPath();
        ctx.moveTo(fl.calLine[0].x * z, fl.calLine[0].y * z);
        ctx.lineTo(fl.calLine[1].x * z, fl.calLine[1].y * z);
        ctx.stroke();
      }
      if (tracerState.calPt1) {
        ctx.fillStyle = '#dc2626';
        ctx.beginPath();
        ctx.arc(tracerState.calPt1.x * z, tracerState.calPt1.y * z, 5, 0, Math.PI * 2);
        ctx.fill();
      }
      // Draw traced rooms
      for (const rm of fl.rooms) {
        const x = rm.x0 * z, y = rm.y0 * z, w = (rm.x1 - rm.x0) * z, h = (rm.y1 - rm.y0) * z;
        ctx.fillStyle = 'rgba(37, 99, 235, 0.20)';
        ctx.strokeStyle = '#1d4ed8';
        ctx.lineWidth = 2;
        ctx.fillRect(x, y, w, h);
        ctx.strokeRect(x, y, w, h);
        ctx.fillStyle = '#0f172a';
        ctx.font = 'bold 12px sans-serif';
        ctx.fillText(`${rm.label} (${rm.areaM2.toFixed(1)} m²)`, x + 5, y + 16);
      }
      // Draw active drag preview
      if (tracerState.dragStart && tracerState.dragCur) {
        const x0 = Math.min(tracerState.dragStart.x, tracerState.dragCur.x);
        const y0 = Math.min(tracerState.dragStart.y, tracerState.dragCur.y);
        const wPx = Math.abs(tracerState.dragCur.x - tracerState.dragStart.x);
        const hPx = Math.abs(tracerState.dragCur.y - tracerState.dragStart.y);
        ctx.fillStyle = 'rgba(22, 163, 74, 0.22)';
        ctx.strokeStyle = '#15803d';
        ctx.lineWidth = 2;
        ctx.setLineDash([5, 3]);
        ctx.fillRect(x0 * z, y0 * z, wPx * z, hPx * z);
        ctx.strokeRect(x0 * z, y0 * z, wPx * z, hPx * z);
        ctx.setLineDash([]);
        if (fl.mmPerPx) {
          const wm = (wPx * fl.mmPerPx) / 1000.0;
          const hm = (hPx * fl.mmPerPx) / 1000.0;
          ctx.fillStyle = '#14532d';
          ctx.font = 'bold 12px sans-serif';
          ctx.fillText(`${wm.toFixed(2)} × ${hm.toFixed(2)} m (${(wm * hm).toFixed(1)} m²)`, x0 * z + 5, y0 * z + 16);
        }
      }
      // Draw DB marker
      if (fl.dbPx) {
        ctx.fillStyle = '#dc2626';
        ctx.fillRect(fl.dbPx.x * z - 12, fl.dbPx.y * z - 9, 24, 18);
        ctx.fillStyle = '#ffffff';
        ctx.font = 'bold 10px sans-serif';
        ctx.fillText('DB', fl.dbPx.x * z - 7, fl.dbPx.y * z + 4);
      }
    }

    function renderTracerRoomList() {
      const fl = getOrInitTracerFloor(tracerState.activePageNo);
      const list = document.getElementById('tracerRoomList');
      const cnt = document.getElementById('tracerRoomCount');
      if (cnt) cnt.textContent = String(fl.rooms.length);
      if (!list) return;
      list.innerHTML = fl.rooms.map((rm, idx) => `<div class="tracer-room-item">
        <span><strong>${escapeHtml(rm.label)}</strong> · ${rm.areaM2.toFixed(1)} m²</span>
        <button type="button" class="btn btn-secondary btn-xs" style="width:auto;margin:0;padding:1px 6px;"
          onclick="deleteTracedRoom(${idx})">×</button>
      </div>`).join('');
    }

    function deleteTracedRoom(idx) {
      const fl = getOrInitTracerFloor(tracerState.activePageNo);
      fl.rooms.splice(idx, 1);
      renderTracerRoomList();
      renderTracerPageThumbs();
      redrawTracerCanvas();
    }

    function clearActiveFloorTrace() {
      const fl = getOrInitTracerFloor(tracerState.activePageNo);
      fl.rooms = [];
      fl.dbPx = null;
      renderTracerRoomList();
      renderTracerPageThumbs();
      redrawTracerCanvas();
    }

    (function bindTracerCanvasEvents() {
      const c = document.getElementById('tracerCanvas');
      if (!c) return;
      c.addEventListener('mousedown', (ev) => {
        if (!tracerState.imgObj) return;
        const pt = _canvasEventToImgPx(ev);
        const fl = getOrInitTracerFloor(tracerState.activePageNo);
        if (tracerState.mode === 'calibrate') {
          if (!tracerState.calPt1) {
            tracerState.calPt1 = pt;
            const st = document.getElementById('tracerStatus');
            if (st) st.textContent = T.pdfCalSecond || 'Now click the second endpoint of that dimension.';
            redrawTracerCanvas();
          } else {
            const pxDist = Math.hypot(pt.x - tracerState.calPt1.x, pt.y - tracerState.calPt1.y);
            const knownM = parseFloat(document.getElementById('tracerKnownM').value || '10') || 10;
            if (pxDist > 5) {
              fl.mmPerPx = (knownM * 1000.0) / pxDist;
              fl.calLine = [tracerState.calPt1, pt];
              tracerState.calPt1 = null;
              updateTracerScaleBadge();
              setTracerMode('room');
              const st = document.getElementById('tracerStatus');
              if (st) st.textContent = T.pdfReadyTrace || 'Scale calibrated — drag rectangles over rooms.';
            }
          }
          return;
        }
        if (tracerState.mode === 'db') {
          fl.dbPx = pt;
          redrawTracerCanvas();
          return;
        }
        if (!fl.mmPerPx) applyPresetScale100();
        tracerState.dragStart = pt;
        tracerState.dragCur = pt;
      });
      c.addEventListener('mousemove', (ev) => {
        if (!tracerState.dragStart) return;
        tracerState.dragCur = _canvasEventToImgPx(ev);
        redrawTracerCanvas();
      });
      window.addEventListener('mouseup', () => {
        if (!tracerState.dragStart || !tracerState.dragCur) return;
        const fl = getOrInitTracerFloor(tracerState.activePageNo);
        const x0 = Math.min(tracerState.dragStart.x, tracerState.dragCur.x);
        const y0 = Math.min(tracerState.dragStart.y, tracerState.dragCur.y);
        const x1 = Math.max(tracerState.dragStart.x, tracerState.dragCur.x);
        const y1 = Math.max(tracerState.dragStart.y, tracerState.dragCur.y);
        tracerState.dragStart = null;
        tracerState.dragCur = null;
        if (fl.mmPerPx && (x1 - x0) > 8 && (y1 - y0) > 8) {
          const areaM2 = ((x1 - x0) * fl.mmPerPx * (y1 - y0) * fl.mmPerPx) / 1e6;
          if (areaM2 >= 1.0) {
            const typeSel = document.getElementById('tracerRoomType');
            const lblInp = document.getElementById('tracerRoomLabel');
            const rType = typeSel.value;
            const autoLbl = typeSel.options[typeSel.selectedIndex].text.split(' (')[0];
            const label = (lblInp.value || '').trim() || `${autoLbl} ${fl.rooms.length + 1}`;
            fl.rooms.push({ x0, y0, x1, y1, roomType: rType, label, areaM2 });
            lblInp.value = '';
            renderTracerRoomList();
            renderTracerPageThumbs();
          }
        }
        redrawTracerCanvas();
      });
    })();

    async function exportTracedToWorkbench(autoSolve) {
      const readyFloors = Object.values(tracerState.floors).filter(fl => fl.rooms.length > 0 && fl.mmPerPx);
      if (!readyFloors.length) {
        const st = document.getElementById('tracerStatus');
        if (st) st.textContent = T.pdfNeedRoom || 'Trace at least one room before generating CAD .DXF.';
        return;
      }
      const floorsPayload = readyFloors.map(fl => {
        const scale = fl.mmPerPx;
        const imgH = tracerState.imgH || 1200;
        const toCad = (px, py) => [Math.round(px * scale), Math.round((imgH - py) * scale)];
        return {
          floor: fl.floor,
          submain_m: fl.submainM,
          ceiling_height_mm: 3000.0,
          db_location_mm: fl.dbPx ? toCad(fl.dbPx.x, fl.dbPx.y) : null,
          rooms: fl.rooms.map(rm => ({
            label: rm.label,
            room_type: rm.roomType,
            polygon_mm: [
              toCad(rm.x0, rm.y1),
              toCad(rm.x1, rm.y1),
              toCad(rm.x1, rm.y0),
              toCad(rm.x0, rm.y0),
            ],
          })),
        };
      });
      const projName = pdfUploadedFile
        ? pdfUploadedFile.name.replace(/\.pdf$/i, '').replace(/[_-]+/g, ' ')
        : 'Traced Blueprint';
      const st = document.getElementById('tracerStatus');
      if (st) st.textContent = T.pdfGeneratingDxf || 'Generating layered CAD .DXF...';
      try {
        const resp = await fetch('/v1/trace/export-dxf', {
          method: 'POST',
          headers: authHeaders(true),
          body: JSON.stringify({
            project_name: projName,
            building_type: 'independent_house',
            floors: floorsPayload,
          }),
        });
        if (!resp.ok) throw new Error(await resp.text());
        const body = await resp.json();
        closePdfTracerModal();
        await loadExportedDxfsIntoWorkbench(body.floors, autoSolve);
      } catch (err) {
        if (st) st.textContent = `Export failed: ${err.message}`;
      }
    }
