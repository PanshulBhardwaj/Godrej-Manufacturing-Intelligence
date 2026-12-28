import { useRef, useState } from 'react'
import { CheckCircle2, Download, UploadCloud } from 'lucide-react'
import { useApp } from '../ctx'
import { Badge, Btn, Card, ErrorBox, Input, Select, Spinner, Tabs } from '../components/ui'
import QualityReport from '../components/QualityReport'
import { BusinessData, ImportHistory, Notes, Versions } from '../components/BusinessData'
import { useSearchParams } from 'react-router-dom'
import { usePrefs } from '../prefs'
import { Back } from '../components/simple'
import { api, download, fmt, useFetch } from '../lib'

const LEVEL: Record<string, 'green' | 'amber' | 'red'> = { high: 'green', review: 'amber', low: 'red' }

/** In the simple view the technical parts of a step are folded away. */
function Fold({ title, simple, children }: { title: string; simple: boolean; children: any }) {
  return simple ? <details className="glass rounded-2xl mb-4"><summary className="cursor-pointer px-5 py-4 text-accent">{title}</summary><div className="px-5 pb-5">{children}</div></details> : <>{children}</>
}

function Wizard({ onDone }: { onDone: () => void }) {
  const { datasets } = useApp(), simple = usePrefs().view === 'simple'
  const fileRef = useRef<HTMLInputElement>(null)
  const [pv, setPv] = useState<any>(null)
  const [map, setMap] = useState<Record<string, string>>({})
  const [sheet, setSheet] = useState('')
  const [val, setVal] = useState<any>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [done, setDone] = useState<any>(null)
  const [opts, setOpts] = useState({ create: false, append: '' as string, name: '', source: 'Manual upload', type: 'actual' })

  const [ans, setAns] = useState<Record<string, 'yes' | 'no'>>({})
  const body = (a = ans, m = map, sh = sheet) => ({ answers: a, mapping: m, sheet: sh || undefined, create_missing_master: opts.create, append_to_dataset_id: opts.append ? Number(opts.append) : undefined })
  const answer = (id: string, v: 'yes' | 'no') => { const a = { ...ans, [id]: v }; setAns(a); run(async () => setVal(await api(`/api/uploads/${pv.upload_id}/validate`, { body: body(a) }))) }
  const wait = (val?.questions ?? []).filter((q: any) => q.must && !q.answer)
  const run = async (f: () => Promise<void>) => { setBusy(true); setErr(''); try { await f() } catch (e: any) { setErr(e.message + (Array.isArray(e.details) ? ' ' + e.details.join(' ') : '')) } finally { setBusy(false) } }

  const applyPreview = (p: any) => {
    setPv(p); setSheet(p.sheet || ''); setVal(null); setDone(null); setAns({})
    const m: Record<string, string> = {}
    Object.entries(p.suggestions).forEach(([f, s]: any) => { if (s.level !== 'low') m[f] = s.column })  // low-confidence suggestions are shown, not pre-applied
    const use = p.remembered ? p.remembered.mapping : m
    if (simple && p.fields.every((f: any) => !f.required || use[f.key])) api(`/api/uploads/${p.upload_id}/validate`, { body: body({}, use, p.sheet || '') }).then(setVal).catch(e => setErr(e.message))        // nothing to choose, so the check starts by itself
    setMap(use); setOpts(o => ({ ...o, name: o.name || p.file_name.replace(/\.[^.]+$/, ''), type: /simulated|demo/i.test(p.file_name) ? 'simulated' : o.type }))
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
        <p className="text-sm text-soft mt-1">{fmt(done.imported)} records imported{done.appended_to_existing ? ' into the existing dataset' : ''}; {fmt(done.skipped)} rows were skipped. Select the dataset in the header to analyse it. The plant and profit reports are being refreshed; see <a className="text-accent underline" href="/automations">Automations</a>.</p>
        <Btn kind="ghost" onClick={() => { setPv(null); setVal(null); setDone(null); setMap({}); setOpts(o => ({ ...o, name: '', append: '' })) }}>Upload another file</Btn></div></div></Card>)

  return (
    <div className="space-y-4">
      {err && <ErrorBox message={err} />}
      <Card title={simple ? '1. Choose your file' : '1 · Upload a file'}>
        <div className="border-2 border-dashed border-line rounded-xl p-6 text-center" onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); e.dataTransfer.files[0] && upload(e.dataTransfer.files[0]) }}>
          <UploadCloud className="mx-auto text-dim" /><p className="text-sm text-soft mt-2">Drop a CSV or Excel file here, or</p>
          <input ref={fileRef} type="file" accept=".csv,.tsv,.txt,.xlsx,.xls" className="hidden" onChange={e => { const x = e.target.files?.[0]; e.target.value = ''; if (x) upload(x) }} />
          <div className="mt-2"><Btn onClick={() => fileRef.current?.click()} disabled={busy}>Choose file</Btn></div>
          <p className="text-xs text-muted mt-2">{simple ? 'It needs a date, a plant and how much was made.' : 'Up to 25 MB. Needs at least a date, a plant and a production quantity; every other column is optional.'}</p>
        </div>
        {busy && !pv && <Spinner label="Reading file…" />}
      </Card>
      {pv && <>
        <Card title={simple ? `2. ${pv.fields.every((f: any) => !f.required || map[f.key]) ? 'We read your file' : 'Tell us which column is which'}` : `2 · Preview and map columns — ${pv.file_name}`} action={pv.sheets.length > 1 && <Select value={sheet} onChange={e => changeSheet(e.target.value)}>{pv.sheets.map((s: string) => <option key={s}>{s}</option>)}</Select>}>
          {pv.duplicate_of_upload_id && <div className="mb-3"><Badge tone="amber">This exact file was already imported (upload #{pv.duplicate_of_upload_id}). Rows that already exist are skipped when appending.</Badge></div>}
          <Notes list={pv.notes} />
          {pv.remembered && <p className="text-sm text-soft mb-3">Matched as {pv.remembered.by} did last time, because the headings are the same. Please check.</p>}
          {simple && <p className="text-lg text-ink mb-4">{pv.file_name}: {fmt(pv.row_count)} rows. {pv.fields.every((f: any) => !f.required || map[f.key]) ? `${Object.keys(map).length} columns were understood.` : `Please choose a column for: ${pv.fields.filter((f: any) => f.required && !map[f.key]).map((f: any) => f.label.toLowerCase()).join(', ')}.`}</p>}
          <Fold simple={simple && pv.fields.every((f: any) => !f.required || map[f.key])} title="Check or change the columns">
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
            <Btn onClick={validate} disabled={busy}>{simple ? 'Check the file' : 'Validate data'}</Btn>
          </div></Fold>
        </Card>
        {simple && !val && !err && pv.fields.every((f: any) => !f.required || map[f.key]) && <Spinner label="Checking your file…" />}
        {val && <Card title={simple ? '3. Result of the check' : '3 · Validation results'}>
          {val.blocking?.length > 0 && <ErrorBox message={val.blocking.join(' ')} />}
          {simple && val.counts?.total_rows != null && <p className="font-display text-[1.6rem] leading-snug text-ink mb-4">{val.counts.rows_added_up ? `${fmt(val.counts.valid_rows)} daily figures are ready.` : `${fmt(val.counts.valid_rows)} of ${fmt(val.counts.total_rows)} rows are ready.`}</p>}
          {val.questions?.length > 0 && <div className="rounded-2xl border border-warn/40 p-4 mb-4"><h3 className="text-sm font-medium text-ink">{wait.length ? `${wait.length} ${wait.length === 1 ? 'question needs' : 'questions need'} your answer` : 'Your answers'}</h3><p className="text-xs text-muted mb-1">These change what the figures mean, so the app does not decide. The results below already use your answers.</p>
            <ul className="divide-y divide-line">{val.questions.map((q: any) => <li key={q.id} className="py-3"><p className={simple ? 'text-[1.0625rem] text-ink' : 'text-sm text-soft'}>{q.what}{q.rows.length > 0 && <span className="text-muted"> Rows {q.rows.slice(0, 5).join(', ')}{q.count > 5 ? ' and more' : ''}.</span>}</p>
              <div className="flex flex-wrap gap-2 mt-2" role="group" aria-label="Answer">{(['yes', 'no'] as const).map(v => <button key={v} aria-pressed={q.answer === v} disabled={busy} onClick={() => answer(q.id, v)} className={`text-left text-sm rounded-xl border px-3 py-2 cursor-pointer disabled:opacity-60 ${q.answer === v ? 'border-accent bg-accent/15 text-ink' : 'border-line text-soft hover:border-accent'}`}>{q[v]}{!q.answer && q.suggest === v && <span className="text-xs text-muted"> (suggested)</span>}</button>)}</div>{!q.must && !q.answer && <p className="text-xs text-muted mt-1">Without an answer: {q.no.charAt(0).toLowerCase() + q.no.slice(1)}.</p>}</li>)}</ul></div>}
          <Notes list={val.notes?.filter((n: string) => !pv.notes?.includes(n))} />
          {val.intake?.left_out > 0 && <p className="text-sm text-warn mb-3">{fmt(val.intake.left_out)} {val.intake.left_out === 1 ? 'row is' : 'rows are'} left out{val.intake.production_left_out >= 0.001 ? `, with ${(val.intake.production_left_out * 100).toFixed(1)}% of the production in this file` : ''}.</p>}
          <Fold simple={simple} title="More about the check">
          {val.unused_columns?.length > 0 && <p className="text-xs text-muted mb-3">Columns that are not used: {val.unused_columns.slice(0, 12).join(', ')}{val.unused_columns.length > 12 ? ' and more' : ''}.</p>}
          {val.counts?.total_rows != null && <div className="grid grid-cols-2 md:grid-cols-5 gap-3 text-sm mb-4">
            {[['Rows read', val.counts.total_rows], ['Valid rows', val.counts.valid_rows], ['Rows with errors', val.counts.rows_with_errors], ['Already in dataset', val.counts.rows_skipped_existing], ['Warnings', val.counts.warnings]].map(([a, b]) =>
              <div key={a as string} className="border border-line rounded-xl px-3 py-2"><div className="text-xs text-muted">{a}</div><div className="text-lg font-semibold">{fmt(b)}</div></div>)}</div>}
          {val.date_range && <p className="text-sm text-soft mb-3">Valid rows span {val.date_range[0]} to {val.date_range[1]}.</p>}
          <div className="grid md:grid-cols-2 gap-4 mb-4">
            <div><div className="text-sm font-medium mb-1 text-good">Can be calculated</div><ul className="text-sm list-disc ml-4">{val.kpi_availability.available.map((k: string) => <li key={k}>{k}</li>)}</ul></div>
            <div><div className="text-sm font-medium mb-1 text-warn">Cannot be calculated from this file</div>{val.kpi_availability.unavailable.length ? <ul className="text-sm list-disc ml-4">{val.kpi_availability.unavailable.map((k: any) => <li key={k.kpi}>{k.kpi} <span className="text-muted">— needs {k.needs.join(', ')}</span></li>)}</ul> : <div className="text-sm text-muted">Nothing is missing.</div>}</div></div>
          {val.quality && <details className="mb-4 rounded-xl border border-line p-3"><summary className="cursor-pointer text-accent text-sm">Data quality check: {val.quality.grade} ({Math.round(val.quality.score)} of 100). See why, and what the data still allows</summary><div className="mt-3"><QualityReport q={val.quality} compact /></div></details>}
          {val.issues?.length > 0 && <><div className="text-sm font-medium mb-1">Issues ({fmt(val.issues_total)}{val.issues_total > val.issues.length ? `, first ${val.issues.length} shown` : ''}). Rows with errors are not imported; warnings are.</div>
            <div className="overflow-auto max-h-72 border border-line rounded-xl"><table className="w-full"><thead><tr><th>Row</th><th>Type</th><th>Field</th><th>Problem</th><th>Value</th></tr></thead>
              <tbody>{val.issues.map((i: any, k: number) => <tr key={k}><td>{i.row ?? 'file'}</td><td><Badge tone={i.severity === 'error' ? 'red' : 'amber'}>{i.severity}</Badge></td><td>{i.field}</td><td>{i.message}</td><td className="text-muted">{i.value}</td></tr>)}</tbody></table></div></>}
          <div className="flex gap-2 mt-3">
            <Btn kind="ghost" onClick={() => download(`/api/uploads/${pv.upload_id}/validation-report?format=csv`, body()).catch(e => setErr(e.message))}><Download size={14} />Validation report (CSV)</Btn>
            <Btn kind="ghost" onClick={() => download(`/api/uploads/${pv.upload_id}/validation-report?format=xlsx`, body()).catch(e => setErr(e.message))}><Download size={14} />Excel</Btn></div></Fold>
        </Card>}
        {val?.can_import && <Card title={simple ? '4. Save it' : '4 · Confirm and import'}>
          <div className="grid md:grid-cols-3 gap-3 text-sm">
            {!opts.append && <label className="flex flex-col gap-1 text-xs text-muted">{simple ? 'Give it a name' : 'Dataset name'}<Input value={opts.name} onChange={e => setOpts({ ...opts, name: e.target.value })} /></label>}
            {!simple && <label className="flex flex-col gap-1 text-xs text-muted">Source<Input value={opts.source} onChange={e => setOpts({ ...opts, source: e.target.value })} /></label>}
            <label className="flex flex-col gap-1 text-xs text-muted">{simple ? 'What kind of figures?' : 'Data type'}<Select value={opts.type} onChange={e => setOpts({ ...opts, type: e.target.value })}><option value="actual">{simple ? 'Real company figures' : 'Actual company data'}</option><option value="simulated">{simple ? 'Practice figures' : 'Simulated'}</option></Select></label>
          </div>
          <p className="text-sm text-soft mt-3">{fmt(val.counts.valid_rows)} valid rows will be imported. {simple ? 'Nothing you added before is changed.' : 'Previous uploads are never overwritten; every record keeps a link to this upload.'}</p>
          <div className="mt-3"><Btn onClick={doImport} disabled={busy || wait.length > 0 || (!opts.append && !opts.name.trim())}>{simple ? 'Save' : `Import ${fmt(val.counts.valid_rows)} records`}</Btn>{wait.length > 0 && <span className="text-xs text-warn ml-3">Answer the questions above first.</span>}</div>
        </Card>}
      </>}
    </div>)
}

