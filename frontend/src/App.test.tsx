import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import App from './App'
import { api, ApiError, type ProblemSummary, type Workspace } from './api'

vi.mock('monaco-vim', () => ({ initVimMode: vi.fn() }))

vi.mock('@monaco-editor/react', () => ({
  default: ({ value, onChange }: { value: string; onChange: (value: string) => void }) => (
    <textarea aria-label="Code" value={value} onChange={(event) => onChange(event.target.value)} />
  ),
}))

afterEach(() => {
  window.localStorage.clear()
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
})

it('sets an invited user’s first password, refreshes the session, and signs out', async () => {
  vi.stubEnv('VITE_COGNITO_REGION', 'us-east-1')
  vi.stubEnv('VITE_COGNITO_CLIENT_ID', 'test-client')
  const cognitoCalls: Array<{ action: string; body: unknown }> = []
  const fetchMock = vi.fn(async (url: string, options: RequestInit) => {
    if (url.endsWith('/api/problems')) return Response.json({ problems: [] })

    expect(url).toBe('https://cognito-idp.us-east-1.amazonaws.com/')
    const action = new Headers(options.headers).get('X-Amz-Target')?.split('.').at(-1) ?? ''
    const body = JSON.parse(options.body as string)
    cognitoCalls.push({ action, body })
    if (action === 'RespondToAuthChallenge') {
      return Response.json({
        AuthenticationResult: { AccessToken: 'access-first', RefreshToken: 'refresh', ExpiresIn: 61 },
      })
    }
    if (body.AuthFlow === 'REFRESH_TOKEN_AUTH') {
      return Response.json({ AuthenticationResult: { AccessToken: 'access-next', ExpiresIn: 3600 } })
    }
    if (action === 'RevokeToken') return Response.json({})
    return Response.json({
      ChallengeName: 'NEW_PASSWORD_REQUIRED',
      ChallengeParameters: { USER_ID_FOR_SRP: 'invited-user' },
      Session: 'password-challenge',
    })
  })
  vi.stubGlobal('fetch', fetchMock)

  render(<App />)
  fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'invited@example.com' } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'temporary-password' } })
  fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
  fireEvent.change(await screen.findByLabelText('New password'), { target: { value: 'PermanentPassword1' } })
  fireEvent.click(screen.getByRole('button', { name: 'Set password' }))
  await screen.findByRole('button', { name: 'Sign out' })
  expect(screen.getByText('No problems available.')).toBeInTheDocument()
  expect(cognitoCalls[1]).toEqual({
    action: 'RespondToAuthChallenge',
    body: {
      ClientId: 'test-client',
      ChallengeName: 'NEW_PASSWORD_REQUIRED',
      ChallengeResponses: { USERNAME: 'invited-user', NEW_PASSWORD: 'PermanentPassword1' },
      Session: 'password-challenge',
    },
  })
  expect(fetchMock).toHaveBeenCalledWith('/api/problems', expect.objectContaining({
    headers: { Authorization: 'Bearer access-first' },
  }))
  await waitFor(() => expect(cognitoCalls[2]?.body).toMatchObject({
    AuthFlow: 'REFRESH_TOKEN_AUTH', AuthParameters: { REFRESH_TOKEN: 'refresh' },
  }), { timeout: 2500 })
  fireEvent.click(screen.getByRole('button', { name: 'Refresh problems' }))
  expect(fetchMock).toHaveBeenCalledWith('/api/problems', expect.objectContaining({
    headers: { Authorization: 'Bearer access-next' },
  }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Refresh problems' })).toBeEnabled())
  fireEvent.click(screen.getByRole('button', { name: 'Sign out' }))
  expect(screen.getByRole('button', { name: 'Sign in' })).toBeInTheDocument()
  expect(cognitoCalls.at(-1)).toEqual({ action: 'RevokeToken', body: { ClientId: 'test-client', Token: 'refresh' } })
})

