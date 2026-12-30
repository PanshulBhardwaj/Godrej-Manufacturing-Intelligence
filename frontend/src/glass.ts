/** Everything that can be adjusted about the glass that moves, in one place. The still surfaces are set in index.css (:root).
 *  Colour in the light is off everywhere unless a control asks for it with <Chromatic>. Only Home and Quick Search do. */
export const LENS = {
  travel: [.27, .36],       // seconds until the lens reaches its place: next tab, far tab
  far: 480,                 // pixels that count as far
  overshoot: 3,             // pixels it runs past its place
  stretch: .16,             // most it gets longer, as a share of its width
  speed: 1000,              // pixels a second at which it is stretched the most
  flatten: .2,              // how much of the stretch it loses in height
  follow: 42,               // how quickly the stretch follows the speed
}
export const LIGHT = {
  pad: 14,                  // room around the control for the soft light outside
  rim: 3.1,                 // width of the lit edge in pixels
  split: 1.3,               // distance between red and blue across the edge, in pixels
  drift: [.022, 5.5],          // the same along the edge: share of its length, and the most in pixels
  inside: 6, outside: 6.5,    // how far light reaches into and out of the glass
  lap: 4.6,                 // seconds for one sweep around the edge
  rest: 1.1, hover: 1.3, press: 1.3,       // brightness
  rise: .07, fall: .17,     // seconds: how fast it brightens and calms down
}
