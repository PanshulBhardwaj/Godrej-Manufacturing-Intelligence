import { useRef, useState } from 'react'
import { CheckCircle2, Download, UploadCloud } from 'lucide-react'
import { useApp } from '../ctx'
import { Badge, Btn, Card, ErrorBox, Input, Select, Spinner, Tabs } from '../components/ui'
import { api, download, fmt, useFetch } from '../lib'

const LEVEL: Record<string, 'green' | 'amber' | 'red'> = { high: 'green', review: 'amber', low: 'red' }

function Wizard({ onDone }: { onDone: () => void }) {
  const { datasets } = useApp()
  const fileRef = useRef<HTMLInputElement>(null)
  const [pv, setPv] = useState<any>(null)
  const [map, setMap] = useState<Record<string, string>>({})
  const [sheet, setSheet] = useState('')
  const [val, setVal] = useState<any>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [done, setDone] = useState<any>(null)
  const [opts, setOpts] = useState({ create: false, append: '' as string, name: '', source: 'Manual upload', type: 'actual' })

  const body = () => ({ mapping: map, sheet: sheet || undefined, create_missing_master: opts.create, append_to_dataset_id: opts.append ? Number(opts.append) : undefined })
  const run = async (f: () => Promise<void>) => { setBusy(true); setErr(''); try { await f() } catch (e: any) { setErr(e.message + (Array.isArray(e.details) ? ' ' + e.details.join(' ') : '')) } finally { setBusy(false) } }

  const applyPreview = (p: any) => {
    setPv(p); setSheet(p.sheet || ''); setVal(null); setDone(null)
    const m: Record<string, string> = {}
    Object.entries(p.suggestions).forEach(([f, s]: any) => { if (s.level !== 'low') m[f] = s.column })  // low-confidence suggestions are shown, not pre-applied
    setMap(m); setOpts(o => ({ ...o, name: o.name || p.file_name.replace(/\.[^.]+$/, '') }))
  }
  const upload = (file: File) => run(async () => { const fd = new FormData(); fd.append('file', file); applyPreview(await api('/api/uploads', { form: fd })) })
  const changeSheet = (s: string) => run(async () => { applyPreview(await api(`/api/uploads/${pv.upload_id}/preview?sheet=${encodeURIComponent(s)}`)); setSheet(s) })
  const validate = () => run(async () => setVal(await api(`/api/uploads/${pv.upload_id}/validate`, { body: body() })))
  const doImport = () => run(async () => {
    const r = await api(`/api/uploads/${pv.upload_id}/import`, { body: { ...body(), dataset_name: opts.name, source: opts.source, data_type: opts.type } })
    setDone(r); onDone()
  })

  if (done) return (
    <Card><div className="flex items-start gap-3"><CheckCircle2 className="text-good mt-0.5" />
      <div><div className="font-semibold text-ink">Import complete</div>
        <p className="text-sm text-soft mt-1">{fmt(done.imported)} records imported{done.appended_to_existing ? ' into the existing dataset' : ''}; {fmt(done.skipped)} rows were skipped. Select the dataset in the header to analyse it.</p>
        <Btn kind="ghost" onClick={() => { setPv(null); setVal(null); setDone(null); setMap({}) }}>Upload another file</Btn></div></div></Card>)

  return (
    <div className="space-y-4">
      {err && <ErrorBox message={err} />}
      <Card title="1 · Upload a file">
        <div className="border-2 border-dashed border-line rounded-xl p-6 text-center" onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); e.dataTransfer.files[0] && upload(e.dataTransfer.files[0]) }}>
          <UploadCloud className="mx-auto text-dim" /><p className="text-sm text-soft mt-2">Drop a CSV or Excel file here, or</p>
          <input ref={fileRef} type="file" accept=".csv,.tsv,.xlsx,.xls" className="hidden" onChange={e => e.target.files?.[0] && upload(e.target.files[0])} />
          <div className="mt-2"><Btn onClick={() => fileRef.current?.click()} disabled={busy}>Choose file</Btn></div>
          <p className="text-xs text-muted mt-2">Up to 25 MB. Needs at least a date, a plant and a production quantity; every other column is optional.</p>
        </div>
        {busy && !pv && <Spinner label="Reading file…" />}
      </Card>
      {pv && <>
        <Card title={`2 · Preview and map columns — ${pv.file_name}`} action={pv.sheets.length > 1 && <Select value={sheet} onChange={e => changeSheet(e.target.value)}>{pv.sheets.map((s: string) => <option key={s}>{s}</option>)}</Select>}>
          {pv.duplicate_of_upload_id && <div className="mb-3"><Badge tone="amber">This exact file was already imported (upload #{pv.duplicate_of_upload_id}). Rows that already exist are skipped when appending.</Badge></div>}
          <div className="text-xs text-muted mb-2">{fmt(pv.row_count)} rows · first 15 shown</div>
          <div className="overflow-x-auto border border-line rounded-xl max-h-64"><table className="w-full"><thead><tr>{pv.columns.map((c: string) => <th key={c}>{c}</th>)}</tr></thead>
            <tbody>{pv.preview_rows.map((r: any, i: number) => <tr key={i}>{pv.columns.map((c: string) => <td key={c} className="whitespace-nowrap">{r[c] ?? ''}</td>)}</tr>)}</tbody></table></div>
          <h3 className="font-medium text-sm mt-5 mb-2">Match your columns to the standard fields</h3>
          <p className="text-xs text-muted mb-2">Confident matches are filled in. Uncertain ones are shown as “suggested” and are NOT used until you pick them. Review everything before validating.</p>
          <table className="w-full"><thead><tr><th>Standard field</th><th>Your column</th><th>Match</th></tr></thead><tbody>
            {pv.fields.map((f: any) => { const s = pv.suggestions[f.key]; return (
              <tr key={f.key}><td>{f.label}{f.required && <span className="text-bad"> *</span>}</td>
                <td><Select value={map[f.key] || ''} onChange={e => { const m = { ...map }; if (e.target.value) m[f.key] = e.target.value; else delete m[f.key]; setMap(m); setVal(null) }}>
                  <option value="">— not in file —</option>{pv.columns.map((c: string) => <option key={c} value={c}>{c}</option>)}</Select></td>
                <td>{s ? <Badge tone={LEVEL[s.level]}>{map[f.key] === s.column ? `${s.level} (${Math.round(s.confidence * 100)}%)` : `suggested: ${s.column} (${Math.round(s.confidence * 100)}%)`}</Badge> : map[f.key] ? <Badge>manual</Badge> : <span className="text-dim text-xs">–</span>}</td></tr>) })}
          </tbody></table>
          <div className="flex flex-wrap items-center gap-4 mt-4 text-sm">
            <label className="flex items-center gap-2"><input type="checkbox" checked={opts.create} onChange={e => { setOpts({ ...opts, create: e.target.checked }); setVal(null) }} />Create unknown plants/products in master data</label>
            <label className="flex items-center gap-2">Add to
              <Select value={opts.append} onChange={e => { setOpts({ ...opts, append: e.target.value }); setVal(null) }}><option value="">a new dataset</option>{datasets.filter(d => !d.is_demo).map(d => <option key={d.id} value={d.id}>{d.name} (append)</option>)}</Select></label>
            <Btn onClick={validate} disabled={busy}>Validate data</Btn>
          </div>
        </Card>
        {val && <Card title="3 · Validation results">
          {val.blocking?.length > 0 && <ErrorBox message={val.blocking.join(' ')} />}
          {val.counts?.total_rows != null && <div className="grid grid-cols-2 md:grid-cols-5 gap-3 text-sm mb-4">
            {[['Rows read', val.counts.total_rows], ['Valid rows', val.counts.valid_rows], ['Rows with errors', val.counts.rows_with_errors], ['Already in dataset', val.counts.rows_skipped_existing], ['Warnings', val.counts.warnings]].map(([a, b]) =>
              <div key={a as string} className="border border-line rounded-xl px-3 py-2"><div className="text-xs text-muted">{a}</div><div className="text-lg font-semibold">{fmt(b)}</div></div>)}</div>}
          {val.date_range && <p className="text-sm text-soft mb-3">Valid rows span {val.date_range[0]} to {val.date_range[1]}.</p>}
          <div className="grid md:grid-cols-2 gap-4 mb-4">
            <div><div className="text-sm font-medium mb-1 text-good">Can be calculated</div><ul className="text-sm list-disc ml-4">{val.kpi_availability.available.map((k: string) => <li key={k}>{k}</li>)}</ul></div>
            <div><div className="text-sm font-medium mb-1 text-warn">Cannot be calculated from this file</div>{val.kpi_availability.unavailable.length ? <ul className="text-sm list-disc ml-4">{val.kpi_availability.unavailable.map((k: any) => <li key={k.kpi}>{k.kpi} <span className="text-muted">— needs {k.needs.join(', ')}</span></li>)}</ul> : <div className="text-sm text-muted">Nothing is missing.</div>}</div></div>
          {val.issues?.length > 0 && <><div className="text-sm font-medium mb-1">Issues ({fmt(val.issues_total)}{val.issues_total > val.issues.length ? `, first ${val.issues.length} shown` : ''}). Rows with errors are not imported; warnings are.</div>
            <div className="overflow-auto max-h-72 border border-line rounded-xl"><table className="w-full"><thead><tr><th>Row</th><th>Type</th><th>Field</th><th>Problem</th><th>Value</th></tr></thead>
              <tbody>{val.issues.map((i: any, k: number) => <tr key={k}><td>{i.row ?? 'file'}</td><td><Badge tone={i.severity === 'error' ? 'red' : 'amber'}>{i.severity}</Badge></td><td>{i.field}</td><td>{i.message}</td><td className="text-muted">{i.value}</td></tr>)}</tbody></table></div></>}
          <div className="flex gap-2 mt-3">
            <Btn kind="ghost" onClick={() => download(`/api/uploads/${pv.upload_id}/validation-report?format=csv`, body()).catch(e => setErr(e.message))}><Download size={14} />Validation report (CSV)</Btn>
            <Btn kind="ghost" onClick={() => download(`/api/uploads/${pv.upload_id}/validation-report?format=xlsx`, body()).catch(e => setErr(e.message))}><Download size={14} />Excel</Btn></div>
        </Card>}
        {val?.can_import && <Card title="4 · Confirm and import">
          <div className="grid md:grid-cols-3 gap-3 text-sm">
            {!opts.append && <label className="flex flex-col gap-1 text-xs text-muted">Dataset name<Input value={opts.name} onChange={e => setOpts({ ...opts, name: e.target.value })} /></label>}
            <label className="flex flex-col gap-1 text-xs text-muted">Source<Input value={opts.source} onChange={e => setOpts({ ...opts, source: e.target.value })} /></label>
            <label className="flex flex-col gap-1 text-xs text-muted">Data type<Select value={opts.type} onChange={e => setOpts({ ...opts, type: e.target.value })}><option value="actual">Actual company data</option><option value="simulated">Simulated</option></Select></label>
          </div>
          <p className="text-sm text-soft mt-3">{fmt(val.counts.valid_rows)} valid rows will be imported. Previous uploads are never overwritten; every record keeps a link to this upload.</p>
          <div className="mt-3"><Btn onClick={doImport} disabled={busy || (!opts.append && !opts.name.trim())}>Import {fmt(val.counts.valid_rows)} records</Btn></div>
        </Card>}
      </>}
    </div>)
}

