# crowsnest relations page: design brief

*Written 2026-11-28 with the design-lead skill, after the page trapped a phone (the map took every touch and nothing below it could be reached). This file is the page's design contract: the builder follows it, a review is held against it, and a change of look or layout is a change here first. It covers the page `crowsnest relations --page` writes (`crowsnest/relations_page.py`, `crowsnest/data/relations/`). The report page has its own rules in `crowsnest/report.py`.*

## 1. What it is, and for whom

- **Kind:** devtool (a status page for a fleet of coding sessions).
- **Who uses it, where:** one person, on a phone held in one hand, glancing between other things; sometimes at a desk with a wide window.
- **Top three tasks:** 1. See whether anything waits on me, and what. 2. See where the asks are (which projects, which sessions) at a glance. 3. Follow a relation: who started whom, who messaged whom, what surrounds one session. Everything else is secondary and may sit one tap deeper.
- **Mode:** productive. **Personality in one word:** calm.

## 2. Look and feel

- **Direction:** Quiet pro (`quiet-pro`): near-neutral surfaces, hairline borders, colour reserved for the state of a session.
- **Chosen by:** the lead's default for this kind; the owner has not picked from the gallery.
- **What makes it this page's and not the template's:** it shares its colour tokens with the report page (`openloops.dashboard.CSS`), so the two read as one product, and the only saturated colours are the four session states.
- **Deliberate departures from the direction, and why:**
  - **Type.** The page is one file that fetches nothing, so no web font can be loaded. It uses the platform's interface sans for text and controls, the tokens' serif for the two headings, and the tokens' mono only for session names, places and times. Sizes are 12, 14, 16 and 20 px and no others.
  - **Icons.** Inline SVG paths in the Lucide style (`menu`, `x`, `sliders-horizontal`, `maximize-2`, `plus`, `minus`, `chevron-right`, `external-link`), 2 px stroke; no icon font, nothing fetched.
- **Both modes ship** (the tokens carry light and dark; the page follows the system).

## 3. Layout

