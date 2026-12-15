// The price on CATALOG.md (catalog.py) and in the chat (lessons.ts) are one formula: checked on every record of the catalog.
// A file of its own: it reads the catalog and the page from the disk, and a runner that does not allow that fails here only.
import { readFileSync } from 'node:fs'
import { expect, test } from 'claude-code/testing'
import { catalogTokens } from '../hooks/lessons'

type Entry = { id: string; scope: 'all' | 'project'; action?: string; symptom?: string; cause?: string; fix?: string; trigger?: string }
const LABELS = [['action', 'Action'], ['symptom', 'Symptom'], ['cause', 'Cause'], ['fix', 'Fix'], ['trigger', 'Trigger']] as const
const textOf = (e: Entry) => LABELS.flatMap(([k, label]) => (e[k] ? [`${label}: ${e[k]!.split(/\s+/).join(' ')}`] : [])).join('\n') // lessons.text_of

const read = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf-8')
const entries = (JSON.parse(read('../catalog/lessons.json')) as { lessons: Entry[] }).lessons

test('catalog: every card of CATALOG.md shows the price the chat counts', () => {
  const page = read('../../CATALOG.md')
  const prices = new Map([...page.matchAll(/^### (\S+) · [^·]+ · ≈(\d+) /gm)].map(m => [m[1]!, Number(m[2])]))
  expect(prices.size).toBe(entries.length)
  for (const e of entries) expect([e.id, catalogTokens({ scope: e.scope, fix: e.fix, text: e.scope === 'all' ? e.fix! : textOf(e) })]).toEqual([e.id, prices.get(e.id)])
})
