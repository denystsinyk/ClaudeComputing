import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import App from './App'

vi.mock('monaco-vim', () => ({ initVimMode: vi.fn() }))

vi.mock('@monaco-editor/react', () => ({
  default: ({ value, onChange }: { value: string; onChange: (value: string) => void }) => (
    <textarea aria-label="Code" value={value} onChange={(event) => onChange(event.target.value)} />
  ),
}))

afterEach(() => vi.unstubAllGlobals())

it('loads a workspace, edits a file, saves it, and runs the current snapshot', async () => {
  const calls: Array<{ path: string; method: string; body?: unknown }> = []
  const fetchMock = vi.fn(async (input: string, options: RequestInit) => {
    const path = input.replace('/api', '')
    const method = options.method ?? 'GET'
    const body = options.body ? JSON.parse(options.body as string) : undefined
    calls.push({ path, method, body })
    const payloads: Record<string, object> = {
      'GET /problems': { problems: [{ id: 'task-store', title: 'Task Store', difficulty: 'easy', estimatedMinutes: 25, language: 'python' }] },
      'GET /settings/keys/openai': { connected: false },
      'GET /problems/task-store': { id: 'task-store', title: 'Task Store', difficulty: 'easy', estimatedMinutes: 25, language: 'python', instructions: '# Implement the store\n\nUse `task.py`.', files: { 'task.py': 'old' }, visibleTests: {} },
      'GET /problems/task-store/workspace': { files: { 'task.py': 'old' }, revision: 0, updatedAt: null },
      'GET /problems/task-store/submissions': { submissions: [] },
      'PUT /problems/task-store/workspace': { files: body?.files, revision: 1, updatedAt: '2026-01-01T00:00:00Z' },
      'POST /problems/task-store/run': { jobId: 'job-1', status: 'QUEUED' },
      'GET /jobs/job-1': { jobId: 'job-1', problemId: 'task-store', mode: 'run', status: 'COMPLETED', result: { verdict: 'PASS', summary: { passed: 1, failed: 0, errors: 0, skipped: 0, duration_ms: 1 }, tests: [{ name: 'test_store', status: 'PASSED' }] } },
    }
    return new Response(JSON.stringify(payloads[`${method} ${path}`]), { status: 200 })
  })
  vi.stubGlobal('fetch', fetchMock)

  render(<App />)
  fireEvent.change(screen.getByLabelText('Local bearer token'), { target: { value: 'secret' } })
  fireEvent.click(screen.getByRole('button', { name: 'Connect' }))

  const editor = await screen.findByRole('textbox', { name: 'Code' })
  expect(screen.getByRole('heading', { name: 'Implement the store' })).toBeInTheDocument()
  expect(screen.getByText('task.py', { selector: 'code' })).toBeInTheDocument()
  expect(screen.queryByText('Python interview practice')).not.toBeInTheDocument()
  expect(editor).toHaveValue('old')
  fireEvent.change(editor, { target: { value: 'new code' } })
  expect(screen.getByTestId('save-state')).toHaveTextContent('Unsaved changes')

  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(screen.getByTestId('save-state')).toHaveTextContent('Saved · revision 1'))
  fireEvent.click(screen.getByRole('button', { name: 'Run Tests' }))
  await waitFor(() => expect(calls).toContainEqual({ path: '/problems/task-store/run', method: 'POST', body: { files: { 'task.py': 'new code' } } }))
  await waitFor(() => expect(screen.getByTestId('job-result')).toHaveTextContent('PASS'), { timeout: 2500 })
  expect(screen.getByRole('region', { name: 'Latest job result' })).toHaveClass('result-section--pass')
  expect(screen.getByText('PASSED')).toHaveClass('status-pass')
  expect(calls).toContainEqual({ path: '/problems/task-store/workspace', method: 'PUT', body: { files: { 'task.py': 'new code' }, revision: 0 } })
})