it('saves the workspace and only sends the test draft when running tests', async () => {
  const calls: Array<{ path: string; method: string; body?: unknown }> = []
  const fetchMock = vi.fn(async (input: string, options: RequestInit) => {
    const path = input.replace('/api', '')
    const method = options.method ?? 'GET'
    const body = options.body ? JSON.parse(options.body as string) : undefined
    calls.push({ path, method, body })
    const payloads: Record<string, object> = {
      'GET /problems': { problems: [{ id: 'task-store', title: 'Task Store', difficulty: 'easy', estimatedMinutes: 25, language: 'python' }] },
      'GET /problems/task-store': { id: 'task-store', title: 'Task Store', difficulty: 'easy', estimatedMinutes: 25, language: 'python', instructions: '# Implement the store\n\nUse `task.py`.', files: { 'task.py': 'old' }, visibleTests: {} },
      'GET /problems/task-store/workspace': { files: { 'task.py': 'old' }, revision: 0, updatedAt: null },
      'GET /problems/task-store/submissions': { submissions: [] },
      'PUT /problems/task-store/workspace': { files: body?.files, revision: 1, updatedAt: '2026-01-01T00:00:00Z' },
      'POST /problems/task-store/run': { jobId: 'job-1', status: 'QUEUED' },
      'GET /jobs/job-1': { jobId: 'job-1', problemId: 'task-store', mode: 'run', status: 'COMPLETED', result: { verdict: 'PASS', summary: { passed: 1, failed: 0, errors: 0, skipped: 0, duration_ms: 1 }, tests: [{ name: 'test_store', status: 'PASSED' }] } },
      'POST /problems/task-store/submit': { jobId: 'job-2', status: 'QUEUED' },
    }
    return new Response(JSON.stringify(payloads[`${method} ${path}`]), { status: 200 })
  })
  vi.stubGlobal('fetch', fetchMock)

  render(<App />)
  fireEvent.change(screen.getByLabelText('Local bearer token'), { target: { value: 'secret' } })
  fireEvent.click(screen.getByRole('button', { name: 'Connect' }))
  fireEvent.click(await screen.findByRole('button', { name: /^Task Store/ }))

  const editor = await screen.findByRole('textbox', { name: 'Code' })
  expect(screen.getByRole('heading', { name: 'Implement the store' })).toBeInTheDocument()
  expect(screen.getByText('task.py', { selector: 'code' })).toBeInTheDocument()
  expect(screen.queryByText('Python interview practice')).not.toBeInTheDocument()
  expect(editor).toHaveValue('old')
  fireEvent.change(editor, { target: { value: 'new code' } })
  expect(screen.getByTestId('save-state')).toHaveTextContent('Unsaved changes')

  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(screen.getByTestId('save-state')).toHaveTextContent('Saved · revision 1'))
  fireEvent.click(screen.getByRole('tab', { name: 'My tests' }))
  const userTests = 'def test_my_store():\n    assert True'
  fireEvent.change(editor, { target: { value: userTests } })
  expect(screen.getByTestId('save-state')).toHaveTextContent('Saved · revision 1')
  fireEvent.click(screen.getByRole('tab', { name: 'task.py' }))
  expect(editor).toHaveValue('new code')

  fireEvent.click(screen.getByRole('button', { name: 'Run Tests' }))
  await waitFor(() => expect(calls).toContainEqual({ path: '/problems/task-store/run', method: 'POST', body: { files: { 'task.py': 'new code' }, userTests } }))
  await waitFor(() => expect(screen.getByTestId('job-result')).toHaveTextContent('PASS'), { timeout: 2500 })
  expect(screen.getByRole('region', { name: 'Latest job result' })).toHaveClass('result-section--pass')
  expect(screen.getByText('PASSED')).toHaveClass('status-pass')
  expect(calls).toContainEqual({ path: '/problems/task-store/workspace', method: 'PUT', body: { files: { 'task.py': 'new code' }, revision: 0 } })
  fireEvent.click(screen.getByRole('button', { name: 'Submit' }))
  await waitFor(() => expect(calls).toContainEqual({ path: '/problems/task-store/submit', method: 'POST', body: { files: { 'task.py': 'new code' } } }))
})

