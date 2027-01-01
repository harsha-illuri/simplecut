import type { Aspect, View } from '../player/film'

/** The engine's JSON, as it arrives. */

export type EventKind = 'trip' | 'party' | 'everyday' | 'other'
export type Analysis = 'not_analysed' | 'scheduled' | 'queued' | 'analysing' | 'paused' | 'ready' | 'failed'
export interface FootageEvent { id: string; name: string; kind: EventKind; note: string; created: number; analysis: Analysis; job: number | null; sources: number; copy_job: number | null; copies: string | null }
export interface Poster { proxy: string; at: number }
export interface EventSummary {
  files?: number; cameras?: string[]; dates?: string[]; recordings?: number; minutes?: number; segments?: number; kept?: number; described?: number
  strong?: number; unusable?: number; per_day?: Record<string, number>; used_by?: { id: string; title: string }[]; poster?: Poster | null; people?: string[]; new_people?: number
}

export interface Stage { name: string; state: 'pending' | 'running' | 'done' | 'failed'; done: number | null; total: number | null; started: number | null; finished: number | null; summary: Record<string, unknown> | null; step?: string; /** Seconds until the whole analysis is done; null when nobody can know yet. */ left?: number | null }
export interface Job { id: number; kind: string; target: string; state: 'queued' | 'running' | 'paused' | 'done' | 'failed' | 'cancelled'; not_before: number; created: number; started: number | null; finished: number | null; stages: Stage[]; error: string | null; options?: { models?: string[]; /** Part of a film that makes itself. */ auto?: boolean } }

export interface Segment {
  id: string; take: string; start: number; end: number; time: string | null; sound: string[]; speech: string[]; proxy: string | null; people: string[]
  desc: { summary: string; focus: string; moment_type: string; brief_fit: number; usable: boolean; setting?: string; emotion?: string } | null
}

export interface EventFile { name: string; path: string; source: number | null; online: boolean; bytes: number | null; copying?: boolean; unreadable?: boolean }
export type StepState = 'done' | 'working' | 'waiting' | 'failed' | 'off'
export interface EventRecording {
  id: string; camera: string | null; created: string | null; duration: number; orientation: string | null; proxy: string | null; files: EventFile[]; films: string[]; segments: number; unusable: number
  problems: { start: number; end: number; reason: string }[]; steps: Record<'preview' | 'shots' | 'sound' | 'faces' | 'described', StepState>; described: number; to_describe: number; error: string | null
}
export interface EventFiles { recordings: EventRecording[]; new_files: EventFile[]; offline_sources: { id: number; path: string }[] }

export interface Project {
  id: string; title: string; brief: string; min_minutes: number; max_minutes: number; aspect: Aspect; created: number; events: string[]; events_ready: boolean; /** It goes on by itself until there's a cut. */ auto?: boolean; has_story: boolean; has_plan: boolean; has_render: boolean
  poster?: Poster | null; undo_steps?: number; jobs: Record<string, { id: number; state: string }>
}

export type Answer = string | number[] | string[]
export interface Question { id: string; kind: 'one' | 'many' | 'range'; question: string; options?: string[]; default: Answer; note?: string }
export interface Story {
  proposal: { title: string; chapters: { name: string; days: string[]; hint: string }[]; must_haves: { moment: string; shots: string[] }[] }
  questions: Question[]; answers: Record<string, Answer>; notes: string[]; places_ceiling: number
  spec: { auto_length?: boolean; min_minutes: number; max_minutes: number; places_share_min: number; places_share_max: number; chapters: { name: string; days?: string[]; hint?: string }[]; must_include: string[]; featured: string[] }
}

export interface PlanClip { shot: string; in: number; out: number; take: string; take_in: number; take_out: number; focus?: string; reason?: string; role?: string; alternates?: PlanClip[]; locked?: boolean; edited?: boolean; marker?: string[]
  color?: ClipColor; frame?: Framing; speed?: number; steady?: boolean; title?: ClipTitle }
