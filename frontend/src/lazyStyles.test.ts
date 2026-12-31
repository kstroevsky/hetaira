import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

const SRC = resolve(__dirname)
const read = (file: string) => readFileSync(file, 'utf8')
const classesOf = (css: string) =>
  new Set([...read(css).replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/\.([a-z]{2}-[\w-]+)/g)].map((m) => m[1]))

/** A module and everything it always loads with it; `import()` starts another chunk. */
function staticGraph(entry: string, seen = new Set<string>()): Set<string> {
  if (seen.has(entry)) return seen
  seen.add(entry)
  if (entry.endsWith('.css')) return seen
  // A type import leaves nothing in the bundle, so it brings no styles either.
  const code = read(entry).replace(/import type [^']*'[^']*'/g, '')
  for (const [, spec] of code.matchAll(/(?:from|^import) '(\.[^']+)'/gm)) {
    const base = join(dirname(entry), spec)
    const file = [base, `${base}.tsx`, `${base}.ts`].find((path) => /\.(tsx?|css)$/.test(path) && existsSync(path))
    if (file) staticGraph(file, seen)
  }
  return seen
}

const sources = readdirSync(SRC, { recursive: true, encoding: 'utf8' })
  .filter((file) => /\.tsx?$/.test(file) && !file.includes('.test.'))
  .map((file) => join(SRC, file))

const lazyEntries = sources.flatMap((file) =>
  [...read(file).matchAll(/import\('(\.[^']+)'\)/g)]
    .map(([, spec]) => `${join(dirname(file), spec)}.tsx`)
    .filter((path) => existsSync(path)),
)

describe('stylesheets that load with their page', () => {
  const always = staticGraph(join(SRC, 'main.tsx'))
  const shared = new Set([...always].filter((f) => f.endsWith('.css')).flatMap((f) => [...classesOf(f)]))
  const own = readdirSync(join(SRC, 'styles'))
    .map((file) => join(SRC, 'styles', file))
    .filter((file) => !always.has(file))

  it.each([...new Set(lazyEntries)].map((entry) => [entry.slice(SRC.length + 1), entry]))(
    '%s brings every stylesheet it needs',
    (_name, entry) => {
      const graph = staticGraph(entry)
      const code = [...graph].filter((f) => !f.endsWith('.css') && !always.has(f)).map(read).join('\n')
      const loaded = new Set([...graph].filter((f) => f.endsWith('.css')).flatMap((f) => [...classesOf(f)]))
      for (const css of own.filter((file) => !graph.has(file))) {
        const used = [...classesOf(css)].filter(
          (name) =>
            !shared.has(name) &&
            !loaded.has(name) &&
            new RegExp(`(?<![\\w-])${name}(?![\\w-])`).test(code),
        )
        expect(used, css.slice(SRC.length + 1)).toEqual([])
      }
    },
  )
})
