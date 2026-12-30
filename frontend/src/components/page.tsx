import { ReactNode } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { helpFor, WORDS } from '../help'
import { nameOf, useWords } from '../prefs'
import { tcn } from '../lib'
import { useMe } from './session'
import { Info } from './info'

/** What a page is for and how to use it, behind the ⓘ of its heading. */
export function PageInfo({ extra }: { extra?: ReactNode }) {
  const { pathname } = useLocation(), me = useMe(), h = helpFor(pathname)
  if (!h) return extra ? <Info>{extra}</Info> : null
  const next = (h.next ?? []).filter(([to]) => me.pages.some(p => to.startsWith(p)))
  return <Info label="About this page" wide><p className="font-semibold text-ink">What It Does</p><p className="mt-1">{h.what}</p>{extra && <div className="mt-1.5">{extra}</div>}
    <p className="font-semibold text-ink mt-3">How to Use It</p><ol className="mt-1 list-decimal ml-4 space-y-1">{h.steps.map(s => <li key={s}>{s}</li>)}</ol>
    {h.words.length > 0 && <details className="mt-3"><summary className="link cursor-pointer inline-block">Words on This Page</summary><dl className="mt-1.5 space-y-1.5">{h.words.map(k => <div key={k}><dt className="text-ink font-medium inline">{WORDS[k][0]}: </dt><dd className="inline">{WORDS[k][1]}</dd></div>)}</dl></details>}
    {next.length > 0 && <p className="mt-3 flex flex-wrap gap-x-4 gap-y-1">{next.map(([to, l]) => <Link key={to} to={to} className="link">{l}</Link>)}</p>}</Info>
}

/** The heading of a page: its name, the ⓘ, and on the right whatever belongs to the whole page. */
export const PageTitle = ({ children, extra, right, className = 'mb-5' }: { children?: ReactNode; extra?: ReactNode; right?: ReactNode; className?: string }) => {
  const { pathname } = useLocation(), { lang } = useWords()
  return <div data-title className={`flex flex-wrap items-center gap-x-4 gap-y-3 ${className}`}><div className="flex items-center gap-1.5 min-w-0"><h1 className="font-display text-title text-ink">{tcn(children ?? nameOf(pathname, lang))}</h1><PageInfo extra={extra} /></div>{right && <div className="ml-auto flex flex-wrap items-center gap-2">{right}</div>}</div>
}
/** A heading inside a page, with its explanation behind the ⓘ instead of below it. */
export const Heading = ({ children, info, right, className = 'text-section' }: { children: ReactNode; info?: ReactNode; right?: ReactNode; className?: string }) => <div className="flex items-center gap-1.5"><h2 className={`font-display text-ink ${className}`}>{tcn(children)}</h2>{info && <Info>{info}</Info>}{right && <div className="ml-auto">{right}</div>}</div>