export type ColorSlider = 'exposure' | 'contrast' | 'highlights' | 'shadows' | 'whites' | 'blacks' | 'temperature' | 'tint' | 'vibrance' | 'saturation' | 'hue'
export type Look = 'warm' | 'cool' | 'vivid' | 'soft' | 'film' | 'bw'
/** -100 to 100 each. `auto`: SimpleCut worked it out, and does again when the clip shows another shot. */
export type ClipColor = Partial<Record<ColorSlider, number>> & { look?: Look | null; auto?: boolean; of?: string }
/** `for`: the film's shape it was set in; it counts only there. Without it: wide. */
export interface Framing { zoom?: number; x?: number; y?: number; turn?: number; for?: Aspect }
/** `opening` and `card` (simple and short, for a chapter): in a picture of its own before the clip, which makes the film
 * that much longer. `theme` is that picture. */
export interface ClipTitle { text: string; note?: string; place: 'middle' | 'corner' | 'card' | 'opening'; seconds: number; theme?: string }
export interface TitleTheme { key: string; name: string; group: string; style: 'painted' | 'paper' }
/** `paint`: its own picture is still to be painted, and `theme` is a ready-made one until then. */
export interface TitleOffer { text: string; note: string; theme: string; paint?: object }
export interface ChapterOffers { cards: { chapter: number; text: string; paint?: object }[]; at: number }
export interface TitleOffers { chapter: number; index: number; at: number; titles: TitleOffer[] }
/** What a whole recording was given: its clips have it unless they were changed on their own. */
export interface RecordingEdits { color?: ClipColor; frame?: Framing }
export interface Plan { title: string; auto_color?: boolean; recordings?: Record<string, RecordingEdits>; must_include_coverage?: { item: number; shot: string }[]; /** Must-haves left out on purpose, by name. */ must_skips?: string[]; chapters: { name: string; slots: PlanClip[] }[]; meta: { runtime_s: number; places_share: number; people_share: number; problems: string[] } }
export interface TimelineClip { chapter: number; index: number; shot: string; take: string; in: number; out: number; take_in: number; take_out: number; start: number; length: number; snapped: boolean; trimmed: boolean; min_in: number; max_out: number; speed: number; steady?: { path: string; from: number } | null; /** How it's framed: by hand, or by itself in a film that isn't wide. */ view?: View | null; opening?: { start: number; length: number; path: string } | null }
export interface Timeline { clips: TimelineClip[]; beats: number[]; runtime_s: number }
export interface Take { id: string; proxy: string; duration: number; event?: string; event_take?: string }
export interface Candidate { shot: string; in: number; out: number; summary: string; brief_fit: number; take?: string; take_in?: number }
export interface ChangeRecord { instruction: string; message: string; applied: number; /** Whether the cut is any different. */ changed?: boolean; skipped: string[]; at: number }

export type Edit =
  | { op: 'swap'; chapter: number; index: number; alternate: number }
  | { op: 'replace'; chapter: number; index: number; shot: string }
  | { op: 'trim'; chapter: number; index: number; in: number; out: number }
  | { op: 'remove'; chapter: number; index: number }
  | { op: 'lock'; chapter: number; index: number; locked: boolean }
  | { op: 'move'; chapter: number; index: number; to_index: number; to_chapter?: number }
  | { op: 'length'; chapter: number; seconds: number }
  | { op: 'add_must_have'; item: number }
  | { op: 'skip_must_have'; item: number }
  | { op: 'color'; chapter: number; index: number; values?: Partial<ClipColor>; reset?: boolean }
  | { op: 'auto_color'; chapter?: number; index?: number; on: boolean }
  | { op: 'copy_color'; chapter: number; index: number; to: 'recording' | 'chapter' | 'film' }
  | { op: 'recording'; takes: string[]; color?: ClipColor; frame?: Framing; auto?: boolean }
  | { op: 'put_back'; recordings: Record<string, RecordingEdits | null>; clips: Pick<PlanClip, 'shot' | 'in' | 'color' | 'frame'>[] }
  | { op: 'frame'; chapter: number; index: number; values: Framing }
  | { op: 'speed'; chapter: number; index: number; speed: number }
  | { op: 'steady'; chapter: number; index: number; on: boolean }
  | { op: 'title'; chapter: number; index: number; text: string; note?: string; place?: ClipTitle['place']; seconds?: number; theme?: string }
  | { op: 'titles'; on: boolean; place?: 'corner' | 'card'; theme?: string }
  | { op: 'undo' }