- **Archetype:** Dashboard, with a stage inside it (the map).
- **Phone (under 60rem): the page is an ordinary scrolling document.** Nothing is fixed at the bottom. Top to bottom: one sticky bar (Approvals with its count, then Inbox and Sessions, as a segmented control; search; the menu of other pages), one row under it that scrolls away with the page (the status sentence or the Inbox's chips, and at its end how fresh the snapshot is), then the content: the brief (the first asks, then one line of ways on: the asks it left out and the unread answers, each opening the Inbox on that list), the map's own row of controls (Map or Board, the views, Layers), the map in a bounded frame, the rows for what is not drawn, a footer with the full time.
- **The bar holds three destinations, never forms of one (#332):** Approvals, Inbox and Sessions. *Sessions* is every session, in one of two forms chosen by a small Map | Board switch at the start of the row under the brief, in the same place in either form (the board takes the map's place under it, and a wide window keeps the brief's pane for both, except between 60 and 75rem while a sheet is open, when the map or the board gets the brief's room); changing form keeps the scroll (as far as the other form's page is long enough to keep it) and the keyboard's place; the bar's Sessions is pressed in either form and goes back to the form last used. The map has no Needs-you view: it listed the sessions that wait on the person, which Inbox › Asks lists with their asks, and an old link to it (`#view=needs`) opens Inbox › Asks, whatever lens the page opens on, and the address is rewritten to say so. Search's *Go to* lists the bar's places by their names; Sessions is also found by *map* and *board*.
- **The Inbox is the first lens, and what the page opens on when told to** (`entry = "inbox"`). Under the bar it has one row of filter chips (All, Asks, Answers), in place of the status sentence, which the Inbox does not show: a count is said once. Asks and Answers carry their counts; All carries none, because things to do and things to read do not add up to a number that means anything. With no Answers lane there is nothing to filter and no row of chips. Then two lanes on one screen. *Asks*: the sessions that cannot go on until their person answers, decisions first, the first three and a row that opens the rest. *Answers*: what the sessions said to the person's own questions, the unread ones, the newest first, the first two and a row that opens the rest. Then, folded, what does not wait on the person. The page carries the newest fifty unread answers; it counts all of them and says how many are not on the page and where they are. A page made without the person's questions has no Answers lane and no chip for it.
- **Approvals is the first item of the bar on a page made with its console store,** and the one place that reads anything while the page is open. It lists the messages that go out only on the person's yes, one card each: what it is and to whom, a short id a person can say, who asked and when, the exact text (never clipped), when it expires, Approve and Decline, Copy link. Beside its name is the page's only filled badge: the number of cards, from the same test that draws them, filled in ink so that it is not one more amber mark among the map's. With none waiting the name stays and the badge goes; when the store cannot be read the badge is hollow, in the warning colour, with the last known number and a question mark, and the place says what failed and offers the way out (Sign in when signed out, Try again otherwise), because a count that silently reads as none is the worst thing this page can show. It has no second row: what it shows is live, so the snapshot's age says nothing about it. A page made without the store has no such item.
- **Search is one box over everything the page holds,** opened from an icon that is always in the bar (and by Ctrl/Cmd+K or `/` with a keyboard). On a phone it takes the screen: the field on top, focused by the tap that opened it, the list sized to what the keyboard leaves. In a wide window it is a panel under the bar. Nothing typed: what must not be missed first (the approvals), then the first asks, what was opened lately, and where one can go. Something typed: every record is scanned on each keystroke (no library, no index: a few thousand short records), ranked in tiers (an exact id, the start of an id, a title or name at its start, at a word's start, inside a word, the body) and within a tier what waits on the person first, then the newest. One word that is an id or the start of exactly one puts that item first as *Go to*, and Enter opens it; Enter also opens a single hit, and with several it guesses nothing and lets the keyboard go. Only what a person is shown or told of an id counts as one (a session's id, an approval's id and its short form). Hits of several kinds are grouped in a fixed order (Approvals, Asks, Answers, Sessions, Places, Issues and pages, Go to), three per group on a phone and five when wide, each with *Show all n*, which is the same as pressing that kind's chip. A time term (`2h`, `3d`, `1w`, `today`, `yesterday`) becomes a chip that says what it meant and can be removed, which removes the term. What this page does not hold (open loops, published documents) is said under the results, with the links to their pages. On a narrow phone the lenses scroll before the search and the menu give way.
- **The map never takes the page's scroll.** In the scrolling layout the map is a picture: a swipe that starts on it scrolls the page, a tap on a mark opens that mark. *Expand* gives the map the whole screen and every gesture (one finger pans, two zoom, plus and minus buttons for one hand); it is a history entry, so Back, Escape or the close button leave it at the scroll position it was opened from. One view, the Overview, is taller than a screen: on a phone its frame grows to the drawing, which is fitted to the width so that the project names stay readable, and the page scrolls past it.
- **Wide (60rem and up): the page fits the window and does not scroll,** so the map takes gestures directly. One bar holds the brand, Approvals and the lenses, and the links to other pages, with the status sentence and the freshness on a line of their own under it; the brief is a left pane, the map fills the rest, a node's details open as a right pane.
- **Chrome budget on a phone:** one bar and one more row above the content (the Inbox's chips, or the status sentence on the other lenses); the content starts in the top 20% of a 390 by 844 screen and the first item in the top quarter.

## 4. Actions and icons

| Action | Tier | Shown as | Icon | Name (accessible name and tooltip) |
|---|---|---|---|---|
| Open Approvals | 1 | label, first in the segmented control, with a filled count | none | "Approvals, 2 waiting" |
| Approve, Decline a held message | content, on its card | labels: solid and outline | none | the label; "Approving…" while it is sent |
| Copy the link to one approval | content, on its card | text button | none | Copy link |
| Go to Inbox or Sessions | 1 | labels, segmented, after Approvals | none | the label |
| Show Sessions as a map or a board | 1 for Sessions, first on its own row | labels, segmented | none | the label; the group is named "Map or board" |
| Search | 1 | icon; Ctrl/Cmd+K and `/` | `search` | Search |
| Close search | 1 in that mode | icon | `x` | Close search |
| Narrow the results (Needs you, a kind, a time) | 1 in search | label chips with counts | none | the label |
| Filter the Inbox (All, Asks, Answers) | 1 for the Inbox | label chips, each with its count | none | the label |
| Open an ask | content | the row | none | the row's text; opens the session's details |
| Read an answer | content | the row, which opens in place; a link a session wrote shows the site it goes to beside its words | `chevron-right`, turned when open | the row's text |
| Open the session | content, in an opened answer and in a session's details | label and icon | `external-link` | Open the session |
| Reload the snapshot | 1, at the end of the row under the bar | text: the time, or how old when stale | none | "Snapshot from 07:43. Reload." |
| Other pages | 1 on a phone; inline links when wide | icon | `menu` | Other pages |
| Switch the map's view | 1 for the map | label chips | none | the label |
| Layers and key (how much, derived links, legend) | 2 | icon | `sliders-horizontal` | Layers and key |
| Expand the map | 1 for the map, phone only | icon and label | `maximize-2` | Expand |
| Close the expanded map, close a sheet | 1 in that mode | icon | `x` | Close the map / Close |
| Zoom in, zoom out, Fit | expanded map and wide only | icons, and the word Fit | `plus`, `minus` | Zoom in / Zoom out / Fit |
| Open what is not drawn | content | a row: state dot, count, chevron | `chevron-right` | "64 more need you" |

## 5. Information architecture

- **Navigation model:** three destinations in the bar: Approvals (its own kind of thing, read live), Inbox and Sessions (two lenses over one document); inside the Inbox a row of filters, inside Sessions a Map | Board switch and, on the map, a row of views. Details of one node open in a sheet (phone) or a side pane (wide).
- **Where each of the top three tasks starts:** 1. on the first screen (the Inbox: its counts and its first asks and answers), no tap. 2. on the first screen below the brief, or one tap on *Sessions* then *Overview*. 3. one tap on a view chip, or a tap on a mark and then *Focus here*.

## 6. Interaction rules

The behaviour rules are `tw-frontend-ux`. Specific here:

- **Staleness is said once, where the eye lands:** the freshness control under the bar turns into "5 h old" in the warning colour; it is the reload button. A reload that brings nothing newer says so in the footer.
- **Sheets:** one at a time; a transparent backdrop closes the open one and keeps a tap from reaching the page behind; focus moves into the sheet and back to where it came from.
- **Approvals:** a press is acknowledged before anything is sent ("Approving…", both buttons inert); the tap writes the same document the every-session page writes, and the count drops at once. The card then says what was done until the courier settles it; a tap that could not be sent, was refused, or got no answer in 90 seconds says so on the card and offers the buttons again. No undo: it would race the courier. A link to one approval (`#approvals/<id>`) always ends in words: its card marked, what became of it, that no such id is here, or that the store could not be asked; never the default view in silence.
- **Search and history:** opening the box is an entry, so Back closes it; typing replaces that entry (Back never steps through half-typed words, and a reload keeps what was typed); opening a result is an entry, so Back from the item returns to the list as it was. The field is focused only by the tap or key that opens it, never on a load or on coming back.
- **History:** opening Approvals, opening a node's details, focusing on a node, expanding the map and going to the inbox from the brief are entries; switching lens, filter, view or level replaces.
- **Empty and failing states:** a view with nothing to show says what is missing in the map's frame; if the drawing library cannot start, the frame says so and points at the Inbox and the Board, which hold the same sessions.

## 7. Components

- **Reused:** the report's colour tokens and sanitiser; Cytoscape.js for the drawing. **New here:** the inline icon helper (`relations_page._icon`) and the page's own controls, because the page may load nothing.

## 8. Do and do not

- Do: keep colour for session state only (a link is ink and underlined, because teal means a working session); keep every control at least 44 px tall; keep the map's controls directly above the map.
- Do not: fix anything to the bottom of the phone layout; let the map take a gesture while the page can scroll; use a text glyph as an icon; add a font size.

## 9. Acceptance checks

- [ ] `tests/test_relations_touch.py` passes (a real browser with touch emulation): a swipe that starts on the map scrolls the page and leaves the map where it was; everything below the map can be reached and hit; a tap opens a mark and Back closes it; Expand gives the map the screen and the gestures until Back.
- [ ] The same tests, for the Inbox: it opens on what waits, the first ask starts in the top quarter of a phone screen and both lanes are on the first screen; each chip lists what it counts; an answer opens in place and an ask opens its session; a link made when the lens was called the docket still opens it.
- [ ] The same tests, for the navigation (#332): the bar holds Inbox and Sessions, Sessions is pressed on the map and on the board and returns to the form last used, the Map | Board switch is 44 px tall, the map has no Needs-you view, and a link to it opens Inbox › Asks.
- [ ] `tests/test_relations_approvals.py` passes (a real browser at phone width against a made-up store): the count is the number of cards, even behind many newer intents; nothing waiting shows the name and no badge; an unreadable store never reads as none; Approve writes the tap and the count drops at once; a refused or unsent tap says so; a link ends in found, settled, unknown or could-not-check; the bar fits 390 px with every control at 44 px.
- [ ] `tests/test_relations_search.py` passes (a real browser): the search control is in a 390 px bar at 44 px and one tap puts the cursor in a 16 px field; the empty box lists the approvals first; words find and group every kind with caps and *Show all n*; the start of an id goes to that item and Enter opens it; Back returns to the list with what was typed, and once more leaves the box; a time term is a removable chip; `/` and Ctrl+K open it in a wide window.
- [ ] `ui_probe.py` on a phone: the controls end and the content starts in the top 20% of the screen; no control under 44 px; no text under 12 px; no glyph used as an icon. The probe's `system-font` finding is expected (section 2).
- [ ] At 1440 px the page uses the full width and does not scroll.

## 10. Decisions

| Date | Decision | Why |
|---|---|---|
| 2026-11-28 | On a phone the page scrolls and the map is a picture with an explicit Expand mode | The first version filled the screen with a canvas that took every touch: the owner could not reach what was below it. Two independent reviews (visual, behaviour) recommended the same model; a two-finger mode and tap-to-activate were rejected (one-handed use; a tap already means "details"). |
| 2026-11-28 | One freshness control in the bar in place of a banner | Staleness was said twice and was the loudest block on the screen. |
| 2026-11-28 | The map's views and Layers sit directly above the map; no bottom dock | A fixed bottom bar hid the rows under it once the phone's bottom inset was added. |
| 2026-11-28 | System interface sans, no web font | The page fetches nothing. |
| 2026-11-28 | After the design review: the Overview's frame grows on a phone; native checkboxes take the theme; links are ink; only the bar is sticky | The Overview's names were 4.5 px in a fixed frame; white checkboxes were the brightest marks in the dark sheet; teal was both link and state; the sticky header kept 100 px at every scroll position. |
| 2026-11-28 | The Docket becomes the Inbox, the first lens and what a phone opens on: asks and unread answers on one screen, the counts on the filter chips | The owner asked for it to be obvious what needs him and easy to see his questions and their answers. "Questions" meant sessions asking him on one page and him asking sessions on the other, and one count was shown as four numbers. Two independent reads (behaviour, visual) reached the same two-lane model. |
| 2026-11-28 | The page carries the newest fifty unread answers and counts them all | A record nobody has read through yet holds hundreds of unread answers: megabytes of text on a phone, and a list nobody scrolls. The count stays true and the page says where the rest are. |
| 2026-12-05 | Approvals is the first item of the bar, with the page's only filled badge; the cards with Approve and Decline are on this page | A message was held for the person's yes, the person was told to approve it "on the page", opened this page and found nothing: the cards were on another page under another name. A place that must not be missed is a labelled item in the visible navigation with a count, not a section elsewhere, a banner or a menu entry. |
| 2026-12-05 | The freshness control moves from the bar to the end of the row under it (changes the decision of 2026-11-28 above) | Four items and the menu fill a 390 px bar. Staleness is still said once, in one control, one row lower. |
| 2026-12-05 | One word, "Approvals", defined in `crowsnest/words.py`; older words for it are read, never printed | The same thing was called held, waiting for your yes, approvals and card in four kinds of text, so being told where to go did not help. |
| 2026-12-05 | After the design review: the badge is ink, not amber; Approve and Decline are 24 px apart; a signed-out store offers Sign in; the card does not repeat the place's subtitle; the footer's snapshot time is not shown on Approvals | Amber made the count one of five alike marks on the map lens; Decline cannot be taken back and sat 8 px from Approve; "Try again" cannot mend a sign-out; two times in two formats said different things on a place that is live. |
| 2026-12-05 | Search: one box, a scan with tiered ranking, opened from an icon always in the bar; the Layers sheet's *Find* is gone | An item's text, time or id led nowhere on a page with no way to look anything up, and the one find box was two taps deep and matched labels only. At this size a scan per keystroke costs under a millisecond, so there is no index to rebuild each time the page is. People looking for their own things type one or two words and want what waits, then the newest, not a relevance score. |
| 2026-12-05 | The lens control scrolls on a narrow phone; the pages this one does not hold are linked, not searched | Five labelled items and two icons do not fit under about 380 px, and the search and the menu must not be the ones to go. Open loops and published documents have their own pages and their own search; copying thousands of titles into a page rebuilt every minute would duplicate both. |
| 2026-12-05 | After the search review: choosing a result closes any open sheet or panel; the kind and the Needs-you filter survive opening a result, so Back returns to the same list; the note about other pages is one line when there are results; a row never says a name twice; the box closes with a back arrow, not a second X; the address is updated a moment after the last key | A sheet stayed open over the lens a result led to; Back returned to a different list than the one left; the note took a quarter of the list above the keyboard; the field's own clear mark and the close button were the same glyph; a browser limits how often the address may be replaced. |
| 2026-12-12 | The bar's lenses become two destinations, Inbox and Sessions; Map and Board are forms of Sessions; the map's Needs-you view is removed (#332) | Three of the four bar items were peers when two (Map, Board) were the same thing drawn two ways, and one map view (Needs you) repeated Inbox › Asks with less in it. One place per kind of thing makes each findable by one name. |
