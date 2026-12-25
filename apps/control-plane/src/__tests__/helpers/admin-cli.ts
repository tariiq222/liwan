import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const controlPlaneRoot = fileURLToPath(new URL('../../..', import.meta.url))

export type AdminCliResult = { code: number | null; stdout: string; stderr: string }
export type AdminCliOptions = {
  /** The runtime role's URL: the CLI refuses a superuser URL. */
  databaseUrl: string
  installationId: string
  /** The repository the catalog commands read; the default is a path that does not exist. */
  repositoryRoot?: string
  /** Overrides the base environment; `undefined` removes a variable. */
  env?: Record<string, string | undefined>
  /** What the command reads on standard input; the default is an empty one. */
  stdin?: string | Buffer
}

/** Runs `src/admin.ts` as a child process with a minimal environment and returns its exit code and output. */
export function runAdminCli(args: string[], options: AdminCliOptions): Promise<AdminCliResult> {
  return new Promise((resolve, reject) => {
    const child = spawn('npx', ['tsx', 'src/admin.ts', ...args], {
      cwd: controlPlaneRoot,
      env: {
        PATH: process.env.PATH,
        HOME: process.env.HOME,
        USER: process.env.USER,
        CONTROL_DATABASE_URL: options.databaseUrl,
        CONTROL_INSTALLATION_ID: options.installationId,
        CONTROL_SERVICE_KEY: 'k'.repeat(40),
        ADMIN_SECRET_KEYS: `k1:${'s'.repeat(40)}`,
        ADMIN_SECRET_KEY_ID: 'k1',
        PAYMENT_TOKEN_KEYS: process.env.PAYMENT_TOKEN_KEYS,
        PAYMENT_TOKEN_KEY_ID: process.env.PAYMENT_TOKEN_KEY_ID,
        ADMIN_RP_ID: 'localhost',
        ADMIN_ORIGIN: 'http://localhost:3100',
        LIWAN_CLI_INVENTORY: '/tmp/liwan-cli-test/inventory.json',
        LIWAN_CLI_STATE_DIR: '/tmp/liwan-cli-test/state',
        LIWAN_REPOSITORY_ROOT: options.repositoryRoot ?? '/tmp/liwan-cli-test/repo',
        ...options.env,
      } as NodeJS.ProcessEnv,
    })
    let stdout = ''; let stderr = ''
    child.stdout.on('data', (d) => { stdout += d }); child.stderr.on('data', (d) => { stderr += d })
    child.on('error', reject)
    // A command that refuses before it reads its input closes the pipe first: its exit code and output still tell what it did.
    child.stdin.on('error', () => undefined)
    child.stdin.end(options.stdin ?? '')
    child.on('close', (code) => resolve({ code, stdout, stderr }))
  })
}
