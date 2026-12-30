import type { Me } from './components/session'

/** What the first tour says, in the order it is shown. [English, Hindi]; Hindi exists for the simple view.
    A step points at `data-tour` marks in the page, never at a class or a text. The first way whose first mark is on the page is used; a step without any is left out and the count goes down. */
type Two = [string, string]
export type Way = { marks: string[]; title: Two; text: Two; hint: Two }
export type Step = Way & { key: string; top?: boolean; keys?: boolean }

export const WELCOME: Record<'title' | 'text' | 'go' | 'skip' | 'count' | 'count1', Two> = {
  title: ['Welcome to GMI', 'GMI में आपका स्वागत है'], text: ['Discover how to make better manufacturing decisions, identify opportunities and stay ahead of operational problems.', 'जानें कि उत्पादन के बेहतर फ़ैसले कैसे लें, बचत के मौके कैसे पहचानें और समस्याओं से आगे कैसे रहें।'],
  go: ['Show Me Around', 'मुझे दिखाएँ'], skip: ['Skip for Now', 'अभी नहीं'], count: ['{n} quick steps • Less than a minute', '{n} छोटे कदम • एक मिनट से कम'], count1: ['1 quick step • Less than a minute', '1 छोटा कदम • एक मिनट से कम'],
}
export const SAY: Record<'step' | 'skip' | 'back' | 'next' | 'finish' | 'done' | 'again' | 'tour' | 'keys', Two> = {
  step: ['Step {i} of {n}', 'कदम {i} / {n}'], skip: ['Skip Tour', 'टूर छोड़ें'], back: ['Back', 'पीछे'], next: ['Next', 'आगे'], finish: ['Finish Tour', 'टूर पूरा करें'], done: ["You're ready to explore GMI.", 'अब आप GMI इस्तेमाल कर सकते हैं।'], again: ['Replay this tour anytime from your profile.', 'यह टूर आप अपनी प्रोफ़ाइल से कभी भी दोबारा देख सकते हैं।'], tour: ['Tour of GMI', 'GMI का टूर'], keys: ['opens Search', 'से खोज खुलती है'],
}

