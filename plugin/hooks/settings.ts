// The mod's own settings file, one per computer, in the mod's home folder: %USERPROFILE%\.claude\alethite\settings.json.
// Its keys are the manifest's userConfig fields; a value there wins over /config (pluginConfigs in Claude Code's settings.json).
import { T } from './text'

const at = (home: string, folder: string) => [home, '.claude', folder, 'settings.json'].join(home.includes('/') ? '/' : '\\')
export const settingsPath = (home: string) => at(home, 'alethite')
// The folder of the name before the rename: until cg.py has moved it (its first run), the file is read from there.
export const oldSettingsPath = (home: string) => at(home, 'cacheguard')

// Keys cg.py writes or reads in the file itself (the encryption key under DPAPI, the index folder, the aliases of a project, /al-cleanup on, askSyncedFacts; showLimits, a removed option, is dropped silently): no option, never shown, reported only for askSyncedFacts that is not true or false.
const SILENT = ['encryptionKey', 'indexDir', 'projectAliases', 'deleteOldChats', 'showLimits', 'agents', 'askSyncedFacts']

// The options with the file's values over them, and the file's keys that are not a field or not of the field's type, left out.
export const withFile = (options: Record<string, unknown>, text: string) => {
  const file: unknown = JSON.parse(text.replace(/^\uFEFF/, '')) // Windows editors and PowerShell save UTF-8 with a BOM
  if (typeof file !== 'object' || file === null || Array.isArray(file)) throw new Error(T.settingsNotObject)
  const isField = ([k, v]: [string, unknown]) => k in options && typeof v === typeof options[k]
  const isSilent = ([k, v]: [string, unknown]) => SILENT.includes(k) && (k !== 'askSyncedFacts' || typeof v === 'boolean') // the owner types it, and cg.py takes only true: "true" would turn nothing on without a word
  const entries = Object.entries(file)
  const missing = Object.keys(options).filter(k => !(k in file)) // the file lacks them: the background job would run without
  return { options: { ...options, ...Object.fromEntries(entries.filter(isField)) }, bad: entries.filter(e => !isField(e) && !isSilent(e)).map(([k]) => k), missing }
}
