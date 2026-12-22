import { expect, test } from 'claude-code/testing'
import { healthLines, homeNotesOf, isPythonScript, parseCg, parseJson } from '../hooks/py'
import { T } from '../hooks/text'

const parse = (r: { exitCode: number; stdout: string; stderr: string }) => parseCg(r, parseJson(r.stdout))

test('parseCg: ok JSON', () => expect(parse({ exitCode: 0, stdout: '{"hits":[]}', stderr: '' })).toEqual({ hits: [] }))
test('parseCg: error JSON', () => expect(() => parse({ exitCode: 1, stdout: '{"error":"OperationalError: x"}', stderr: '' })).toThrow('OperationalError: x'))
test('parseCg: traceback without JSON', () => expect(() => parse({ exitCode: 1, stdout: '', stderr: 'Traceback…\nNameError: y' })).toThrow('NameError: y'))
test('parseCg: silent failure', () => expect(() => parse({ exitCode: 3, stdout: '', stderr: '' })).toThrow('exit 3'))
test('parseCg: only the last 300 characters of stderr', () => {
  let msg = ''
  try {
    parse({ exitCode: 1, stdout: '', stderr: 'HEAD' + 'x'.repeat(300) })
  } catch (err) {
    msg = (err as Error).message
  }
  expect(msg).toBe('x'.repeat(300))
})
test('health: empty memory and index error are spelled out', () => {
  const lines = healthLines({ version: '2.1.295', index: 'OperationalError: x', memory: null, root: 'C:/w', embedCmd: '' })
  expect(lines.join('\n')).toContain('OperationalError: x')
  expect(lines.join('\n')).toContain(T.memoryNotLoaded)
})
test('health: last error is shown with where and message', () => {
  const lines = healthLines({ version: '2.1.295', index: {}, memory: null, root: 'C:/w', embedCmd: '', lastError: { at: 0, where: 'recall', msg: 'boom' } })
  expect(lines.join('\n')).toContain('recall')
  expect(lines.join('\n')).toContain('boom')
})
test('health: with no key the line on turning encryption on comes once, and the error of another step stays the last error', () => {
  const needs = 'sync works only through an encrypted sync folder, and this computer has no key'
  const sync = { machine: 'HOMEPC', last: { at: '2026-12-17T10:00:00Z', dir: '\\\\NAS\\cg', pushed: 0, pulled: 0, memory: null, errors: 1, error: needs }, peers: [], origins: {}, notes: [needs] }
  const h = (lastError: { at: number; where: string; msg: string }, syncDir = '\\\\NAS\\cg') =>
    healthLines({ version: '2.1.295', index: { sync }, memory: null, root: 'C:/w', embedCmd: '', syncDir, lastError })
  const count = (lines: string[]) => lines.filter(l => l.includes(needs)).length
  expect(count(h({ at: 0, where: 'al-sync', msg: needs }))).toBe(1) // /al-sync told it as an error: said once, as the note
  const embed = h({ at: 0, where: 'embed', msg: 'Ollama is not answering' })
  expect(count(embed)).toBe(1)
  expect(embed.join('\n')).toContain('Ollama is not answering')
  expect(h({ at: 0, where: 'al-sync', msg: needs }, '').join('\n')).toContain(needs) // no folder set, no note: the error is the only line of it
})
const cmd = 'python "C:/p/scripts/cg.py" embed --model embeddinggemma --max-seconds 100000'
const vectors = { model: 'embeddinggemma', with_vectors: 40, total: 100, updated: '2026-10-18T09:00:00Z' }
test('health: vectors, and the command to finish them while some records have none', () => {
  const lines = healthLines({ version: '2.1.295', index: { vectors }, memory: null, root: 'C:/w', embedCmd: cmd })
  expect(lines).toContain(T.vectorsLine('embeddinggemma', 40, 100, '2026-10-18T09:00:00Z'))
  expect(lines).toContain(T.vectorsHint(cmd))
})
test('health: from 400 000 vectors a line says the search reads them all and slows down past about 500 000', () => {
  const lines = (total: number) => healthLines({ version: '2.1.295', index: { vectors: { ...vectors, with_vectors: total, total: total + 7 } }, memory: null, root: 'C:/w', embedCmd: cmd })
  expect(lines(399_999).join(' ')).not.toContain(T.vectorsMany(399_999))
  expect(lines(400_000)).toContain(T.vectorsMany(400_000))
})
test('health: every record has vectors: no command; nothing about vectors when the index is unreadable', () => {
  const done = healthLines({ version: '2.1.295', index: { vectors: { ...vectors, with_vectors: 100 } }, memory: null, root: 'C:/w', embedCmd: cmd })
  expect(done).toContain(T.vectorsLine('embeddinggemma', 100, 100, '2026-10-18T09:00:00Z'))
  expect(done.join(' ')).not.toContain(cmd)
  expect(healthLines({ version: '2.1.295', index: 'OperationalError: x', memory: null, root: 'C:/w', embedCmd: cmd }).join(' ')).not.toContain('Vectors')
})
test('health: the project scope is shown, and a hint when it matches no conversation', () => {
  const health = (convs: number) => healthLines({ version: '2.1.295', index: { project: { key: 'c:/w', convs } }, memory: null, root: 'C:/w', embedCmd: cmd })
  expect(health(12)).toContain(T.projectLine('C:/w', 12))
  expect(health(12)).not.toContain(T.projectEmpty)
  expect(health(0)).toContain(T.projectLine('C:/w', 0))
  expect(health(0)).toContain(T.projectEmpty)
  // nothing to say when the index could not be read, or cg.py did not report a project
  expect(healthLines({ version: '2.1.295', index: 'OperationalError: x', memory: null, root: 'C:/w', embedCmd: cmd }).join(' ')).not.toContain('Project')
  expect(healthLines({ version: '2.1.295', index: {}, memory: null, root: 'C:/w', embedCmd: cmd }).join(' ')).not.toContain('Project')
})
test('health: records the model could not embed are counted; none, no line', () => {
  const lines = (failed: number) => healthLines({ version: '2.1.295', index: { vectors: { ...vectors, failed } }, memory: null, root: 'C:/w', embedCmd: cmd })
  expect(lines(3)).toContain(T.vectorsFailed(3))
  expect(lines(0).join(' ')).not.toContain(T.vectorsFailed(0))
})
test('health: the encryption line comes after the settings file, when cg.py reports it; none otherwise', () => {
  const encryption = { on: true, db: 'efs', key: 'ok', notes: ['n1'] }
  const lines = healthLines({ version: '2.1.295', index: { encryption }, memory: null, root: 'C:/w', embedCmd: cmd, settingsFile: 'C:/h/settings.json', shareCipher: 'cryptography' })
  const at = lines.indexOf(T.healthEncryptionOn('EFS', 'AES-GCM'))
  expect(at).toBeGreaterThan(lines.indexOf(T.healthSettings('C:/h/settings.json')))
  expect(lines[at + 1]).toBe('n1')
  expect(healthLines({ version: '2.1.295', index: { encryption: { ...encryption, on: false, db: 'plain', key: 'missing', notes: [] } }, memory: null, root: 'C:/w', embedCmd: cmd }).join(' ')).toContain(T.healthEncryptionOff)
  expect(healthLines({ version: '2.1.295', index: {}, memory: null, root: 'C:/w', embedCmd: cmd }).join(' ')).not.toContain(T.healthEncryptionOff)
  expect(healthLines({ version: '2.1.295', index: 'OperationalError: x', memory: null, root: 'C:/w', embedCmd: cmd }).join(' ')).not.toContain(T.healthEncryptionOff)
})
test('health: the notes of the index folder come right after the index line, when cg.py reports them; none otherwise', () => {
  const index = { db: 'C:/h/index.db', convs: 1, rows: 2, size_mb: 3, index_dir: { configured: 'D:/cg', fallback: true, notes: ['n1', 'n2'] } }
  const lines = healthLines({ version: '2.1.295', index, memory: null, root: 'C:/w', embedCmd: cmd })
  const at = lines.indexOf(T.healthIndex(index))
  expect(at).toBeGreaterThan(-1)
  expect(lines.slice(at + 1, at + 3)).toEqual(['n1', 'n2'])
  const quiet = healthLines({ version: '2.1.295', index: { ...index, index_dir: { configured: null, fallback: false, notes: [] } }, memory: null, root: 'C:/w', embedCmd: cmd })
  expect(quiet).toEqual(healthLines({ version: '2.1.295', index: { ...index, index_dir: undefined }, memory: null, root: 'C:/w', embedCmd: cmd }))
  expect(healthLines({ version: '2.1.295', index: 'OperationalError: x', memory: null, root: 'C:/w', embedCmd: cmd }).join(' ')).not.toContain('n1')
})
test('health: the notes of the mod folder move come after the notes of the index folder; none, no line', () => {
  const index = { db: 'C:/h/index.db', convs: 1, rows: 2, size_mb: 3, index_dir: { configured: 'D:/cg', fallback: true, notes: ['n1'] } }
  const lines = healthLines({ version: '2.1.295', index, memory: null, root: 'C:/w', embedCmd: cmd, homeNotes: ['h1', 'h2'] })
  expect(lines.slice(lines.indexOf(T.healthIndex(index)) + 1, lines.indexOf(T.healthIndex(index)) + 4)).toEqual(['n1', 'h1', 'h2'])
  expect(healthLines({ version: '2.1.295', index, memory: null, root: 'C:/w', embedCmd: cmd, homeNotes: [] })).toEqual(healthLines({ version: '2.1.295', index, memory: null, root: 'C:/w', embedCmd: cmd }))
})
test('home notes of an answer: the strings of home_notes, nothing for another shape or no JSON', () => {
  expect(homeNotesOf(parseJson('{"home_notes":["a","b"],"error":"x"}'))).toEqual(['a', 'b'])
  expect(homeNotesOf(parseJson('{"home_notes":["a",1,null,""]}'))).toEqual(['a'])
  expect(homeNotesOf(parseJson('{"home_notes":"a"}'))).toEqual([])
  expect(homeNotesOf(parseJson('{}'))).toEqual([])
  expect(homeNotesOf(parseJson('Traceback…'))).toEqual([])
})
test('health: the rules line follows the lessons line, only when some lessons are global', () => {
  const lessons = { count: 2, shown: 0, chars: 0, stopped: 0, isOn: true }
  const lines = (global: number) => healthLines({ version: '2.1.295', index: {}, memory: null, root: 'C:/w', embedCmd: cmd, lessons, rules: { global, tokens: 140 } })
  const on = lines(3)
  expect(on[on.indexOf(T.healthLessons(2, 0, 0, 0, true)) + 1]).toBe(T.healthRules(3, 140, true))
  expect(lines(0).join(' ')).not.toContain(T.healthRules(0, 140, true))
})
test('isPythonScript: a .bat, .cmd or .ps1 shim is refused, python.exe and a bare name are not', () => {
  const shims = ['C:\\Users\\a\\.pyenv\\pyenv-win\\shims\\python.bat', 'python.CMD', '"C:\\Py Shims\\python.cmd"', 'run.ps1 ']
  const fine = ['python', 'C:\\Python312\\python.exe', 'py', '"C:\\Program Files\\Python\\python.exe"', 'C:\\tools\\bat\\python.exe', 'python.batch']
  expect([shims.map(isPythonScript), fine.map(isPythonScript)]).toEqual([shims.map(() => true), fine.map(() => false)])
  expect(T.pythonScript('python.bat')).toContain('python.bat')
})

test('the sandboxes have a line of /al-health, and none has no line', () => {
  const h = (index: Record<string, unknown>) => healthLines({ version: '2.1.295', index, memory: null, root: 'C:/w', embedCmd: '' })
  expect(h({ sandboxes: { count: 2, mb: 160 } })).toContain('Sandboxes: 2, 160 MB on disk')
  expect(h({}).join('\n')).not.toContain('Sandboxes')
})
