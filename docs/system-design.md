# DFBossReminder System Design

## 1. Requirement

> 1. 可以記下 user id, 即 14008279 格式的 df user id
> 2. 根據玩家實時座標, 標出附近方圓一定距離(可動態設置)的 boss 的座標
> 3. 可以開啟白名單模式, 在白名單的座標如出現 boss 才顯示
> 4. 如果可以的話, 直接在遊戲界面做 overlay, 像現時遊戲中的 buff 數據

Then, after the first live run:

> 1. 我要求overlay 在遊戲視窗里, minimap 的下方用亮綠色顯示list 出來, 字體大小約12px, 格式是:
>    `6 x Bandits | 1052 x 1018 | 5LD1`
>    如果是big boss / ultra boss: `Devil Hound | 1052 x 1018 | 18:00`
>    注,18:00 是完結時間
> 2. 程序要有獨立配置界面去做白名單以及overlay字體大小/顏色配置
> 3. 如果遊戲主程序沒開, overlay 不允許開啟

Then, 2026-09-23:

> 1. 刪除座標白名單功能
> 2. 加入座標個性化樣式功能, 例如我想做到, 1015, 999和1020,998 在有boss 時顯示紅色字
> 3. 合併config 和Reminder, 打開config 後, 按開始鍵就打開overlay
> 4. 刪除auto move with client 功能(現在也不work, ssh 去debug), 然後變為在config 接調整位置鍵

Read as engineering statements:

* **R1** — an account id in the `14008279` form is entered once and remembered.
* **R2** — using the player's live coordinates, show the bosses within a
  configurable radius of them.
* **R3** — ~~a whitelist mode~~ **replaced by R7**: coordinate *styles*, where a boss at
  a named coordinate is drawn in a colour the player chooses. The filter is gone; the
  radius is the only thing that decides which rows exist.
* **R4** — an in-client overlay under the region minimap, bright green, ~12 px, in a
  fixed line format, with a second format for big/ultra bosses that shows the end
  time instead of a bearing.
* **R5** — a settings window for the style rules, the font size and the colours; since
  R9 it is also how the overlay is started.
* **R6** — no game running, no overlay.
* **R7** — coordinate styles: `1015,999` and `1020,998` are shown in red when a boss is
  there. A style changes a row's colour, never whether the row is there.
* **R8** — no automatic re-anchoring. The readout stopped following the game window; its
  position is set by the player, from buttons in the settings window.
* **R9** — one program: opening the config and pressing 開始 opens the overlay.
* **R10** — a tick box on every boss line: one click hides that boss's other lines too, and
  only until its next cycle (2026-10-06).
* **R13** — the bearing reads ``1L1U`` rather than ``1LU1`` (2026-10-07), and a row can carry a
  **field note** after it: where inside that block the ``6 x Bandits`` spawn sits (``RU``, ``L``,
  ``C``) or which wall to trap a boss against (``WRU``, ``WL``, ``WC``), read off the player's own
  two Death Row maps.
* **R12** — the readout re-anchors itself every 30 seconds, and the 重新校正位置 button stays
  (2026-10-07).
* **R11** — an ultra (big) boss is shown whatever the distance: "ultra boss 無法顯示,
  應該是不受距離限制的" (2026-10-07); and "ultra" means a configured name **on a daily
  spawn**, not the same name on a city cycle ("1056 X 991 的 Devil Hound 才要顯示").

## 2. The facts this design turns on

All of them are recorded with sources in `docs/verified-facts.md`; the ones that
decide the architecture are here.

| Fact | Consequence |
| --- | --- |
| The boss map (`/bossmap/json/`) lists each event's spawn blocks as `["x","y"]` string pairs, in the map's own coordinate grid (measured live: a 60-minute city cycle listing 29 blocks around `1000–1060 x 981–1020`) | The boss side of R2/R3 is a set of map blocks |
| A profile (`/profile/json/<id>`) publishes `gpscoords: ["1057","1017"]` — the account's map block, in that same grid | The player side of R2 is a map block, and it is addressed by account id — which is exactly what R1 asks to remember |
| The client's in-memory player position is **block-local**, not a map coordinate (measured: world `(48.27, 38.89)` while the map read `1057 x 1017`) | Reading game memory cannot answer R2: the two numbers are in different spaces and cannot be compared |
| The client has no plugin API, and the sibling project's boundary is read-only observation with no injection, no memory writes and no input | Any in-client rendering must be an external overlay window, not a mod (D1) |
| `gpscoords` is the account's *last known* block; the profiler only publishes it while the game has reported one | "Real-time" means "as fresh as the profiler is", so freshness must be visible, not assumed (D6) |

### 2.1 Why the in-memory position is not used, stated plainly

The obvious reading of "real-time coordinates" is "read them from the running
client", and the sibling project proves that is possible. It is not usable here, and
the measurement above is why: the client's position is local to the block the player
is standing in, so `(48.27, 38.89)` and `1057,1017` are the same place in two
different coordinate systems. Comparing an in-memory position with a boss's map
block would be arithmetic on two unrelated numbers, and the result would look
plausible while being wrong — the worst kind of failure this project can have.

The map block is therefore the only coordinate this tool uses, for both sides, and
it comes from the one source that publishes it: the profiler, keyed by the account
id that R1 asks to remember.

