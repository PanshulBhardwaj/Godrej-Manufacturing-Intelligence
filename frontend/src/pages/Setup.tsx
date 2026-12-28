import { FormEvent, useEffect, useMemo, useState } from 'react'
import { useSearchParams, Link } from 'react-router-dom'
import { Check, CircleDashed, Download, FileUp, Pencil, Plus, Trash2, TriangleAlert } from 'lucide-react'
import { useApp } from '../ctx'
import { useMe } from '../components/session'
import { Badge, Btn, Card, Drawer, Empty, ErrorBox, Field, Input, Select, Spinner, Tabs } from '../components/ui'
import { api, day, download, fmt, useFetch, when } from '../lib'

const TABS = ['Progress', 'Lists', 'Rules', 'History']
const ELSE: Record<string, [string, string]> = { plants: ['/master', 'Plants and products'], logistics: ['/logistics', 'Pricing and freight'], prices: ['/logistics', 'Pricing and freight'], orders: ['/allocation?tab=saved', 'Orders'], calendar: ['/settings', 'Settings'] }
const REF: Record<string, string> = { line: 'lines', shift: 'shifts', material: 'materials', recipe: 'recipes' }

function Progress({ d, go, reload, may }: any) {
  const [busy, setBusy] = useState(false), [err, setErr] = useState('')
  const example = async (on: boolean) => { setBusy(true); setErr(''); try { await api(`/api/setup-example?dataset_id=${d.dataset.id}`, { method: on ? 'POST' : 'DELETE' }); reload() } catch (e: any) { setErr(e.message) } finally { setBusy(false) } }
  const open = (k: string) => ELSE[k] ? <Link className="text-accent underline underline-offset-4" to={ELSE[k][0]}>Open {ELSE[k][1]}</Link> : <button type="button" className="text-accent cursor-pointer" onClick={() => go(k)}>Open the list</button>
  return <div className="space-y-5">{err && <ErrorBox message={err} />}
    <Card title={`${d.percent}% of the set-up is there`}><div className="h-2.5 rounded-full bg-white/10 overflow-hidden" role="progressbar" aria-valuenow={d.percent} aria-valuemin={0} aria-valuemax={100} aria-label="Set-up progress"><div className="h-full bg-gradient-to-r from-[#7c5cff] to-[#4dc3ff]" style={{ width: `${d.percent}%` }} /></div>
      <p className="text-sm text-soft mt-3">This counts how many of the parts below are filled in, each with the same weight. It says how complete the data is, not how good. The app works without them: plans then use daily figures and say what was not checked.</p>
      {may && d.example_possible && <div className="mt-4 flex flex-wrap items-center gap-3"><Btn kind="ghost" disabled={busy} onClick={() => example(!d.example_loaded)}>{d.example_loaded ? 'Remove the example set-up' : 'Load an example set-up'}</Btn><span className="text-sm text-muted">{d.example_loaded ? 'Made-up lines, shifts, recipes, stock and people are switched on for the demo plants.' : 'Made-up lines, shifts, recipes, stock and people for the demo plants, to try it out. It can be removed again.'}</span></div>}</Card>
    <Card title="For the whole company"><ul className="grid md:grid-cols-2 gap-4">{d.company.map((c: any) => <Part key={c.key} x={{ ...c, done: +c.complete, total: 1 }}>{open(c.list)}</Part>)}</ul></Card>
    {d.plants.map((p: any) => <Card key={p.plant_id} title={p.plant} action={<span className="text-sm text-soft">Planned: {p.level.toLowerCase()} <Badge tone={p.percent === 100 ? 'green' : 'amber'}>{p.complete} of {p.of} parts</Badge></span>}><ul className="grid md:grid-cols-2 gap-4">{p.parts.map((x: any) => <Part key={x.key} x={x}>{open(x.list)}</Part>)}</ul></Card>)}
  </div>
}
const Part = ({ x, children }: any) => <li className="flex gap-3 text-sm">{x.complete ? <Check size={18} className="text-good shrink-0 mt-0.5" aria-label="Complete" /> : x.done > 0 ? <TriangleAlert size={18} className="text-warn shrink-0 mt-0.5" aria-label="Partly there" /> : <CircleDashed size={18} className="text-muted shrink-0 mt-0.5" aria-label="Missing" />}
  <div><p className="text-ink">{x.title}{x.total > 1 && !x.complete && <span className="text-muted"> {x.done} of {x.total}</span>}</p>{!x.complete && <p className="text-soft">{x.missing}{x.needed_for && <span className="text-muted"> Needed for: {x.needed_for.charAt(0).toLowerCase() + x.needed_for.slice(1)}.</span>} {children}</p>}</div></li>

