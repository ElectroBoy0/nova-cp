import { DEFAULT_TEMPLATES, isLegacyDefaultTemplate } from "@/lib/code-templates"
import type { SupportedLanguage, TestCase } from "@/types/code-execution"
import type { Problem } from "@/types/problems"

const LAST_SESSION_KEY = "novacp_workspace_last_session"
const LANGUAGE_KEY_PREFIX = "novacp_workspace_lang_"
const CODE_KEY_PREFIX = "novacp_workspace_"
const CUSTOM_TESTCASES_KEY_PREFIX = "novacp_workspace_custom_tests_"

const VALID_LANGUAGES = new Set<SupportedLanguage>(["cpp", "python", "java"])

export interface WorkspaceSessionSnapshot {
  problemParam: string
  canonicalKey: string
  problem: Problem
  language: SupportedLanguage
  updatedAt: string
}

function isValidLanguage(value: unknown): value is SupportedLanguage {
  return typeof value === "string" && VALID_LANGUAGES.has(value as SupportedLanguage)
}

/**
 * Computes a stable canonical problem key (e.g. "1696B") so code, language, and custom
 * testcases remain consistent before and after backend UUID metadata resolves.
 */
export function getCanonicalProblemKey(
  problem?: {
    id?: string | null
    platform?: string | null
    platform_problem_id?: string | null
    contest_id?: number | null
    contest_code?: string | null
    index?: string | null
  } | null
): string {
  if (!problem) return "scratch"
  if (problem.contest_id && problem.index) {
    return `${problem.contest_id}${problem.index.toUpperCase()}`
  }
  if (problem.platform === "atcoder" || problem.contest_code) {
    if (problem.platform_problem_id?.startsWith("AC_")) {
      return problem.platform_problem_id.slice(3)
    }
    if (problem.contest_code && problem.index) {
      return `${problem.contest_code.toLowerCase()}_${problem.index.toLowerCase()}`
    }
  }
  return problem.id || "scratch"
}

export function getProblemUrlParam(
  problem?: {
    id?: string | null
    platform?: string | null
    platform_problem_id?: string | null
    contest_id?: number | null
    contest_code?: string | null
    index?: string | null
  } | null
): string {
  if (!problem) return ""
  if (problem.contest_id && problem.index) {
    return `${problem.contest_id}${problem.index.toUpperCase()}`
  }
  if (problem.platform === "atcoder" || problem.contest_code) {
    if (problem.platform_problem_id?.startsWith("AC_")) {
      return problem.platform_problem_id.slice(3)
    }
    if (problem.contest_code && problem.index) {
      return `${problem.contest_code.toLowerCase()}_${problem.index.toLowerCase()}`
    }
  }
  return problem.id || ""
}

type WorkspaceProblemLike = {
  id?: string | null
  platform?: string | null
  platform_problem_id?: string | null
  contest_id?: number | null
  contest_code?: string | null
  index?: string | null
}

export function loadWorkspaceCode(
  problem: WorkspaceProblemLike | null,
  language: SupportedLanguage
): string {
  const canonicalKey = getCanonicalProblemKey(problem)
  const canonicalStorageKey = `${CODE_KEY_PREFIX}${canonicalKey}_${language}`
  const legacyStorageKey =
    problem?.id && problem.id !== canonicalKey
      ? `${CODE_KEY_PREFIX}${problem.id}_${language}`
      : null

  try {
    const saved = localStorage.getItem(canonicalStorageKey)
    if (saved && !isLegacyDefaultTemplate(saved, language)) {
      return saved
    }

    if (legacyStorageKey) {
      const legacySaved = localStorage.getItem(legacyStorageKey)
      if (legacySaved && !isLegacyDefaultTemplate(legacySaved, language)) {
        // Migrate legacy UUID-keyed code to the canonical key transparently
        localStorage.setItem(canonicalStorageKey, legacySaved)
        return legacySaved
      }
    }
  } catch {
    // Ignore storage errors (e.g. private browsing restrictions)
  }

  return DEFAULT_TEMPLATES[language]
}

export function saveWorkspaceCode(
  problem: WorkspaceProblemLike | null,
  language: SupportedLanguage,
  code: string
): void {
  const canonicalKey = getCanonicalProblemKey(problem)
  const canonicalStorageKey = `${CODE_KEY_PREFIX}${canonicalKey}_${language}`
  try {
    localStorage.setItem(canonicalStorageKey, code)
  } catch {
    // Ignore storage quota / access errors
  }
}

