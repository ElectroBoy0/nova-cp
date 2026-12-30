"use client"

import React, { useState, useEffect, useCallback, useMemo, useRef } from "react"
import { useSearchParams, useRouter } from "next/navigation"
import {
  Play,
  RotateCcw,
  ExternalLink,
  Layers,
  Loader2,
  Keyboard,
  Minimize2,
  Send,
  IndentIncrease,
} from "lucide-react"
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { cn } from "@/lib/utils"
import { ProblemPanel } from "./problem-panel"
import { MonacoCodeEditor, type MonacoCodeEditorHandle } from "./monaco-code-editor"
import { TerminalPanel } from "./terminal-panel"
import { CFSubmitModal } from "./cf-submit-modal"
import { DEFAULT_TEMPLATES, LANGUAGE_OPTIONS } from "@/lib/code-templates"
import {
  getCanonicalProblemKey,
  getProblemUrlParam,
  loadCustomTestCases,
  loadLastWorkspaceSession,
  loadProblemLanguage,
  loadWorkspaceCode,
  mergeSampleAndCustomTestCases,
  saveCustomTestCases,
  saveLastWorkspaceSession,
  saveProblemLanguage,
  saveWorkspaceCode,
} from "@/lib/workspace-session"
import { getProblemStatementDetails } from "@/lib/problem-statement-helper"
import { useRunCode } from "@/lib/code-execution"
import { useProblems, useProblem, useProblemStatement, useProblemSearch } from "@/hooks/use-problems"
import { useSnippets } from "@/hooks/use-snippets"
import { useUserProfile, useUpdateSettings } from "@/lib/users"
import { ProblemSearchCombobox } from "./problem-search-combobox"
import { SolveTimer } from "./solve-timer"
import { recordSolveSession } from "@/lib/solve-history"
import { loadTimerState } from "@/lib/solve-timer"
import { playSuccessSound } from "@/lib/sound"
import type { SupportedLanguage, TestCase, CodeRunResponse } from "@/types/code-execution"
import type { Problem, ProblemSearchResult } from "@/types/problems"

interface WorkspaceClientProps {
  userId?: string
  initialProblemId?: string
}