A future in-memory global-coordinate reader would slot in behind
`services.profiler.player_block` without touching the domain, and would be adopted
only with a recorded measurement that it agrees with the map.

### 2.2 The last three decisions this section needed, and where the data came from

**The tier is in the payload after all, and it took two wrong answers to find it.** The
payload has no field that grades a boss - a name, a count, spawn blocks and two
timestamps - so "big/ultra" was first a **configured name list** (the wiki's Special
Daily Bosses: Devil Hound, Volatile Leaper, Behemoth). That was wrong twice over, and
each time the player said so: *a name is not an identity*. On 2026-10-07 the map carried
three ``1 x Devil Hound`` entries at once, and only one was the daily boss. The field
that distinguishes them is the **length of the window**, which the map has had all along:
city cycles last one hour, special spawns two or three. So a special boss is a spawn
whose window is **longer than an hour** - the player's own simplification, and it needs
no configuration at all, which is what makes it unable to disagree with the game.

**The bearing encoding was derived, then confirmed.** ``5LD1`` is
``{n}L|R`` followed by ``U|D{n}``: five blocks left and one down. That reading comes
from the example itself — the player was at ``1057,1017`` and the boss at
``1052,1018``, which is ``5`` left and ``1`` down — so it is checked rather than
guessed, and the format is pinned by a test with those exact numbers.

**The minimap rectangle was measured, not assumed.** ``(1060, 10, 215)`` in client
coordinates, read off a live 1280x720 client capture: the minimap's own ``BUNKER``
header sits at its top and its ``1057 X 1017`` readout at its bottom, which brackets
the rectangle from both sides. It also matches the value the sibling project measured
independently.

## 3. Decisions

### D1 — An external click-through overlay, never a mod

R4's "overlay in the game interface" is produced by a separate topmost window over
the client area, drawn per-pixel with `UpdateLayeredWindow`, with
`WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST`: clicks
pass through to the game, the window never takes focus, and it stays out of the
taskbar and alt-tab.

Rejected: injecting a DLL or hooking Mono so the client draws it itself. There is no
plugin API, so that route is injection by definition, and it is exactly the boundary
the sibling project draws (read-only, no injection, no memory writes). It would also
break on every client update.

The same window serves R4 and the safer presentation: `--presentation overlay`
anchors it to the game's client rectangle, `--presentation panel` anchors it to the
screen instead, and both are the same code with a different rectangle.

### D2 — One coordinate system, from the profiler, keyed by the remembered id

The player's block and the bosses' blocks both come from `dfprofiler.com`, in the
game's map grid. `services/profiler.py` fetches; `domain/` does all the arithmetic.
R1's remembered id is what makes the player side possible at all.

### D3 — The radius is the only filter, and it lives in the plan

`domain/plan.py` is a pure function of `(events, player, settings, now)`. The radius
test uses the **block** count (`chebyshev`), because that is how a player walks, and
the ordering uses the straight-line distance only to break ties between cells that
are equally many blocks away, so the order never contradicts the count a row prints.

There used to be a second filter — the whitelist — and it was removed on 2026-09-23
([[D19→D19 — A style is a colour, not a filter]], which replaced it with colours). Worth
recording what it did well, because it is the reason the replacement is shaped as it is:
in whitelist mode the whitelist **was** the filter and the radius did not apply, so a
watched coordinate was reported wherever the player was. That is a genuinely different
question from "what is near me", and mixing the two would have made either one useless.
Nothing in the plan asks that question now; the styles ask "how should this row look",
which is a question about a row that already exists.

### D4 — Fail closed, and never invent a value

| Condition | Behaviour |
| --- | --- |
| No account id configured | refuse to start (interactive) and print the command that sets one |
| No `gpscoords` for the account | draw no distances, say `no player position`, list nothing when told to |
| Boss map fetch fails | keep the last good plan, mark it stale, and say how old and why |
| Fetch fails before any success | draw no rows, say `no data yet: <reason>` |
| Not Windows, or the overlay cannot be created | fall back to the console and print the reason |
| Game window not found | anchor to the screen and note it; do not refuse to draw |
| Client covers the whole monitor | note the fullscreen risk; do not guess that it is fullscreen |

A windowed overlay cannot be drawn over an exclusive-fullscreen swap chain, so that
case is reported rather than worked around.

### D5 — Settings that stick, per field

`domain/settings.py` reads the JSON settings file with **per-field fallback and
clamping**: one bad value never discards the rest, and a number that is out of range
is clamped rather than rejected. `parse_settings` and `to_dict` are inverses, which
is what lets `--user-id 14008279` write a file this module reads back unchanged — the
mechanism behind R1. Anything given on the command line is remembered unless
`--no-save` is passed, so the player sets these once.

### D6 — Freshness is shown, not assumed

Every draw carries how long ago the data was fetched, and a plan older than
`stale_seconds` is marked stale and coloured as a warning. `gpscoords` is the
account's last known position, and a tool that hid that would let the player walk
toward a stale bearing without knowing it.

### D8 — The readout is trimmed to the width, and the name is what gives way