export default function DataManagement() {
  const { datasets, datasetId, setDatasetId, refreshDatasets } = useApp()
  const up = useFetch<any[]>('/api/uploads')
  const [tab, setTab] = useState('Upload data')
  return (
    <div>
      <h1 className="font-display text-[2rem] leading-tight text-ink mb-4">Data Management</h1>
      <Tabs tabs={['Upload data', 'Datasets', 'Upload history']} value={tab} onChange={setTab} />
      {tab === 'Upload data' && <Wizard onDone={() => { refreshDatasets(); up.reload() }} />}
      {tab === 'Datasets' && <Card><table className="w-full"><thead><tr><th>Name</th><th>Type</th><th>Source</th><th>Records</th><th>Period</th><th>Created</th><th></th></tr></thead>
        <tbody>{datasets.map(d => <tr key={d.id}><td className="font-medium">{d.name}</td><td><Badge tone={d.data_type === 'simulated' ? 'amber' : 'green'}>{d.data_type}</Badge></td><td>{d.source}</td><td>{fmt(d.record_count)}</td><td>{d.date_min} → {d.date_max}</td>
          <td className="text-muted">{d.created_at?.slice(0, 10)}</td><td>{d.id === datasetId ? <Badge tone="navy">In use</Badge> : <Btn kind="ghost" onClick={() => setDatasetId(d.id)}>Analyse this</Btn>}</td></tr>)}</tbody></table></Card>}
      {tab === 'Upload history' && <Card>{up.loading ? <Spinner /> : up.error ? <ErrorBox message={up.error} /> : !up.data?.length ? <p className="text-sm text-muted">No files uploaded yet. The demo datasets were generated by the seed script.</p> :
        <table className="w-full"><thead><tr><th>#</th><th>File</th><th>Uploaded</th><th>Status</th><th>Rows</th><th>Imported</th><th>Skipped</th><th>Dataset</th></tr></thead>
          <tbody>{up.data.map(u => <tr key={u.id}><td>{u.id}</td><td>{u.file_name}{u.sheet ? <span className="text-dim"> · {u.sheet}</span> : ''}</td><td>{u.uploaded_at.slice(0, 16).replace('T', ' ')}</td>
            <td><Badge tone={u.status === 'imported' ? 'green' : u.status === 'failed' ? 'red' : 'slate'}>{u.status}</Badge></td><td>{fmt(u.row_count)}</td><td>{fmt(u.imported_count)}</td><td>{fmt(u.skipped_count)}</td><td>{u.dataset_id ?? '–'}</td></tr>)}</tbody></table>}</Card>}
    </div>)
}