/** One form for every list, drawn from the same table of fields the server checks with. */
function Form({ list, row, refs, ds, done, close }: any) {
  const [v, setV] = useState<Record<string, string>>(() => Object.fromEntries(list.fields.map((f: any) => { const x = row ? row[f.name] : f.default; return [f.name, x == null ? '' : typeof x === 'boolean' ? x ? 'yes' : 'no' : f.type === 'datetime' ? String(x).replace(' ', 'T') : String(x)] }))), [errs, setErrs] = useState<Record<string, string>>({}), [err, setErr] = useState(''), [busy, setBusy] = useState(false)
  const save = async (e: FormEvent) => { e.preventDefault(); setBusy(true); setErrs({}); setErr('')
    try { await api(`/api/setup/${list.key}${row ? `/${row.id}` : ''}?dataset_id=${ds}`, { method: row ? 'PUT' : 'POST', body: Object.fromEntries(list.fields.filter((f: any) => !row?.hidden?.includes(f.name)).map((f: any) => [f.name, v[f.name] === '' ? null : v[f.name]])) }); done() }
    catch (x: any) { if (x.details?.fields) setErrs(x.details.fields); else setErr(x.message) } finally { setBusy(false) } }
  const set = (k: string) => (e: any) => setV({ ...v, [k]: e.target.value })
  return <form onSubmit={save} className="space-y-4" noValidate>{err && <ErrorBox message={err} />}
    {list.fields.filter((f: any) => !row?.hidden?.includes(f.name)).map((f: any) => { const id = `f-${f.name}`, p = { id, value: v[f.name], onChange: set(f.name), className: 'w-full', 'aria-invalid': !!errs[f.name], 'aria-describedby': errs[f.name] ? `${id}-err` : f.help ? `${id}-help` : undefined }
      const opts: [string, string][] | null = f.type === 'choice' ? f.options.map((o: string) => [o, o]) : f.type === 'bool' ? [['yes', 'Yes'], ['no', 'No']] : refs[f.type] ?? null
      return <Field key={f.name} id={id} label={f.label + (f.required ? ' (required)' : '')} help={f.help} error={errs[f.name]}>{opts ? <Select {...p}>{(!f.required || !v[f.name]) && f.type !== 'choice' && f.type !== 'bool' && <option value="">{f.required ? 'Choose' : 'None'}</option>}{opts.map(([a, b]) => <option key={a} value={a}>{b}</option>)}</Select>
        : <Input {...p} type={f.type === 'date' ? 'date' : f.type === 'datetime' ? 'datetime-local' : f.type === 'time' ? 'time' : 'text'} inputMode={['number', 'int', 'percent'].includes(f.type) ? 'decimal' : undefined} />}</Field> })}
    <div className="flex gap-3 pt-2"><Btn type="submit" disabled={busy}>{row ? 'Save changes' : 'Add'}</Btn><Btn kind="ghost" onClick={close}>Cancel</Btn></div></form>
}