/** The ways of each step. The last hint of step four follows what the person may really do. */
export function waysOf(me: Pick<Me, 'actions'>): { key: string; top?: boolean; keys?: boolean; ways: Way[] }[] {
  const yes = me.actions.includes('approve_orders')
  return [
    { key: 'plant', ways: [
      { marks: ['recommended-plant', 'why-plant'], title: ['Find the Right Plant', 'सही प्लांट खोजें'], text: ['GMI compares eligible plants and recommends an option based on production costs, available capacity and delivery requirements.', 'GMI योग्य प्लांट की तुलना करता है और बनाने के खर्च, खाली क्षमता और डिलीवरी की ज़रूरत देखकर एक प्लांट सुझाता है।'], hint: ['Select “Why This Plant?” to understand the recommendation.', 'सुझाव का कारण जानने के लिए “यही प्लांट क्यों?” दबाएँ।'] },
      { marks: ['order-form'], title: ['Find the Right Plant', 'सही प्लांट खोजें'], text: ['Choose a product, a quantity, a destination and a deadline. GMI then compares the eligible plants and recommends one.', 'उत्पाद, मात्रा, जगह और तारीख चुनें। फिर GMI योग्य प्लांट की तुलना करके एक सुझाता है।'], hint: ['There is no recommendation to show yet. Select “Find Best Plant” to get one.', 'अभी कोई सुझाव नहीं है। सुझाव के लिए “सही प्लांट खोजें” दबाएँ।'] },
      { marks: ['add-data'], title: ['Start With Your Records', 'अपने रिकॉर्ड से शुरू करें'], text: ['GMI needs production records before it can compare plants. Add an Excel or CSV file here.', 'प्लांट की तुलना के लिए GMI को उत्पादन के रिकॉर्ड चाहिए। यहाँ Excel या CSV फ़ाइल जोड़ें।'], hint: ['The app checks the file before anything is saved.', 'सेव करने से पहले ऐप फ़ाइल की जाँच करता है।'] }] },
    { key: 'savings', ways: [
      { marks: ['estimated-savings'], title: ['Understand Your Potential Savings', 'संभावित बचत समझें'], text: ['See how the recommended option compares with the next best plant, using the estimated delivered cost of each.', 'देखें कि सुझाया गया प्लांट अगले सबसे अच्छे प्लांट से कितना सस्ता है। दोनों का अनुमानित कुल खर्च जोड़ा जाता है।'], hint: ['Estimated savings are separate from actual, finance-verified savings.', 'अनुमानित बचत और वित्त विभाग की जाँची हुई असली बचत अलग-अलग हैं।'] },
      { marks: ['savings-overview'], title: ['Understand Your Potential Savings', 'संभावित बचत समझें'], text: ['Potential savings are what GMI has found. Realised savings are counted only after a result was recorded.', 'संभावित बचत वह है जो GMI ने खोजी है। असली बचत नतीजा दर्ज होने के बाद ही गिनी जाती है।'], hint: ['The two are never added together.', 'दोनों को कभी जोड़ा नहीं जाता।'] }] },
    { key: 'attention', ways: [
      { marks: ['needs-attention'], title: ['Know What Needs Attention', 'जानें किस पर ध्यान देना है'], text: ['Find inventory shortages, operational risks and other important issues that may require your attention.', 'स्टॉक की कमी, काम के जोखिम और दूसरी ज़रूरी बातें यहाँ मिलती हैं।'], hint: ['Open an issue to review its details and available next steps.', 'पूरी जानकारी और अगले कदम के लिए किसी एक को खोलें।'] },
      { marks: ['no-attention'], title: ['Know What Needs Attention', 'जानें किस पर ध्यान देना है'], text: ['Nothing needs your attention right now. Inventory shortages, operational risks and other important issues will appear here.', 'अभी किसी बात पर ध्यान देने की ज़रूरत नहीं है। स्टॉक की कमी, जोखिम और दूसरी ज़रूरी बातें यहाँ दिखेंगी।'], hint: ['Each one comes with its reason and the next step.', 'हर बात के साथ उसका कारण और अगला कदम होता है।'] }] },
    { key: 'review', ways: [
      { marks: ['review-plan'], title: ['Stay in Control', 'फ़ैसला आपका'], text: ['Review the recommended plant, estimated costs, delivery commitments and available alternatives before making your decision.', 'फ़ैसले से पहले सुझाया गया प्लांट, अनुमानित खर्च, डिलीवरी की तारीख और दूसरे विकल्प देखें।'],
        hint: yes ? ['GMI provides the recommendation. Authorised people retain approval control.', 'GMI सिर्फ़ सुझाव देता है। मंज़ूरी अधिकृत लोग ही देते हैं।'] : ['You can review and compare every option. Approval stays with authorised people.', 'आप हर विकल्प देख और तुलना कर सकते हैं। मंज़ूरी अधिकृत लोग देते हैं।'] }] },
    { key: 'menu', top: true, keys: true, ways: [
      { marks: ['main-navigation', 'global-search'], title: ['Everything Is Within Reach', 'सब कुछ आपकी पहुँच में'], text: ["Use the navigation bar to explore GMI's tools, or search for plants, products, orders and reports from here.", 'मेन्यू से GMI के टूल खोलें, या यहाँ से प्लांट, उत्पाद, ऑर्डर और रिपोर्ट खोजें।'], hint: ['You can return to this tour anytime from your profile.', 'यह टूर आप अपनी प्रोफ़ाइल से कभी भी दोबारा देख सकते हैं।'] }] },
  ]
}
/** The steps this person can be shown now. `has` tells whether a mark is on the page. */
export const stepsFor = (me: Pick<Me, 'actions'>, has: (mark: string) => boolean): Step[] => waysOf(me).flatMap(({ ways, ...s }) => { const w = ways.find(x => has(x.marks[0])); return w ? [{ ...s, ...w }] : [] })