export interface Lut { id: string; name: string; path: string; events?: number }
/** One camera's videos: how many, how many in a flat log profile, and one to look at. */
export interface CameraRow { camera: string; videos: number; log: number; hdr: boolean; sample: { path: string; at: number }; lut?: string | null; /** Someone said so, even if it's none. */ chosen?: boolean }
export interface EventLuts { cameras: CameraRow[]; videos: Record<string, string | null>; stale: number }

export interface Marker { id: string; event: string; note: string; found: boolean; take: string | null; take_in: number | null; take_out: number | null; state?: 'in_cut' | 'missing' | 'skipped' | 'not_found' | 'no_cut'; clip?: { chapter: number; index: number } | null }
export interface MarkerResult { marker: Marker; added: boolean; error: string | null }
export interface RecordingSegment { id: string; start: number; end: number; state: 'used' | 'unused' | 'unusable'; chapter: string | null; reason: string | null; summary: string | null; brief_fit: number | null; best: [number, number] | null; people: string[]; sound: string[] }
export interface Recording { id: string; camera: string | null; created: string | null; duration: number; proxy: string; orientation: string | null; segments: RecordingSegment[]; markers: Marker[] }
export interface RecordingsTarget { event: string; project?: string; take?: string; time?: number }

export interface Person { id: string; name: string; starred: boolean; events?: string[]; segments?: number; face?: string | null }
export interface FaceCluster { id: string; faces: string[]; face_count: number; segments: string[]; minor: boolean; ignored: boolean; person: { id: string; name: string } | null; how: 'named' | 'recognised' | null; suggestion: { id: string; name: string } | null }

export interface Track { id: string; path: string; title: string; artist: string; license: string | null; duration: number; bpm: number | null; mood: string | null; state: 'new' | 'ready' | 'failed'; missing: boolean }
export interface ProjectMusic {
  settings: { mode: 'one' | 'chapters'; level: number; end_on_music: boolean; chosen: 'suggested' | 'you'; natural: number; duck: 'off' | 'a_little' | 'a_lot'; snap: boolean }
  why: string; assignments: { chapter: string; track: string | null }[]; chapters: { name: string; seconds: number }[]
  pieces: { track: string; at: number; length: number; offset: number }[]; runtime: number; ready: boolean; analysing: number
}
export interface OnlineSong { id: string; title: string; artist: string; license: string; duration: number; preview: string; page?: string; track?: string | null; thumbnail?: string | null }
export interface OnlineShelf { key: string; kind: 'season' | 'mood' | 'film'; title: string; songs: OnlineSong[] }
/** Songs found with words the AI picked for a film. */
export interface SuggestedSongs { searches: string[][]; songs: OnlineSong[]; at: number }
export interface OnlineStatus { on: boolean; connected: boolean; searches_left: number | null; limit_reached_until: number | null; verified: boolean | null }

