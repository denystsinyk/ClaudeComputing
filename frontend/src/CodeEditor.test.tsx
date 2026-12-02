import { StrictMode } from 'react'
import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import CodeEditor from './CodeEditor'

const { instance, initVimMode, dispose } = vi.hoisted(() => ({
  instance: {},
  initVimMode: vi.fn(),
  dispose: vi.fn(),
}))

vi.mock('monaco-vim', () => ({ initVimMode }))
vi.mock('@monaco-editor/react', async () => {
  const { useEffect } = await import('react')
  return {
    default: ({ onMount, value, onChange }: {
      onMount: (editor: unknown) => void
      value: string
      onChange: (value: string) => void
    }) => {
      useEffect(() => onMount(instance), [onMount])
      return <textarea aria-label="Code" value={value} onChange={(event) => onChange(event.target.value)} />
    },
  }
})

beforeEach(() => {
  vi.clearAllMocks()
  initVimMode.mockImplementation((_editor, node: HTMLElement) => {
    node.textContent = 'NORMAL'
    return { dispose }
  })
})

it('toggles Vim bindings, keeps them across file switches, and cleans up on unmount', () => {
  const onChange = vi.fn()
  const view = render(<StrictMode><CodeEditor path="task.py" value="original" onChange={onChange} /></StrictMode>)
  expect(initVimMode).not.toHaveBeenCalled()
  const toggle = screen.getByRole('checkbox', { name: 'Vim mode' })
  const status = screen.getByLabelText('Vim status')
  expect(status).not.toBeVisible()

  fireEvent.click(toggle)
  expect(initVimMode).toHaveBeenCalledExactlyOnceWith(instance, status)
  expect(status).toBeVisible()
  expect(status).toHaveTextContent('NORMAL')
  fireEvent.change(screen.getByRole('textbox', { name: 'Code' }), { target: { value: 'edited' } })
  expect(onChange).toHaveBeenCalledWith('edited')

  view.rerender(<StrictMode><CodeEditor path="task_store.py" value="other file" onChange={onChange} /></StrictMode>)
  expect(toggle).toBeChecked()
  expect(initVimMode).toHaveBeenCalledTimes(1)
  expect(screen.getByRole('textbox', { name: 'Code' })).toHaveValue('other file')

  fireEvent.click(toggle)
  expect(dispose).toHaveBeenCalledTimes(1)
  expect(status).toBeEmptyDOMElement()
  expect(status).not.toBeVisible()

  fireEvent.click(toggle)
  expect(initVimMode).toHaveBeenCalledTimes(2)
  view.unmount()
  expect(dispose).toHaveBeenCalledTimes(2)
})
