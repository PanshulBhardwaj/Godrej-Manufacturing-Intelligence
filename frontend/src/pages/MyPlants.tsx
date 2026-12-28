import { Link, useParams } from 'react-router-dom'
import { ArrowRight } from 'lucide-react'
import { useApp } from '../ctx'
import { AREA, areaWord, Back, Lamp, LampWord, Listen } from '../components/simple'
import { ErrorBox, Spinner } from '../components/ui'
import { useWords } from '../prefs'
import { shortPlant, useFetch } from '../lib'

export default function MyPlants() {
  const { id } = useParams(), { datasetId } = useApp(), { lang, t } = useWords()
  const { data: d, error } = useFetch<any>(datasetId ? `/api/simple?dataset_id=${datasetId}&lang=${lang}` : null)
  if (error) return <ErrorBox message={error} />
  if (!d) return <Spinner />
  const p = id ? d.plants.find((x: any) => String(x.id) === id) : null
  if (id && !p) return <><Back to="/my-plants" /><p className="text-soft">{t('none')}</p></>
  if (p) return <div className="max-w-4xl mx-auto"><Back to="/my-plants">{t('plants')}</Back>
    <header className="flex flex-wrap items-center gap-5 mb-7"><Lamp l={p.light} big /><div className="flex-1 min-w-[12rem]"><h1 className="font-display text-[2.4rem] md:text-[3rem] leading-tight text-ink">{shortPlant(p.name)}</h1><p className="text-lg"><LampWord l={p.light} /></p></div><Listen text={[`${shortPlant(p.name)}. ${t(p.light)}`, ...p.areas.filter((a: any) => a.text).map((a: any) => a.text)]} /></header>
    <ul className="glass rounded-[1.75rem] divide-y divide-white/10 overflow-hidden">{p.areas.map((a: any) => { const I = AREA[a.area], none = a.light === 'none', row = <><I size={24} className="text-soft shrink-0" aria-hidden /><span className="flex-1 min-w-0"><span className="block text-muted">{t(areaWord(a.area))}</span><span className="block text-xl text-ink">{none ? t('none') : a.text}</span>{a.others_text && <span className="block text-muted">{a.others_text}</span>}</span><Lamp l={a.light} /><span className="sr-only">{t(a.light)}</span></>
      return <li key={a.area}>{none ? <div className="flex items-center gap-4 px-5 py-5">{row}</div> : <Link to={`/problems/${p.id}/${a.area}`} className="press flex items-center gap-4 px-5 py-5 hover:bg-white/5">{row}<ArrowRight size={18} className="text-dim shrink-0" /></Link>}</li> })}</ul>
    <Link to={`/plants/${p.id}`} className="inline-block text-accent text-lg mt-5 py-2">{t('details')}</Link></div>
  return <div className="max-w-5xl mx-auto"><h1 className="font-display text-[2.2rem] md:text-[3rem] leading-tight text-ink mb-6">{t('plants_t')}</h1>
    <ul className="grid sm:grid-cols-2 gap-4">{d.plants.map((x: any) => <li key={x.id}><Link to={`/my-plants/${x.id}`} className="press glass rounded-[1.75rem] p-6 block h-full"><span className="flex items-center gap-4"><Lamp l={x.light} big /><span><span className="block font-display text-[1.8rem] leading-tight text-ink">{shortPlant(x.name)}</span><LampWord l={x.light} /></span></span>
      <span className="mt-5 grid grid-cols-5 gap-2">{x.areas.map((a: any) => <span key={a.area} className="flex flex-col items-center gap-1.5 text-center text-xs text-soft"><Lamp l={a.light} />{t(areaWord(a.area))}<span className="sr-only">: {t(a.light)}</span></span>)}</span></Link></li>)}</ul></div>
}