The first cut of the new format used a fixed name budget, and the live run showed
what that costs: a joined multi-boss name (``1 x Evolved Longarms + 1 x Irradiated
Evolved Longarms``) ran past the panel, and the window's own ellipsis then ate the
block coordinate and the bearing — the two fields the row exists for. The name budget
is now computed from the configured width and font size, minus everything that
follows the name, so the coordinate and the third field can never be the fields that
disappear. A test asserts that every row drawn at the shipped size fits the shipped
width.

### D9 — The settings window is a window, and (since D20) the program's face

``--config`` opens a tkinter window, and the tools it needs are injected rather than
imported: ``load``, ``save`` and a ``controller`` that can start, stop and nudge the
readout. With no controller the window is still a working settings editor, which is what
a machine with no game uses. The value-building and validation are plain functions, so
"load, show, save" round-trips are tested without a display, and a value the tool had to
change is *reported* rather than silently stored.

It builds itself **withdrawn** when asked (``visible=False``), which is how
``tools/pc/audit-config-gui.py`` checks the widget tree on the game PC. That parameter
exists because of a mistake worth keeping: a pytest file that *opened* the window to
inspect it put a dozen settings windows on the developer's screen while the suite ran.
Checking a window is worth doing; interrupting whoever is sitting at the machine is not,
and the machine that matters is the Windows one anyway.

tkinter rather than a packaged toolkit: it is in the standard library, so it keeps the
project's zero runtime dependencies and the PyInstaller build small, and a settings form
does not need more. (The second ``--windowed`` exe it used to be built into is gone —
one program, one exe, see D20.)

### D11 — A transparent surface needs its glyph pixels made opaque

Worth recording, because it is invisible from the code: **GDI's text drawing does not
write the alpha byte.** On an opaque surface that is harmless, since the backing left
255 there. On a surface cleared to `alpha 0` — which is what a fully transparent
backing is — the glyphs are drawn and then composited away by
`UpdateLayeredWindow`, so the readout is present, correct, and completely invisible.
The live run found it by crashing the surface dump rather than by showing nothing,
which is a reminder that a diagnostic that fails loudly beats a feature that fails
quietly.

The fix tests each pixel for "not zero" and gives it a full alpha. That test is exact
because the surface is cleared to exactly zero first, and it is why the shadow colour
is near-black rather than black: a pure black shadow would be drawn and then discarded
by the same rule.

### D14 — The client's font is taken from the client, not shipped

The readout is meant to look like the game, and the game's HUD font turned out to be
**VIPER NORA** - a 1999 freeware face baked into the client's Unity assets and not
installed on any machine, so naming it would find nothing. Three ways to close that
gap, and why the third was chosen:

* **name a similar installed font** - cheap, and wrong: the whole request is that it
  looks like the game, and it would not;
* **ship the TTF** - it renders exactly, but it redistributes someone else's font on a
  licence that was written for embedding in a game, not for a third-party tool;
* **read it out of the client's own installation** - exact, read-only, and nothing is
  redistributed: the bytes come from the copy of the game the tool is already reading,
  they are cached in this project's own state directory, and they are loaded with
  ``FR_PRIVATE`` so no font is installed and the player's font list is untouched.

The extractor's rule is what makes it safe on a 200 MB asset: a candidate font header
counts only when its **own** ``name`` table contains the family being looked for, so a
coincidental ``\x00\x01\x00\x00`` sequence cannot win. That rule is tested against
a TrueType file the test builds itself, which is the only way to test an extractor
whose real input cannot be shipped.

### D15 — Two faces, chosen per row

VIPER NORA has no CJK glyphs, so the Chinese header and notes cannot be drawn in it -
they come out as empty boxes. Rather than give up either the game's look or the
Chinese labels, the overlay keeps two faces and each row picks by its own content:
boss lines (ASCII) in the client's font, rows containing Chinese in a CJK face.
Without this the readout would be perfect boss lines sitting above four lines of
boxes.

### D16 — The weight is reported, the shadow is what lightens the text

The readout was asked for `font-weight: 300`. Reading the font's metadata answers a
different question than the one being asked: it declares a single face
(`OS/2 usWeightClass` 400, subfamily "Regular"), so *"is there a lighter outline to
select?"* is **no** — but that says nothing about whether GDI honours the number
anyway. It does: `GetObjectW` echoes 300 straight back, so the read-back cannot be
used as evidence of the drawn strokes either.

The probe therefore measures pixels instead of trusting either signal, and found a
three-band reality: **100 through 500 render byte-identically** (one MD5, one ink
count), and **700 and up make GDI synthesise a heavier face** even though the family
has no bold. Two consequences the code follows:

* the readout reports what it asked for *next to* what GDI returned, and never claims
  the strokes weigh that number — the honest reading is "300 is at the floor";
* the visible lightening came from the **shadow**, not the weight. Four one-pixel
  offsets put dark fringe on all four sides of every glyph, which at 10 px presses
  against every stem and reads as emboldening; one offset keeps the fringe on a single
  side. That is why the weight change alone would have been imperceptible.

This is the general shape of a Windows-only cosmetic setting: the request, the
recorded value and the drawn pixels are three different things, and only the third is
what the player sees.

### D19 — A style is a colour, not a filter

The third requirement was a **whitelist**: only bosses at coordinates the player named
were shown. On 2026-09-23 the player dropped it and asked for the same coordinate idea
applied to *appearance* - "1015,999 and 1020,998, when there is a boss, show it in red".

