---
name: SimpleCut
description: A desktop app that turns trip footage and a short brief into a finished film. Dark and light, neutral, one yellow.
colors:
  bg: "#0e0e0e"
  well: "#141414"
  surface: "#181818"
  surface-raised: "#232323"
  control: "#2e2e2e"
  control-strong: "#434343"
  track: "#4a4a4a"
  solid: "#f5f5f5"
  on-solid: "#141414"
  text: "#f5f5f5"
  text-soft: "#dadada"
  text-muted: "#c4c4c4"
  text-quiet: "#a8a8a8"
  text-ghost: "#8e8e8e"
  accent: "#ffd43b"
  on-accent: "#1c1600"
  accent-edge: "#ffd43b"
  accent-text: "#ffd43b"
  accent-wash: "#38310f"
  danger: "#ff9c8f"
  ready: "#6fd08c"
  family: "#ff9a76"
  on-family: "#3a1206"
  places: "#2f8fa6"
  lane-title: "#a9d3f2"
  on-lane-title: "#0f2a3e"
  lane-music: "#245c3d"
  lane-music-wave: "#8fe0b0"
  lane-music-label: "#143a26"
  on-lane-music: "#d3f5e0"
  float: "#0e0e0e"
  on-picture: "#f5f5f5"
  on-picture-soft: "#dadada"
  scrim: "rgba(10,10,10,0.88)"
  shade: "rgba(14,14,14,0.74)"
  bg-light: "#f0f0f0"
  well-light: "#ffffff"
  surface-light: "#ffffff"
  surface-raised-light: "#f2f2f2"
  control-light: "#dedede"
  control-strong-light: "#cbcbcb"
  track-light: "#b8b8b8"
  solid-light: "#141414"
  on-solid-light: "#f5f5f5"
  text-light: "#141414"
  text-soft-light: "#303030"
  text-muted-light: "#454545"
  text-quiet-light: "#5c5c5c"
  text-ghost-light: "#6a6a6a"
  accent-edge-light: "#1c1600"
  accent-text-light: "#6b5300"
  accent-wash-light: "#fff0b0"
  danger-light: "#961a12"
  ready-light: "#1f7a3d"
typography:
  display:
    fontFamily: "Onest, system-ui"
    fontSize: "72pt"
    fontWeight: 400
    lineHeight: 1.04
    letterSpacing: "-0.04em"
  question:
    fontFamily: "Onest, system-ui"
    fontSize: "44pt"
    fontWeight: 400
    lineHeight: 1.1
    letterSpacing: "-0.035em"
  narration:
    fontFamily: "Onest, system-ui"
    fontSize: "30pt"
    fontWeight: 400
    lineHeight: 1.22
    letterSpacing: "-0.02em"
  stat:
    fontFamily: "Onest, system-ui"
    fontSize: "64pt"
    fontWeight: 300
    lineHeight: 1
    letterSpacing: "-0.04em"
  screen-title:
    fontFamily: "Onest, system-ui"
    fontSize: "24pt"
    fontWeight: 500
    lineHeight: 1.2
    letterSpacing: "-0.02em"
  panel-title:
    fontFamily: "Onest, system-ui"
    fontSize: "20pt"
    fontWeight: 500
    lineHeight: 1.25
    letterSpacing: "0"
  card-title:
    fontFamily: "Onest, system-ui"
    fontSize: "18pt"
    fontWeight: 500
    lineHeight: 1.4
    letterSpacing: "0"
  control-label:
    fontFamily: "Onest, system-ui"
    fontSize: "16pt"
    fontWeight: 500
    lineHeight: 1.4
    letterSpacing: "0"
  body:
    fontFamily: "Onest, system-ui"
    fontSize: "15pt"
    fontWeight: 400
    lineHeight: 1.4
    letterSpacing: "0"
  note:
    fontFamily: "Onest, system-ui"
    fontSize: "14pt"
    fontWeight: 400
    lineHeight: 1.4
    letterSpacing: "0"
rounded:
  sm: "12pt"
  md: "20pt"
  lg: "28pt"
  xl: "36pt"
  pill: "999pt"
spacing:
  s1: "4pt"
  s2: "8pt"
  s3: "12pt"
  s4: "16pt"
  s5: "20pt"
  s6: "24pt"
  s7: "28pt"
  s8: "40pt"
  s9: "56pt"
