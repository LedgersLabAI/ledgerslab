# Quadrahelm's UI Bible

How Quadrahelm looks, moves and speaks, as AJ approved it on 31 December 2026. Use it for every new Quadrahelm screen, and as the starting point when another platform moves to this look. Two guides sit beside it and are not repeated here: [Quadrahelm's logo Bible](../../runtime/tower_assets/logos/README.md) and [Ledgers Lab's own UI Bible](../ui-bible/README.md).

![The home, on a computer and a phone](home.webp)
![A screen in its window, on a computer and a phone](screen.webp)

*The pictures show made-up test records.*

## The idea

You talk to it. The globe is Quadrahelm; everything else is something it is showing you.

1. **Speaking comes first.** Talk is the main button, and typing is one press away. Anything you can click, you can also ask for by name.
2. **One globe, never replaced.** It moves with the voice. It travels to the side when a screen opens, and back when it closes. It is never swapped for a picture, a loader or a simpler ball.
3. **One window.** Every screen opens in the same window, grows out of the globe or the panel you chose, and closes back to it. The page never jumps.
4. **Down to the original.** Every figure opens the list behind it, every row opens its record, and every record links to where it came from. A chevron marks what opens.
5. **Nothing invented.** A figure that wasn't read says "unknown", never 0. Examples are labelled as examples.
6. **It asks before anything that spends, merges, stops or can't be undone**, and says in one sentence what will happen.

## Colour

The scene behind the window is always dark. Inside the window, dark is the usual look and light is a choice.

| Name | Dark | Used for |
| --- | --- | --- |
| Night | `#03060F`, rising to `#08163A` behind the globe | The scene |
| Window | `#070C20` at 96%, edge `#4DB2FF` | The one window |
| Panel | `#0A1029` at 85%, edge `#3E9BFF` at 40% | Panels, cards and figures |
| Inner panel | `#050A1C` at 80%, edge `#3E9BFF` at 18% | Boxes inside a panel, and fields |
| Ink, soft ink, quiet ink | `#EAF4FF`, `#CFE0F7`, `#9DB4D6` | Text |
| Action blue | `#1C5CFF` to `#2B7BFF` | Talk, main buttons and the chosen tab |
| Link blue | `#5CB2FF`, `#6FBEFF` | Links and small marks |
| Gold | `#F0C465` | Chevrons, the screen count and "needs you" |
| Good, warning, bad | `#4FE3A8`, `#FFCB6B`, `#FF8FA3` | Results only |

- These are CSS variables in `home.css`. Use the variable, not the number.
- **"Make it red."** People can recolour Quadrahelm. `look.js` turns the blues to the chosen colour, globe included, and keeps text readable. Good, warning and bad never change, so a screen must not use those three as decoration.
- Colour never carries meaning alone: a state always has its word.

## Type

| Part | Font |
| --- | --- |
| Screen title | Space Grotesk 700, 28px (21px on a phone) |
| Panel title | Space Grotesk 600, 18px |
| Big figure | Space Grotesk 700, 28 to 30px, with a soft glow |
| Text | Inter 500, 15px; notes 12.5px at the smallest |
| Task numbers, code and commits | JetBrains Mono |
| The name as a logo | Inter Tight 600, only as the logo Bible draws it |

Titles are in ordinary sentence case. Write in UK English, short and plain: "Nothing is waiting for you", not "0 pending items".

## Shapes

- Window 20px round, panels 18px, small cards 14px, fields 12px, chips and main buttons fully round.
- Panels are flat, with a lit edge and a soft blue glow. No grey gradients, and no blur behind text.
- Things you press are at least 40px tall, and 44px on a phone.
- A list is plain rows with a thin line between them: the title, a quiet line under it, a badge and a gold chevron. Rows are not boxes.

## The home

Panels float round the globe: what needs you, agents, work, spending, QA, what was merged. `home.js` works out how many fit and places them, so none ever overlaps the globe, the words or another panel. On a phone they become a few short tiles above and below it. Under the globe are the words it is saying, then Talk and Type; Bye joins them during a conversation.

## A screen

- Title, "4 of 29" with arrows, then Close. Most screens have nothing under the title; where the design has a line there, it is one line. The order of the screens is the list in `ORDER` in `jarvis.js`. On a phone the line is left out, and a swipe turns the page.
- Related screens share a row of tabs directly under the title. Needs you, New task and Ready to merge have none.
- What matters first: what needs you, then what is happening, then the history.
- Deeper pages show a trail back at the top.
- Empty, loading and "couldn't read" each say so in a sentence. An empty box is a fault.

## Live

The one screen that isn’t in the window when there is room: the scene itself becomes the screen, so it stays dark in both themes. The real globe stands in the middle, jobs are on the left, AIs on an arc on the right, and a thread in each AI’s own colour joins them round the globe, meeting it at a tangent, never ending at its edge. A thread grows when work starts, and flashes and fades when it ends. No thread is ever decoration: each is one AI on one job. With “reduce motion” they stand still. Under 1,001px wide it is a list in the usual window.

## Sound and speech

- **One voice, Daniel**, for every line. If it fails, the words stay on screen and no other voice takes over.
- It falls silent the moment you speak. "Shut up" quiets it, "wake up" brings it back, and "bye" closes the microphone. Leaving the page closes it too.
- It says what it did, not what it is about to do, and keeps to one or two sentences.
- Music is Quadrahelm's own, plays only in the entrance and the briefing, and fades under the last line.
- The entrance is built from what is true at that moment. It is never a recording.

## Movement

- Opening and closing take about a third of a second, and move from where the thing was to where it is going.
- Nothing blinks, and nothing moves to fill time except the globe and its grid.
- When the device asks for less motion, everything is still and nothing is lost.

## Before a new screen ships

1. It is in `PAGES`, `SCREENS` and `ABOUT` in `jarvis.js`, and in the pages the model may open (`runtime/jarvis_brain.py`), so it can be asked for by name.
2. Every figure and row opens its source.
3. Checked at 1440 and 390 wide, dark and light, and once in another colour: nothing overlaps, is cut off or scrolls sideways.
4. Checked with nothing to show, with a source that can't be read, and with long titles.
5. A keyboard reaches everything, and Escape closes the window.

## Where it lives

`home.css` (colours, panels, the home and the window), `home.js` (where panels go, opening and closing), `ball.js` (the globe), `stage.js` (the entrance and the briefing), `look.js` (recolouring), `talk.js` (orders and names), `room.css` (the Control Centre and Control Tower in the same shell), `login.css` (sign-in) and `brand.css` (the logo).
