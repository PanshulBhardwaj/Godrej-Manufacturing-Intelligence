import { Prefs, setPrefs, usePrefs } from '../prefs'

/** One choice of how the app looks for this person, kept in this browser. */
export function Pick<K extends keyof Prefs>({ k, label, xs }: { k: K; label: string; xs: [Prefs[K], string][] }) {
  const p = usePrefs()
  return <div role="group" aria-label={label}><p className="text-xs text-muted mb-1.5">{label}</p><div className="flex gap-1 rounded-xl bg-track p-1">{xs.map(([v, l]) => <button key={v} type="button" aria-pressed={p[k] === v} onClick={() => setPrefs({ [k]: v })} className={`press flex-1 rounded-lg px-3 py-2 text-sm cursor-pointer ${p[k] === v ? 'bg-surface text-brand font-semibold shadow-sm' : 'text-soft hover:text-ink'}`}>{l}</button>)}</div></div>
}