it('uses a red result background when a visible test fails', async () => {
  vi.stubGlobal('fetch', vi.fn(async (input: string, options: RequestInit) => {
    const path = input.replace('/api', '')
    const method = options.method ?? 'GET'
    const payloads: Record<string, object> = {
      'GET /problems': { problems: [{ id: 'task-store', title: 'Task Store', difficulty: 'easy', estimatedMinutes: 25, language: 'python' }] },
      'GET /problems/task-store': { id: 'task-store', title: 'Task Store', difficulty: 'easy', estimatedMinutes: 25, language: 'python', instructions: 'Implement the store.', files: { 'task.py': 'old' }, visibleTests: {} },
      'GET /problems/task-store/workspace': { files: { 'task.py': 'old' }, revision: 0, updatedAt: null },
      'GET /problems/task-store/submissions': { submissions: [] },
      'POST /problems/task-store/run': { jobId: 'job-1', status: 'QUEUED' },
      'GET /jobs/job-1': { jobId: 'job-1', problemId: 'task-store', mode: 'run', status: 'COMPLETED', result: { verdict: 'FAIL', summary: { passed: 1, failed: 1, errors: 0, skipped: 0, duration_ms: 31 }, tests: [{ name: 'test_one', status: 'PASSED', duration_ms: 0 }, { name: 'test_two', status: 'FAILED', duration_ms: 12, message: 'assertion failed' }] } },
    }
    return new Response(JSON.stringify(payloads[`${method} ${path}`]), { status: 200 })
  }))

  render(<App />)
  fireEvent.change(screen.getByLabelText('Local bearer token'), { target: { value: 'secret' } })
  fireEvent.click(screen.getByRole('button', { name: 'Connect' }))
  fireEvent.click(await screen.findByRole('button', { name: /^Task Store/ }))
  await screen.findByRole('textbox', { name: 'Code' })
  fireEvent.click(screen.getByRole('button', { name: 'Run Tests' }))

  await waitFor(() => expect(screen.getByRole('region', { name: 'Latest job result' })).toHaveClass('result-section--fail'), { timeout: 2500 })
  expect(screen.getByText('FAILED')).toHaveClass('status-fail')
  expect(screen.getByText('PASSED')).toHaveClass('status-pass')
  expect(screen.getByText('assertion failed')).toBeInTheDocument()
  expect(screen.getByText('Execution time: 31 ms')).toBeInTheDocument()
  expect(screen.getByText('test_one · 0 ms')).toBeInTheDocument()
  expect(screen.getByText('test_two · 12 ms')).toBeInTheDocument()
})

it('shows the verdict, pass count, and error for each past submission', async () => {
  vi.stubGlobal('fetch', vi.fn(async (input: string, options: RequestInit) => {
    const path = input.replace('/api', '')
    const method = options.method ?? 'GET'
    const payloads: Record<string, object> = {
      'GET /problems': { problems: [{ id: 'task-store', title: 'Task Store', difficulty: 'easy', estimatedMinutes: 25, language: 'python' }] },
      'GET /problems/task-store': { id: 'task-store', title: 'Task Store', difficulty: 'easy', estimatedMinutes: 25, language: 'python', instructions: 'Implement the store.', files: { 'task.py': 'old' }, visibleTests: {} },
      'GET /problems/task-store/workspace': { files: { 'task.py': 'old' }, revision: 0, updatedAt: null },
      'GET /problems/task-store/submissions': {
        submissions: [
          { submissionId: 's-3', jobId: 'j-3', createdAt: '2026-01-03T00:00:00Z', status: 'FAILED', verdict: null, error: { code: 'runner_timeout' } },
          { submissionId: 's-2', jobId: 'j-2', createdAt: '2026-01-02T00:00:00Z', status: 'COMPLETED', verdict: 'FAIL', summary: { passed: 3, failed: 1, errors: 1, skipped: 2, duration_ms: 40 } },
          { submissionId: 's-1', jobId: 'j-1', createdAt: '2026-01-01T00:00:00Z', status: 'COMPLETED', verdict: 'PASS', summary: { passed: 5, failed: 0, errors: 0, skipped: 0, duration_ms: 35 } },
        ],
      },
    }
    return new Response(JSON.stringify(payloads[`${method} ${path}`]), { status: 200 })
  }))

  render(<App />)
  fireEvent.change(screen.getByLabelText('Local bearer token'), { target: { value: 'secret' } })
  fireEvent.click(screen.getByRole('button', { name: 'Connect' }))
  fireEvent.click(await screen.findByRole('button', { name: /^Task Store/ }))

  const history = within(await screen.findByRole('region', { name: 'Submission history' }))
  const items = await history.findAllByRole('listitem')
  expect(items).toHaveLength(3)
  expect(items[0]).toHaveTextContent(/FAILED · runner_timeout$/)
  expect(items[1]).toHaveTextContent(/COMPLETED · FAIL · 3\/5 tests passed$/)
  expect(items[2]).toHaveTextContent(/COMPLETED · PASS · 5\/5 tests passed$/)
})