The distinction is the whole design. A filter decides **which rows exist**, so a rule for
one corner of the map silently hides the rest of it, and an empty readout cannot be told
apart from a rule that matched nothing. A style decides **how a matching row is drawn**,
and every boss keeps its place in the list - so the answer to "why is it not red?" is
"no boss is standing there", which the console states outright (`座標樣式 N 組，命中 M 列`).

What moved and what stayed: `domain/whitelist.py` became `domain/coordinates.py` (the
cells, the radius and their parsing were never the problem), `domain/styles.py` added the
rule itself, and everything that existed to *filter* - the mode, the suppression counter,
the `[白名單]` marker, `allows_any`, the plan's whitelist branch - was deleted rather than
left dormant. The rule's first match wins, because rule order is visible in the settings
window and a precedence rule that is invisible while editing is worse than a plain one.

### D20 — One program, so there is one thing to start

The tool had two exes: the readout and a separate settings window. The player asked for
them merged, with a start button - and the earlier session had already shown why: they
could not find the config exe on the Desktop, and a tool whose entry point is unclear is
a tool that is not running.

So the settings window is now the program's face. With no arguments it opens; 開始 runs
the overlay **in the same process, in a thread**; 停止 (or closing the window) takes it
down. The reasons for in-process rather than spawning a child:

* 停止 actually stops it, immediately, with no second process to lose track of;
* a position nudge reaches the running overlay at once, because the controller and the
  loop hold the same objects;
* the old two-exe arrangement is what produced the orphaned windows and stale builds that
  cost time in the sessions before this one.

What did **not** merge: the command line. `--once`, `--presentation`, `--highlight` and
the console presentation are unchanged, and they are what the probes and the runbook use -
a GUI is not a thing to verify a fetch with. `main(default_to_config=True)` is set by the
entry scripts rather than inferred from "no arguments", because a test that calls
`main([])` must not open a window on whatever machine runs the suite.

### D22 — The overlay's thread owns the overlay's window

Two player-visible bugs came from one rule that was not being followed, so it is worth
stating plainly: **every window call for the overlay happens on the thread that created
it.**

* ``DestroyWindow`` only works from the creating thread. The overlay was built on the
  settings window's thread and destroyed from the loop's, so 停止 silently failed - the
  window stayed on screen - and the next 開始 built a second overlay over it while two
  threads drew into the same device contexts. That is the crash the player reported about
  ten seconds in.
* ``SetWindowPos`` from another thread posts messages to the owner and waits for it to
  process them. The overlay has no message loop (nothing needs one now the hotkeys are
  gone), so the position arrows **hung the settings window** with the call never returning.

The fix for both is the same shape: the controller's ``start`` runs the whole life of the
readout - create, draw, destroy - on one worker thread, and reports back through an event
whether the overlay came up. Anything the window wants done to it (a nudge, a re-anchor)
is **queued** in ``Watch.request_settings`` and carried out by that thread between its
sleep slices, with the caller waiting for the answer. The answer matters: when the loop is
busy fetching, the request times out and the window says the move did not happen rather
than pretending it did.

### D23 — The position buttons adjust; the settings configure

The first attempt made the arrows write into 對齊位移 x/y and save them. Then 重新校正位置
- the button the player asked for, "put it back where I configured it" - did **nothing**,
because the configured position moved with every press: there was no original left to
return to. The live run reported exactly that: `did not restore the position`.

So the two are separated, and the names now mean what they say:

* **顯示位置** (anchor, 對齊位移, the minimap rectangle) is the configuration. It changes
  when the player types in it, and it is saved;
* **位置微調**'s arrows are a **live adjustment** on top of it, held by the presenter and
  never saved. It is for "the game window moved" and "get this out of the way for a
  moment", and it lasts exactly as long as the readout does;
* **重新校正位置** drops the adjustment, **measures the game window again**, and re-reads
  the configuration against *that* rectangle. The re-measuring is the whole point, and the
  player said so: they move the game window while playing, the readout stays where the
  client used to be, and nothing brought it back. Recomputing from the rectangle captured at
  start - which is what the first version did - put the readout back on the *old* position
  and changed nothing.

The consequence worth stating: starting the readout again returns it to the configured
position. That is the same statement as the button, and it is the one that makes the
configuration the source of truth.

### D25 — "Ultra boss" is a name **on a daily window**, and is never hidden by distance

Two rounds of the same mistake, both reported by the player. First *"ultra boss 無法顯示, 應該是不受
距離限制的"*, then - after the exemption worked - *"1056 X 991 的 Devil Hound 才要顯示, 其他地方
是同名但非 ultra boss, json 數據應該有分別"*. They were right on both counts, and the second one
named where the answer had to come from: the payload.

**The map does say which spawn is the daily one; it says it in the length of the window.** Measured
across a whole live payload (50 entries, 2026-10-07):

| window | entries | what they are |
| --- | --- | --- |
| 1.00 h | 26 | the city cycles, one per zone - **including two `1 x Devil Hound` entries** with ten and twelve blocks |
| 2.00 h | 8 | the multi-boss event groups (`1 x Evolved Longarms + 1 x Irradiated Mother + …`) |
| 3.00 h | 1 | `1 x Devil Hound` at `1056,991`, a single fixed block - the daily boss |
| 0.08 h | 2 | short special spawns (Six-Armed Bandit) |