function Import({ list, ds, done }: any) {
  const [file, setFile] = useState<File | null>(null), [r, setR] = useState<any>(null), [err, setErr] = useState(''), [busy, setBusy] = useState(false), [ok, setOk] = useState('')
  const send = async (f: File, save: boolean) => { setBusy(true); setErr(''); const form = new FormData(); form.append('file', f); form.append('save', String(save))
    try { const x = await api(`/api/setup/${list.key}/file?dataset_id=${ds}`, { form }); if (save) { setOk(`Imported: ${x.new} new, ${x.changed} changed, ${x.same} the same as before.`); setR(null); setFile(null); done() } else setR(x) } catch (e: any) { setErr(e.message); setR(null) } finally { setBusy(false) } }
  return <div className="space-y-4 text-sm"><p className="text-soft">1. Get the template. 2. Fill it in. 3. Choose the file. The app checks every row and shows what would change. Nothing is saved before you confirm.</p>
    <div className="flex flex-wrap gap-3"><Btn kind="ghost" onClick={() => download(`/api/setup/${list.key}/template?format=xlsx`, undefined, `${list.key}-template.xlsx`)}><Download size={15} aria-hidden />Template for Excel</Btn><Btn kind="ghost" onClick={() => download(`/api/setup/${list.key}/template?format=csv`, undefined, `${list.key}-template.csv`)}><Download size={15} aria-hidden />Template as CSV</Btn></div>
    <label className="block text-muted">File to import<input type="file" accept=".csv,.xlsx" className="block mt-1.5 text-ink" onChange={e => { const f = e.target.files?.[0] ?? null; setFile(f); setOk(''); if (f) send(f, false) }} /></label>
    {busy && <Spinner label="Checking the file" />}{err && <ErrorBox message={err} />}{ok && <p role="status" className="text-good">{ok}</p>}
    {r && <div aria-live="polite"><p className="text-ink text-base">{r.rows} rows: {r.new} new, {r.changed} changed, {r.same} the same{r.error_count ? `, ${r.error_count} values to correct` : ''}.</p>{r.ignored_columns.length > 0 && <p className="text-warn mt-1">These columns are not used: {r.ignored_columns.join(', ')}.</p>}
      {r.error_count > 0 ? <><table className="w-full mt-3"><thead><tr><th>Row</th><th>Column</th><th>What to correct</th></tr></thead><tbody>{r.errors.slice(0, 50).map((e: any, i: number) => <tr key={i}><td>{e.row}</td><td>{e.column}</td><td>{e.text}</td></tr>)}</tbody></table><p className="text-soft mt-3">Correct the file and choose it again. Nothing was saved.</p></>
        : r.new + r.changed > 0 ? <div className="mt-4"><Btn disabled={busy || !file} onClick={() => file && send(file, true)}>Import {r.new + r.changed} rows</Btn></div> : <p className="text-soft mt-2">There is nothing to change.</p>}</div>}</div>
}

const WEEK = 'Mon Tue Wed Thu Fri Sat Sun'
export const shortDays = (x: string) => { const d = x.split(' '); return d.length > 2 && WEEK.includes(x) ? `${d[0]} to ${d[d.length - 1]}` : d.join(', ') }
const show = (r: any, f: any) => { const x = r.say[f.name] ?? r[f.name]; return r.hidden?.includes(f.name) ? 'hidden' : x == null || x === '' ? '–' : typeof x === 'boolean' ? x ? 'Yes' : 'No' : f.type === 'date' ? day(x) : f.type === 'days' ? shortDays(x) : ['number', 'int', 'percent'].includes(f.type) ? fmt(x, Number.isInteger(x) ? 0 : 2) : String(x) }