export function loadProblemLanguage(problem: WorkspaceProblemLike | null): SupportedLanguage | null {
  const canonicalKey = getCanonicalProblemKey(problem)
  try {
    const saved = localStorage.getItem(`${LANGUAGE_KEY_PREFIX}${canonicalKey}`)
    if (isValidLanguage(saved)) {
      return saved
    }
    if (problem?.id && problem.id !== canonicalKey) {
      const legacySaved = localStorage.getItem(`${LANGUAGE_KEY_PREFIX}${problem.id}`)
      if (isValidLanguage(legacySaved)) {
        return legacySaved
      }
    }
  } catch {
    // Ignore storage errors
  }
  return null
}

export function saveProblemLanguage(
  problem: WorkspaceProblemLike | null,
  language: SupportedLanguage
): void {
  const canonicalKey = getCanonicalProblemKey(problem)
  try {
    localStorage.setItem(`${LANGUAGE_KEY_PREFIX}${canonicalKey}`, language)
  } catch {
    // Ignore storage errors
  }
}

export function loadCustomTestCases(problem: WorkspaceProblemLike | null): TestCase[] {
  const canonicalKey = getCanonicalProblemKey(problem)
  try {
    const raw = localStorage.getItem(`${CUSTOM_TESTCASES_KEY_PREFIX}${canonicalKey}`)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    return parsed
      .filter(
        (tc): tc is TestCase =>
          Boolean(tc) &&
          typeof tc.id === "string" &&
          typeof tc.input === "string" &&
          tc.id.startsWith("custom-")
      )
      .map((tc) => ({
        id: tc.id,
        name: typeof tc.name === "string" ? tc.name : undefined,
        input: tc.input,
        expected_output:
          typeof tc.expected_output === "string" && tc.expected_output.trim().length > 0
            ? tc.expected_output
            : undefined,
      }))
  } catch {
    return []
  }
}

export function saveCustomTestCases(
  problem: WorkspaceProblemLike | null,
  testCases: TestCase[]
): void {
  const canonicalKey = getCanonicalProblemKey(problem)
  const customOnly = testCases
    .filter((tc) => tc.id.startsWith("custom-"))
    .map((tc) => ({
      id: tc.id,
      name: tc.name,
      input: tc.input,
      expected_output: tc.expected_output,
    }))
  const storageKey = `${CUSTOM_TESTCASES_KEY_PREFIX}${canonicalKey}`

  try {
    if (customOnly.length === 0) {
      localStorage.removeItem(storageKey)
    } else {
      localStorage.setItem(storageKey, JSON.stringify(customOnly))
    }
  } catch {
    // Ignore storage errors
  }
}

export function mergeSampleAndCustomTestCases(
  samples: TestCase[],
  customCases: TestCase[]
): TestCase[] {
  if (customCases.length === 0) return samples
  const seenIds = new Set(samples.map((tc) => tc.id))
  const uniqueCustom = customCases.filter((tc) => !seenIds.has(tc.id))
  return [...samples, ...uniqueCustom]
}

export function loadLastWorkspaceSession(): WorkspaceSessionSnapshot | null {
  try {
    const raw = localStorage.getItem(LAST_SESSION_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<WorkspaceSessionSnapshot>
    if (
      !parsed ||
      typeof parsed.problemParam !== "string" ||
      !parsed.problemParam ||
      !parsed.problem ||
      typeof parsed.problem !== "object" ||
      typeof parsed.problem.id !== "string"
    ) {
      return null
    }
    const language = isValidLanguage(parsed.language) ? parsed.language : "cpp"
    const canonicalKey =
      typeof parsed.canonicalKey === "string" && parsed.canonicalKey
        ? parsed.canonicalKey
        : getCanonicalProblemKey(parsed.problem)

    return {
      problemParam: parsed.problemParam,
      canonicalKey,
      problem: parsed.problem,
      language,
      updatedAt: typeof parsed.updatedAt === "string" ? parsed.updatedAt : new Date().toISOString(),
    }
  } catch {
    return null
  }
}

export function saveLastWorkspaceSession(problem: Problem, language: SupportedLanguage): void {
  const problemParam = getProblemUrlParam(problem)
  if (!problemParam) return

  const snapshot: WorkspaceSessionSnapshot = {
    problemParam,
    canonicalKey: getCanonicalProblemKey(problem),
    problem,
    language,
    updatedAt: new Date().toISOString(),
  }

  try {
    localStorage.setItem(LAST_SESSION_KEY, JSON.stringify(snapshot))
  } catch {
    // Ignore storage errors
  }
}
