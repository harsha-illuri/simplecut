// Prints a version's section of CHANGELOG.md, for its release: node scripts/notes.mjs v0.2.0
// Stops when the tag isn't the version in package.json, or has no notes.
import { readFileSync } from 'node:fs'

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')
const tag = process.argv[2] ?? '', version = tag.replace(/^v/, ''), { version: own } = JSON.parse(read('../package.json'))
const stop = (why) => { console.error(why); process.exit(1) }
if (!/^v\d+\.\d+\.\d+$/.test(tag)) stop(`"${tag}" isn't a tag like v0.2.0`)
if (version !== own) stop(`the tag says ${version}, desktop/package.json says ${own}`)
const section = read('../../CHANGELOG.md').split(/^## /m).find((s) => s.startsWith(`${version}\n`))
const notes = section?.slice(version.length).trim()
if (!notes) stop(`CHANGELOG.md has nothing under "## ${version}"`)
console.log(notes)
