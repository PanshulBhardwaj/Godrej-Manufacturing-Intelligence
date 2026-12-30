import { Link, useParams } from 'react-router-dom'
import { ArrowRight } from 'lucide-react'
import { useApp } from '../ctx'
import { AREA, areaWord, Back, Lamp, LampWord, Listen } from '../components/simple'
import { PageTitle } from '../components/page'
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
  if (p) return <div><Back to="/my-plants">{t('plants')}</Back>
    <header className="flex flex-wrap items-center gap-5 mb-7"><Lamp l={p.light} big /><div className="flex-1 min-w-[12rem]"><h1 className="font-display text-title text-ink">{shortPlant(p.name)}</h1><p className="text-lg"><LampWord l={p.light} /></p></div><Listen text={[`${shortPlant(p.name)}. ${t(p.light)}`, ...p.areas.filter((a: any) => a.text).map((a: any) => a.text)]} /></header>
    <ul className="glass rounded-panel divide-y divide-line overflow-hidden">{p.areas.map((a: any) => { const I = AREA[a.area], none = a.light === 'none', row = <><I size={24} className="text-soft shrink-0" aria-hidden /><span className="flex-1 min-w-0"><span className="block text-muted">{t(areaWord(a.area))}</span><span className="block text-[1.08rem] font-medium text-ink">{none ? t('none') : a.text}</span>{a.others_text && <span className="block text-muted">{a.others_text}</span>}</span><Lamp l={a.light} /><span className="sr-only">{t(a.light)}</span></>
      return <li key={a.area}>{none ? <div className="flex items-center gap-4 px-5 py-5">{row}</div> : <Link to={`/problems/${p.id}/${a.area}`} className="press flex items-center gap-4 px-5 py-5 hover:bg-brand/5">{row}<ArrowRight size={18} className="text-dim shrink-0" /></Link>}</li> })}</ul>
    <Link to={`/plants/${p.id}`} className="inline-block link text-lg mt-5 py-2">{t('details')}</Link></div>
  return <div><PageTitle>{t('plants_t')}</PageTitle>
    <ul className="glass rounded-panel divide-y divide-line overflow-hidden">{d.plants.map((x: any) => <li key={x.id}><Link to={`/my-plants/${x.id}`} className="press hover:bg-brand/[.05] px-5 xl:px-7 py-5 flex flex-wrap lg:flex-nowrap items-center gap-x-6 gap-y-4"><span className="lg:w-72 flex items-center gap-4 max-lg:flex-1"><Lamp l={x.light} big /><span><span className="block font-display text-section text-ink">{shortPlant(x.name)}</span><LampWord l={x.light} /></span></span>
      <span className="grid grid-cols-5 gap-2 flex-1 max-lg:order-last max-lg:basis-full">{x.areas.map((a: any) => <span key={a.area} className="flex flex-col xl:flex-row xl:justify-start items-center gap-1.5 xl:gap-2.5 text-center text-xs xl:text-sm text-soft"><Lamp l={a.light} />{t(areaWord(a.area))}<span className="sr-only">: {t(a.light)}</span></span>)}</span><ArrowRight size={18} strokeWidth={1.7} className="text-dim shrink-0" aria-hidden /></Link></li>)}</ul></div>
}
