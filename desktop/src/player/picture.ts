import { placeAt, type View } from './film'

/**
 * Draws a clip's frame with its color and its framing: a small WebGL2 program that looks every pixel up in the clip's
 * color table (a 33-step cube the engine makes, the same one the export hands to ffmpeg) and turns, moves and zooms
 * the picture. What a picture of another shape leaves free is filled with a blurred copy of it, as in the export.
 */

/** What part of a picture shows, and where on the film's frame. The export does the same sum (engine/framing.py). */
export interface Window { /** On the film's frame. */ width: number; height: number; /** Of the picture, before it's turned; the middle is measured from the picture's middle. */ w: number; h: number; x: number; y: number; turn: number }

/** `pw` and `ph`: the picture as large as it fits on the frame. `t`: the second of the recording, for a framing that moves. */
export function windowOf(view: View | undefined, pw: number, ph: number, W: number, H: number, t = 0): Window {
  const zoom = view?.fill ? Math.max(W / pw, H / ph) : Math.max(1, (view?.zoom ?? 100) / 100), { x, y } = placeAt(view, t), turn = (view?.turn ?? 0) * Math.PI / 180
  const width = Math.min(W, pw * zoom), height = Math.min(H, ph * zoom)
  let w = width / zoom, h = height / zoom
  const c = Math.cos(turn), s = Math.abs(Math.sin(turn))
  const k = Math.max(1, (w * c + h * s) / pw, (w * s + h * c) / ph)  // a turned picture needs a little zoom, or its corners show
  w /= k; h /= k
  const roomX = Math.max(0, pw - (w * c + h * s)) / 2, roomY = Math.max(0, ph - (w * s + h * c)) / 2
  return { width, height, w, h, x: x / 100 * roomX, y: y / 100 * roomY, turn }
}

const SIZE = 33
const KEEP = 96  // tables on the graphics card, 0.3 MB each

const VERTEX = `#version 300 es
void main() { vec2 p = vec2(gl_VertexID & 1, gl_VertexID >> 1) * 4.0 - 1.0; gl_Position = vec4(p, 0, 1); }`
const FRAGMENT = `#version 300 es
precision highp float; precision highp sampler3D;
uniform sampler2D picture; uniform sampler3D colors; uniform bool graded;
uniform vec2 film, shown, size, part, middle, turn;  // turn: cosine, sine
out vec4 color;
vec2 at(vec2 p) { return (vec2(p.x * turn.x - p.y * turn.y, p.x * turn.y + p.y * turn.x) + middle) / size + 0.5; }
void main() {
  vec2 p = vec2(gl_FragCoord.x, film.y - gl_FragCoord.y) - film / 2.0;
  vec3 c = vec3(0);
  if (abs(p.x) > shown.x / 2.0 || abs(p.y) > shown.y / 2.0) {
    // beside it: what shows, made to cover the frame, blurred over a ninth of its height and a little darker
    float less = 1.0 / max(film.x / part.x, film.y / part.y), step = film.y / 54.0;
    float lod = log2(max(1.0, step * less * float(textureSize(picture, 0).x) / size.x));
    for (int i = -2; i <= 2; i++) for (int j = -2; j <= 2; j++) {
      vec2 q = clamp((p + vec2(i, j) * step) * less, -part / 2.0, part / 2.0);
      c += textureLod(picture, at(q), lod).rgb * float((3 - abs(i)) * (3 - abs(j))) / 81.0;
    }
    c = max(c - 0.093, 0.0);
  } else c = texture(picture, at(p / shown * part)).rgb;
  color = vec4(graded ? texture(colors, c * (${SIZE - 1}.0 / ${SIZE}.0) + 0.5 / ${SIZE}.0).rgb : c, 1);
}`

export class Painter {
  private readonly canvas: OffscreenCanvas
  private readonly gl: WebGL2RenderingContext | null
  private readonly at: Record<string, WebGLUniformLocation | null> = {}
  private readonly picture: WebGLTexture | null = null
  private readonly tables = new Map<string, WebGLTexture>()
  private readonly coming = new Map<string, Promise<void>>()