export function WorkspaceClient({ userId, initialProblemId }: WorkspaceClientProps) {
  const searchParams = useSearchParams()
  const router = useRouter()

  const problemIdParam = searchParams.get("problemId") || initialProblemId || ""
  const searchQueryParam =
    searchParams.get("search") || searchParams.get("name") || searchParams.get("problemName") || ""

  // Fetch initial problem set for default fallback
  const { data: problemsData } = useProblems({ limit: 50 })
  const problems = problemsData?.items || []

  // Direct fast metadata fetch for currently requested problem ID
  const { data: directProblem } = useProblem(problemIdParam || undefined)

  // Dynamic search if query parameter provided
  const { data: searchResults } = useProblemSearch({
    q: searchQueryParam,
    limit: 5,
  })

  const [selectedProblem, setSelectedProblem] = useState<Problem | ProblemSearchResult | null>(null)
  const [sessionChecked, setSessionChecked] = useState<boolean>(
    Boolean(problemIdParam || searchQueryParam)
  )
  const prevProblemIdParamRef = useRef(problemIdParam)

  // Clear stale selectedProblem if URL problemId changes externally (e.g. browser Back/Forward)
  useEffect(() => {
    if (problemIdParam !== prevProblemIdParamRef.current) {
      prevProblemIdParamRef.current = problemIdParam
      if (selectedProblem && problemIdParam) {
        const selectedKey = getCanonicalProblemKey(selectedProblem)
        if (selectedKey !== problemIdParam && selectedProblem.id !== problemIdParam) {
          setSelectedProblem(null)
        }
      }
    }
  }, [problemIdParam, selectedProblem])

  // Restore the latest active problem and language when opening bare /solve
  useEffect(() => {
    if (problemIdParam || searchQueryParam) {
      setSessionChecked(true)
      return
    }
    if (!selectedProblem) {
      const lastSession = loadLastWorkspaceSession()
      if (lastSession) {
        setSelectedProblem(lastSession.problem)
        setLanguage(lastSession.language)
        router.replace(`/solve?problemId=${encodeURIComponent(lastSession.problemParam)}`, {
          scroll: false,
        })
      }
    }
    setSessionChecked(true)
  }, [problemIdParam, searchQueryParam, selectedProblem, router])

  // Auto-select problem matching search query if no specific problemIdParam is given
  useEffect(() => {
    if (
      !problemIdParam &&
      searchQueryParam &&
      searchResults?.results &&
      searchResults.results.length > 0
    ) {
      const exact = searchResults.results.find(
        (p: ProblemSearchResult) =>
          (p.name || p.title || "").toLowerCase() === searchQueryParam.toLowerCase()
      )
      setSelectedProblem(exact || searchResults.results[0] || null)
    }
  }, [searchResults, problemIdParam, searchQueryParam])

  // User profile for saved Codeforces cookie & preferences
  const { data: userProfile } = useUserProfile(userId)
  const cfCookie = userProfile?.custom_preferences?.cf_session_cookie

  // Load problem statement if problemIdParam or selectedProblem is specified
  const effectiveProblemId = problemIdParam || getProblemUrlParam(selectedProblem) || undefined
  const { data: stmtData } = useProblemStatement(effectiveProblemId, cfCookie)

  // Load user custom snippets for editor auto-completion
  const { data: snippetsData } = useSnippets(userId, { limit: 100 })
  const userSnippets = snippetsData?.items || []

  const currentProblem: Problem | null = useMemo(() => {
    if (selectedProblem) {
      return {
        id: selectedProblem.id,
        platform: selectedProblem.platform,
        platform_problem_id: selectedProblem.platform_problem_id,
        contest_id: selectedProblem.contest_id,
        contest_code: selectedProblem.contest_code ?? null,
        index: selectedProblem.index,
        name: selectedProblem.name,
        rating: selectedProblem.rating,
        tags: selectedProblem.tags || [],
        url: selectedProblem.url,
        solved_count: selectedProblem.solved_count,
      }
    }
    if (problemIdParam) {
      const found = problems.find(
        (p) =>
          p.id === problemIdParam ||
          `${p.contest_id}${p.index}` === problemIdParam ||
          getCanonicalProblemKey(p) === problemIdParam
      )
      if (found) return found

      if (directProblem) return directProblem

      if (stmtData) {
        const inferredPlatform =
          stmtData.platform || (stmtData.contest_id ? "codeforces" : "atcoder")
        const isAtCoder = inferredPlatform === "atcoder"
        const acContest = stmtData.contest_code || ""
        const acRawId = acContest
          ? `${acContest}_${stmtData.index.toLowerCase()}`
          : stmtData.problem_id
        return {
          id: stmtData.problem_id || problemIdParam,
          platform: inferredPlatform,
          platform_problem_id: isAtCoder
            ? `AC_${acRawId}`
            : `CF_${stmtData.contest_id}_${stmtData.index}`,
          contest_id: stmtData.contest_id,
          contest_code: stmtData.contest_code ?? null,
          index: stmtData.index,
          name: stmtData.name || stmtData.title,
          rating: stmtData.rating,
          tags: stmtData.tags || [],
          url:
            stmtData.cf_url ||
            (isAtCoder && acContest
              ? `https://atcoder.jp/contests/${acContest}/tasks/${acRawId}`
              : `https://codeforces.com/contest/${stmtData.contest_id}/problem/${stmtData.index}`),
          solved_count: null,
        }
      }

      // If problemIdParam is formatted like '166A', synthesize immediate CF problem representation
      const match = problemIdParam ? problemIdParam.match(/^(\d+)([A-Za-z]\d*)$/) : null
      if (match && match[1] && match[2]) {
        const contestId = parseInt(match[1], 10)
        const idx = match[2].toUpperCase()
        return {
          id: problemIdParam,
          platform: "codeforces",
          platform_problem_id: `CF_${contestId}_${idx}`,
          contest_id: contestId,
          index: idx,
          name: `${contestId}${idx}`,
          rating: null,
          tags: [],
          url: `https://codeforces.com/problemset/problem/${contestId}/${idx}`,
          solved_count: null,
        }
      }

      // If problemIdParam is formatted like 'abc350_d', synthesize immediate AtCoder representation
      const acMatch = problemIdParam
        ? problemIdParam.match(/^(?:ac_)?([a-z][a-z0-9]*)_([a-z0-9]+)$/i)
        : null
      if (acMatch && acMatch[1] && acMatch[2] && !problemIdParam.toLowerCase().startsWith("cf_")) {
        const contestCode = acMatch[1].toLowerCase()
        const idx = acMatch[2].toUpperCase()
        const rawId = `${contestCode}_${idx.toLowerCase()}`
        return {
          id: problemIdParam,
          platform: "atcoder",
          platform_problem_id: `AC_${rawId}`,
          contest_id: null,
          contest_code: contestCode,
          index: idx,
          name: rawId,
          rating: null,
          tags: [],
          url: `https://atcoder.jp/contests/${contestCode}/tasks/${rawId}`,
          solved_count: null,
        }
      }
    }
    if (!sessionChecked) return null
    return problems[0] ?? null
  }, [selectedProblem, problemIdParam, problems, directProblem, stmtData, sessionChecked])

  const canonicalProblemKey = useMemo(
    () => getCanonicalProblemKey(currentProblem),
    [currentProblem]
  )

  // Language & Code State
  const [language, setLanguage] = useState<SupportedLanguage>("cpp")
  const [code, setCode] = useState<string>(DEFAULT_TEMPLATES.cpp)
  const editorRef = useRef<MonacoCodeEditorHandle>(null)
  const [leftPanelVisible, setLeftPanelVisible] = useState<boolean>(true)

  // Custom Testcases initialized from current problem
  const [testCases, setTestCases] = useState<TestCase[]>([])
  const [lastRunResult, setLastRunResult] = useState<CodeRunResponse | null>(null)
  const runCodeMutation = useRunCode()

  // Split Panel Width & Height Resizing
  const [leftPanelWidth, setLeftPanelWidth] = useState<number>(480)
  const [editorHeightPercent, setEditorHeightPercent] = useState<number>(58)
  const [isTerminalCollapsed, setIsTerminalCollapsed] = useState<boolean>(false)
  const [isDraggingHorizontal, setIsDraggingHorizontal] = useState(false)
  const [isDraggingVertical, setIsDraggingVertical] = useState(false)

  // Problem font size & focus maximize state
  const [problemFontSize, setProblemFontSize] = useState<number>(15)
  const [isProblemMaximized, setIsProblemMaximized] = useState<boolean>(false)

  // Codeforces submit modal
  const [showCFSubmitModal, setShowCFSubmitModal] = useState(false)
  const updateSettingsMutation = useUpdateSettings()

  // Load saved dimensions
  useEffect(() => {
    const savedWidth = localStorage.getItem("novacp_workspace_left_width")
    if (savedWidth) {
      const parsed = Number(savedWidth)
      if (parsed >= 280 && parsed <= 1200) setLeftPanelWidth(parsed)
    }
    const savedHeight = localStorage.getItem("novacp_workspace_editor_height")
    if (savedHeight) {
      const parsed = Number(savedHeight)
      if (parsed >= 25 && parsed <= 85) setEditorHeightPercent(parsed)
    }
    const savedProblemFontSize = localStorage.getItem("novacp_workspace_problem_font_size")
    if (savedProblemFontSize) {
      const parsed = Number(savedProblemFontSize)
      if (parsed >= 12 && parsed <= 24) setProblemFontSize(parsed)
    }
    const savedTerminalCollapsed = localStorage.getItem("novacp_workspace_terminal_collapsed")
    if (savedTerminalCollapsed === "true") {
      setIsTerminalCollapsed(true)
    }
  }, [])

  const leftWidthRef = useRef(leftPanelWidth)
  leftWidthRef.current = leftPanelWidth

  const editorHeightRef = useRef(editorHeightPercent)
  editorHeightRef.current = editorHeightPercent

  const toggleTerminalCollapse = useCallback(() => {
    setIsTerminalCollapsed((prev) => {
      const next = !prev
      localStorage.setItem("novacp_workspace_terminal_collapsed", String(next))
      setTimeout(() => window.dispatchEvent(new Event("resize")), 50)
      return next
    })
  }, [])

  // Escape key exits problem maximized focus mode, and trigger Monaco layout update
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && isProblemMaximized) {
        setIsProblemMaximized(false)
      }
    }
    window.addEventListener("keydown", handleKeyDown)
    return () => window.removeEventListener("keydown", handleKeyDown)
  }, [isProblemMaximized])

  useEffect(() => {
    // When focus/maximize toggles, notify Monaco to resize layout immediately
    const timer = setTimeout(() => {
      window.dispatchEvent(new Event("resize"))
    }, 50)
    return () => clearTimeout(timer)
  }, [isProblemMaximized, leftPanelVisible])

  // Drag listeners with rAF and debounced storage for buttery smooth 120fps resizing
  useEffect(() => {
    if (!isDraggingHorizontal && !isDraggingVertical) return

    let rafId: number | null = null

    const handleMouseMove = (e: MouseEvent) => {
      if (rafId !== null) return

      rafId = requestAnimationFrame(() => {
        rafId = null
        if (isDraggingHorizontal) {
          const minWidth = 280
          const maxWidth = Math.max(minWidth, window.innerWidth - 380)
          const newWidth = Math.min(Math.max(e.clientX, minWidth), maxWidth)
          leftWidthRef.current = newWidth
          setLeftPanelWidth(newWidth)
        } else if (isDraggingVertical) {
          const headerHeight = 48
          const availableHeight = window.innerHeight - headerHeight
          const relativeY = e.clientY - headerHeight
          const ratio = relativeY / availableHeight
          if (ratio > 0.88) {
            setIsTerminalCollapsed(true)
            localStorage.setItem("novacp_workspace_terminal_collapsed", "true")
            setTimeout(() => window.dispatchEvent(new Event("resize")), 50)
          } else {
            const newPercent = Math.min(Math.max(ratio * 100, 25), 82)
            editorHeightRef.current = newPercent
            setEditorHeightPercent(newPercent)
            setIsTerminalCollapsed(false)
            localStorage.setItem("novacp_workspace_terminal_collapsed", "false")
          }
        }
      })
    }

    const handleMouseUp = () => {
      if (rafId !== null) {
        cancelAnimationFrame(rafId)
        rafId = null
      }
      setIsDraggingHorizontal(false)
      setIsDraggingVertical(false)
      localStorage.setItem("novacp_workspace_left_width", String(leftWidthRef.current))
      localStorage.setItem("novacp_workspace_editor_height", String(editorHeightRef.current))
      window.dispatchEvent(new Event("resize"))
    }

    window.addEventListener("mousemove", handleMouseMove)
    window.addEventListener("mouseup", handleMouseUp)
    return () => {
      if (rafId !== null) cancelAnimationFrame(rafId)
      window.removeEventListener("mousemove", handleMouseMove)
      window.removeEventListener("mouseup", handleMouseUp)
    }
  }, [isDraggingHorizontal, isDraggingVertical])

  // Update test cases when problem changes or when live sample tests arrive from Codeforces,
  // preserving any custom testcases saved for this problem.
  useEffect(() => {
    if (!currentProblem) return
    const customCases = loadCustomTestCases(currentProblem)

    if (!stmtData?.is_fallback && stmtData?.sample_tests && stmtData.sample_tests.length > 0) {
      setTestCases(mergeSampleAndCustomTestCases(stmtData.sample_tests, customCases))
      setLastRunResult(null)
    } else if (stmtData?.is_fallback) {
      const details = getProblemStatementDetails(currentProblem)
      setTestCases(mergeSampleAndCustomTestCases(details.sampleTests, customCases))
      setLastRunResult(null)
    } else if (!stmtData) {
      // If problem has curated official samples (e.g. 166A, 2064B), load them immediately
      const details = getProblemStatementDetails(currentProblem)
      if (details.sampleTests.length > 0 && !details.description.includes("follow the step-by-step")) {
        setTestCases(mergeSampleAndCustomTestCases(details.sampleTests, customCases))
        setLastRunResult(null)
      } else if (customCases.length > 0) {
        setTestCases(customCases)
        setLastRunResult(null)
      }
    }
  }, [canonicalProblemKey, stmtData?.is_fallback, stmtData?.sample_tests])

  // Restore saved per-problem language on switch and persist the latest active session
  const prevProblemKeyRef = useRef<string | null>(null)
  useEffect(() => {
    if (!sessionChecked || !currentProblem) return
    const isProblemSwitch = prevProblemKeyRef.current !== canonicalProblemKey
    prevProblemKeyRef.current = canonicalProblemKey

    if (isProblemSwitch) {
      const savedLang = loadProblemLanguage(currentProblem)
      if (savedLang && savedLang !== language) {
        setLanguage(savedLang)
        saveLastWorkspaceSession(currentProblem, savedLang)
        return
      }
    }
    saveLastWorkspaceSession(currentProblem, language)
  }, [sessionChecked, canonicalProblemKey, currentProblem, language])

  // Restore saved code for the current problem and language
  useEffect(() => {
    if (!sessionChecked || !currentProblem) return
    const loaded = loadWorkspaceCode(currentProblem, language)
    setCode(loaded)
  }, [sessionChecked, canonicalProblemKey, language])

  const handleCodeChange = (newCode: string) => {
    setCode(newCode)
    saveWorkspaceCode(currentProblem, language, newCode)
  }

  const handleLanguageChange = (nextLang: SupportedLanguage) => {
    setLanguage(nextLang)
    if (currentProblem) {
      saveProblemLanguage(currentProblem, nextLang)
      saveLastWorkspaceSession(currentProblem, nextLang)
    }
  }

  const handleTestCasesChange = useCallback(
    (updated: TestCase[]) => {
      setTestCases(updated)
      if (currentProblem) {
        saveCustomTestCases(currentProblem, updated)
      }
    },
    [currentProblem]
  )

  // Reset starter boilerplate
  const handleResetTemplate = () => {
    const defaultBoilerplate = DEFAULT_TEMPLATES[language]
    setCode(defaultBoilerplate)
    saveWorkspaceCode(currentProblem, language, defaultBoilerplate)
  }

  // Run user code
  const handleRunCode = useCallback(async () => {
    if (runCodeMutation.isPending) return
    if (isTerminalCollapsed) {
      setIsTerminalCollapsed(false)
      localStorage.setItem("novacp_workspace_terminal_collapsed", "false")
      setTimeout(() => window.dispatchEvent(new Event("resize")), 50)
    }
    try {
      const result = await runCodeMutation.mutateAsync({
        language,
        code,
        test_cases: testCases.map((tc) => ({
          id: tc.id,
          input: tc.input,
          expected_output: tc.expected_output?.trim() ? tc.expected_output : undefined,
        })),
        time_limit_ms: 2000,
        memory_limit_mb: 256,
      })
      setLastRunResult(result)

      if (result.status === "ACCEPTED") {
        playSuccessSound()
      }

      if (result.test_cases && result.test_cases.length > 0) {
        const updated: TestCase[] = testCases.map((tc) => {
          const res = result.test_cases.find((r) => r.id === tc.id)
          if (!res) return tc
          return {
            ...tc,
            actual_output: res.actual_output,
            status: res.status,
            time_ms: res.time_ms,
            memory_kb: res.memory_kb,
            stderr: res.stderr ?? undefined,
          }
        })
        setTestCases(updated)
      }
    } catch (err: unknown) {
      console.error("Run code error:", err)
      const message = err instanceof Error ? err.message : "Code execution request failed."
      setLastRunResult({
        status: "INTERNAL_ERROR",
        compile_output: message,
        total_time_ms: 0,
        peak_memory_kb: 0,
        test_cases: [],
      })
    }
  }, [runCodeMutation, language, code, testCases, isTerminalCollapsed])

  // Keyboard Shortcuts Registration
  const [showShortcutsModal, setShowShortcutsModal] = useState(false)

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      // ⌘↵ or Ctrl+Enter -> Run Code
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault()
        handleRunCode()
        return
      }

      // ⌘B -> Toggle Left Problem Statement Panel
      if (e.key === "b" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault()
        setLeftPanelVisible((prev) => !prev)
        return
      }

      // ⌘/ or Shift+? (outside editable inputs / Monaco editor) -> Toggle Shortcuts Guide
      const target = e.target
      const activeEl = document.activeElement
      const editableSelector =
        "input, textarea, select, [contenteditable='true'], [role='textbox'], .monaco-editor"
      const isEditable = Boolean(
        (target instanceof Element && target.closest(editableSelector)) ||
          (target instanceof HTMLElement && target.isContentEditable) ||
          (activeEl instanceof Element && activeEl.closest(editableSelector)) ||
          (activeEl instanceof HTMLElement && activeEl.isContentEditable)
      )

      if (
        (e.key === "/" && (e.metaKey || e.ctrlKey)) ||
        (e.key === "?" && !e.metaKey && !e.ctrlKey && !e.altKey && !isEditable)
      ) {
        e.preventDefault()
        setShowShortcutsModal((prev) => !prev)
        return
      }

      // ESC -> Close shortcuts modal if open
      if (e.key === "Escape" && showShortcutsModal) {
        setShowShortcutsModal(false)
        return
      }
    }

    window.addEventListener("keydown", handleKeyDown)
    return () => window.removeEventListener("keydown", handleKeyDown)
  }, [handleRunCode, showShortcutsModal])

  const handleSelectProblem = (problem: Problem | ProblemSearchResult) => {
    setSelectedProblem(problem)
    const probParam = problem.contest_id ? `${problem.contest_id}${problem.index}` : problem.id
    router.replace(`/solve?problemId=${probParam}`, { scroll: false })
  }

  return (
    <div
      className={cn(
        "flex h-screen w-full flex-col overflow-hidden bg-background text-foreground",
        (isDraggingHorizontal || isDraggingVertical) && "cursor-col-resize select-none"
      )}
    >
      <header className="z-10 flex h-12 shrink-0 items-center justify-between border-b border-border bg-surface-1 px-4">
        <div className="flex items-center gap-2.5">
          <Button
            variant="ghost"
            size="icon-sm"
            onClick={() => {
              if (isProblemMaximized) {
                setIsProblemMaximized(false)
              } else {
                setLeftPanelVisible(!leftPanelVisible)
              }
            }}
            title={leftPanelVisible ? "Hide Problem Statement" : "Show Problem Statement"}
            className="text-muted-foreground hover:text-foreground"
          >
            <Layers className="h-4 w-4" />
          </Button>

          {isProblemMaximized && (
            <Button
              variant="outline"
              size="sm"
              onClick={() => setIsProblemMaximized(false)}
              className="h-7 gap-1 border-primary/40 bg-primary/10 text-xs font-medium text-primary hover:bg-primary/20"
              title="Restore side-by-side editor (Esc)"
            >
              <Minimize2 className="h-3.5 w-3.5" />
              <span>Exit Focus Mode</span>
            </Button>
          )}

          <ProblemSearchCombobox
            currentProblem={currentProblem}
            onSelectProblem={handleSelectProblem}
            userId={userId}
          />
        </div>

        <div className="flex items-center gap-2">
          <SolveTimer
            problemId={currentProblem?.id || problemIdParam || "default"}
            problemName={currentProblem?.name || "Problem"}
            virtualContestEndTime={
              searchParams.get("virtualContestEndTime")
                ? Number(searchParams.get("virtualContestEndTime"))
                : null
            }
          />

          <select
            value={language}
            onChange={(e) => handleLanguageChange(e.target.value as SupportedLanguage)}
            className="rounded-md border border-border bg-surface-2 px-2.5 py-1 font-mono text-xs font-medium text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
          >
            {LANGUAGE_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>

          <Button
            variant="ghost"
            size="sm"
            onClick={handleResetTemplate}
            title="Reset boilerplate"
            className="h-7 gap-1 text-xs text-muted-foreground hover:text-foreground"
          >
            <RotateCcw className="h-3 w-3" />
            <span className="hidden sm:inline">Reset</span>
          </Button>

          <Button
            variant="ghost"
            size="sm"
            onClick={() => editorRef.current?.formatCode()}
            title="Auto-indent code (⇧⌥F) · Zoom font with ⌘/Ctrl + Scroll"
            className="h-7 gap-1 text-xs text-muted-foreground hover:text-foreground"
          >
            <IndentIncrease className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Indent</span>
          </Button>
        </div>

        <div className="flex items-center gap-2">
          <Button
            size="sm"
            onClick={handleRunCode}
            disabled={runCodeMutation.isPending}
            className="h-8 gap-1.5 bg-primary px-3 text-xs font-semibold text-primary-foreground shadow-sm transition-transform hover:bg-primary/90 active:scale-[0.98]"
          >
            {runCodeMutation.isPending ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Play className="h-3.5 w-3.5 fill-current" />
            )}
            <span>Run Code</span>
            <kbd className="py-0.2 ml-1 hidden rounded bg-primary-foreground/20 px-1 font-mono text-[10px] lg:inline">
              ⌘↵
            </kbd>
          </Button>

          {currentProblem &&
            (currentProblem.platform === "atcoder" ? (
              <Button
                variant="outline"
                size="sm"
                asChild
                className="hidden items-center gap-1.5 border-border/80 bg-surface-1 px-3 py-1 text-xs text-foreground transition-all hover:border-sky-500/60 hover:bg-surface-2 hover:text-sky-400 sm:flex"
              >
                <a
                  href={
                    currentProblem.contest_code
                      ? `https://atcoder.jp/contests/${currentProblem.contest_code}/submit?taskScreenName=${
                          currentProblem.platform_problem_id?.startsWith("AC_")
                            ? currentProblem.platform_problem_id.slice(3)
                            : `${currentProblem.contest_code}_${currentProblem.index.toLowerCase()}`
                        }`
                      : currentProblem.url
                  }
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  <Send className="h-3 w-3 text-sky-400" />
                  <span>Submit on AC</span>
                </a>
              </Button>
            ) : (
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  const saved = loadTimerState(currentProblem.id)
                  const duration = saved?.elapsedSolvingSeconds || saved?.seconds || 0
                  recordSolveSession({
                    problemId: currentProblem.id,
                    problemName: currentProblem.name,
                    durationSeconds: duration,
                    startedAt: saved?.sessionStartedAt || new Date().toISOString(),
                    mode: saved?.mode || "count_up",
                    status: "submitted",
                    language,
                  })
                  setShowCFSubmitModal(true)
                }}
                className="hidden items-center gap-1.5 border-border/80 bg-surface-1 px-3 py-1 text-xs text-foreground transition-all hover:border-primary/60 hover:bg-surface-2 hover:text-primary sm:flex"
              >
                <Send className="h-3 w-3 text-primary" />
                <span>Submit on CF</span>
              </Button>
            ))}

          <Button
            variant="ghost"
            size="icon-sm"
            onClick={() => setShowShortcutsModal(true)}
            title="Keyboard Shortcuts (⌘/ or ?)"
            className="h-8 w-8 text-muted-foreground hover:text-foreground"
          >
            <Keyboard className="h-4 w-4" />
          </Button>
        </div>
      </header>

      <div className="relative flex flex-1 overflow-hidden">
        {leftPanelVisible && (
          <div
            style={isProblemMaximized ? undefined : { width: `${leftPanelWidth}px` }}
            className={cn(
              "h-full overflow-hidden bg-surface-1/30",
              !isDraggingHorizontal && "transition-[width] duration-150 ease-out",
              isProblemMaximized ? "w-full flex-1" : "hidden shrink-0 md:block"
            )}
          >
            <ProblemPanel
              problem={currentProblem}
              sessionCookie={cfCookie}
              onLoadSampleTests={(samples) => {
                const customCases = loadCustomTestCases(currentProblem)
                setTestCases(mergeSampleAndCustomTestCases(samples, customCases))
              }}
              fontSize={problemFontSize}
              onFontSizeChange={(newSize) => {
                setProblemFontSize(newSize)
                localStorage.setItem("novacp_workspace_problem_font_size", String(newSize))
              }}
              isMaximized={isProblemMaximized}
              onToggleMaximize={() => setIsProblemMaximized((prev) => !prev)}
              onSetWidthPreset={(ratio) => {
                setIsProblemMaximized(false)
                const newWidth = Math.min(
                  Math.max(Math.round(window.innerWidth * ratio), 280),
                  window.innerWidth - 380
                )
                setLeftPanelWidth(newWidth)
                localStorage.setItem("novacp_workspace_left_width", String(newWidth))
              }}
            />
          </div>
        )}

        {leftPanelVisible && !isProblemMaximized && (
          <div
            onMouseDown={(e) => {
              e.preventDefault()
              setIsDraggingHorizontal(true)
            }}
            onDoubleClick={() => setLeftPanelWidth(Math.round(window.innerWidth * 0.5))}
            className={cn(
              "group z-30 -mr-1 hidden w-1.5 shrink-0 cursor-col-resize items-center justify-center transition-all hover:w-2 md:flex",
              isDraggingHorizontal ? "w-2 bg-primary" : "bg-border/60 hover:bg-primary/50"
            )}
          >
            <div className="h-8 w-1 rounded-full bg-muted-foreground/30 transition-colors group-hover:bg-primary-foreground/80" />
          </div>
        )}

        {/* Right Panel: Code Editor + Sandboxed Test Cases Terminal */}
        <div
          className={cn(
            "flex h-full min-w-0 flex-1 flex-col overflow-hidden",
            isProblemMaximized && "hidden"
          )}
        >
          <div
            style={
              isTerminalCollapsed
                ? { height: "calc(100% - 38px)" }
                : { height: `${editorHeightPercent}%` }
            }
            className={cn(
              "shrink-0 overflow-hidden",
              isTerminalCollapsed ? "min-h-0 flex-1" : "min-h-[160px]"
            )}
          >
            <MonacoCodeEditor
              ref={editorRef}
              language={language}
              value={code}
              onChange={handleCodeChange}
              onRun={handleRunCode}
              userSnippets={userSnippets}
            />
          </div>

          {!isTerminalCollapsed && (
            <div
              onMouseDown={(e) => {
                e.preventDefault()
                setIsDraggingVertical(true)
              }}
              onDoubleClick={() => {
                setEditorHeightPercent(58)
                localStorage.setItem("novacp_workspace_editor_height", "58")
                setTimeout(() => window.dispatchEvent(new Event("resize")), 50)
              }}
              className={cn(
                "group z-20 flex h-1.5 shrink-0 cursor-row-resize items-center justify-center border-t border-border/50 transition-all hover:h-2",
                isDraggingVertical ? "h-2 bg-primary" : "bg-surface-2/60 hover:bg-primary/50"
              )}
            >
              <div className="h-1 w-8 rounded-full bg-muted-foreground/30 transition-colors group-hover:bg-primary-foreground/80" />
            </div>
          )}

          <div
            className={cn(
              "overflow-hidden",
              isTerminalCollapsed ? "h-[38px] shrink-0" : "min-h-[140px] flex-1"
            )}
          >
            <TerminalPanel
              testCases={testCases}
              onChangeTestCases={handleTestCasesChange}
              lastRunResult={lastRunResult}
              isRunning={runCodeMutation.isPending}
              isCollapsed={isTerminalCollapsed}
              onToggleCollapse={toggleTerminalCollapse}
            />
          </div>
        </div>

        {/* High-speed capture overlay during drag to prevent Monaco/text event hijacking */}
        {(isDraggingHorizontal || isDraggingVertical) && (
          <div
            className={cn(
              "fixed inset-0 z-50 select-none bg-transparent",
              isDraggingHorizontal ? "cursor-col-resize" : "cursor-row-resize"
            )}
          />
        )}
      </div>

      {/* Keyboard Shortcuts Dialog */}
      <Dialog open={showShortcutsModal} onOpenChange={setShowShortcutsModal}>
        <DialogContent className="gap-0 overflow-hidden border-border/80 bg-card/95 p-0 shadow-2xl backdrop-blur-xl sm:max-w-md">
          <DialogHeader className="border-b border-border/60 bg-surface-1/40 p-5 pb-3">
            <div className="mb-1 flex items-center gap-2">
              <div className="rounded-md border border-primary/20 bg-primary/10 p-1 text-primary">
                <Keyboard className="h-4 w-4" />
              </div>
              <DialogTitle className="text-base font-bold text-foreground">
                Workspace Hotkeys
              </DialogTitle>
            </div>
            <DialogDescription className="text-xs text-muted-foreground">
              Essential keyboard shortcuts for rapid competitive programming workflows.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-2.5 p-5 font-mono text-xs">
            <div className="flex items-center justify-between rounded-lg border border-border/40 bg-surface-1/50 p-2">
              <span className="font-sans text-muted-foreground">Execute Code (Sandbox)</span>
              <div className="flex items-center gap-1">
                <kbd className="rounded border border-border bg-muted px-2 py-0.5 text-[11px] font-bold text-foreground">
                  ⌘
                </kbd>
                <kbd className="rounded border border-border bg-muted px-2 py-0.5 text-[11px] font-bold text-foreground">
                  ↵ Enter
                </kbd>
              </div>
            </div>

            <div className="flex items-center justify-between rounded-lg border border-border/40 bg-surface-1/50 p-2">
              <span className="font-sans text-muted-foreground">Command Palette / Search</span>
              <div className="flex items-center gap-1">
                <kbd className="rounded border border-border bg-muted px-2 py-0.5 text-[11px] font-bold text-foreground">
                  ⌘
                </kbd>
                <kbd className="rounded border border-border bg-muted px-2 py-0.5 text-[11px] font-bold text-foreground">
                  K
                </kbd>
              </div>
            </div>

            <div className="flex items-center justify-between rounded-lg border border-border/40 bg-surface-1/50 p-2">
              <span className="font-sans text-muted-foreground">Toggle Problem Statement</span>
              <div className="flex items-center gap-1">
                <kbd className="rounded border border-border bg-muted px-2 py-0.5 text-[11px] font-bold text-foreground">
                  ⌘
                </kbd>
                <kbd className="rounded border border-border bg-muted px-2 py-0.5 text-[11px] font-bold text-foreground">
                  B
                </kbd>
              </div>
            </div>

            <div className="flex items-center justify-between rounded-lg border border-border/40 bg-surface-1/50 p-2">
              <span className="font-sans text-muted-foreground">Open Control Center</span>
              <div className="flex items-center gap-1">
                <kbd className="rounded border border-border bg-muted px-2 py-0.5 text-[11px] font-bold text-foreground">
                  ⌘
                </kbd>
                <kbd className="rounded border border-border bg-muted px-2 py-0.5 text-[11px] font-bold text-foreground">
                  S
                </kbd>
              </div>
            </div>

            <div className="flex items-center justify-between rounded-lg border border-border/40 bg-surface-1/50 p-2">
              <span className="font-sans text-muted-foreground">Close Modals / Overlays</span>
              <kbd className="rounded border border-border bg-muted px-2 py-0.5 text-[11px] font-bold text-foreground">
                ESC
              </kbd>
            </div>

            <div className="flex items-center justify-between rounded-lg border border-border/40 bg-surface-1/50 p-2">
              <span className="font-sans text-muted-foreground">Auto-Indent Code</span>
              <div className="flex items-center gap-1">
                <kbd className="rounded border border-border bg-muted px-2 py-0.5 text-[11px] font-bold text-foreground">
                  ⇧
                </kbd>
                <kbd className="rounded border border-border bg-muted px-2 py-0.5 text-[11px] font-bold text-foreground">
                  ⌥
                </kbd>
                <kbd className="rounded border border-border bg-muted px-2 py-0.5 text-[11px] font-bold text-foreground">
                  F
                </kbd>
              </div>
            </div>

            <div className="flex items-center justify-between rounded-lg border border-border/40 bg-surface-1/50 p-2">
              <span className="font-sans text-muted-foreground">Zoom Editor Font</span>
              <div className="flex items-center gap-1">
                <kbd className="rounded border border-border bg-muted px-2 py-0.5 text-[11px] font-bold text-foreground">
                  ⌘ / Ctrl
                </kbd>
                <kbd className="rounded border border-border bg-muted px-2 py-0.5 text-[11px] font-bold text-foreground">
                  Scroll
                </kbd>
              </div>
            </div>

            <div className="flex items-center justify-between rounded-lg border border-border/40 bg-surface-1/50 p-2">
              <span className="font-sans text-muted-foreground">Toggle Shortcuts Guide</span>
              <div className="flex items-center gap-1">
                <kbd className="rounded border border-border bg-muted px-2 py-0.5 text-[11px] font-bold text-foreground">
                  ⌘
                </kbd>
                <kbd className="rounded border border-border bg-muted px-2 py-0.5 text-[11px] font-bold text-foreground">
                  /
                </kbd>
              </div>
            </div>
          </div>
        </DialogContent>
      </Dialog>

      {/* Codeforces Submit Modal */}
      {currentProblem && (
        <CFSubmitModal
          isOpen={showCFSubmitModal}
          onClose={() => setShowCFSubmitModal(false)}
          problem={currentProblem}
          code={code}
          language={language}
          userId={userId}
          cfHandle={userProfile?.cf_handle?.handle}
          savedCookie={userProfile?.custom_preferences?.cf_session_cookie}
          onSaveCookie={(cookie) => {
            if (userId) {
              updateSettingsMutation.mutate({
                userId,
                settings: {
                  custom_preferences: {
                    ...(userProfile?.custom_preferences || {}),
                    cf_session_cookie: cookie,
                  },
                },
              })
            }
          }}
          onAccepted={() => {
            playSuccessSound()
            const saved = loadTimerState(currentProblem.id)
            const duration = saved?.elapsedSolvingSeconds || saved?.seconds || 0
            recordSolveSession({
              problemId: currentProblem.id,
              problemName: currentProblem.name,
              durationSeconds: duration,
              startedAt: saved?.sessionStartedAt || new Date().toISOString(),
              mode: saved?.mode || "count_up",
              status: "solved",
              language,
            })
          }}
        />
      )}
    </div>
  )
}
