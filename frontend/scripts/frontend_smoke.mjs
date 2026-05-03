import { existsSync } from 'node:fs'
import { readFile } from 'node:fs/promises'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = dirname(fileURLToPath(import.meta.url))
const frontendRoot = resolve(__dirname, '..')
const routerPath = resolve(frontendRoot, 'src/router/index.js')
const routerSource = await readFile(routerPath, 'utf8')

const lazyImports = [...routerSource.matchAll(/import\('([^']+)'\)/g)].map((match) => match[1])
const missingImports = lazyImports
  .map((importPath) => ({
    importPath,
    absolutePath: resolve(frontendRoot, 'src/router', importPath)
  }))
  .filter((entry) => !existsSync(entry.absolutePath))

if (missingImports.length) {
  throw new Error(
    `router lazy import missing: ${missingImports.map((entry) => entry.importPath).join(', ')}`
  )
}

const discoveredPaths = new Set(
  [...routerSource.matchAll(/path:\s*'([^']+)'/g)].map((match) => match[1])
)

const expectedPaths = [
  '/',
  'dashboard',
  'overview',
  'messages',
  'streaming',
  'batch-register',
  'batch-register/settings',
  'account-ops',
  'ai-publish',
  'nurturing',
  'devices',
  'accounts',
  'tasks',
  'backups',
  'statistics'
]

const missingPaths = expectedPaths.filter((path) => !discoveredPaths.has(path))
if (missingPaths.length) {
  throw new Error(`router paths missing: ${missingPaths.join(', ')}`)
}

const requiredSourceFiles = [
  'src/App.vue',
  'src/components/Layout.vue',
  'src/data/controlCenter.js',
  'src/data/messageCenter.js',
  'src/data/inboxWorkbench.js',
  'src/data/statistics.js'
].map((relativePath) => resolve(frontendRoot, relativePath))

const missingFiles = requiredSourceFiles.filter((absolutePath) => !existsSync(absolutePath))
if (missingFiles.length) {
  throw new Error(`critical frontend source missing: ${missingFiles.join(', ')}`)
}

console.log(
  `[frontend smoke] verified ${lazyImports.length} lazy views, ${expectedPaths.length} critical routes, ${requiredSourceFiles.length} source modules`
)