function Lists({ d, k, go, ds, may, reload, tell }: any) {
  const list = d.lists.find((l: any) => l.key === k) ?? d.lists[0], { plants, products } = useApp(), [edit, setEdit] = useState<any>(null), [n, setN] = useState(0), [off, setOff] = useState<any>(null), [err, setErr] = useState(''), [q, setQ] = useState('')
  const r = useFetch<any[]>(`/api/setup/${list.key}?dataset_id=${ds}&_=${n}`), need = [...new Set<string>(list.fields.map((f: any) => f.type).filter((t: string) => REF[t]))]
  const a = useFetch<any[]>(need[0] ? `/api/setup/${REF[need[0]]}?dataset_id=${ds}&_=${n}` : null), b = useFetch<any[]>(need[1] ? `/api/setup/${REF[need[1]]}?dataset_id=${ds}&_=${n}` : null)
  const cities = useFetch<any>(list.fields.some((f: any) => f.type === 'city') ? `/api/allocation/options?dataset_id=${ds}` : null)
  const name = (t: string, x: any) => t === 'line' ? `${x.say.plant_id}, ${x.name}` : t === 'shift' ? `${x.say.plant_id}, ${x.name}` : t === 'material' ? `${x.name} (${x.unit})` : `${x.say.product_id ?? x.say.material_id}, ${x.version}`
  const refs = useMemo(() => ({ plant: plants.map((p: any) => [String(p.id), p.name]), product: products.map((p: any) => [String(p.id), p.name]), city: (cities.data?.destinations ?? []).map((c: any) => [String(c.id), c.name]), ...Object.fromEntries(need.map((t, i) => [t, ((i ? b.data : a.data) ?? []).map((x: any) => [String(x.id), name(t, x)])])) }), [plants, products, a.data, b.data, cities.data, list.key])
  useEffect(() => { setQ(''); setErr('') }, [list.key])
  const done = () => { setEdit(null); setN(n + 1); reload(); tell() }
  const remove = async () => { try { await api(`/api/setup/${list.key}/${off.id}?dataset_id=${ds}`, { method: 'DELETE' }); setOff(null); done() } catch (e: any) { setErr(e.message); setOff(null) } }
  const cols = list.fields.filter((f: any) => f.required || (r.data ?? []).some(x => x[f.name] != null && x[f.name] !== '' && x[f.name] !== f.default)).slice(0, 8), rows = (r.data ?? []).filter(x => !q || JSON.stringify([x.say, x]).toLowerCase().includes(q.toLowerCase())), groups = [...new Set<string>(d.lists.map((l: any) => l.group))]
  return <div className="grid lg:grid-cols-[15rem_minmax(0,1fr)] gap-6 items-start">
    <nav aria-label="Set-up lists" className="glass rounded-3xl p-3 max-lg:hidden">
      {groups.map(g => <div key={g} className="mb-3"><p className="text-xs text-muted px-3 py-1.5">{g}</p>{d.lists.filter((l: any) => l.group === g).map((l: any) => <button key={l.key} type="button" aria-current={l.key === list.key} onClick={() => go(l.key)} className={`block w-full text-left rounded-xl px-3 py-2 text-sm cursor-pointer ${l.key === list.key ? 'lens text-ink font-medium' : 'text-soft hover:text-ink'}`}>{l.title}</button>)}</div>)}</nav>
    <label className="lg:hidden text-xs text-muted">List<Select className="w-full mt-1" value={list.key} onChange={e => go(e.target.value)}>{d.lists.map((l: any) => <option key={l.key} value={l.key}>{l.title}</option>)}</Select></label>
    <Card title={list.title} action={may && <span className="flex flex-wrap gap-2"><Btn kind="ghost" onClick={() => setEdit('file')}><FileUp size={15} aria-hidden />Import a file</Btn><Btn onClick={() => setEdit('new')}><Plus size={15} aria-hidden />Add</Btn></span>}>
      <p className="text-sm text-soft mb-4">{list.text}</p>{err && <div className="mb-4"><ErrorBox message={err} /></div>}{r.error && <ErrorBox message={r.error} />}
      {!r.data && !r.error ? <Spinner /> : !r.data?.length ? <Empty title="Nothing here yet" hint={may ? 'Add a record, or import a file made from the template.' : 'Ask an administrator to fill this in.'} /> : <>
        {r.data.length > 8 && <label className="block mb-3"><span className="sr-only">Search this list</span><Input type="search" placeholder="Search this list" className="w-full sm:w-72" value={q} onChange={e => setQ(e.target.value)} /></label>}
        <table className="w-full"><thead><tr>{cols.map((f: any) => <th key={f.name} className={['number', 'int', 'percent'].includes(f.type) ? 'text-right' : ''}>{f.label}</th>)}{may && <th><span className="sr-only">Change</span></th>}</tr></thead>
          <tbody>{rows.slice(0, 200).map(x => <tr key={x.id}>{cols.map((f: any, i: number) => <td key={f.name} className={['number', 'int', 'percent'].includes(f.type) ? 'text-right' : ''}>{show(x, f)}{i === 0 && x.is_demo && <> <Badge tone="amber">Example</Badge></>}</td>)}
            {may && <td className="whitespace-nowrap text-right"><button type="button" aria-label={`Change ${show(x, list.fields[0])}`} onClick={() => setEdit(x)} className="p-2 rounded-full text-soft hover:text-ink cursor-pointer"><Pencil size={15} /></button><button type="button" aria-label={`Remove ${show(x, list.fields[0])}`} onClick={() => setOff(x)} className="p-2 rounded-full text-soft hover:text-bad cursor-pointer"><Trash2 size={15} /></button></td>}</tr>)}</tbody></table>
        {rows.length > 200 && <p className="text-xs text-muted mt-3">The first 200 of {fmt(rows.length)} are shown. Search to find others.</p>}</>}</Card>
    <Drawer open={!!edit} onClose={() => setEdit(null)} title={edit === 'file' ? `Import: ${list.title}` : edit === 'new' ? `Add: ${list.title}` : `Change: ${list.title}`}>{edit === 'file' ? <Import list={list} ds={ds} done={() => { setN(n + 1); reload(); tell() }} /> : edit && <Form key={edit.id ?? 'new'} list={list} row={edit === 'new' ? null : edit} refs={refs} ds={ds} done={done} close={() => setEdit(null)} />}</Drawer>
    <Drawer open={!!off} onClose={() => setOff(null)} title="Remove this record?">{off && <><p className="text-soft">New plans will not use it any more. It stays in the history, and approved orders are not changed.</p><div className="flex gap-3 mt-5"><Btn kind="danger" onClick={remove}>Remove</Btn><Btn kind="ghost" onClick={() => setOff(null)}>Keep it</Btn></div></>}</Drawer></div>
}