it('uses a red result background when a visible test fails', async () => {
  vi.stubGlobal('fetch', vi.fn(async (input: string, options: RequestInit) => {
    const path = input.replace('/api', '')
    const method = options.method ?? 'GET'
    const payloads: Record<string, object> = {
      'GET /problems': { problems: [{ id: 'task-store', title: 'Task Store', difficulty: 'easy', estimatedMinutes: 25, language: 'python' }] },
      'GET /settings/keys/openai': { connected: false },
      'GET /problems/task-store': { id: 'task-store', title: 'Task Store', difficulty: 'easy', estimatedMinutes: 25, language: 'python', instructions: 'Implement the store.', files: { 'task.py': 'old' }, visibleTests: {} },
      'GET /problems/task-store/workspace': { files: { 'task.py': 'old' }, revision: 0, updatedAt: null },
      'GET /problems/task-store/submissions': { submissions: [] },
      'POST /problems/task-store/run': { jobId: 'job-1', status: 'QUEUED' },
      'GET /jobs/job-1': { jobId: 'job-1', problemId: 'task-store', mode: 'run', status: 'COMPLETED', result: { verdict: 'FAIL', summary: { passed: 1, failed: 1, errors: 0, skipped: 0, duration_ms: 1 }, tests: [{ name: 'test_one', status: 'PASSED' }, { name: 'test_two', status: 'FAILED', message: 'assertion failed' }] } },
    }
    return new Response(JSON.stringify(payloads[`${method} ${path}`]), { status: 200 })
  }))

  render(<App />)
  fireEvent.change(screen.getByLabelText('Local bearer token'), { target: { value: 'secret' } })
  fireEvent.click(screen.getByRole('button', { name: 'Connect' }))
  await screen.findByRole('textbox', { name: 'Code' })
  fireEvent.click(screen.getByRole('button', { name: 'Run Tests' }))

  await waitFor(() => expect(screen.getByRole('region', { name: 'Latest job result' })).toHaveClass('result-section--fail'), { timeout: 2500 })
  expect(screen.getByText('FAILED')).toHaveClass('status-fail')
  expect(screen.getByText('PASSED')).toHaveClass('status-pass')
  expect(screen.getByText('assertion failed')).toBeInTheDocument()
})