function DatasetQuality() {
  const { datasetId, dataset } = useApp()
  const q = useFetch<any>(datasetId ? `/api/datasets/${datasetId}/quality` : null)
  if (q.error) return <ErrorBox message={q.error} />
  if (!q.data) return <Spinner label="Checking the dataset…" />
  return <div><p className="text-sm text-muted mb-4">Quality check of <b className="text-ink">{dataset?.name}</b>: what is missing, what looks odd, and what you can still conclude from it.</p><QualityReport q={q.data} /></div>
}

export default function DataManagement() {
  const { datasets, datasetId, setDatasetId, refreshDatasets } = useApp()
  const up = useFetch<any[]>('/api/uploads')
  const [params] = useSearchParams(), [tab, setTab] = useState(({ reasons: 'Stoppages, orders, quality', business: 'Sales, stock and readings' } as any)[params.get('tab') ?? ''] ?? 'Production data'), simple = usePrefs().view === 'simple', only = simple && !!params.get('tab'), [n, setN] = useState(0)
  return (
    <div>
      {only && <Back to="/add" />}<h1 className="font-display text-[2rem] leading-tight text-ink mb-4">{simple ? 'Add your records' : 'Data Management'}</h1>
      {!only && <Tabs tabs={['Production data', 'Stoppages, orders, quality', 'Sales, stock and readings', 'Versions', 'Datasets', 'Data quality', 'Upload history']} value={tab} onChange={setTab} />}
      {tab === 'Sales, stock and readings' && <BusinessData first={params.get('tab') === 'business' ? params.get('kind') ?? undefined : undefined} onDone={() => { refreshDatasets(); up.reload() }} />}
      {tab === 'Stoppages, orders, quality' && <><BusinessData group="reasons" first={['downtime', 'deliveries', 'inspections'].includes(params.get('kind') ?? '') ? params.get('kind')! : undefined} onDone={() => { refreshDatasets(); up.reload(); setN(n + 1) }} /><ImportHistory stamp={n} /></>}
      {tab === 'Versions' && <Versions />}
      {tab === 'Production data' && <Wizard onDone={() => { refreshDatasets(); up.reload() }} />}
      {tab === 'Datasets' && <Card><table className="w-full"><thead><tr><th>Name</th><th>Type</th><th>Source</th><th>Records</th><th>Period</th><th>Created</th><th></th></tr></thead>
        <tbody>{datasets.map(d => <tr key={d.id}><td className="font-medium">{d.name}</td><td><Badge tone={d.data_type === 'simulated' ? 'amber' : 'green'}>{d.data_type}</Badge></td><td>{d.source}</td><td>{fmt(d.record_count)}</td><td>{d.date_min} → {d.date_max}</td>
          <td className="text-muted">{d.created_at?.slice(0, 10)}</td><td>{d.id === datasetId ? <Badge tone="navy">In use</Badge> : <Btn kind="ghost" onClick={() => setDatasetId(d.id)}>Analyse this</Btn>}</td></tr>)}</tbody></table></Card>}
      {tab === 'Data quality' && <DatasetQuality />}
      {tab === 'Upload history' && <Card>{up.loading ? <Spinner /> : up.error ? <ErrorBox message={up.error} /> : !up.data?.length ? <p className="text-sm text-muted">No files uploaded yet. The demo datasets were generated by the seed script.</p> :
        <table className="w-full"><thead><tr><th>#</th><th>File</th><th>Uploaded</th><th>Status</th><th>Rows</th><th>Imported</th><th>Skipped</th><th>Dataset</th></tr></thead>
          <tbody>{up.data.map(u => <tr key={u.id}><td>{u.id}</td><td>{u.file_name}{u.sheet ? <span className="text-dim"> · {u.sheet}</span> : ''}</td><td>{u.uploaded_at.slice(0, 16).replace('T', ' ')}</td>
            <td><Badge tone={u.status === 'imported' ? 'green' : u.status === 'failed' ? 'red' : 'slate'}>{u.status}</Badge></td><td>{fmt(u.row_count)}</td><td>{fmt(u.imported_count)}</td><td>{fmt(u.skipped_count)}</td><td>{u.dataset_id ?? '–'}</td></tr>)}</tbody></table>}</Card>}
    </div>)
}
