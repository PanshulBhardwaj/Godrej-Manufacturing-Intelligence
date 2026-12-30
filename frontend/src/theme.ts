import C from './theme.json'
/** The one list of colours. Tailwind, the style sheet and the charts all read theme.json. */
export { C }
/** Series that belong side by side. White text on every one of them reaches 4.5 to 1. They differ in brightness as well as in colour, and lines also differ in their stroke. */
export const SERIES = [C.brand, '#AE5F32', '#2F7F7B', '#6B7788', '#926D16', '#7A5B8C', '#3E7AAC', '#5D7B3E', '#9C4F62', '#4E5968']
export const DASH = [undefined, undefined, undefined, '7 4', '7 4', '2 3', '2 3', '10 3 2 3', '10 3 2 3', '4 2']
/** No reason was written down, or nothing is known. */
export const UNKNOWN = `repeating-linear-gradient(45deg,${C.stone} 0 4px,${C.track} 4px 8px)`
