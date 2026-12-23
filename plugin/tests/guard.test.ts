import { expect, test } from 'claude-code/testing'
import { isRealIndex, isStale, isUnresolved, lifetimeOf, ownerCommands, price, isGuessed, shouldDenyBackground, shouldStop, statusText } from '../hooks/guard'
import { setLanguage } from '../hooks/text'
import type { Snap } from '../types'

// the Russian texts of stage 1 for one test; the module is this file's own, the plugin's language is not touched
const inRussian = (body: () => void) => {
  setLanguage('ru')
  try {
    body()
  } finally {
    setLanguage('en')
  }
}

const now = 10_000_000_000
const snap = (over: Partial<Snap> = {}): Snap => ({ id: 'id', model: 'claude-opus-5-5', now, tokens: 512_000, at: now - 6.2 * 3_600_000, cost: null,
  limits: [{ kind: 'five_hour', percentUsed: 7 }, { kind: 'seven_day', percentUsed: 70 }], ...over })

test('price: a newer model of a known family is guessed by that family, Sonnet 5 only when there is none', () => {
  expect(price('claude-haiku-5-6', 100_000, true)).toBe(price('claude-haiku-5-5', 100_000, true))
  expect(price('claude-haiku-6', 300_000, true)).toBe(0.3)
  expect(price('claude-opus-6', 1_000_000, false)).toBe(0.2)
  expect(price('claude-sonnet-6', 1_000_000, false)).toBe(0.1)
  expect(price('claude-zzz-9', 1_000_000, false)).toBe(0.2)
  expect(isGuessed('claude-opus-6')).toBe(true)
})

test('price: haiku-5-5 over 100k uses the long-context price', () => {
  expect(price('claude-haiku-5-5', 300_000, true)).toBe(0.3)
})
test('stale: both thresholds, defaults 100k and 55 min', () => {
  expect(isStale(snap({ tokens: 120_000, at: now - 56 * 60_000 }), 100_000, 55)).toBe(true)
  expect(isStale(snap({ tokens: 90_000, at: now - 56 * 60_000 }), 100_000, 55)).toBe(false)
  expect(isStale(snap({ tokens: 120_000, at: now - 54 * 60_000 }), 100_000, 55)).toBe(false)
  expect(isStale(snap({ at: null }), 100_000, 55)).toBe(false)
})
test('stale: thresholds are strict, "больше"', () => {
  expect(isStale(snap({ tokens: 100_000, at: now - 56 * 60_000 }), 100_000, 55)).toBe(false)
  expect(isStale(snap({ tokens: 120_000, at: now - 55 * 60_000 }), 100_000, 55)).toBe(false)
  expect(isStale(snap({ tokens: 100_001, at: now - 55 * 60_000 - 1 }), 100_000, 55)).toBe(true)
})
test('status line', () => {
  expect(statusText(290_000, now - 18 * 60_000, now)).toBe('ctx 290k · cache ~42 min')
  expect(statusText(290_000, now - 61 * 60_000, now)).toBe('ctx 290k · cache expired')
  inRussian(() => {
    expect(statusText(290_000, now - 18 * 60_000, now)).toBe('ctx 290k · кэш ~42 мин')
    expect(statusText(290_000, now - 61 * 60_000, now)).toBe('ctx 290k · кэш истёк')
  })
})

test('shouldStop: only a found, idle, not yet stopped agent older than its limit', () => {
  const a = { found: true, age: 900, limit: 300 }
  expect(shouldStop(a, false, false)).toBe(true)
  expect(shouldStop({ ...a, found: false }, false, false)).toBe(false)
  expect(shouldStop(a, true, false)).toBe(false)
  expect(shouldStop(a, false, true)).toBe(false)
  expect(shouldStop({ ...a, age: 300 }, false, false)).toBe(false)
  expect(shouldStop({ ...a, age: null }, false, false)).toBe(false)
})

test('shouldDenyBackground: only an alethite:* type with run_in_background true', () => {
  expect(shouldDenyBackground('alethite:coder', true)).toBe(true)
  expect(shouldDenyBackground('alethite:coder', 'true')).toBe(true)
  expect(shouldDenyBackground('alethite:coder', 'false')).toBe(false)
  expect(shouldDenyBackground('alethite:coder', false)).toBe(false)
  expect(shouldDenyBackground('alethite:coder', undefined)).toBe(false)
  expect(shouldDenyBackground('general-purpose', true)).toBe(false)
  expect(shouldDenyBackground(undefined, true)).toBe(false)
})

