import { existsSync, readFileSync, readdirSync } from 'node:fs'
import { dirname, extname, isAbsolute, join, relative, resolve } from 'node:path'
import ts from 'typescript'
import { discoverLocaleFiles } from '@liwan/ui/i18n/localeFiles.ts'

type Messages = Record<string, unknown>
type Component = { pascalName: string, kebabName?: string, filePath: string }
type AutoImport = { name: string, as?: string, from: string }
type Options = { srcDir: string, localesDir: string, layerDirs?: string[], components?: Component[], imports?: AutoImport[], aliases?: Record<string, string> }
type Source = { references: string[], dependencies: string[] }

function withoutComments(source: string, vue: boolean): string {
  const stripScript = (script: string) => {
    // Query trivia only at parser-owned boundaries. A standalone scanner cannot
    // distinguish closing regex slashes or template tails from comment starts.
    const tree = ts.createSourceFile('locale-comments.ts', script, ts.ScriptTarget.Latest, true)
    const comments = new Map<number, number>()
    const visit = (node: ts.Node) => {
      for (const comment of [...ts.getLeadingCommentRanges(script, node.pos) ?? [], ...ts.getTrailingCommentRanges(script, node.end) ?? []]) comments.set(comment.pos, comment.end)
      ts.forEachChild(node, visit)
    }
    visit(tree)
    let previous = 0
    let result = ''
    for (const [start, end] of [...comments].sort(([a], [b]) => a - b)) {
      result += script.slice(previous, start) + script.slice(start, end).replace(/[^\n]/g, ' ')
      previous = end
    }
    return result + script.slice(previous)
  }
  if (!vue) return stripScript(source)
  return source.replace(/<!--[^]*?-->/g, comment => comment.replace(/[^\n]/g, ' '))
    .replace(/(<script\b[^>]*>)([\s\S]*?)(<\/script>)/g, (_all, open: string, script: string, close: string) => open + stripScript(script) + close)
}

function filesIn(dir: string): string[] {
  if (!existsSync(dir)) return []
  return readdirSync(dir, { withFileTypes: true }).flatMap(entry => {
    if (entry.name === '__tests__' || entry.name === 'node_modules') return []
    const path = join(dir, entry.name)
    return entry.isDirectory() ? filesIn(path) : /\.(?:vue|[cm]?[jt]s)$/.test(path) && !/\.(?:test|spec)\./.test(path) ? [path] : []
  })
}

function leaves(value: Messages, prefix = '', output: Record<string, unknown> = {}): Record<string, unknown> {
  for (const [key, child] of Object.entries(value)) {
    const path = prefix ? `${prefix}.${key}` : key
    if (child && typeof child === 'object' && !Array.isArray(child)) leaves(child as Messages, path, output)
    else output[path] = child
  }
  return output
}

function assignPath(target: Messages, path: string, value: unknown) {
  const segments = path.split('.')
  let current = target
  for (const segment of segments.slice(0, -1)) current = (current[segment] ??= {}) as Messages
  current[segments.at(-1)!] = value
}

function sourceReferences(source: string): string[] {
  // Read scripts with the TS parser: constants used by t(key), labelKey tables,
  // template expressions and string concatenation retain their fixed prefix.
  const references = new Set<string>()
  const add = (text: string, dynamic = false) => {
    if (text.includes('.') && /^[A-Za-z][\w-]*(?:\.[\w-]+)*\.?$/.test(text)) references.add(dynamic ? `${text}*` : text)
  }
  const scripts = source.includes('<template') || source.includes('<script')
    ? [...source.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/g)].map(match => match[1]!).join('\n')
    : source
  const tree = ts.createSourceFile('locale-source.ts', scripts, ts.ScriptTarget.Latest, true)
  const visit = (node: ts.Node) => {
    if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) add(node.text, node.text.endsWith('.'))
    else if (ts.isTemplateExpression(node)) add(node.head.text, true)
    ts.forEachChild(node, visit)
  }
  visit(tree)
  // Vue expressions are not a standalone TS program. Dotted key prefixes are
  // safe to collect conservatively; dictionary lookup discards non-message IDs.
  for (const match of source.matchAll(/\b[A-Za-z][\w-]*\.(?:[\w-]+\.?)*/g)) {
    const dynamic = source.slice(match.index + match[0].length).startsWith('${')
    // A prose sentence ending in "finance." is not a dynamic namespace.
    if (match[0].split('.').length === 2 && match[0].endsWith('.') && !dynamic) continue
    add(match[0], dynamic || match[0].endsWith('.'))
  }
  return [...references]
}

function linkedKeys(value: unknown): string[] {
  return typeof value === 'string' ? [...value.matchAll(/@(?:\.[\w-]+)?:([\w.-]+)/g)].map(match => match[1]!) : []
}

