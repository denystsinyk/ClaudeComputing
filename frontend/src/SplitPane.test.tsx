import { fireEvent, render, screen } from '@testing-library/react'
import { useRef, useState } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { DEFAULT_EDITOR_PCT, DEFAULT_PROBLEM_PCT, SplitHandle, useSplitLayout } from './SplitPane'

afterEach(() => {
  window.localStorage.clear()
  vi.restoreAllMocks()
})

function SplitHarness() {
  const containerRef = useRef<HTMLDivElement>(null)
  const [resizing, setResizing] = useState(false)
  const split = useSplitLayout()
  return (
    <div ref={containerRef} data-testid="container" data-resizing={String(resizing)}>
      <span data-testid="values">{`${split.problemPct},${split.editorPct}`}</span>
      <SplitHandle
        orientation="vertical"
        label="Resize problem and workspace panels"
        value={split.problemPct}
        min={split.problemBounds.min}
        max={split.problemBounds.max}
        containerRef={containerRef}
        onChange={split.setProblemPct}
        onReset={split.resetProblemPct}
        onDragStateChange={setResizing}
      />
      <SplitHandle
        orientation="horizontal"
        label="Resize editor and output panels"
        value={split.editorPct}
        min={split.editorBounds.min}
        max={split.editorBounds.max}
        containerRef={containerRef}
        onChange={split.setEditorPct}
        onReset={split.resetEditorPct}
        onDragStateChange={setResizing}
      />
    </div>
  )
}

it('resizes via pointer drag, clamps bounds, resets on double click, and persists', () => {
  const view = render(<SplitHarness />)
  const container = screen.getByTestId('container')
  vi.spyOn(container, 'getBoundingClientRect').mockReturnValue({
    left: 0,
    top: 0,
    right: 1000,
    bottom: 800,
    width: 1000,
    height: 800,
    x: 0,
    y: 0,
    toJSON: () => ({}),
  })

  const vertical = screen.getByRole('separator', { name: 'Resize problem and workspace panels' })
  const horizontal = screen.getByRole('separator', { name: 'Resize editor and output panels' })

  expect(screen.getByTestId('values')).toHaveTextContent(`${DEFAULT_PROBLEM_PCT},${DEFAULT_EDITOR_PCT}`)

  fireEvent.pointerDown(vertical, { button: 0, pointerType: 'mouse', pointerId: 1 })
  expect(container).toHaveAttribute('data-resizing', 'true')
  fireEvent(window, new MouseEvent('pointermove', { clientX: 480 }))
  expect(screen.getByTestId('values')).toHaveTextContent(`48,${DEFAULT_EDITOR_PCT}`)
  fireEvent(window, new MouseEvent('pointermove', { clientX: 900 }))
  expect(screen.getByTestId('values')).toHaveTextContent(`65,${DEFAULT_EDITOR_PCT}`)
  fireEvent(window, new MouseEvent('pointerup'))
  expect(container).toHaveAttribute('data-resizing', 'false')

  fireEvent.pointerDown(horizontal, { button: 0, pointerType: 'mouse', pointerId: 1 })
  fireEvent(window, new MouseEvent('pointermove', { clientY: 600 }))
  fireEvent(window, new MouseEvent('pointerup'))
  expect(screen.getByTestId('values')).toHaveTextContent('65,75')

  view.unmount()
  render(<SplitHarness />)
  expect(screen.getByTestId('values')).toHaveTextContent('65,75')

  fireEvent.doubleClick(screen.getByRole('separator', { name: 'Resize problem and workspace panels' }))
  fireEvent.doubleClick(screen.getByRole('separator', { name: 'Resize editor and output panels' }))
  expect(screen.getByTestId('values')).toHaveTextContent(`${DEFAULT_PROBLEM_PCT},${DEFAULT_EDITOR_PCT}`)
})

it('supports keyboard resizing and ignores corrupt localStorage data', () => {
  window.localStorage.setItem('sudosolver.splitLayout', '{bad json')
  render(<SplitHarness />)

  const vertical = screen.getByRole('separator', { name: 'Resize problem and workspace panels' })
  const horizontal = screen.getByRole('separator', { name: 'Resize editor and output panels' })

  fireEvent.keyDown(vertical, { key: 'ArrowRight' })
  fireEvent.keyDown(horizontal, { key: 'ArrowUp' })
  expect(vertical).toHaveAttribute('aria-valuenow', String(DEFAULT_PROBLEM_PCT + 2))
  expect(horizontal).toHaveAttribute('aria-valuenow', String(DEFAULT_EDITOR_PCT - 2))

  fireEvent.keyDown(vertical, { key: 'Home' })
  fireEvent.keyDown(horizontal, { key: 'End' })
  expect(vertical).toHaveAttribute('aria-valuenow', '20')
  expect(horizontal).toHaveAttribute('aria-valuenow', '80')
})