test('background given as TRUE or 1 is denied', () => {
  for (const v of ['TRUE', 'True', 1, '1', true, 'true']) expect(shouldDenyBackground('alethite:coder', v)).toBe(true)
  for (const v of [false, 'false', 0, '0', undefined, null, 2]) expect(shouldDenyBackground('alethite:coder', v)).toBe(false)
})

test('a 5-minute cache: expiry, minutes left and the write price (1.25x input, not 2x)', () => {
  expect(statusText(290_000, now - 4 * 60_000, now, 300_000)).toBe('ctx 290k · cache ~1 min')
  expect(statusText(290_000, now - 10 * 60_000, now, 300_000)).toBe('ctx 290k · cache expired')
  expect(Number(price('claude-opus-5-5', 300_000, true, 300_000).toFixed(6))).toBe(1.5)
  expect(Number(price('claude-opus-5-5', 300_000, false, 300_000).toFixed(6))).toBe(0.06)
})

test('lifetime: a write that names no lifetime counts as 5 minutes', () => {
  expect(lifetimeOf({ cache_creation_input_tokens: 5000 })).toBe(300_000)
  expect(lifetimeOf({ cache_creation_input_tokens: 5000, ephemeral_1h_input_tokens: 5000 })).toBe(3_600_000)
  expect(lifetimeOf({ cache_creation_input_tokens: 0 })).toBeUndefined()
})

test('stale: a cache shorter than an hour is highlighted a minute before its end at the latest', () => {
  const lit = (min: number, idle = 55) => isStale(snap({ tokens: 120_000, at: now - min * 60_000, ttl: 300_000 }), 100_000, idle)
  expect([lit(3.9), lit(4.1), lit(3, 2)]).toEqual([false, true, true])
})

const subs = (c: string) => ownerCommands(c).map(o => o.sub)

test('ownerCommands: every command of the owner, in each form a shell runs cg.py', () => {
  for (const sub of ['forget', 'encrypt on', 'index-dir', 'cleanup on', 'cleanup off', 'facts-decide', 'lesson-save', 'lessons-suggest-no', 'lessons-share', 'catalog-add', 'agents-write', 'agents-run', 'agents-key', 'agents-external', 'agents-set', 'settings-fill', 'job install', 'job remove', 'index --rebuild', 'index --reb', 'sync --sync-dir x --skip-batch PC 3', 'bg-start', 'bg-resume', 'handoff-sent --session x', 'bg-queue --chain c remove', 'sandbox-new', 'sandbox-clear'])
    expect(subs(`python cg.py ${sub}`)).toHaveLength(1)
  for (const c of [
    'python "C:\\Program Files\\Alethite\\plugin\\scripts\\cg.py" forget --conv a --pos 1',
    'py -3 -X utf8 C:/_git/Alethite/plugin/scripts/cg.py --lang ru forget',
    '& "C:\\Py 3\\python.exe" .\\cg.py forget',
    'cd plugin/scripts && python3 ./cg.py forget',
    '$py cg.py forget',
    'FOO=1 python -u cg.py --projects x forget',
    'bash <<EOF\npython cg.py forget\nEOF',
    'python cg.py \\\n  forget --conv a',
    './cg.py forget',
    'bash -c "python cg.py forget"',
    'powershell -Command "python C:/_git/cg.py forget"',
    'ssh host "python cg.py forget"',
  ])
    expect(subs(c)).toEqual(['forget'])
})

test('ownerCommands: brackets around the command, another case and a runner before it', () => {
  for (const c of [
    '(python cg.py forget)',
    '(cd x && python cg.py forget)',
    '$(python cg.py forget)',
    'x=$(python cg.py forget)',
    '$x = (python cg.py forget)',
    'ls; (./cg.py forget)',
    'python CG.PY forget',
    'uv run cg.py forget',
    'uv run --with numpy python cg.py forget',
    'poetry run cg.py forget',
    'pipenv run python cg.py forget',
    '& "C:\\Program Files (x86)\\Python\\python.exe" cg.py forget',
  ])
    expect([c, subs(c)]).toEqual([c, ['forget']])
  expect(subs('(cat cg.py forget)')).toEqual([])
  expect(subs('npm run cg.py forget')).toEqual([])
})

