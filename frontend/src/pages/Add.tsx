import { Link } from 'react-router-dom'
import { Boxes, Factory, Leaf, PackageCheck, ShieldCheck, ShoppingBag, Truck, Users, Wrench } from 'lucide-react'
import { useWords } from '../prefs'
import { PageTitle } from '../components/page'

const KINDS: [string, any, string, string, string, string][] = [
  ['/data?tab=production', Factory, 'Daily Production', 'रोज़ का उत्पादन', 'What each plant made each day', 'हर प्लांट ने हर दिन क्या बनाया'],
  ['/data?tab=reasons&kind=downtime', Wrench, 'Machine Stops', 'मशीन रुकना', 'When a machine stopped, and why', 'मशीन कब और क्यों रुकी'],
  ['/data?tab=reasons&kind=deliveries', Truck, 'Orders', 'ऑर्डर', 'Promised and real delivery dates', 'वादे की और असली तारीख'],
  ['/data?tab=reasons&kind=inspections', ShieldCheck, 'Quality Checks', 'क्वालिटी जाँच', 'What was rejected, and why', 'क्या रिजेक्ट हुआ और क्यों'],
  ['/data?tab=business&kind=sales', ShoppingBag, 'Sales', 'बिक्री', 'What customers bought', 'ग्राहकों ने क्या खरीदा'],
  ['/data?tab=business&kind=stock', Boxes, 'Stock', 'स्टॉक', 'What is in the store today', 'आज गोदाम में क्या है'],
  ['/data?tab=business&kind=purchases', PackageCheck, 'Purchases', 'खरीद', 'What you ordered from suppliers', 'सप्लायर से क्या मँगाया'],
  ['/data?tab=business&kind=workforce', Users, 'Cost of People', 'लोगों का खर्च', 'Monthly totals, no names', 'महीने का जोड़, बिना नाम'],
  ['/data?tab=business&kind=environment', Leaf, 'Energy and Water', 'बिजली और पानी', 'Meter readings', 'मीटर रीडिंग'],
]
export default function Add() {
  const { lang, t } = useWords(), hi = lang === 'hi'
  return <div><PageTitle extra={t('add_s')}>{t('add_t')}</PageTitle>{lang === 'hi' && <p className="text-soft mb-5">{t('en_only')}</p>}
    <ul className="grid sm:grid-cols-2 lg:grid-cols-3 gap-4">{KINDS.map(([to, I, a, b, c, d]) => <li key={to}><Link to={to} className="press group glass rounded-panel p-6 block h-full"><I size={28} strokeWidth={1.8} className="text-brand" aria-hidden /><span className="block font-display text-section text-ink mt-4">{hi ? b : a}</span><span className="block text-soft mt-1 reveal">{hi ? d : c}</span></Link></li>)}</ul></div>
}
