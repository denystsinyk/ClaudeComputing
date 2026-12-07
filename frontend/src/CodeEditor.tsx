import { useEffect, useRef, useState } from 'react'
import Editor from '@monaco-editor/react'
import type { editor } from 'monaco-editor'
import { initVimMode } from 'monaco-vim'

interface CodeEditorProps {
  path: string
  value: string
  onChange: (value: string) => void
  vimEnabled: boolean
  onVimChange: (enabled: boolean) => void
}

export default function CodeEditor({ path, value, onChange, vimEnabled, onVimChange }: CodeEditorProps) {
  const [instance, setInstance] = useState<editor.IStandaloneCodeEditor | null>(null)
  const statusBar = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!vimEnabled || !instance || !statusBar.current) return
    const node = statusBar.current
    const vim = initVimMode(instance, node)
    return () => {
      vim.dispose()
      node.replaceChildren()
    }
  }, [vimEnabled, instance])

  return (
    <>
      <div className="editor-settings">
        <label className="vim-toggle">
          <input type="checkbox" checked={vimEnabled} onChange={(event) => onVimChange(event.target.checked)} />
          Vim mode
        </label>
      </div>
      <div className="editor-frame" data-testid="code-editor">
        <Editor
          path={path}
          language="python"
          theme="vs-dark"
          value={value}
          onMount={setInstance}
          onChange={(nextValue) => onChange(nextValue ?? '')}
          options={{ minimap: { enabled: false }, fontSize: 14, automaticLayout: true, ariaLabel: `${path} code editor` }}
        />
      </div>
      <div ref={statusBar} className="vim-status" aria-label="Vim status" hidden={!vimEnabled} />
    </>
  )
}