test('ownerCommands: job install with an option before the word is still the owner\'s', () => {
  expect(subs('python cg.py job --minutes 5 install')).toEqual(['job'])
  expect(subs('python cg.py job --minutes 5 status')).toEqual([])
})

test('ownerCommands: reading the file, a text about the command and what the model needs pass', () => {
  for (const c of [
    'python cg.py recall --query "how to forget"',
    'python cg.py status; cat cg.py | grep forget',
    'grep -n forget cg.py',
    'python test_cg.py forget',
    'python cg.py encrypt status',
    'python cg.py cleanup status',
    'python cg.py job status',
    'python cg.py bg-queue --chain c list',
    'python cg.py index --session abc',
    'python cg.py forget --help',
    'git commit -m "python cg.py forget is the owner\'s"',
    '# python cg.py forget\nls',
    "cat > notes.md <<'EOF'\npython cg.py forget\nEOF",
    "$t = @'\npython cg.py forget\n'@",
    'git commit -m "$(cat <<\'EOF\'\nThe owner\'s: python cg.py forget\nEOF\n)"',
  ])
    expect(subs(c)).toEqual([])
})

test('isRealIndex: a copy passes, the home index and the one of indexDir do not', () => {
  expect(ownerCommands('python cg.py --db C:/tmp/x/index.db forget')[0]!.db).toBe('C:/tmp/x/index.db')
  expect(ownerCommands('python cg.py --db="C:\\A B\\index.db" forget')[0]!.db).toBe('C:\\A B\\index.db')
  expect(isRealIndex('C:/tmp/x/index.db', undefined)).toBe(false)
  expect(isRealIndex('C:\\Users\\Ann\\.claude\\alethite\\index.db', undefined)).toBe(true)
  expect(isRealIndex('$env:USERPROFILE\\.claude\\Alethite\\index.db', undefined)).toBe(true)
  expect(isRealIndex('~/.claude/cacheguard/index.db', undefined)).toBe(true)
  expect(isRealIndex('/d/mem/index.db', 'D:\\mem\\')).toBe(true)
  expect(isRealIndex('D:\\copy\\index.db', 'D:\\mem')).toBe(false)
})

test('isRealIndex: the path is normalized first; one that cannot be resolved is no copy; settings that cannot be read', () => {
  for (const p of ['~/.claude/./alethite/index.db', 'C:/u/.claude/x/../alethite/index.db', '%USERPROFILE%\\.CLAUDE\\alethite\\x\\..\\INDEX.DB', '${env:USERPROFILE}/.claude//alethite/./index.db'])
    expect([p, isRealIndex(p, undefined)]).toEqual([p, true])
  expect(isRealIndex('D:/mem/a/../index.db', 'D:/mem/.')).toBe(true)
  expect(isRealIndex('~/mem/index.db', 'C:\\Users\\Ann\\mem', 'C:\\Users\\Ann')).toBe(true)
  expect(isRealIndex('$HOME/mem/index.db', '%USERPROFILE%/mem', 'C:/Users/Ann')).toBe(true)
  expect(isRealIndex('C:/tmp/x/index.db', null)).toBe(true)
  expect(isRealIndex('C:/tmp/x/copy.db', null)).toBe(false)
  for (const c of ['--db (Join-Path $HOME ".claude/alethite/index.db")', '--db="$(pwd)/index.db"', '--db $db', '--db "%TEMP%\\index.db"', '--db `pwd`/index.db', '--d=$env:TEMP/index.db']) {
    const [o] = ownerCommands(`python cg.py ${c} forget`)
    expect([c, o?.sub, isUnresolved(o!.db!)]).toEqual([c, 'forget', true])
  }
  expect(ownerCommands('(python cg.py --db C:/tmp/index.db forget)')[0]!.db).toBe('C:/tmp/index.db')
  for (const p of ['C:/tmp/x/index.db', '~/copy/index.db', '$env:USERPROFILE\\copy\\index.db', 'C:\\Program Files (x86)\\index.db']) expect([p, isUnresolved(p)]).toEqual([p, false])
})