The player's rule, in two steps the same day: *"有些 Special Daily 是2小時的, 將規則簡化為大於
一小時的boss 不受半徑限制即可"*, then *"2小時的 boss 群不應該當是ultra boss, 也要受半徑限制"*.
Both statements hold at once, because the two-hour band is where the **groups** are:

* **a window longer than an hour** - threshold 1.5 h, inside the empty band between 1 h and 2 h, so
  neither a city cycle nor a daily can flip sides over a few minutes of drift;
* **and a spawn of exactly one boss.** Of the eight two-hour entries in the live feed, seven spawn
  several different bosses in one event (`1 x Flaming Zombie<br />2 x Riot Shield Guy`) and one
  spawns four of the same (`4 x Flaming Zombie`). A Special Daily is a *single* boss - one Devil
  Hound, one Behemoth - which is what makes it worth a row from anywhere. The count is in the name
  the map publishes, per boss, so no extra field is needed.

**The name list is gone**, from the settings file and from the settings window with it: a knob that
cannot affect anything is worse than no knob, and the map already answers the question.

**And a big boss is never hidden by the radius.** The radius decides which ordinary bosses are
listed; a big boss is always listed. Two details keep that from flooding a strip that fits
fourteen rows:

* **an out-of-range big boss is one row, not one per block.** The daily `1 x Devil Hound` lists a
  single block, but a name on a long window can list several; an event with blocks inside the
  radius is listed by those blocks (unchanged), and an event with none inside it is listed once,
  by its nearest one;
* **with no player position nothing changes** - there is no distance to be exempt from, and that
  case belongs to ``show_all_without_player``, which defaults to listing everything anyway.

Two counts stay honest about it: ``beyond_radius`` counts ordinary bosses out of range only, and
``nearby_sightings`` counts the rows the radius accounts for, so the console title never calls a
boss forty blocks away "nearby". A ``big_far`` note tells the console why such a row is there.

### D27 — The field notes come from the player's own maps, and the reading is checked

Two annotated screenshots the player sent on 2026-10-07 (kept in ``docs/evidence/``): their
*Bandits Spawn Locations* map, one red dot per block marking where the ``6 x Bandits`` stand
inside it, and their *Boss Fighting Map*, small red bar clusters marking the wall a boss can be
trapped against (its green dots are the player's own positions and are ignored).

``tools/build-fieldnotes.py`` reads both and generates ``domain/fieldnotes.py``. The parts worth
recording are the ones that went wrong first:

* **the grid is measured, not assumed.** The maps are stitched from 120 px tiles and each
  screenshot is cropped differently - the fighting map sits 37 px right and 6 px down from the
  spawn map - so each carries its own phase, taken from the long straight seams. A phase fitted
  to the marks themselves agrees to within 4 px, and every mark then sits at least 19 px inside
  its cell;
* **the anchor is the player's own**, and it is checked against the game: the bottom-right-most
  dot is block ``1058,1019``, and under that anchor every ``6 x Bandits`` spawn block the live
  boss map reports is in the table. The first version of the reader had this transposed
  (row/column) and matched one of three - the cross-check against the live map is what caught it;
* **red is not enough on its own.** The region outlines are drawn in the same pure red as the
  marks, and so are the maps' own labels. Blobs are filtered by size, by whether they sit on map
  art rather than black, and - decisively - by whether they lie *on a block boundary*, because
  the outlines run along the grid and the marks sit inside cells;
* **the code is a coarse reading of a continuous position.** The marks are at their true spots,
  so a three-by-three description cuts somewhere; roughly half the cells are within a tenth of a
  boundary, where ``L`` and ``C`` are a judgement call rather than a fact. That is inherent in
  asking for three letters, and the tables live in a generated file the player can correct.

A row shows **one** note, never two: the bandit note when the row is a bandit spawn, the wall note
for the same block otherwise - rule 3 in the player's words, and the only reading under which both
maps are useful, since their areas overlap almost entirely.

### D26 — The automatic re-anchor is the button on a timer, with three guards

R12: *"每30秒自動做一次overlay 位置校正, overlay 校正按鈕保留"* (2026-10-07). This feature has a
history worth keeping: the readout followed the client every few seconds until 2026-09-23, when the
player had it deleted - it moved the list under them while they were reading it, it re-measured a
window that had not moved, and there was no way to switch it off.

What is back is not that. It is the **button's own code path** (measure the client again, then place
the readout where 顯示位置 says) run on a timer, and the guards are what the old version lacked:

* **it moves only when the client has actually moved.** ``reposition`` answers with a note only when
  the corner it computes differs from the one the window is at, and the loop logs (and therefore
  acts on) nothing else. A stationary client produces an empty note and a silent pass - measured:
  one pass with the client still, `notes ['']`;
* **it never touches the player's nudge.** The button clears 位置微調 because that is what a button
  called 重新校正位置 means; the timer passes no nudge at all, so an arrow the player pressed
  survives every pass. Measured live: a (5, 5) nudge was still applied after the client moved
  60 px and the timer had re-anchored;
* **it can be switched off**, and it is a setting rather than a constant (``auto_align_seconds``,
  default 30, 0 = never) precisely because "there was no way to switch it off" is one of the
  reasons the first version was deleted;