/** Build-only source graph. It contains no customer, route or request state. */
export function buildLocalePlan(options: Options) {
  const localeFiles = discoverLocaleFiles(options.localesDir)
  const codes = Object.keys(localeFiles)
  const dictionaries: Record<string, Record<string, Messages>> = {}
  const flat: Record<string, Record<string, unknown>> = {}
  const keyFiles = new Map<string, Set<string>>()
  for (const code of codes) {
    dictionaries[code] = {}
    flat[code] = {}
    for (const file of localeFiles[code]!) {
      const name = file.slice(file.indexOf('/') + 1, -5)
      const messages = JSON.parse(readFileSync(join(options.localesDir, file), 'utf8')) as Messages
      dictionaries[code]![name] = messages
      Object.assign(flat[code]!, leaves(messages))
      if (name === 'common') continue
      for (const key of Object.keys(leaves(messages))) {
        if (!keyFiles.has(key)) keyFiles.set(key, new Set())
        keyFiles.get(key)!.add(name)
      }
    }
  }
  const srcDir = resolve(options.srcDir)
  const sourceDirs = [...new Set([srcDir, ...(options.layerDirs ?? []).map(dir => resolve(dir))])]
  const files = [...new Set(sourceDirs.flatMap(filesIn))]
  const sourceFiles = new Set(files)
  const sources = new Map<string, Source>()
  const identifiers = new Map<string, Set<string>>()
  const index = (name: string, path: string) => {
    if (!sourceFiles.has(path)) return
    if (!identifiers.has(name)) identifiers.set(name, new Set())
    identifiers.get(name)!.add(path)
  }
  for (const item of options.imports ?? []) index(item.as ?? item.name, item.from)
  for (const item of options.components ?? []) {
    index(item.pascalName, item.filePath)
    index(`Lazy${item.pascalName}`, item.filePath)
    if (item.kebabName) { index(item.kebabName, item.filePath); index(`lazy-${item.kebabName}`, item.filePath) }
  }
  const localImport = (from: string, specifier: string): string | undefined => {
    let base: string | undefined
    if (specifier.startsWith('.')) base = resolve(dirname(from), specifier)
    else if (/^(?:~|@)\//.test(specifier)) base = resolve(srcDir, specifier.slice(2))
    else if (isAbsolute(specifier)) base = specifier
    else {
      for (const [alias, target] of Object.entries(options.aliases ?? {})) {
        if (specifier.startsWith(`${alias}/`)) { base = resolve(target, specifier.slice(alias.length + 1)); break }
      }
    }
    if (!base) return
    return [base, ...['.ts', '.vue', '.js', '.mjs', '/index.ts', '/index.js'].map(suffix => base + suffix)].find(file => sourceFiles.has(file))
  }
  for (const file of files) {
    const text = withoutComments(readFileSync(file, 'utf8'), extname(file) === '.vue')
    const dependencies = new Set<string>()
    for (const match of text.matchAll(/(?:\bfrom\s*|\bimport\s*\(\s*|\bimport\s*)['"]([^'"]+)['"]/g)) {
      const dependency = localImport(file, match[1]!)
      if (dependency) dependencies.add(dependency)
    }
    for (const name of text.match(/[A-Za-z_$][\w$-]*/g) ?? []) {
      for (const dependency of identifiers.get(name) ?? []) if (dependency !== file) dependencies.add(dependency)
    }
    sources.set(file, { references: sourceReferences(text), dependencies: [...dependencies] })
  }
  const closure = (roots: string[]) => {
    const visited = new Set<string>()
    const visit = (file: string) => {
      if (visited.has(file)) return
      visited.add(file)
      for (const dependency of sources.get(file)?.dependencies ?? []) visit(dependency)
    }
    roots.forEach(visit)
    return visited
  }
  const sharedRoots = files.filter(file => {
    const owner = sourceDirs.find(dir => file.startsWith(`${dir}/`))!
    const path = relative(owner, file).replaceAll('\\', '/')
    return /^(?:app\.vue|error\.vue|layouts\/|middleware\/|plugins\/|modules\/)/.test(path)
      || (owner === srcDir && /^components\/(?:shell|shared)\//.test(path))
  })
  const sharedFiles = closure(sharedRoots)
  const refs = (paths: Iterable<string>) => [...paths].flatMap(file => sources.get(file)?.references ?? [])
  const prefixKeys = new Map<string, Set<string>>()
  for (const key of new Set(Object.values(flat).flatMap(dictionary => Object.keys(dictionary)))) {
    const segments = key.split('.')
    for (let count = 1; count <= segments.length; count++) {
      const prefix = segments.slice(0, count).join('.')
      if (!prefixKeys.has(prefix)) prefixKeys.set(prefix, new Set())
      prefixKeys.get(prefix)!.add(key)
    }
  }
  const matchingKeys = (references: string[]) => {
    const keys = new Set<string>()
    for (const reference of references) {
      if (reference.endsWith('*')) {
        const prefix = reference.slice(0, -1)
        for (const key of keyFiles.keys()) if (key.startsWith(prefix)) keys.add(key)
      } else {
        for (const key of prefixKeys.get(reference.replace(/\.$/, '')) ?? []) keys.add(key)
      }
    }
    // Linked messages can cross namespace files and must exist at first render.
    const addLinks = (key: string) => {
      for (const dictionary of Object.values(flat)) for (const linked of linkedKeys(dictionary[key])) {
        if (!keys.has(linked)) { keys.add(linked); addLinks(linked) }
      }
    }
    for (const key of keys) addLinks(key)
    return keys
  }
  const sharedKeys = matchingKeys(refs(sharedFiles))
  const shell: Record<string, Messages> = Object.fromEntries(codes.map(code => [code, {}]))
  for (const code of codes) for (const key of sharedKeys) {
    if (keyFiles.has(key) && key in flat[code]!) assignPath(shell[code]!, key, flat[code]![key])
  }
  const pages: Record<string, string[]> = {}
  for (const file of files.filter(file => sourceDirs.some(dir => file.startsWith(join(dir, 'pages') + '/')) && extname(file) === '.vue')) {
    const keys = matchingKeys(refs([...closure([file])].filter(dependency => dependency === file || !sharedFiles.has(dependency))))
    const names = new Set<string>()
    for (const key of keys) for (const name of keyFiles.get(key) ?? []) names.add(name)
    pages[relative(srcDir, file).replaceAll('\\', '/')] = [...names].sort()
  }
  return { shell, pages, files: localeFiles, dictionaries }
}
