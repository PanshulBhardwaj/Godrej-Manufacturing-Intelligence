import { Link } from 'react-router-dom'
import { Boxes, Factory, Leaf, PackageCheck, ShieldCheck, ShoppingBag, Truck, Users, Wrench } from 'lucide-react'
import { useWords } from '../prefs'

const KINDS: [string, any, string, string, string, string][] = [
  ['/data?tab=production', Factory, 'Daily production', 'रोज़ का उत्पादन', 'What each plant made each day', 'हर प्लांट ने हर दिन क्या बनाया'],
  ['/data?tab=reasons&kind=downtime', Wrench, 'Machine stops', 'मशीन रुकना', 'When a machine stopped, and why', 'मशीन कब और क्यों रुकी'],
  ['/data?tab=reasons&kind=deliveries', Truck, 'Orders', 'ऑर्डर', 'Promised and real delivery dates', 'वादे की और असली तारीख'],
  ['/data?tab=reasons&kind=inspections', ShieldCheck, 'Quality checks', 'क्वालिटी जाँच', 'What was rejected, and why', 'क्या रिजेक्ट हुआ और क्यों'],
  ['/data?tab=business&kind=sales', ShoppingBag, 'Sales', 'बिक्री', 'What customers bought', 'ग्राहकों ने क्या खरीदा'],
  ['/data?tab=business&kind=stock', Boxes, 'Stock', 'स्टॉक', 'What is in the store today', 'आज गोदाम में क्या है'],
  ['/data?tab=business&kind=purchases', PackageCheck, 'Purchases', 'खरीद', 'What you ordered from suppliers', 'सप्लायर से क्या मँगाया'],
  ['/data?tab=business&kind=workforce', Users, 'Cost of people', 'लोगों का खर्च', 'Monthly totals, no names', 'महीने का जोड़, बिना नाम'],
  ['/data?tab=business&kind=environment', Leaf, 'Energy and water', 'बिजली और पानी', 'Meter readings', 'मीटर रीडिंग'],
]
export default function Add() {
  const { lang, t } = useWords(), hi = lang === 'hi'
  return <div className="max-w-5xl mx-auto"><h1 className="font-display text-[2.2rem] md:text-[3rem] leading-tight text-ink">{t('add_t')}</h1><p className="text-lg text-soft mt-2 mb-6">{t('add_s')} {t('en_only')}</p>
    <ul className="grid sm:grid-cols-2 lg:grid-cols-3 gap-4">{KINDS.map(([to, I, a, b, c, d]) => <li key={to}><Link to={to} className="press glass rounded-[1.5rem] p-6 block h-full"><I size={30} className="text-accent underline underline-offset-4" aria-hidden /><span className="block font-display text-[1.5rem] text-ink mt-4">{hi ? b : a}</span><span className="block text-soft mt-1">{hi ? d : c}</span></Link></li>)}</ul></div>
}
