// Writes src/renderer/design/{tokens.css,icons.ts} from docs/design, the source of truth. A test fails when
// they differ. Run `pnpm design` after changing tokens.json or an icon.
import { readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const docs = new URL('../../docs/design/', import.meta.url)
const out = new URL('../src/renderer/design/', import.meta.url)
export const tokens = JSON.parse(readFileSync(new URL('tokens.json', docs), 'utf8'))

/** With Increase Contrast on, the quieter steps move up one. */
const STRONGER = { 'text-ghost': 'text-quiet', 'text-quiet': 'text-muted', 'text-muted': 'text-soft', 'text-soft': 'text', track: 'text-quiet', 'on-picture-soft': 'on-picture' }

export function css() {
  const color = ({ dark, light }) => (dark === light ? dark : `light-dark(${light}, ${dark})`)
  const colors = tokens.color.tokens
  const value = Object.fromEntries(colors.map((c) => [c.name, c.value]))
  const type = tokens.type.groups.flatMap((g) => g.styles)
  return `/* Written by scripts/design.mjs from docs/design/tokens.json. Don't edit. */
:root {
  color-scheme: light dark;
${colors.map((c) => `  --${c.name}: ${color(c.value)};`).join('\n')}
${[...tokens.spacing.tokens, ...tokens.radius.tokens].map((t) => `  --${t.name}: ${t.value};`).join('\n')}
  --font-ui: ${tokens.type.families.ui};
}
@media (prefers-contrast: more) {
  :root {
${Object.entries(STRONGER).map(([a, b]) => `    --${a}: ${color(value[b])};`).join('\n')}
  }
}
${type.map((s) => `.type-${s.name} { font-size: ${s.fontSize}; line-height: ${s.lineHeight}; font-weight: ${s.fontWeight}; letter-spacing: ${s.letterSpacing}; }`).join('\n')}
`
}

export function icons() {
  const dir = new URL('icons/', docs)
  const list = readdirSync(dir).filter((f) => f.endsWith('.svg') && f !== 'simplecut-mark.svg').sort()
  const inside = (f) => /<svg[^>]*>([\s\S]*)<\/svg>/.exec(readFileSync(new URL(f, dir), 'utf8'))[1].replaceAll('#000', 'currentColor').replace(/\s*\n\s*/g, '')
  return `// Written by scripts/design.mjs from docs/design/icons. Don't edit.
export const icons = {
${list.map((f) => `  '${f.replace('.svg', '')}': '${inside(f)}',`).join('\n')}
} as const

export type IconName = keyof typeof icons
`
}

export const files = { 'tokens.css': css, 'icons.ts': icons }
if (process.argv[1] === fileURLToPath(import.meta.url)) for (const [name, make] of Object.entries(files)) writeFileSync(new URL(name, out), make())