function Rules({ d, reload, may }: any) {
  const [m, setM] = useState(d.rules.minimum), [c, setC] = useState(d.rules.changeover_minutes == null ? '' : String(d.rules.changeover_minutes)), [msg, setMsg] = useState(''), [err, setErr] = useState('')
  const save = async (e: FormEvent) => { e.preventDefault(); setErr(''); setMsg(''); try { await api('/api/setup-rules', { method: 'PUT', body: { minimum: m, ...(c.trim() === '' ? { clear_changeover: true } : { changeover_minutes: Number(c) }) } }); setMsg('Saved. New plans and approvals use these rules.'); reload() } catch (x: any) { setErr(x.message) } }
  return <Card title="Rules for plans and approvals"><form onSubmit={save} className="space-y-6 max-w-2xl text-sm">
    <fieldset disabled={!may}><legend className="text-ink font-medium mb-2">How sure must a plan be before it can be approved?</legend>{[['partial', 'Any plan that is possible', 'What was not checked is named on the plan. This is the start setting.'], ['conditional', 'Only plans where everything was checked', 'It may still rest on a condition, such as a confirmed delivery.'], ['verified', 'Only verified plans', 'Every check was made on your own data, without conditions.']].map(([k, t, s]) => <label key={k} className="flex gap-3 py-2 cursor-pointer"><input type="radio" name="min" className="mt-1" checked={m === k} onChange={() => setM(k)} /><span><span className="text-ink">{t}</span><span className="block text-muted">{s}</span></span></label>)}</fieldset>
    <Field id="chg" label="Minutes for a changeover that is not in the list" help="Leave it empty if you do not know. The plan then says that changeover times are missing."><Input id="chg" inputMode="decimal" disabled={!may} value={c} onChange={e => setC(e.target.value)} className="w-40" /></Field>
    {err && <ErrorBox message={err} />}{msg && <p role="status" className="text-good">{msg}</p>}{may && <Btn type="submit">Save</Btn>}</form></Card>
}

