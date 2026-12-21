import React, { forwardRef, useEffect, useImperativeHandle, useRef } from "react"
import Editor, { type OnMount } from "@monaco-editor/react"
import { Loader2 } from "lucide-react"
import type { SupportedLanguage } from "@/types/code-execution"
import type { Snippet } from "@/types/snippets"
import { getAvailableSnippets } from "@/lib/default-snippets"
import { formatCodeIndentation } from "@/lib/code-formatter"

export interface MonacoCodeEditorHandle {
  formatCode: () => void
}

interface MonacoCodeEditorProps {
  language: SupportedLanguage
  value: string
  onChange: (value: string) => void
  fontSize?: number
  onRun?: () => void
  readOnly?: boolean
  userSnippets?: Snippet[]
}

export const MonacoCodeEditor = forwardRef<MonacoCodeEditorHandle, MonacoCodeEditorProps>(
  function MonacoCodeEditor(
    {
      language,
      value,
      onChange,
      fontSize = 14,
      onRun,
      readOnly = false,
      userSnippets = [],
    },
    ref
  ) {
    const editorRef = useRef<any>(null)
    const monacoRef = useRef<any>(null)
    const providerRef = useRef<any>(null)
    const zoomDisposableRef = useRef<{ dispose: () => void } | null>(null)
    const languageRef = useRef<SupportedLanguage>(language)
    languageRef.current = language
    const onRunRef = useRef(onRun)
    onRunRef.current = onRun

    const formatCurrentCode = () => {
      const editor = editorRef.current
      const model = editor?.getModel?.()
      if (!editor || !model) return

      const currentValue = model.getValue()
      const formatted = formatCodeIndentation(currentValue, languageRef.current, 4)
      if (formatted !== currentValue) {
        const prevPosition = editor.getPosition()
        editor.pushUndoStop()
        editor.executeEdits("novacp-indent", [
          {
            range: model.getFullModelRange(),
            text: formatted,
            forceMoveMarkers: true,
          },
        ])
        editor.pushUndoStop()
        if (prevPosition) {
          const lineCount = model.getLineCount()
          const lineNumber = Math.min(prevPosition.lineNumber, lineCount)
          const column = Math.min(prevPosition.column, model.getLineMaxColumn(lineNumber))
          editor.setPosition({ lineNumber, column })
        }
      }
      editor.focus()
    }

    useImperativeHandle(ref, () => ({
      formatCode: formatCurrentCode,
    }))

    useEffect(() => {
      return () => {
        if (zoomDisposableRef.current) {
          zoomDisposableRef.current.dispose()
          zoomDisposableRef.current = null
        }
      }
    }, [])

  const monacoLanguage = language === "cpp" ? "cpp" : language === "python" ? "python" : "java"

  // Register or update snippet completion provider for active language
  useEffect(() => {
    if (!monacoRef.current) return

    const monaco = monacoRef.current

    // Dispose previous completion item provider if existing
    if (providerRef.current) {
      providerRef.current.dispose()
      providerRef.current = null
    }

    const availableSnippets = getAvailableSnippets(language, userSnippets)

    providerRef.current = monaco.languages.registerCompletionItemProvider(monacoLanguage, {
      provideCompletionItems: (model: any, position: any) => {
        const word = model.getWordUntilPosition(position)
        const range = {
          startLineNumber: position.lineNumber,
          endLineNumber: position.lineNumber,
          startColumn: word.startColumn,
          endColumn: word.endColumn,
        }

        const suggestions = availableSnippets.flatMap((snippet) => {
          // Primary trigger item (e.g. "dsu", "segtree", "fastio")
          const mainItem = {
            label: {
              label: snippet.trigger,
              description: snippet.title,
            },
            kind: monaco.languages.CompletionItemKind.Snippet,
            documentation: {
              value: `### ${snippet.title} (${snippet.category})\n\n${snippet.description}\n\n\`\`\`${monacoLanguage}\n${snippet.code}\n\`\`\``,
            },
            detail: `⚡ Snippet: ${snippet.title}`,
            insertText: snippet.code,
            insertTextRules: monaco.languages.CompletionItemInsertTextRule.InsertAsSnippet,
            range,
            sortText: `0_${snippet.trigger}`,
            filterText: `${snippet.trigger} ${snippet.title} ${snippet.aliases.join(" ")}`,
          }

          // Alias items (e.g. typing full title or acronyms)
          const aliasItems = (snippet.aliases || []).map((alias) => ({
            label: {
              label: alias,
              description: `Snippet: ${snippet.title}`,
            },
            kind: monaco.languages.CompletionItemKind.Snippet,
            documentation: {
              value: `### ${snippet.title} (${snippet.category})\n\n${snippet.description}\n\n\`\`\`${monacoLanguage}\n${snippet.code}\n\`\`\``,
            },
            detail: `⚡ Snippet: ${snippet.title}`,
            insertText: snippet.code,
            insertTextRules: monaco.languages.CompletionItemInsertTextRule.InsertAsSnippet,
            range,
            sortText: `1_${alias}`,
            filterText: `${alias} ${snippet.title} ${snippet.trigger}`,
          }))

          return [mainItem, ...aliasItems]
        })

        return { suggestions }
      },
    })

    return () => {
      if (providerRef.current) {
        providerRef.current.dispose()
        providerRef.current = null
      }
    }
  }, [language, monacoLanguage, userSnippets])

  const handleEditorDidMount: OnMount = (editor, monaco) => {
    editorRef.current = editor
    monacoRef.current = monaco

    // Define custom NovaCP dark theme matching Linear/Raycast aesthetic
    monaco.editor.defineTheme("novacp-dark", {
      base: "vs-dark",
      inherit: true,
      rules: [
        { token: "comment", foreground: "6272a4", fontStyle: "italic" },
        { token: "keyword", foreground: "ff79c6" },
        { token: "string", foreground: "f1fa8c" },
        { token: "number", foreground: "bd93f9" },
        { token: "type", foreground: "8be9fd" },
        { token: "identifier", foreground: "f8f8f2" },
      ],
      colors: {
        "editor.background": "#0d1117",
        "editor.foreground": "#e6edf3",
        "editorCursor.foreground": "#a855f7",
        "editor.lineHighlightBackground": "#161b22",
        "editorLineNumber.foreground": "#484f58",
        "editorLineNumber.activeForeground": "#c9d1d9",
        "editor.selectionBackground": "#3b82f640",
      },
    })

    monaco.editor.setTheme("novacp-dark")

    // Add keyboard shortcut for running code (Cmd+Enter on Mac, Ctrl+Enter on Win/Linux)
    editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.Enter, () => {
      if (onRunRef.current) {
        onRunRef.current()
      }
    })

    // Add keyboard shortcut for auto-indenting code (Shift+Alt+F)
    editor.addCommand(monaco.KeyMod.Shift | monaco.KeyMod.Alt | monaco.KeyCode.KeyF, () => {
      formatCurrentCode()
    })

    // Restore and persist mouse-wheel font zoom level
    try {
      const savedZoom = localStorage.getItem("novacp_workspace_editor_zoom")
      if (savedZoom !== null) {
        const parsedZoom = Number(savedZoom)
        if (!Number.isNaN(parsedZoom) && parsedZoom >= -5 && parsedZoom <= 10) {
          monaco.editor.EditorZoom.setZoomLevel(parsedZoom)
        }
      }
    } catch {
      // Ignore storage errors
    }

    if (zoomDisposableRef.current) {
      zoomDisposableRef.current.dispose()
    }
    zoomDisposableRef.current = monaco.editor.EditorZoom.onDidChangeZoomLevel(
      (zoomLevel: number) => {
        const clamped = Math.min(10, Math.max(-5, zoomLevel))
        if (clamped !== zoomLevel) {
          monaco.editor.EditorZoom.setZoomLevel(clamped)
          return
        }
        try {
          localStorage.setItem("novacp_workspace_editor_zoom", String(zoomLevel))
        } catch {
          // Ignore storage errors
        }
      }
    )
  }

  return (
    <div className="relative h-full w-full overflow-hidden bg-[#0d1117]">
      <Editor
        height="100%"
        language={monacoLanguage}
        value={value}
        onChange={(val) => onChange(val || "")}
        onMount={handleEditorDidMount}
        theme="vs-dark"
        options={{
          fontSize,
          mouseWheelZoom: true,
          fontFamily: "var(--font-jetbrains-mono), 'JetBrains Mono', 'Fira Code', monospace",
          fontLigatures: true,
          lineNumbers: "on",
          roundedSelection: false,
          scrollBeyondLastLine: false,
          readOnly,
          minimap: { enabled: false },
          automaticLayout: true,
          tabSize: 4,
          insertSpaces: true,
          padding: { top: 12, bottom: 12 },
          bracketPairColorization: { enabled: true },
          // Sublime Text & VS Code style snippet expansion
          suggestOnTriggerCharacters: true,
          quickSuggestions: { other: true, comments: false, strings: false },
          tabCompletion: "on",
          acceptSuggestionOnEnter: "on",
          snippetSuggestions: "top",
          suggest: {
            showSnippets: true,
            snippetsPreventQuickSuggestions: false,
            insertMode: "insert",
          },
          wordBasedSuggestions: "currentDocument",
        }}
        loading={
          <div className="flex h-full w-full items-center justify-center gap-2 bg-card text-xs text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin text-primary" />
            <span>Loading Monaco Editor...</span>
          </div>
        }
      />
    </div>
  )
})
