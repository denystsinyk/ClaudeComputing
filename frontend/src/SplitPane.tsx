import { useCallback, useEffect, useState, type KeyboardEvent, type PointerEvent as ReactPointerEvent, type RefObject } from 'react'

export const DEFAULT_PROBLEM_PCT = 31
export const DEFAULT_EDITOR_PCT = 60
const PROBLEM_BOUNDS = { min: 20, max: 65 }
const EDITOR_BOUNDS = { min: 30, max: 80 }
const STORAGE_KEY = 'sudosolver.splitLayout'
const KEY_STEP = 2

interface SplitLayout {
  problemPct: number
  editorPct: number
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, Math.round(value * 10) / 10))
}

function loadSplitLayout(): SplitLayout {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY)
    if (!raw) return { problemPct: DEFAULT_PROBLEM_PCT, editorPct: DEFAULT_EDITOR_PCT }
    const parsed = JSON.parse(raw) as Partial<SplitLayout>
    const problemPct = typeof parsed.problemPct === 'number' && Number.isFinite(parsed.problemPct)
      ? clamp(parsed.problemPct, PROBLEM_BOUNDS.min, PROBLEM_BOUNDS.max)
      : DEFAULT_PROBLEM_PCT
    const editorPct = typeof parsed.editorPct === 'number' && Number.isFinite(parsed.editorPct)
      ? clamp(parsed.editorPct, EDITOR_BOUNDS.min, EDITOR_BOUNDS.max)
      : DEFAULT_EDITOR_PCT
    return { problemPct, editorPct }
  } catch {
    return { problemPct: DEFAULT_PROBLEM_PCT, editorPct: DEFAULT_EDITOR_PCT }
  }
}

export function useSplitLayout() {
  const [layout, setLayout] = useState<SplitLayout>(loadSplitLayout)

  useEffect(() => {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(layout))
    } catch {
      // Ignore storage errors in restricted browser contexts.
    }
  }, [layout])

  const setProblemPct = useCallback((next: number) => {
    setLayout((current) => ({ ...current, problemPct: clamp(next, PROBLEM_BOUNDS.min, PROBLEM_BOUNDS.max) }))
  }, [])

  const setEditorPct = useCallback((next: number) => {
    setLayout((current) => ({ ...current, editorPct: clamp(next, EDITOR_BOUNDS.min, EDITOR_BOUNDS.max) }))
  }, [])

  const resetProblemPct = useCallback(() => setProblemPct(DEFAULT_PROBLEM_PCT), [setProblemPct])
  const resetEditorPct = useCallback(() => setEditorPct(DEFAULT_EDITOR_PCT), [setEditorPct])

  return {
    problemPct: layout.problemPct,
    editorPct: layout.editorPct,
    problemBounds: PROBLEM_BOUNDS,
    editorBounds: EDITOR_BOUNDS,
    setProblemPct,
    setEditorPct,
    resetProblemPct,
    resetEditorPct,
  }
}

interface SplitHandleProps {
  orientation: 'vertical' | 'horizontal'
  label: string
  value: number
  min: number
  max: number
  containerRef: RefObject<HTMLElement | null>
  onChange: (next: number) => void
  onReset: () => void
  onDragStateChange: (dragging: boolean) => void
}

export function SplitHandle({
  orientation,
  label,
  value,
  min,
  max,
  containerRef,
  onChange,
  onReset,
  onDragStateChange,
}: SplitHandleProps) {
  const [dragging, setDragging] = useState(false)

  useEffect(() => {
    if (!dragging) return

    function handleMove(event: PointerEvent) {
      const container = containerRef.current
      if (!container) return
      const rect = container.getBoundingClientRect()
      if (orientation === 'vertical' && rect.width > 0) {
        onChange(clamp(((event.clientX - rect.left) / rect.width) * 100, min, max))
      } else if (orientation === 'horizontal' && rect.height > 0) {
        onChange(clamp(((event.clientY - rect.top) / rect.height) * 100, min, max))
      }
    }

    function stopDrag() {
      setDragging(false)
      onDragStateChange(false)
    }

    window.addEventListener('pointermove', handleMove)
    window.addEventListener('pointerup', stopDrag)
    window.addEventListener('pointercancel', stopDrag)
    return () => {
      window.removeEventListener('pointermove', handleMove)
      window.removeEventListener('pointerup', stopDrag)
      window.removeEventListener('pointercancel', stopDrag)
    }
  }, [containerRef, dragging, max, min, onChange, onDragStateChange, orientation])

  function handlePointerDown(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.button !== 0 && event.pointerType === 'mouse') return
    event.preventDefault()
    event.currentTarget.setPointerCapture?.(event.pointerId)
    setDragging(true)
    onDragStateChange(true)
  }

  function handleKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const decrementKey = orientation === 'vertical' ? 'ArrowLeft' : 'ArrowUp'
    const incrementKey = orientation === 'vertical' ? 'ArrowRight' : 'ArrowDown'
    if (event.key === decrementKey) {
      event.preventDefault()
      onChange(clamp(value - KEY_STEP, min, max))
    } else if (event.key === incrementKey) {
      event.preventDefault()
      onChange(clamp(value + KEY_STEP, min, max))
    } else if (event.key === 'Home') {
      event.preventDefault()
      onChange(min)
    } else if (event.key === 'End') {
      event.preventDefault()
      onChange(max)
    }
  }

  return (
    <div
      role="separator"
      tabIndex={0}
      aria-label={label}
      aria-orientation={orientation}
      aria-valuemin={min}
      aria-valuemax={max}
      aria-valuenow={Math.round(value)}
      className={`split-handle split-handle--${orientation}`}
      data-dragging={dragging ? 'true' : undefined}
      onPointerDown={handlePointerDown}
      onKeyDown={handleKeyDown}
      onDoubleClick={onReset}
    />
  )
}