  constructor(private width: number, private height: number) {
    this.canvas = new OffscreenCanvas(width, height)
    const gl = this.gl = this.canvas.getContext('webgl2', { alpha: false, antialias: false, depth: false })
    if (!gl) return
    const program = gl.createProgram()
    for (const [kind, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]] as const) {
      const s = gl.createShader(kind)!
      gl.shaderSource(s, source)
      gl.compileShader(s)
      gl.attachShader(program, s)
    }
    gl.linkProgram(program)
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) { this.gl = null; return }
    gl.useProgram(program)
    for (const n of ['picture', 'colors', 'graded', 'film', 'shown', 'size', 'part', 'middle', 'turn']) this.at[n] = gl.getUniformLocation(program, n)
    gl.uniform1i(this.at.picture!, 0)
    gl.uniform1i(this.at.colors!, 1)
    gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.NONE)
    this.picture = gl.createTexture()
    gl.bindTexture(gl.TEXTURE_2D, this.picture)
    this.smooth(gl.TEXTURE_2D)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR)
  }

  /** Paint at another size: the film's frame, or the picture's own. */
  size(width: number, height: number): void {
    if (width === this.width && height === this.height) return
    this.canvas.width = this.width = width
    this.canvas.height = this.height = height
  }

  /** Have a clip's color table at hand before its frames are due. */
  ready(look: string | undefined): Promise<void> {
    if (!look || !this.gl || this.tables.has(look)) return Promise.resolve()
    const have = this.coming.get(look)
    if (have) return have
    const load = fetch(`media://look/?${look}`).then(async (r) => { if (r.ok) this.keep(look, new Float32Array(await r.arrayBuffer())) }).catch(() => {}).finally(() => this.coming.delete(look))
    this.coming.set(look, load)
    return load
  }

  /** The film's whole frame with this picture on it, or null when it can be drawn as it is. `t`: its second of the recording. */
  paint(source: CanvasImageSource & { width: number; height: number }, look: string | undefined, view: View | undefined, t = 0): OffscreenCanvas | null {
    const gl = this.gl, table = look ? this.tables.get(look) : undefined
    if (look && !table) void this.ready(look)
    const same = Math.abs(source.width * this.height / (source.height * this.width) - 1) < 0.01  // as the export sees it
    if (!gl || gl.isContextLost() || (!table && !view && same)) return null
    if (table) { this.tables.delete(look!); this.tables.set(look!, table) }
    const fit = Math.min(this.width / source.width, this.height / source.height), pw = source.width * fit, ph = source.height * fit
    const w = windowOf(view ?? (same ? { fill: true } : undefined), pw, ph, this.width, this.height, t)
    gl.viewport(0, 0, this.width, this.height)
    gl.activeTexture(gl.TEXTURE0)
    gl.bindTexture(gl.TEXTURE_2D, this.picture)
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, source as OffscreenCanvas)
    gl.generateMipmap(gl.TEXTURE_2D)
    gl.activeTexture(gl.TEXTURE1)
    gl.bindTexture(gl.TEXTURE_3D, table ?? null)
    gl.uniform1i(this.at.graded!, table ? 1 : 0)
    gl.uniform2f(this.at.film!, this.width, this.height)
    gl.uniform2f(this.at.shown!, w.width, w.height)
    gl.uniform2f(this.at.size!, pw, ph)
    gl.uniform2f(this.at.part!, w.w, w.h)
    gl.uniform2f(this.at.middle!, w.x, w.y)
    gl.uniform2f(this.at.turn!, Math.cos(w.turn), -Math.sin(w.turn))  // clockwise
    gl.drawArrays(gl.TRIANGLES, 0, 3)
    return this.canvas
  }

  destroy(): void { this.gl?.getExtension('WEBGL_lose_context')?.loseContext() }

  private keep(look: string, table: Float32Array): void {
    const gl = this.gl
    if (!gl || table.length !== SIZE ** 3 * 3) return
    const t = gl.createTexture()
    gl.activeTexture(gl.TEXTURE1)
    gl.bindTexture(gl.TEXTURE_3D, t)
    this.smooth(gl.TEXTURE_3D)
    gl.texImage3D(gl.TEXTURE_3D, 0, gl.RGB16F, SIZE, SIZE, SIZE, 0, gl.RGB, gl.FLOAT, table)
    this.tables.set(look, t)
    if (this.tables.size > KEEP) { const [old, gone] = this.tables.entries().next().value!; gl.deleteTexture(gone); this.tables.delete(old) }
  }

  private smooth(kind: number): void {
    const gl = this.gl!
    for (const p of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(kind, p, gl.LINEAR)
    for (const p of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T, gl.TEXTURE_WRAP_R]) if (p !== gl.TEXTURE_WRAP_R || kind === gl.TEXTURE_3D) gl.texParameteri(kind, p, gl.CLAMP_TO_EDGE)
  }
}
