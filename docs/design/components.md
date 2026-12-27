# Components

What each component is for, and how to use it. `SIMPLECUT_PAGE=gallery pnpm dev` shows them all; the code is in `desktop/src/renderer/components`.

## Icon

Line icons drawn on a 20 px grid with a 1.6 px stroke. They take the color of the text around them.

- Use only the names shown. Add a new drawing to this set before using it.
- Give `label` only when the icon stands alone and isn't inside a button.
- `suggest` marks something SimpleCut proposed or explains. Don't use it as decoration.

## Button

A labelled action. Say exactly what happens: “Export the film”, not “OK”.

- `primary`: the one step that moves the film forward. One per area.
- `solid`: asks SimpleCut to think, or sits on a picture.
- `neutral`: everything else. `ghost`: skippable steps. `danger`: removes something, and undo must bring it back.
- `sm` inside panels, `md` by default, `lg` beside a Composer or as the last step.

## IconButton

A round button for actions people know by picture: back, undo, redo, play. `label` is required and shows as a tooltip. Anything less familiar gets a Button with words.

## ToggleButton

One setting that is on or off, yellow when on. Use it for Lock and Snap to beat. For a choice between named options use SegmentedControl.

## SegmentedControl

Two to four short options, one always chosen: sound, speed, quality. Keep each option to one or two words. More options, or ones that need explaining, become OptionRows.

## TextField

One line of text with its label above. `attention` turns an empty field yellow when the film is waiting on an answer. Use `hideLabel` only where a face or picture beside it already says what it is for.

## Slider

A value people judge by feel: how far music drops, how the film splits. Always show the number, either with `unit` or in the picture that it changes. With `origin`, a double-click puts it back.

## LookTile

A way a clip could look, shown on the clip itself: As filmed, Warm, Film. One of the group is always chosen.

## Composer

Where people tell SimpleCut what they want in their own words. Full size on Home for the brief, `compact` under the storyboard for changes. Pass attachments and settings as children and the button that sends it as `action`. One per screen.

## Panel

The only container. Everything on a screen sits in a panel or directly on `bg`.

- `nested` for a card inside a panel. Never nest deeper than that.
- `proposal` outlines edits SimpleCut suggests and hasn't made. It always offers Dismiss and Apply.
- No shadows and no borders: grounds separate panels.

## Tag

A short fact that can't be clicked. `neutral` for what SimpleCut noticed, `proposal` for a change waiting on a yes, `selected` for something the person chose.

## StatusRow

Which computer is doing the work. The dot always comes with a word, so color is never the only signal.

## ProgressBar

Work with a known end. The label says what is happening now, and a Cancel or Pause button sits nearby.

## AppBar

The top of every screen inside a film: where you are, the four stages, and what you can do here. The stage names stay Brief, Footage, Film, Export. Pass undo, redo and the main button as children.

## NavItem

A place in the sidebar. The sidebar appears only on Home and the library screens, never inside a film.

## FilmCard

A film in the library. The picture is the film's own best frame. `note` says what to do next or what has happened: “2 clips to review”, “Exported”.

## ChoiceCard

An answer you pick by picture: places, people, must-haves. Cards left out fade but stay on screen, so a choice is easy to take back.

## OptionRow

One of a few options that each need a line of explanation, such as the export kinds. Exactly one is selected.

## MediaRow

A small picture with words beside it: must-haves, proposed edits, faces. `round` for people. `pending` fades something not found yet.

## ClipTile

A clip on the storyboard. Its width is its running time: use one scale for the whole storyboard, and let a long chapter wrap onto another line.

- Yellow lock: the person fixed this clip, and new suggestions leave it alone.
- Yellow outline: selected.
- `solid` outline with a tag: a change waiting on a yes. Pass it as `change`.
- Never narrower than 64 px. Under 120 px wide the time is hidden to leave room for the name, and the full name and time show in a tooltip.

## SplitBar

How the film divides between family and places. The two percentages are always written out. Name the place when you can: “Island”, “Coast”.

## Transport

Playback controls that float over the picture, 16 px from its bottom edge. Dark in both themes, because it sits on footage.

## TrimStrip

The whole original take, with the part in use between two yellow handles. Drag a handle, or focus it and use the arrow keys. Pass frames from the whole take, not only the used part, so people can see what they could extend into. Set `snap` to the beat length when Snap to beat is on.

## LaneClip

A clip in the timeline. The kind sets its color and height: `title` blue, `film` its own frames, `sound` coral, `music` green. Colors are the same in both themes. Every lane also has a written label at its left.