export interface ExportChoice { resolution: '720p' | '1080p' | '1440p' | '4k'; format: 'h264' | 'hevc'; /** Mbps; null: right for the size */ bitrate: number | null }
/** How sharp the film's footage is (a height), clips whose original video isn't there, and the automatic bit rates. */
export interface ExportInfo { height: number | null; missing: number; mbps: Record<ExportChoice['format'], Record<ExportChoice['resolution'], number>>; audio_mbps: number }
export interface AppSettings {
  export: ExportChoice
  tonight: string; keep_awake: boolean; power_only: boolean
  notifications: { enabled: boolean; analysed: boolean; cut_ready: boolean; exported: boolean; failed: boolean }
  export_folder: string; export_folder_is_default: boolean; allow_downloads: boolean; debug_log: boolean
  faces: { enabled: boolean; matching: 'strict' | 'balanced' | 'loose'; ask_children: boolean }
  film: { /** As long as it needs, instead of the two below. */ auto_length: boolean; min_minutes: number; max_minutes: number; balance: 'auto' | 'family' | 'even' | 'places'; music_level: number; duck: 'off' | 'a_little' | 'a_lot'; crossfade_s: number; end_on_music: boolean; titles: boolean; auto_color: boolean }
  music: { folders: string[]; licensed_only: boolean; online: boolean }
  advanced: Record<'proxy_encoder' | 'shot_detector' | 'beat_tracker', string | null>
  locked: string[]; effective: Record<string, string>; config_file: string | null
}
export interface Machine { id: string; name: string; url: string; model: string; timeout_s: number; remote: boolean; where: 'this_mac' | 'home' | 'outside'; key: boolean; state?: 'connected' | 'standby' | 'unreachable' | 'model_missing' | null }
export interface BuiltinModel { id: string; name: string; note: string; bytes: number; here: number; downloaded: boolean; memory: number; fits: boolean; license: string }
export interface BuiltinAI {
  supported: boolean; /** The memory is the graphics card's own (a PC); a Mac has one for everything. */ graphics: boolean; memory: number; suggested: string | null; using: string | null; vision: BuiltinModel[]; helpers: { id: string; bytes: number; here: number; downloaded: boolean }[]
  runtime: { release: string | null; build: string | null; looked: number | null }; job: number | null; problem: string | null; failed_job: number | null
  /** What paints title pictures: optional, with a download of its own. */ painter: { bytes: number; here: number; downloaded: boolean; supported: boolean; fits: boolean; job: number | null; problem: string | null; failed_job: number | null }
}
export interface MachineList { machines: Machine[]; active: string | null }
export interface MachineCheck { url: string; where: string | null; encrypted: boolean; answers: boolean; models: string[]; error: string | null }
/** Ollama or LM Studio on this computer: "closed" is installed but not answering, "no_model" has none that suits. */
export interface LocalApp { id: string; name: string; state: 'ready' | 'no_model' | 'closed'; model: string | null; size: number; /** Every model of its that suits SimpleCut, the one to suggest first. */ models: string[]; added: boolean }
export interface MachineTest { /** It reads too little at once to plan a film. */ short?: boolean; id: string; answers: boolean; model_installed: boolean; error: string | null; detail: string | null; seconds_per_shot: number | null }
export interface Storage {
  total: number; kinds: { footage?: number; previews: number; analysis: number; films: number; models: number; faces: number }
  events: { id: string; name: string; bytes: number; previews: number; missing_sources: string[] }[]; free: number; low: boolean
}
export interface Privacy { models: { id: string; name: string; host: string | null; downloaded: boolean; bundled?: boolean }[]; debug_logs: { count: number; bytes: number; paths: string[] }; faces: { people: number; pictures: number } }
export interface MusicFolder { path: string; connected: boolean; tracks: number }

export interface VideoFile { path: string; name: string; bytes: number; folder: string }
/** Where some videos are: on which other drive, whether a copy would share their space, and how much is free. */
export interface Place { drive: string | null; sameDisk: boolean; free: number }
export type SettingsPane = 'machines' | 'library' | 'overnight' | 'privacy' | 'people' | 'films' | 'music' | 'advanced'
/** A SimpleCut newer than this one: what's new in it (Markdown) and where to get it. */
export interface NewVersion { version: string; notes: string; url: string }
export interface Updates { current: string; on: boolean; found: NewVersion | null }
/** What the menu bar asks the front window to do. */
export type MenuCommand = 'new-project' | 'new-event' | 'back' | 'welcome' | 'updates' | 'settings'