* **it refuses a nonsense anchor.** A minimised window measures as a rectangle parked at
  ``-32000``; anchoring to that would hide the readout where nobody can see it, so a client that
  does not overlap the screen leaves the readout where it is and says so. The guard lives in the
  shared move path, so the button refuses it too.

### D24 — The tick boxes are a second window, and a tick belongs to one cycle

The player's sixth request: a box on every boss line, a left click on one hides that boss's
related lines, and the hiding must not survive into the next cycle.

**Why a second window.** The readout is created with ``WS_EX_TRANSPARENT``, and a window
with that flag is skipped entirely by the mouse hit test - it can never receive a click at
all. That flag is the whole reason "a click over the readout reaches the game" is provable
rather than hopeful, and it is not worth trading for a control. So the boxes live in a
window of their own, which does not have the flag, and which is kept out of the way by the
*other* documented hit-test rule: a layered window's transparent pixels let the mouse
through. The strip is cleared to nothing and only the boxes are drawn, so the only pixels
that can take a click are boxes; and since a window's hit test can only swallow clicks
where it has pixels, the worst case is one checkbox wide. This is measured, not assumed:
``tools/pc/probe-checkboxes.py`` does ``WindowFromPoint`` on a box (the column), in the
column's gaps and over the readout's text (the window underneath both times).

The boxes are **filled**, not outlined, for the same reason: an outline is a frame with a
transparent middle, and a click in the middle would fall through to the game.

**The hit test runs in screen coordinates.** ``WM_NCHITTEST`` carries **screen** coordinates while every mouse
message after it carries **client** ones, and the boxes are compared against client rectangles. Answering the
hit test with the wrong pair is invisible in the worst way: the window says "not mine", the system routes the
click to the window underneath (the game), and the box never hears about it - while ``WindowFromPoint``, which
never asks a window anything, still resolves that point to the column. That is how a passing probe shipped a
box the player could not click; the conversion is now explicit (``CheckColumn._to_client``) and pinned by a
contract test.

**The target is the row's cell, not the box.** The box is drawn eleven pixels square because that is what a
checkbox looks like, but the thing that takes the click is the whole row: the column's width by one line
height, filled at an alpha nobody can see, with the box drawn inside it. A layered window's hit test follows
the alpha, so an invisible-but-non-zero fill is a target - and aiming a mouse at an eleven-pixel square to
dismiss a row is a test of the player's aim rather than of their intent.

**Why the click has to be pumped.** Nothing arrives in a window procedure until its thread
dispatches the queue, and until this feature nothing in the project pumped - which is also
the deeper reason a cross-thread window call used to hang for ever (D22). The loop that owns
both windows now pumps inside its sleep slices, and a tick sets a flag that makes the next
slice redraw, so the row goes within a tenth of a second instead of at the next tick.

