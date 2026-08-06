import { execFileSync } from "node:child_process"
import { fileURLToPath } from "node:url"

export default function globalSetup() {
  const script = fileURLToPath(new URL("./prepare.py", import.meta.url))
  if (process.env.CI) execFileSync("python", [script], { stdio: "inherit" })
  else execFileSync("conda", ["run", "-n", "researchinfra", "python", script], { stdio: "inherit" })
}
