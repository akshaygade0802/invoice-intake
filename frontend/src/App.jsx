import React, { useCallback, useEffect, useState } from "react";

const STATUS = {
  GEPRUEFT: { label: "Geprüft", tone: "ok" },
  GEPRUEFT_MIT_HINWEIS: { label: "Geprüft mit Hinweis", tone: "hint" },
  FEHLER: { label: "Fehler", tone: "bad" },
  PRUEFUNG_NOETIG: { label: "Prüfung nötig", tone: "unknown" },
};

// Only these can be corrected. The server enforces the same list; this is
// here so the screen never offers a field the server will refuse.
const FIELDS = [
  ["invoice_number", "Rechnungsnummer"],
  ["invoice_date", "Rechnungsdatum"],
  ["purchase_order", "Bestellung"],
  ["stated_net", "Nettobetrag"],
  ["stated_vat", "USt."],
  ["stated_gross", "Rechnungsbetrag"],
];

const euro = (value) =>
  value == null ? "–" : Number(value).toLocaleString("de-DE", { minimumFractionDigits: 2 });

async function call(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) {
    const body = await response.text();
    throw new Error(body || `${response.status} ${response.statusText}`);
  }
  return response.json();
}

function Document({ file }) {
  if (!file) return null;
  const url = `/api/invoices/${file.id}/document`;

  if (/\.jpe?g$/i.test(file.name)) {
    return <img className="doc" src={url} alt="Rechnung" />;
  }
  return <iframe className="doc" src={url} title="Rechnung" />;
}

function Field({ name, label, value, onSave, disabled }) {
  const [draft, setDraft] = useState(value ?? "");
  useEffect(() => setDraft(value ?? ""), [value]);

  const changed = String(draft) !== String(value ?? "");

  return (
    <div className="field">
      <label htmlFor={name}>{label}</label>
      <input
        id={name}
        value={draft}
        disabled={disabled}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && changed && onSave(name, draft)}
      />
      {changed && (
        <button className="save" onClick={() => onSave(name, draft)}>
          Speichern
        </button>
      )}
    </div>
  );
}

export default function App() {
  const [queue, setQueue] = useState([]);
  const [selected, setSelected] = useState(null);
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const loadQueue = useCallback(async () => {
    try {
      const rows = await call("/api/queue");
      setQueue(rows);
      setSelected((current) => current ?? rows[0]?.id ?? null);
    } catch (problem) {
      setError(String(problem.message));
    }
  }, []);

  const loadDetail = useCallback(async (id) => {
    if (!id) return;
    try {
      setDetail(await call(`/api/invoices/${id}`));
    } catch (problem) {
      setError(String(problem.message));
    }
  }, []);

  useEffect(() => { loadQueue(); }, [loadQueue]);
  useEffect(() => { loadDetail(selected); }, [selected, loadDetail]);

  async function act(url, body) {
    setBusy(true);
    setError(null);
    try {
      await call(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body ?? {}),
      });
      await Promise.all([loadDetail(selected), loadQueue()]);
    } catch (problem) {
      setError(String(problem.message));
    } finally {
      setBusy(false);
    }
  }

  const save = (field, value) =>
    act(`/api/invoices/${selected}/corrections`, { field, value, who: "reviewer" });

  const counts = queue.reduce((all, row) => {
    all[row.status] = (all[row.status] || 0) + 1;
    return all;
  }, {});
  const approved = queue.filter((row) => row.approved).length;

  const fields = detail?.fields;
  const tone = STATUS[detail?.status]?.tone ?? "unknown";

  return (
    <div className="app">
      <header>
        <h1>Rechnungsprüfung</h1>
        <div className="counts">
          {Object.entries(STATUS).map(([key, meta]) =>
            counts[key] ? (
              <span key={key} className={`pill ${meta.tone}`}>
                {counts[key]} {meta.label}
              </span>
            ) : null
          )}
        </div>
        <button
          className="export"
          disabled={approved === 0}
          onClick={() => (window.location = "/api/export")}
        >
          DATEV-Stapel ({approved})
        </button>
      </header>

      {error && <div className="error" onClick={() => setError(null)}>{error}</div>}

      <main>
        <nav>
          {queue.map((row) => (
            <button
              key={row.id}
              className={`row ${STATUS[row.status]?.tone} ${row.id === selected ? "on" : ""}`}
              onClick={() => setSelected(row.id)}
            >
              <span className="id">{row.id}</span>
              <span className="supplier">{row.supplier ?? "nicht lesbar"}</span>
              <span className="gross">{euro(row.gross)}</span>
              {row.approved && <span className="tick">freigegeben</span>}
            </button>
          ))}
        </nav>

        <section className="viewer">
          {detail && <Document file={{ id: detail.id, name: detail.file }} />}
        </section>

        <aside>
          {detail && (
            <>
              <div className={`status ${tone}`}>{STATUS[detail.status]?.label}</div>

              {fields ? (
                <>
                  <div className="supplier-name">{fields.supplier_name}</div>

                  {FIELDS.map(([name, label]) => (
                    <Field
                      key={name}
                      name={name}
                      label={label}
                      value={fields[name]}
                      disabled={busy}
                      onSave={save}
                    />
                  ))}

                  {fields.skonto_source && (
                    <p className="note">
                      Skonto gelesen von: <strong>{fields.skonto_source}</strong>
                      {fields.skonto_source === "cache" &&
                        " — eine gespeicherte Antwort, kein laufendes Modell."}
                    </p>
                  )}

                  <h3>Positionen</h3>
                  <table className="lines">
                    <tbody>
                      {fields.lines.map((line, i) => (
                        <tr key={i}>
                          <td>{line.description}</td>
                          <td className="num">{line.quantity} {line.unit}</td>
                          <td className="num">{euro(line.unit_price)}</td>
                          <td className="num">{line.vat_rate}%</td>
                          <td className="num">{euro(line.amount)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </>
              ) : (
                <p className="note">
                  Dieses Dokument konnte nicht gelesen werden. Es wurden keine
                  Felder übernommen.
                </p>
              )}

              <h3>Prüfergebnis</h3>
              {detail.findings.length === 0 ? (
                <p className="note">Keine Beanstandungen.</p>
              ) : (
                detail.findings.map((finding, i) => (
                  <div key={i} className={`finding ${finding.hard ? "bad" : "hint"}`}>
                    <code>{finding.code}</code>
                    <p>{finding.message}</p>
                  </div>
                ))
              )}

              {detail.corrections.length > 0 && (
                <>
                  <h3>Korrekturen</h3>
                  {detail.corrections.map((c) => (
                    <p key={c.id} className="note">
                      {c.field}: <s>{c.extracted}</s> → <strong>{c.corrected}</strong>
                    </p>
                  ))}
                </>
              )}

              <div className="actions">
                <button
                  className="approve"
                  disabled={busy || detail.approved || ["FEHLER", "PRUEFUNG_NOETIG"].includes(detail.status)}
                  onClick={() => act(`/api/invoices/${detail.id}/approve`, { who: "reviewer" })}
                >
                  {detail.approved ? "Freigegeben" : "Freigeben"}
                </button>
                <button
                  className="reject"
                  disabled={busy}
                  onClick={() => act(`/api/invoices/${detail.id}/send-back`, { who: "reviewer" })}
                >
                  Zurückweisen
                </button>
              </div>
            </>
          )}
        </aside>
      </main>
    </div>
  );
}