it('opens the sorted catalog first and lets learners return from a workspace', async () => {
  const cache = { id: 'cache', title: 'Cache', difficulty: 'medium', estimatedMinutes: 30, language: 'python' }
  const taskStore = { id: 'task-store', title: 'Task Store', difficulty: 'easy', estimatedMinutes: 25, language: 'python' }
  const inbox = { ...taskStore, id: 'inbox', title: 'Inbox' }
  const planner = { ...taskStore, id: 'build-planner', title: 'Build Planner', difficulty: 'hard' }
  const fetchMock = vi.fn(async (input: string, options: RequestInit) => {
    const path = input.replace('/api', '')
    const method = options.method ?? 'GET'
    const payloads: Record<string, object> = {
      'GET /problems': { problems: [planner, cache, taskStore, inbox] },
      'GET /problems/task-store': { ...taskStore, instructions: 'Starter', files: { 'task.py': 'old' }, visibleTests: {} },
      'GET /problems/task-store/workspace': { files: { 'task.py': 'old' }, revision: 0, updatedAt: null },
      'GET /problems/task-store/submissions': { submissions: [] },
      'GET /problems/cache': { ...cache, instructions: 'Build a cache', files: { 'cache.py': 'pass' }, visibleTests: {} },
      'GET /problems/cache/workspace': { files: { 'cache.py': 'pass' }, revision: 0, updatedAt: null },
      'GET /problems/cache/submissions': { submissions: [] },
    }
    return new Response(JSON.stringify(payloads[`${method} ${path}`]), { status: 200 })
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<App />)
  fireEvent.change(screen.getByLabelText('Local bearer token'), { target: { value: 'secret' } })
  fireEvent.click(screen.getByRole('button', { name: 'Connect' }))
  const catalog = await screen.findByRole('list', { name: 'Available problems' })
  const problems = within(catalog)
  const taskStoreButton = problems.getByRole('button', { name: /^Task Store/ })
  expect(problems.getAllByRole('button')).toEqual([
    problems.getByRole('button', { name: /^Inbox/ }),
    taskStoreButton,
    problems.getByRole('button', { name: /^Cache/ }),
    problems.getByRole('button', { name: /^Build Planner/ }),
  ])
  expect(screen.queryByRole('textbox', { name: 'Code' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Generate' })).not.toBeInTheDocument()
  expect(fetchMock.mock.calls.map(([url]) => url)).toEqual(['/api/problems'])

  fireEvent.click(taskStoreButton)
  expect(await screen.findByRole('textbox', { name: 'Code' })).toHaveValue('old')
  fireEvent.click(screen.getByRole('checkbox', { name: 'Vim mode' }))
  fireEvent.click(screen.getByRole('button', { name: 'Back to problems' }))
  fireEvent.click(screen.getByRole('button', { name: /^Cache/ }))
  expect(await screen.findByText('Build a cache')).toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: 'Code' })).toHaveValue('pass')
  expect(screen.getByRole('checkbox', { name: 'Vim mode' })).toBeChecked()
  expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
    '/api/problems',
    '/api/problems/task-store',
    '/api/problems/task-store/workspace',
    '/api/problems/task-store/submissions',
    '/api/problems/cache',
    '/api/problems/cache/workspace',
    '/api/problems/cache/submissions',
  ])
})

async function openWorkspace() {
  const problem: ProblemSummary = { id: 'task-store', title: 'Task Store', difficulty: 'easy', estimatedMinutes: 25, language: 'python' }
  const files = { 'task.py': 'old' }
  vi.spyOn(api, 'problems').mockResolvedValue({ problems: [problem] })
  vi.spyOn(api, 'problem').mockResolvedValue({ ...problem, instructions: 'Starter', files, visibleTests: {} })
  const workspace = vi.spyOn(api, 'workspace').mockResolvedValue({ files, revision: 0, updatedAt: null })
  vi.spyOn(api, 'submissions').mockResolvedValue({ submissions: [] })

  render(<App />)
  fireEvent.change(screen.getByLabelText('Local bearer token'), { target: { value: 'secret' } })
  fireEvent.click(screen.getByRole('button', { name: 'Connect' }))
  fireEvent.click(await screen.findByRole('button', { name: /^Task Store/ }))
  const editor = await screen.findByRole('textbox', { name: 'Code' })
  vi.useFakeTimers()
  return { editor, workspace }
}