**What a tick hides.** One *spawn*, not one line and not one name. A boss event in the live
map lists every block it can be at - the ``6 x Bandits`` the player pointed at had three -
so hiding one line and leaving its siblings is not what was asked for, and the example they
gave is exactly this case. The name is not an identity either: the live map carries two
separate ``2 x Bandits`` events at once, and hiding by name would take out a boss nobody
pointed at. The key is therefore ``(event_id, the cycle's start time)``, with ``game_id`` as
the fallback for a payload that publishes no usable ``event_id`` (absent, empty, or the
``"0"`` this feed writes where it has no value).

**Why ``event_id`` and not ``game_id``** (the mistake this shipped with, found on 2026-10-23
during the Halloween event). ``game_id`` is the entry's **position in the payload**, not an
id, and the payload is a list that is rebuilt all the time: one fetch apart, a
``3 x Six-Armed Bandit`` spawn was inserted at position 8 and every spawn after it slid one
place - ``6 x Bandits`` (``event_id`` 573048, start 1792717860) moved from ``game_id`` 14 to
15, while ``game_id`` 14 became ``4 x Bandits``. Since the dismissal is stored as a key, the
slide either lost the tick (the hidden boss came back) or, worse, handed it to a different
boss of the same family (``4 x Bandits`` vanished, nothing was pointed at it). The player's
report was "打完同類boss 後點選 checkbox，列表不斷刷新", and this is exactly that: rows
changed on every fetch. ``event_id`` stayed 573048 through all of it; a respawned boss is
expected to carry a new one (not live verified, which is why the key keeps the cycle's
``start_time`` as well).

**Why the next cycle shows it again.** Two independent mechanisms, because this is the part
the player asked for explicitly:

* the key contains the cycle's **start time**, so the next spawn of the same boss - same
  name, same blocks - is a different key and nothing hides it;
* after every successful fetch the dismissal is dropped if the feed no longer lists that
  spawn, which is what the end of a cycle looks like from here.

Neither is a timer, and neither is a setting: nothing here is written to the settings file,
so a tick can never become a permanent preference by accident. The end of a dismissal is the
cycle.

### D21 — Position is set by hand, not watched

The readout used to re-anchor itself to the client every five seconds. By 2026-09-23 it
was not working, and the player asked for it to go - replaced by position buttons. Both
halves of that are worth keeping:

* **the feature was worse than it looked.** Re-anchoring moved the list under the player
  while they were reading it, and it could not be switched off;
* **a nudge must be visible.** The arrows act on a running overlay immediately and are
  stored in the offsets, so the position is aimed by looking at the game - which is how
  anyone would place it anyway. The offset is an *inward* inset, so which way it moves
  depends on the corner; `layout.nudged` works that out so an arrow always means "move
  the readout that way", and a test pins the sign for every anchor.

Follow's removal took `watch_pid_seconds` with it: a setting that exists only for a
feature that is gone is a setting that lies about what the tool does.

### D17 — The overlay is the answer; the console is the explanation

The window over the game now draws **only the boss rows**: no header, no waypoint, no
notes, no age, and no reserved band for a title. That is what the player asked for, and
it is a reasonable thing to want - the header repeats what the minimap already shows and
the notes are diagnostics, not something to read while fighting.

The risk it creates has to be answered somewhere, because the removed lines were exactly
the ones that told a correct empty readout from a broken one: "20 格內 / 半徑外 154 個 /
已更新 0 秒前" is how a person knows the feed is alive. So the split is now explicit:

* the **overlay** is the answer - the list, and nothing else;
* the **console** is the explanation - the same rows with the header, the notes and the
  age around them, and it is what `--once`, the runbook and every log show.

Rows are filtered by one flag (`view.rows_for(..., extras=False)`), not by two row
builders, so the two renderings cannot drift: a test asserts that every overlay row
appears in the console rendering. One exception survives in the overlay, deliberately:
the "還有 N 行未顯示" row, which appears only when the maximum height is genuinely
hiding bosses. Silence there would read as "that is the whole list", which is the one
misreading the overlay cannot afford.

### D18 — A regression the tests could not see, because they built the object the wrong way

Commit `d409401` moved the font work into `_game_font_face` and left the hotkey
registration **after one of its `return`s**. The overlay kept working, the ledger kept
saying "F8 really registers as a global hotkey", and the live runs after that commit
simply no longer printed the line that would have shown otherwise - nobody was looking
for its absence.

The unit tests did not catch it either, and that is the interesting part: they build the
presenter with `OverlayPresenter.__new__(...)` and set the attributes by hand, because
the real constructor wants a game window and a Windows overlay. `__init__` was therefore
never executed by any test, so a statement that never runs is invisible to all of them.

Two changes: the registration is its own method called from `__init__`, and a test
constructs the presenter **the way the tool does** - stub overlay class, stubbed window
lookup, real constructor - asserting the key was taken and that a refusal is reported
rather than swallowed. `tools/pc/probe-config-gui.py` and the hotkey probe fill the same
role on the machine: the line is in the run log, and its absence is now a thing to check
rather than a detail.

### D12 — The window follows its content

The height was a fixed setting, and the live run showed it clipping the *notes* at the
bottom of the list — the one part that says whether an empty readout is correct or a
bug, so the worst possible thing to lose silently. The window now sizes itself to what
it has to show, up to the configured height as a maximum, and anything still over that
limit appears as a final line saying how many lines were hidden.

### D13 — There is no hotkey any more, and that is the point

The one global hotkey this project ever had toggled whitelist mode. When the whitelist
was replaced by coordinate styles (D19) it had nothing left to toggle, so the whole
apparatus went: `RegisterHotKey`/`PeekMessage`, the key table, `--hotkey`, the setting,
`tools/pc/probe-hotkeys.py`, and the Windows message pump that only hotkeys wanted.

It is worth recording what it taught while it existed, because it is why its removal was
easy to justify: a hotkey another application holds cannot be registered, and the toggle
then simply does not exist for the player — a failure that had already been misread once
as a conflict when it was two of this project's own overlays competing. A control that
can silently not exist, for a feature that no longer exists, is not worth its code.

Start, stop and position are buttons in the settings window now. Nothing in the tool
registers a hotkey, pumps a message, or reacts to input at all.

### D10 — No game, no overlay

The overlay is a readout *of the running client*: it is anchored to the client's
rectangle and it reports where that client's player is. With the client closed there
is no rectangle to anchor to and no player to measure, so the window is not opened at
all. This is enforced by refusing at construction (``GameNotRunning``, exit code 3)
and by deliberately **not** letting ``make_presenter``'s fallback-to-console path
swallow it — a silent fallback would ignore the presentation the player chose. The
console presentation is never gated, because checking the tool before starting the
game is what it is for.

### D7 — The fetch is a `GET`, and the clock and the network are injected

The profiler client takes a `transport` callable, so the parsing and the whole
refresh are tested against the recorded payloads in `tests/fixtures/` with no
network, and the domain takes `now` as an argument so "an expired boss is not
shown" is a test rather than a race.

## 4. Architecture

```text
        settings.json  (+ command line overrides)
                    |
        [services] dfprofiler GET  --->  boss map + profile (gpscoords, account name)
                    |
        [domain] parse -> events -> sightings
                    |
        [domain] plan:  whitelist? -> radius? -> nearest first -> cap
                    |
        [ui] rows (text + colour) --> overlay window (client area or screen) | console
```

| Module | Responsibility | Runs/tests on macOS |
| --- | --- | --- |
| `domain/geometry.py` | `Block`, chebyshev/euclidean, the bearing words | yes |
| `domain/bosses.py` | boss-map parsing, `BossEvent`, `Sighting`, `expand` | yes |
| `domain/whitelist.py` | whitelist parsing, matching, JSON form | yes |
| `domain/settings.py` | validated settings, clamping, round trip | yes |
| `domain/plan.py` | the whitelist/radius/ordering/cap rules, the tier, the notes | yes |
| `services/profiler.py` | the two `GET`s, `player_block`, `fetch_state` | yes (with a fake transport) |
| `services/window.py` | game client rectangle, screen size, fullscreen risk | types only |
| `ui/layout.py` | anchor → top-left corner arithmetic | yes |
| `ui/panel.py` | the layered click-through overlay window | contract tests only |
| `ui/view.py` | plan → text rows, the two formats, the width budget, the colours | yes |
| `ui/config_gui.py` | the settings window; its data half is pure and tested | the data half |
| `app.py` | settings, poll loop, presenters, CLI, fail-closed | yes (with fakes) |

### 4.1 Data contracts

```text
Block            { x, y }
Bearing          { dx, dy }        -> blocks, horizontal, vertical, describe(style)
BossEvent        { game_id, event_id, name, amount, blocks[], start, end, boss_num, event_type, title }
Sighting         { event, block }                       # one place, one boss
WhitelistEntry   { block, radius, label }               # contains(block)
Settings         { user_id, radius_blocks, whitelist_mode, whitelist[], ... }
BossRow          { name, block, amount, is_mission, distance, bearing, minutes_left, whitelisted }
Plan             { rows[], player, notes[], counts... }
Row              { text, colour, bar? }                 # the overlay's input
```

### 4.2 One pass

```text
tick(now):
  if now >= next_fetch:      refresh()            # GET bossmap + profile, or record the error
  if now >= next_window_check: follow()           # re-anchor to the client rectangle
  if the toggle hotkey was pressed: flip whitelist mode and save
  draw(plan(now), status(now))                    # build the plan, then draw it
```

## 5. What is verified, and what is not

Verified live on the development machine, 2026-09-22, against `dfprofiler.com`
(full records in `docs/verified-facts.md`):

* the boss-map and profile schemas, the `gpscoords` format, and the two coordinate
  spaces;
* `--once` printing a real plan: player `1057,1017`, five bosses within 6 blocks,
  each with a bearing and a distance, and a JSON export carrying the counts;
* whitelist mode: one entry (`1054,987:3`) suppressing 159 of 162 sightings and
  showing three bosses 28–32 blocks away, i.e. outside the radius — the whitelist
  overriding it, as designed;
* 144 tests green, including the contract tests that pin the overlay's style flags and
  that neither Windows module calls anything that writes or sends input.

Verified live on the game PC, 2026-09-22 (client windowed at 1280x720 at
`(242,134)`), with the artifacts in `docs/evidence/`:

* **the overlay is drawn over the game's own client area** — it reports
  `visible=True at (256,148)-(686,388)`, which is exactly the client origin inset by
  the configured 14 px — and it is visible in a capture of that client area;
* the game's **own minimap read `1057 X 1017`** while the readout's header read
  `1057,1017`, which is the independent cross-check that the profiler's `gpscoords`
  is the coordinate the client itself displays;
* **clicks pass through and focus is not taken**: `WindowFromPoint` at the overlay's
  centre resolved to the window underneath, and the foreground window was unchanged;
* the client-rectangle measurement is correct on that machine at its scaling
  (`tools/pc/probe-window.py`);
* the transparent 10 px readout renders with the game showing through, the labels are
  Chinese, and the window sizes itself so the notes are not clipped.

Not verified — and not claimed:

* borderless-windowed presentation, and a display with DPI scaling;
* whether the overlay follows the client when the window is *moved* (the re-anchor
  runs on a timer, but no run has recorded a move);
* whether `gpscoords` updates as often as the player expects — it is the account's
  last known position, so the tool shows the age rather than assuming a cadence.

## 6. Risks and open questions

* **Profiler freshness.** `gpscoords` is the account's last known block. If the game
  reports it rarely, a boss bearing is measured from where the player *was*. The
  panel shows the age; the honest fix would be an in-memory global-coordinate reader
  (§2.1), which does not exist yet.
* **Rules risk.** Whichever way it is built, a third-party tool that reads the game
  or its community data is a rules question the operator owns. This tool sends no
  input and changes no gameplay, which keeps it in the read-only category; drawing
  over the client is the one place it is more intrusive than the sibling project's
  side panel, which is why the safer presentation is always available.
* **Fullscreen.** An overlay cannot be drawn over exclusive fullscreen. Reported,
  not worked around.
* **The boss map is a third party's output.** A schema change must surface as
  "fewer bosses found" (the parser is defensive and the tests use a real payload),
  never as a wrong coordinate.
* **Client updates.** Nothing here reads client memory or offsets, so a client
  update does not break it — that is a benefit of D2 over the in-memory route.

Open questions for the first game-PC session:

1. Does the overlay appear over the client in windowed and borderless-windowed mode,
   and does it stay above the game while the client is focused?
2. Does the client rectangle returned by `GetClientRect` + `ClientToScreen` place
   the overlay exactly where intended, at the display's DPI scaling?
3. Does a click over the overlay reach the game, and does the game keep keyboard
   focus while the overlay is up?
4. With a non-empty whitelist and the toggle, does `F8` flip the mode in the panel
   within a frame?
