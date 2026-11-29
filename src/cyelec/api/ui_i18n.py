"""Greek (EL) User Guide HTML renderers for /el/guide and the embedded Guide tab.

Interactive Workbench UI localization now lives cleanly in typed JSON dictionaries
(`frontend/src/i18n/en.json` and `frontend/src/i18n/el.json`).
"""

from __future__ import annotations

import html
from typing import Literal

from cyelec import __version__

UiLang = Literal["en", "el"]


def render_workbench_guide_tab_el_html(*, show_api_docs: bool = True) -> str:
    """Return Greek quick-start guide HTML embedded inside the Workbench Guide tab."""
    api_li = (
        "<li><strong>Τεκμηρίωση REST API:</strong> Ανοίξτε το "
        '<a href="/docs" target="_blank" rel="noopener">/docs</a> για αυτοματοποιημένη '
        "ενσωμάτωση με ERP / BIM.</li>"
        if show_api_docs
        else ""
    )
    return f"""
    <div style="max-width:960px;line-height:1.6;color:#102a43;">
      <h2 style="color:#1b365d;margin-top:0;">
        Οδηγός Χρήσης CyElec — Ηλεκτρολογικές Μελέτες Κύπρου (BS 7671 / ΑΗΚ)
      </h2>
      <p style="color:#475569;">
        Το <strong>CyElec v{html.escape(__version__)}</strong> εκτελεί ντετερμινιστικούς
        υπολογισμούς BS 7671 (17η Έκδοση A3 · Κ.Δ.Π. 168/2017 προεπιλογή / 18η Έκδοση A2
        προαιρετικό) και κανονισμών ΑΗΚ Κύπρου
        (40°C εσωτερικοί χώροι, 45°C στέγη/εξωτερικοί, σύστημα γείωσης TT, κλίμακες παροχής
        ΑΗΚ, επιλεκτικότητα IEC 60909 και φωτομετρία 2D κατά BS EN 12464-1).
      </p>
      <h3 style="color:#1b365d;">Ροή Εργασίας σε 4 Βήματα</h3>
      <ol>
        <li>
          <strong>Εισαγωγή Κάτοψης:</strong> Επιλέξτε ένα έτοιμο πρότυπο Κύπρου ή ανεβάστε
          αρχιτεκτονικά αρχεία <code>.dxf</code>, <code>.dwg</code>, <code>.ifc</code>,
          διανυσματικό CAD <code>.pdf</code> ή σαρωμένο αρχιτεκτονικό <code>.pdf</code>
          (αυτόματος εντοπισμός ορόφων/χώρων με ΕΛ+EN OCR και διαδραστικός έλεγχος).
        </li>
        <li>
          <strong>Παραμετροποίηση &amp; Τεχνικό Δελτίο:</strong> Προσαρμόστε γείωση (TT/TN-S),
          παροχή ΑΗΚ, αρχιτεκτονική πίνακα (RCBO ή Διακόπτες Φάσης + ΔΔΕ + MCB), Φ/Β + BESS/EPS,
          κλιματισμό (Split / Αντλία Θερμότητας / VRV), φορτιστή EV,
          πισίνα (<code>DB-POOL IP65</code>), ΦΠΑ (19% ή 5%) και στοιχεία εντύπου
          <code>Η.Μ.Υ. 58.18-1</code>.
        </li>
        <li>
          <strong>Οπτικός Έλεγχος Pass-2:</strong> Μετακινήστε τον πίνακα στην κάτοψη ή αλλάξτε
          φάση/Cg ανά κύκλωμα στον πίνακα κυκλωμάτων και επανυπολογίστε άμεσα.
        </li>
        <li>
          <strong>Εξαγωγή Πλήρους Φακέλου ΑΗΚ (ZIP):</strong> Περιλαμβάνει <strong>12 εκτυπώσιμα
          PDF</strong> (<code>E-101</code>..<code>E-104</code>, <code>E-201</code> Μονογραμμικό,
          <code>E-202</code> Κατακόρυφο, <code>E-203</code> Καμπύλες Επιλεκτικότητας I-t,
          <code>E-204</code> Σχέδια Κύριου &amp; Δευτερευόντων Πινάκων, <code>E-301</code>
          Λεπτομέρειες, Τεύχος Υπολογισμών, Έντυπο ΑΗΚ <code>Η.Μ.Υ. 58.18-1</code> &amp;
          Συνοπτικό Πακέτο), αρχεία <code>R2018 DXF</code> και προμέτρηση BOQ 10 ενοτήτων
          σε <code>Excel (.xlsx)</code>.
        </li>
        {api_li}
      </ol>
      <div style="padding:10px 12px;background:#fffbeb;border:1px solid #f59e0b;border-radius:6px;
                  font-size:12px;color:#92400e;">
        <strong>Νομική Επισήμανση ΕΤΕΚ / ΑΗΚ:</strong> Όλες οι μελέτες απαιτούν τελικό έλεγχο,
        φυσικές μετρήσεις επί τόπου (Ze/Ra, μόνωση, χρόνοι ΔΔΕ) και υπογραφή/σφραγίδα
        αδειούχου Ηλεκτρολόγου Μηχανικού ΕΤΕΚ πριν την υποβολή στην ΑΗΚ.
      </div>
    </div>
    """


def render_user_guide_el_html(
    base_url: str = "",
    *,
    show_api_docs: bool = True,
) -> str:
    """Render standalone Greek User Guide page served at GET /el/guide."""
    _ = base_url
    body = render_workbench_guide_tab_el_html(show_api_docs=show_api_docs)
    return f"""<!DOCTYPE html>
<html lang="el">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>CyElec — Οδηγός Χρήσης ΕΤΕΚ / ΑΗΚ (Ελληνικά)</title>
  <link rel="icon" type="image/svg+xml" href="/favicon.svg" />
  <style>
    body {{
      margin: 0; font-family: "Noto Sans", "DejaVu Sans", system-ui, sans-serif;
      background: #f4f7fa; color: #102a43;
    }}
    header {{
      background: #1b365d; color: #fff; padding: 12px 24px;
      display: flex; justify-content: space-between; align-items: center;
    }}
    header a {{
      color: #fff; text-decoration: none; border: 1px solid rgba(255,255,255,0.4);
      padding: 5px 10px; border-radius: 5px; font-size: 12px; margin-left: 8px;
    }}
    main {{
      max-width: 980px; margin: 24px auto; background: #fff;
      border: 1px solid #d9e2ec; border-radius: 8px; padding: 24px 28px;
    }}
  </style>
</head>
<body>
  <header>
    <strong>CyElec v{html.escape(__version__)} — Οδηγός Χρήσης (ΕΛ)</strong>
    <div>
      <a href="/el">Επιστροφή στην Πλατφόρμα (ΕΛ)</a>
      <a href="/guide">English Guide (EN)</a>
    </div>
  </header>
  <main>{body}</main>
</body>
</html>
"""