it('debounces autosave and saves newer edits with the returned revision', async () => {
  const { editor } = await openWorkspace()
  let completeFirstSave!: (workspace: Workspace) => void
  const firstSave = new Promise<Workspace>((resolve) => { completeFirstSave = resolve })
  const save = vi.spyOn(api, 'save')
    .mockReturnValueOnce(firstSave)
    .mockResolvedValueOnce({ files: { 'task.py': 'latest' }, revision: 2, updatedAt: null })

  fireEvent.change(editor, { target: { value: 'first edit' } })
  await act(() => vi.advanceTimersByTimeAsync(500))
  fireEvent.change(editor, { target: { value: 'second edit' } })
  await act(() => vi.advanceTimersByTimeAsync(500))
  expect(save).not.toHaveBeenCalled()
  await act(() => vi.advanceTimersByTimeAsync(250))
  expect(save).toHaveBeenCalledWith('secret', 'task-store', { 'task.py': 'second edit' }, 0)
  expect(screen.getByTestId('save-state')).toHaveTextContent('Saving…')

  fireEvent.change(editor, { target: { value: 'latest' } })
  await act(() => vi.advanceTimersByTimeAsync(1000))
  expect(save).toHaveBeenCalledTimes(1)
  expect(screen.getByRole('button', { name: 'Back to problems' })).toBeDisabled()
  await act(async () => {
    completeFirstSave({ files: { 'task.py': 'second edit' }, revision: 1, updatedAt: null })
  })
  expect(editor).toHaveValue('latest')
  expect(screen.getByTestId('save-state')).toHaveTextContent('Unsaved changes')
  await act(() => vi.advanceTimersByTimeAsync(750))
  expect(save).toHaveBeenNthCalledWith(2, 'secret', 'task-store', { 'task.py': 'latest' }, 1)
  expect(screen.getByTestId('save-state')).toHaveTextContent('Saved · revision 2')
  expect(screen.getByRole('button', { name: 'Back to problems' })).toBeEnabled()
})

it('keeps edits after a save conflict and resumes autosave after a reload', async () => {
  const { editor, workspace } = await openWorkspace()
  const save = vi.spyOn(api, 'save')
    .mockRejectedValueOnce(new ApiError(409, 'workspace_conflict'))
    .mockResolvedValueOnce({ files: { 'task.py': 'new edit' }, revision: 3, updatedAt: null })

  fireEvent.change(editor, { target: { value: 'my edit' } })
  await act(() => vi.advanceTimersByTimeAsync(2000))
  expect(screen.getByRole('alert')).toHaveTextContent('Workspace changed elsewhere')
  expect(editor).toHaveValue('my edit')
  await act(() => vi.advanceTimersByTimeAsync(2000))
  expect(save).toHaveBeenCalledTimes(1)

  workspace.mockResolvedValueOnce({ files: { 'task.py': 'server changes' }, revision: 2, updatedAt: null })
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Reload workspace' })))
  expect(editor).toHaveValue('server changes')
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  fireEvent.change(editor, { target: { value: 'new edit' } })
  await act(() => vi.advanceTimersByTimeAsync(750))
  expect(save).toHaveBeenNthCalledWith(2, 'secret', 'task-store', { 'task.py': 'new edit' }, 2)
  expect(screen.getByTestId('save-state')).toHaveTextContent('Saved · revision 3')
})

it('renders resizable split handles for all three workspace panes', async () => {
  await openWorkspace()
  const vertical = screen.getByRole('separator', { name: 'Resize problem and workspace panels' })
  const horizontal = screen.getByRole('separator', { name: 'Resize editor and output panels' })

  expect(screen.getByRole('main')).toHaveStyle('--problem-width: 31%')
  expect(screen.getByRole('region', { name: 'Code workspace' })).toHaveStyle('--editor-height: 60%')

  fireEvent.keyDown(vertical, { key: 'ArrowRight' })
  fireEvent.keyDown(horizontal, { key: 'ArrowDown' })

  expect(screen.getByRole('main')).toHaveStyle('--problem-width: 33%')
  expect(screen.getByRole('region', { name: 'Code workspace' })).toHaveStyle('--editor-height: 62%')
})