it('connects a key, queues a generation, and opens the private problem', async () => {
  const calls: Array<{ path: string; body?: unknown }> = []
  const summary = { id: 'g-123', title: 'Cache', difficulty: 'medium', estimatedMinutes: 30, language: 'python' }
  const base = { id: 'task-store', title: 'Task Store', difficulty: 'easy', estimatedMinutes: 25, language: 'python' }
  const fetchMock = vi.fn(async (input: string, options: RequestInit) => {
    const path = input.replace('/api', '')
    const method = options.method ?? 'GET'
    const body = options.body ? JSON.parse(options.body as string) : undefined
    calls.push({ path, body })
    const catalog = calls.some((call) => call.path === '/jobs/job-gen') ? [base, summary] : [base]
    const payloads: Record<string, object> = {
      'GET /problems': { problems: catalog },
      'GET /settings/keys/openai': { connected: false },
      'PUT /settings/keys/openai': { connected: true },
      'POST /problems/generate': { jobId: 'job-gen', status: 'QUEUED' },
      'GET /jobs/job-gen': { jobId: 'job-gen', mode: 'generate', status: 'COMPLETED', stage: 'ready', result: { problemId: 'g-123' } },
      'GET /problems/task-store': { ...base, instructions: 'Starter', files: { 'task.py': 'old' }, visibleTests: {} },
      'GET /problems/task-store/workspace': { files: { 'task.py': 'old' }, revision: 0, updatedAt: null },
      'GET /problems/task-store/submissions': { submissions: [] },
      'GET /problems/g-123': { ...summary, instructions: 'Build a cache', files: { 'cache.py': 'pass' }, visibleTests: {} },
      'GET /problems/g-123/workspace': { files: { 'cache.py': 'pass' }, revision: 0, updatedAt: null },
      'GET /problems/g-123/submissions': { submissions: [] },
    }
    return new Response(JSON.stringify(payloads[`${method} ${path}`]), { status: 200 })
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<App />)
  fireEvent.change(screen.getByLabelText('Local bearer token'), { target: { value: 'secret' } })
  fireEvent.click(screen.getByRole('button', { name: 'Connect' }))
  await screen.findByRole('textbox', { name: 'Code' })
  fireEvent.click(screen.getByText('Generate a problem'))
  fireEvent.change(screen.getByLabelText(/OpenAI API key/), { target: { value: 'sk-example' } })
  fireEvent.click(screen.getByRole('button', { name: 'Connect key' }))
  await screen.findByRole('button', { name: 'Replace key' })
  expect(screen.getByLabelText(/OpenAI API key/)).toHaveValue('')
  fireEvent.change(screen.getByLabelText('Topic'), { target: { value: 'concurrency' } })
  fireEvent.click(screen.getByRole('button', { name: 'Generate' }))
  await waitFor(() => expect(calls).toContainEqual({ path: '/problems/generate', body: {
    provider: 'openai', topic: 'concurrency', style: 'random', difficulty: 'medium', duration: 30, notes: '',
  } }))
  fireEvent.click(await screen.findByRole('button', { name: 'Start solving' }, { timeout: 2500 }))
  expect(await screen.findByText('Build a cache')).toBeInTheDocument()
  expect(calls).toContainEqual({ path: '/settings/keys/openai', body: { key: 'sk-example' } })
})

it.each([
  { provider: 'gemini', label: 'Gemini', key: 'gemini-test', error: 'gemini_rate_limited', message: 'Gemini free-tier limit reached' },
  { provider: 'groq', label: 'Groq', key: 'groq-test', error: 'groq_rate_limited', message: 'Groq free-tier token or request limit reached' },
  { provider: 'nemotron', label: 'Nemotron', key: 'nemotron-test', error: 'nemotron_rate_limited', message: 'Nemotron free-tier limit reached' },
  { provider: 'openrouter', label: 'OpenRouter', key: 'openrouter-test', error: 'openrouter_rate_limited', message: 'OpenRouter free-tier limit reached' },
])('connects a $label key separately and routes generation', async ({ provider, label, key, error, message }) => {
  const calls: Array<{ method: string; path: string; body?: unknown }> = []
  vi.stubGlobal('fetch', vi.fn(async (input: string, options: RequestInit) => {
    const path = input.replace('/api', '')
    const method = options.method ?? 'GET'
    const body = options.body ? JSON.parse(options.body as string) : undefined
    calls.push({ method, path, body })
    const payloads: Record<string, object> = {
      'GET /problems': { problems: [{ id: 'task-store', title: 'Task Store', difficulty: 'easy', estimatedMinutes: 25, language: 'python' }] },
      'GET /settings/keys/openai': { connected: false },
      [`GET /settings/keys/${provider}`]: { connected: false },
      [`PUT /settings/keys/${provider}`]: { connected: true },
      'POST /problems/generate': { jobId: 'provider-job', status: 'QUEUED' },
      'GET /jobs/provider-job': { jobId: 'provider-job', provider, mode: 'generate', status: 'FAILED', stage: 'failed', result: { error: { code: error } } },
      'GET /problems/task-store': { id: 'task-store', title: 'Task Store', difficulty: 'easy', estimatedMinutes: 25, language: 'python', instructions: 'Starter', files: { 'task.py': 'old' }, visibleTests: {} },
      'GET /problems/task-store/workspace': { files: { 'task.py': 'old' }, revision: 0, updatedAt: null },
      'GET /problems/task-store/submissions': { submissions: [] },
    }
    return new Response(JSON.stringify(payloads[`${method} ${path}`]), { status: 200 })
  }))
  render(<App />)
  fireEvent.change(screen.getByLabelText('Local bearer token'), { target: { value: 'secret' } })
  fireEvent.click(screen.getByRole('button', { name: 'Connect' }))
  await screen.findByRole('textbox', { name: 'Code' })
  fireEvent.click(screen.getByText('Generate a problem'))
  fireEvent.change(screen.getByLabelText('Provider'), { target: { value: provider } })
  fireEvent.change(screen.getByLabelText(`${label} API key · not connected`), { target: { value: key } })
  fireEvent.click(screen.getByRole('button', { name: 'Connect key' }))
  await screen.findByRole('button', { name: 'Replace key' })
  fireEvent.click(screen.getByRole('button', { name: 'Generate' }))
  await waitFor(() => expect(calls.some((call) => call.method === 'POST' && call.path === '/problems/generate' && (call.body as { provider: string }).provider === provider)).toBe(true))
  expect(calls).toContainEqual({ method: 'PUT', path: `/settings/keys/${provider}`, body: { key } })
  expect(await screen.findByText(new RegExp(message), {}, { timeout: 2500 })).toBeInTheDocument()
})
