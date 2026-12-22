// billing-archive: export the billing records of the control plane to a self-checking folder, and verify one. See cli.ts and README.md.
import { runCli } from './cli.js'

runCli(process.argv.slice(2), process.env).then(code => { process.exitCode = code })