const WORD: Record<string, string> = { setup_added: 'Added', setup_changed: 'Changed', setup_switched_off: 'Removed', setup_imported: 'Imported', setup_rules: 'Rules changed', setup_example_added: 'Example loaded', setup_example_removed: 'Example removed' }
function History() {
  const r = useFetch<any[]>('/api/setup-history')
  if (r.error) return <ErrorBox message={r.error} />
  if (!r.data) return <Spinner />
  const diff = (e: any) => e.before && e.after ? Object.keys(e.after).filter(k => String(e.before[k] ?? '') !== String(e.after[k] ?? '')).map(k => `${k.replace(/_id$/, '').replace(/_/g, ' ')}: ${e.before[k] ?? 'empty'} → ${e.after[k] ?? 'empty'}`).join('; ') : e.file ? `${e.file}: ${e.new} new, ${e.changed} changed` : ''
  return <Card title="Who changed what">{!r.data.length ? <Empty title="No changes yet" /> : <table className="w-full"><thead><tr><th>When</th><th>Who</th><th>What</th><th>List</th><th>Old and new</th></tr></thead><tbody>{r.data.map(e => <tr key={e.id}><td className="whitespace-nowrap">{when(e.at)}</td><td>{e.by === 'anonymous' ? 'Local user' : e.by}</td><td>{WORD[e.action] ?? e.action}</td><td>{e.title ?? '–'}</td><td className="text-soft">{diff(e)}</td></tr>)}</tbody></table>}</Card>
}

/** Everything the company has to tell the app, what is still missing, and what that means for the plans. */
export default function Setup() {
  const { datasetId } = useApp(), me = useMe(), may = me.actions.includes('edit_master'), [p, setP] = useSearchParams(), [n, setN] = useState(0), [hit, setHit] = useState<number | null>(null)
  const r = useFetch<any>(datasetId ? `/api/setup?dataset_id=${datasetId}&_=${n}` : null), [d, setD] = useState<any>(null), tab = p.get('list') ? 'Lists' : TABS.find(t => t.toLowerCase() === p.get('tab')) ?? 'Progress'
  useEffect(() => { if (r.data) setD(r.data) }, [r.data])
  const tell = () => api(`/api/schedule/conflicts?dataset_id=${datasetId}`).then(x => setHit(new Set(x.conflicts.map((c: any) => c.order_id)).size)).catch(() => setHit(null))
  return <div><h1 className="font-display text-[2.4rem] leading-tight mb-1">Set-up</h1><p className="text-soft mb-6">Lines, shifts, materials and people of your company. The more is filled in, the more a plan can check.</p>
    <Tabs tabs={TABS} value={tab} onChange={t => setP(t === 'Progress' ? {} : { tab: t.toLowerCase() }, { replace: true })} />
    {hit != null && hit > 0 && <p role="status" className="mb-5 rounded-2xl border border-warn/45 bg-warn/10 p-4 text-sm text-warn">After this change, {hit} approved {hit === 1 ? 'order no longer fits' : 'orders no longer fit'}. Nothing was moved. <Link className="underline" to="/schedule?tab=problems">See which</Link></p>}
    {r.error ? <ErrorBox message={r.error} /> : !d ? <Spinner /> : tab === 'Lists' ? <Lists d={d} k={p.get('list')} go={(k: string) => setP({ list: k }, { replace: true })} ds={datasetId} may={may} reload={() => setN(n + 1)} tell={tell} /> : tab === 'Rules' ? <Rules key={JSON.stringify(d.rules)} d={d} may={may} reload={() => setN(n + 1)} /> : tab === 'History' ? <History /> : <Progress d={d} may={may} go={(k: string) => setP({ list: k })} reload={() => setN(n + 1)} />}</div>
}
