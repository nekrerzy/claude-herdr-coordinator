/** One row of `coord status --json`. */
export type WorkerRow = {
  task: string
  repos: string
  worker: string
  model: string
  effort: string
  state: string
  live: string
  report: string
  next: string
  headline: string
  /** Context window use, e.g. `212k/1M 21%`, or `-`. */
  ctx: string
}

/** One open item of `coord todo list --json`: an action only the user can take. */
export type Todo = {
  id: number
  task: string
  text: string
  cmd?: string
  where?: string
}

/** The last `coord status` read: its rows, open todos, the watcher line, or the errors. */
export type WorkerSnapshot = {
  rows: WorkerRow[]
  todos: Todo[]
  todoError?: string
  watcher?: string
  error?: string
  at: number
}

declare module 'claude-code' {
  interface PluginState {
    'coord-ui': { snapshot: WorkerSnapshot | null }
  }
}