components:
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.on-accent}"
    typography: "{typography.body}"
    rounded: "{rounded.pill}"
    padding: "0 24pt"
    height: "48pt"
  button-solid:
    backgroundColor: "{colors.solid}"
    textColor: "{colors.on-solid}"
    typography: "{typography.body}"
    rounded: "{rounded.pill}"
    padding: "0 24pt"
    height: "48pt"
  button-neutral:
    backgroundColor: "{colors.control}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
    rounded: "{rounded.pill}"
    padding: "0 24pt"
    height: "48pt"
  button-neutral-hover:
    backgroundColor: "{colors.control-strong}"
  button-small:
    backgroundColor: "{colors.control}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
    rounded: "{rounded.pill}"
    padding: "0 18pt"
    height: "44pt"
  button-dense:
    backgroundColor: "{colors.control}"
    textColor: "{colors.text}"
    typography: "{typography.note}"
    rounded: "{rounded.pill}"
    padding: "0 14pt"
    height: "32pt"
  button-danger:
    backgroundColor: "{colors.control}"
    textColor: "{colors.danger}"
    typography: "{typography.body}"
    rounded: "{rounded.pill}"
    padding: "0 18pt"
    height: "44pt"
  segmented:
    backgroundColor: "{colors.control}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
    rounded: "{rounded.pill}"
    padding: "4pt"
    height: "48pt"
  segmented-selected:
    backgroundColor: "{colors.solid}"
    textColor: "{colors.on-solid}"
  field:
    backgroundColor: "{colors.bg}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
    rounded: "{rounded.pill}"
    padding: "0 18pt"
    height: "44pt"
  nav-item-selected:
    backgroundColor: "{colors.accent-wash}"
    textColor: "{colors.accent-text}"
    typography: "{typography.body}"
    rounded: "{rounded.pill}"
    padding: "0 14pt"
    height: "46pt"
  panel:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
    rounded: "{rounded.xl}"
    padding: "24pt"
  panel-nested:
    backgroundColor: "{colors.surface-raised}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "16pt"
  list-row-selected:
    backgroundColor: "{colors.accent-wash}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "8pt 16pt"
    height: "56pt"
  notice:
    backgroundColor: "{colors.surface-raised}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "4pt 16pt"
  notice-warning:
    backgroundColor: "{colors.accent-wash}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "4pt 16pt"
  status-on-picture:
    backgroundColor: "{colors.float}"
    textColor: "{colors.on-picture}"
    typography: "{typography.note}"
    rounded: "{rounded.pill}"
    padding: "0 12pt"
    height: "28pt"
  lane-music:
    backgroundColor: "{colors.lane-music}"
    textColor: "{colors.on-lane-music}"
    typography: "{typography.note}"
    rounded: "{rounded.sm}"
    padding: "0 10pt"
    height: "40pt"
---

# Design System: SimpleCut

Colors, type, spacing and corners come from `docs/design/tokens.json`, and icons from `docs/design/icons`. `pnpm design`
writes them into `desktop/src/renderer/design` (a test fails if they differ). Controls come from
`desktop/src/renderer/components`.

## Overview

The interface is quiet so the person's footage is the brightest thing on screen. Neutral grounds, rounded panels, big
plain controls, one yellow. Nothing in the window is a stock macOS control.

**Key characteristics**
- Dark and light, following the Mac unless Settings › Advanced › Appearance says otherwise.
- Yellow is the person's own choice. Nothing else is yellow.
- Onest, bundled with the app, 15 pt body, 14 pt smallest.
- Anything pressed is a pill. Anything that holds something is a rounded rectangle.
- No borders and no shadows; grounds and space separate things.
- No purple and no amber.

**Rejected:** pro-editor density, dashboards, toys, walls of text, hairline tables, stock controls.

## Colors

Every color has a dark and a light value and is used by name; a view never asks which theme it is in.

**Who decided.** Two signals that never swap:
- `accent` (yellow) marks what the person chose: the primary button, locks, trim handles, selection.
- An outline in `solid` with the `suggest` icon marks what SimpleCut proposes and hasn't done. The engine applies
  changes at once today, so nothing in the app uses it yet.

