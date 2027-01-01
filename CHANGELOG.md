# Changes

The section for a version becomes its release notes, and SimpleCut shows them when it finds that version. Write for people
who use the app.

## 0.4.0

- **Tall and 4:3 films.** Make a film for a phone held upright, or for a tablet or folding phone. Choose the shape when you start,
  or change it any time beside the storyboard
- **Everyone stays in the picture.** SimpleCut finds the people and animals in each clip and follows them. A group that
  doesn't fit is shown smaller, with a blurred copy around it. When nobody is in a clip, your AI says what it's about. You can set
  any clip's framing yourself in its Frame tab
- **Titles in every shape.** All the painted titles and chapter cards are laid out for tall and 4:3 films too
- **The preview shows the blurred sides** of upright videos in a wide film, as the finished film does

## 0.3.1

- **Change your mind about the film.** Edit what you wrote about it, and SimpleCut makes a new story and a new cut from it
- **Asking for a change works better.** "Shorter campfire, more of the dog" keeps some of the campfire and adds the dog. What your
  description leaves out stays out, unless you ask for it back. And SimpleCut tells you what really changed, clip by clip
- **No more false alarms about must-haves.** One that's still in the film is no longer called missing. When you take one
  out yourself, SimpleCut leaves it at that, and you can bring it back beside the storyboard. Press Leave it out on one you don't need
- **Time left.** While SimpleCut goes through your footage, it says about how long that will take on your computer
- **SimpleCut for Linux.** One command installs it, updates it and removes it. It uses your graphics card, and finds Ollama and
  LM Studio. It's new, and has only been tested on one PC with an NVIDIA card

## 0.3.0

- **Full-screen titles.** Start a film or a chapter with a picture made for the occasion: snow around a cottage, balloons
  going up, fireworks over a city. There are more than 70, for holidays, birthdays, weddings, trips and seasons. The pieces
  move, the words come out on a beat, and your film begins
- **Or just the lettering.** Any theme's typeface also works over your video
- **Titles made for your film.** After every cut, SimpleCut offers three titles beside the storyboard. Get the Titles AI
  (6.4 GB, optional), and it paints a picture for each one from what's in your film, on your own computer. It needs macOS 26 or a
  Windows PC, with 16 GB of memory. You can turn this off in Settings
- **Choose your AI when you start.** The introduction lists what SimpleCut needs and what's optional, and downloads it all
  while you look around
- **Already have Ollama or LM Studio?** SimpleCut finds them, picks a model that suits it, and there's much less to download.
  If you have neither, it downloads its own AI and looks after it. Another address goes under Advanced
- **A card for each chapter.** Your AI writes a few words for every chapter and picks a picture that suits it. With the Titles AI,
  each one is painted from what's in the chapter, in the style of your film's opening. Under "Chapter names" beside the storyboard
- Models that Ollama runs on its own servers are no longer listed as if they were on your computer
- **Suggest.** SimpleCut knows what's in your film. Ask for words, and it gives you three ideas with a theme for each
- **Chapter cards.** A simple version of the same picture can introduce every chapter. Under "Chapter names" beside the
  storyboard, choose Cards
- Titles are drawn at your film's full size, up to 4K
- All of it works in plain words too: "open with a Christmas title that says Our first winter"
- **Camera LUTs are in Color.** Add or change a camera's LUT right where you change the color, in Cut and in Recordings
- **Suggested music.** The AI picks search words that suit your film and shows songs marked "Suggested". You can still
  search for anything yourself. Only words from a fixed list go to Openverse, never what your film is about
- **As long as it needs.** A new length for films: every scene that matters is in, and repeats stay out
- **Say what the film is about, and it makes itself.** SimpleCut goes through the footage, plans the story, makes the cut and opens
  it. Your description counts for more than before: what you ask to leave out stays
  out, what the film is about comes first, and it opens and ends where you say. You can still answer the questions first
- **No music? No problem.** A film can be exported with only its own sound
- **Smaller download.** SimpleCut suggests Qwen3.5 9B on every computer now: it's good for most films, and quicker. Qwen3.6 35B is
  there if you want it and your computer can run it
- Films are as long as they need to be unless you choose a length or write one in the description
- Analysis starts right away unless you choose Tonight or Later
- The introduction says at the start whether your computer can run the AI, and that going through footage takes a while
- **SimpleCut for Windows.** The same app, for Windows PCs
- Adding videos no longer keeps you waiting. The window closes right away, and the event says how many are being added
- On a Windows PC with an NVIDIA card, previews are made on the card and take much less time
- Searching for music with several words finds far more songs, and so do the shelves of music to browse
- When the AI stops working, SimpleCut says what to do about it, and no longer tries every shot first
- Fixed: the music could end before the film did, and "End on the music's ending" could miss the ending
- Fixed: some AI models on Ollama only "thought" and never answered. They work now without extra options
- Fixed: after a crash on a Mac, the built-in AI could keep its memory until it was next used
- Fixed: on some Macs, downloading an AI took ten seconds to begin
- Fixed: the Frame preview in Recordings cut off upright videos and showed a second picture behind them

You find these in Cut: choose a clip, then Title under the film.

## 0.2.0

- **Color.** SimpleCut evens out light and color between clips in new films, and you can change any of it: looks like Warm
  or Film, and sliders from exposure to hue. Use one clip's color for a whole recording, a chapter or the film
- **Camera LUTs.** Filmed in log? Drop in your camera's .cube file when you add videos. The AI then sees real color, and so
  do your films
- **Framing.** Zoom, move and straighten a clip, or fill the frame with an upright video
- **Whole recordings.** Change a recording's color and framing once, for every clip a film uses from it. Copy the edits to
  another recording, or to all of them from the same camera
- **Speed.** Slow motion and fast forward
- **Titles.** Words over a clip, or every chapter's name with one switch
- **Steadier clips.** Take the shake out of a handheld shot
- All of it works in plain words too: "make the beach warmer and slow down the big wave"
- Recordings and Settings open over the app instead of in windows of their own. Close them with the X or Esc
- Fixed: choosing another clip while a change was being saved could jump back to the first one

You find these in Cut: choose a clip, then Color, Frame or Title under the film. For a whole recording, open
Recordings and choose Color or Frame.

Films you already have stay as they are. To even out their color, turn on "Even out color" beside the storyboard.

## 0.1.1

The first public version.

- Describe the film you want, and get a first cut with music
- Change it by hand, or in your own words
- An AI that runs on your Mac, chosen for its memory
- Export from 720p to 4K
- Fixed: SimpleCut couldn't start on a Mac that had an earlier test version

## 0.1.0

A test version, never published.