**Grounds**, in order: `bg`, `surface`, then `surface-raised` or `control`. `surface-raised` never sits directly on
`bg`, and a field filled with `bg` never sits on `bg` (in light they'd vanish). Use `--raised` and
`--field`: a `Panel` sets both, so they are `surface` on the page, and `surface-raised` and `bg` inside a panel.

**Meaning**
- `accent-text` for yellow words and icons; `accent` is a fill only. Thin yellow marks get a 1.5 pt `accent-edge`.
- `accent-wash` under a selected row, and under anything waiting for the person.
- `ready` (green) and `danger` always come with a word. Work in progress is a `places` dot with `text-muted` words.
- `family` and `places` describe the film's balance and its sound, never buttons.
- On footage: `on-picture`, `on-picture-soft`, `float`, `scrim`, `shade`. The same in both themes.
- Timeline lanes keep their colors in both themes: green is always music.

Text contrast is checked by a test for the pairs named in `tokens.json`. Don't make a new pair without adding it.
With Increase Contrast on, the quieter text steps move one step stronger.

## Typography

Onest from the app bundle, registered at launch, never from the network. Styles are in the front matter; views use
the `.type-screen-title` classes for headings; everything else inherits `body`.

- `screen-title` 24: the page or the thing in view. `panel-title` 20: panel and sheet headings, empty states.
- `card-title` 18: names on pictures, chapters. `control-label` 16: the heading over a control.
- `body` 15: everything else. `note` 14: counts, times, second lines. Nothing is smaller.
- `display`, `question`, `narration`, `stat`: only on the designed screens that need them.
- Digits that change in place or line up down a list are tabular (`.time`) and right-align in lists. Elsewhere they
  are plain: Onest's tabular digits leave a gap around a 1.
- Sentence case, in the app's own menus too; only the system menu bar uses title case. Plain verbs, no exclamation
  marks. People make "films"; "project" is only the code's word. The full explanation goes in hover help.

## Layout

- Window: 1280 × 800 at least, designed at 1440 × 900.
- Page margin and panel padding `space-6`; panels `space-4` to `space-6` apart; buttons in a row `space-2`.
- Side columns 300 to 392 pt, scrolling on their own. Pictures give up space first; the primary button never leaves
  the window.
- Press targets are at least 44 pt, apart from the dense size.
- **Dense size:** 32 pt controls with 14 pt text, only in Settings, `ListRow` and Recordings.
  Put `.dense` on the container.

## Elevation & Depth

Depth is a change of ground. No shadows, except under a `Popover` (black 25%, 24 pt blur, y 8). No materials.

## Shapes

Continuous corners: panels 36, cards 28, clips and rows 20, thumbnails and timeline clips 12, checkboxes 8. Buttons,
fields, tags, sliders and tabs are capsules. Faces are circles. Rounder outside, less round inside.

## Components

The closed set. Guidelines for the first group are in `docs/design/components.md`.

| Group | Components |
| --- | --- |
| Actions | `Icon`, `Button`, `IconButton`, `ToggleButton` |
| Inputs | `SegmentedControl`, `OptionRows`, `TextField`, `TextArea`, `Slider`, `Checkbox`, `Select`, `Stepper`, `Composer`, `SettingRow` |
| Containers | `Panel`, `Sheet`, `Popover`, the menu (`menuButton`, `menuAt`), `Tag`, `Notice`, `EmptyState`, `Toast`, `More` |
| Status | `Status`, `StatusRow`, `ProgressBar`, `Meter`, `ProgressRing`, `StepStrip`, `ShareBar` |
| Navigation | `AppBar`, `NavItem`, `PressRow` |
| Cards and rows | `FilmCard`, `ChoiceCard`, `MediaRow`, `ListRow`, `SongTile`, `VideoCard`, `SwapTile`, `Face` |
| Editing | `ClipTile`, `LookTile`, `SplitBar`, `Transport`, `Scrubber`, `TrimStrip`, `LaneClip`, `RecordingLane`, `UseLine` |

Under each is the browser's own control (`<button>`, `<select>`, `<dialog>`, the popover API), so keyboard and
VoiceOver come from the platform. No UI package. `SIMPLECUT_PAGE=gallery pnpm dev` shows them all.

Styles load from one file per page (`styles.css`, `gallery/styles.css`), in order; nothing else imports CSS.

**Settings talk about what people see**, not how it works: no file names from the setup, no model or codec names where a
plain word exists. What only helps with a problem goes under "For troubleshooting".

**The rest**
- **Notice:** `--raised` (warnings `accent-wash`), `radius-md`, an icon, one line, small buttons. For errors and
  blockers, not for explaining a screen.
- **EmptyState:** a 40 pt icon in `text-quiet`, a `panel-title`, one line, one button.
- **ListRow:** 56 pt, `radius-md`, clear at rest, `--raised` on hover, `accent-wash` when selected. Numbers go right.
- **Checkbox:** 22 pt, 8 pt corners, `control`; `accent` with a check when on. Also the on/off control in Settings,
  with `hideLabel`: the system has no switch.
- **Select:** a neutral pill with a chevron that opens a menu, for longer lists.
- **Stepper:** a number between a minus and a plus.
- **Sheet:** a `Panel` over the window, 560 pt, actions bottom right. Escape closes it.
  What must be read before pressing goes in `before`, which stays beside the buttons while the rest scrolls.
- **Popover, menu:** at `radius-lg` and `radius-md`, with the only shadow. A shadow doesn't show on dark, so there
  they are `surface-raised`.
- **Menus are ours**, drawn in the window, with arrow keys, typing to find, and Escape. So are confirmations: a `Sheet`
  through `confirm()`.
- **VideoCard:** one video or segment: picture, name, one quiet line, then what's special about it.
- **Cut has two views**, switched at the top left and remembered: Storyboard (every clip as a card) and Timeline (the
  whole film in lanes, with the selected clip's trim above it).
  The storyboard's "Edit this clip" and a clip's menu open its Color, Frame and Title directly.
- **Overlay:** Recordings and Settings take over the app, below the window's buttons, with an X at the top right and Esc.
  SimpleCut has one window; don't open another.
- **LaneHandles:** the selected clip's edges on the timeline. Drag to make it longer or shorter; the clips after it move
  along while you drag. On a clip under 36 pt wide they sit just outside it.
- **RecordingLane:** a whole recording: used, not used, unusable, the best moment, and flags to drag.
- **Scrubber:** the thin line along the bottom of a film. The ruler and the arrow keys do the same.
- **More:** a line that opens, with our chevron.
- **Toast:** the last thing that went wrong, on a `float` capsule.
- **SongTile:** a cover at `radius-md` with add and play as `IconButton`s.
- **Tour:** pages to step through, one thing on each: words beside a picture (or above it, `wide`), dots, Back, Skip and
  Next. The introduction uses it, and What's new will. Its pictures are the app's own components over stock photos
  (`welcome/SOURCES.md`), never drawings of the app and never anyone's footage.
- **ProgressRing:** `accent-edge` on `control`, so the thin arc shows on light.
- **StepStrip:** a video's five analysis steps as icons.
- **Tooltip:** the `title` attribute.

**Icons:** `<Icon name>`, drawn on a 20 pt grid with a 1.6 pt line and round ends. Add the drawing to
`docs/design/icons`, then run `pnpm design`. No other icon set.

**Focus and motion:** keyboard focus is a 2 pt `accent-edge` ring, 3 pt out. Motion only answers what the person did
and is instant with Reduce Motion on. Sheets, popovers and menus arrive in 150 ms (a fade and a few points of travel);
what is pressed darkens at once.

## Do's and Don'ts

### Do
- **Do** give each area one primary button; everything else is neutral, ghost or in a "…" menu.
- **Do** take every color, size and corner from a token, and every control from `components`. A test fails if a
  view contains a literal color, a corner size or a bare control.
- **Do** add what's missing here first, for both themes, then use it.
- **Do** pair every color that means something with a word or an icon.
- **Do** say what SimpleCut saw and why it chose it, in plain words.
- **Do** check every screen in dark and light, with the synthetic library only.

### Don't
- **Don't** use yellow for decoration, status or anything SimpleCut did.
- **Don't** nest deeper than a panel inside a panel.
- **Don't** draw borders, hairlines or shadows between things.
- **Don't** show stock controls. The exceptions: the menu bar, open
  and save panels, permission prompts, the open list of a `Select` and the player's video layer.
- **Don't** restyle a component where it's used.
- **Don't** mention models, scores or confidence.
- **Don't** put a real person's frame, name or place in a mock, a test or a document.
