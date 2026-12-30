import { beforeEach, describe, it } from "node:test"
import assert from "node:assert/strict"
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
} from "../workspace-session"
import { DEFAULT_TEMPLATES } from "../code-templates"
import type { Problem } from "@/types/problems"
import type { TestCase } from "@/types/code-execution"

class MockLocalStorage {
  private store: Record<string, string> = {}

  getItem(key: string): string | null {
    return this.store[key] ?? null
  }

  setItem(key: string, value: string): void {
    this.store[key] = String(value)
  }

  removeItem(key: string): void {
    delete this.store[key]
  }

  clear(): void {
    this.store = {}
  }
}

const sampleProblem: Problem = {
  id: "uuid-1696b",
  platform: "codeforces",
  platform_problem_id: "CF_1696_B",
  contest_id: 1696,
  index: "B",
  name: "NIT Destroys the Universe",
  rating: 900,
  tags: ["greedy"],
  url: "https://codeforces.com/problemset/problem/1696/B",
  solved_count: 25000,
}

describe("workspace-session persistence", () => {
  beforeEach(() => {
    const mockStorage = new MockLocalStorage()
    ;(globalThis as { localStorage: Storage }).localStorage = mockStorage as unknown as Storage
  })

  it("computes canonical keys and URL params consistently", () => {
    assert.equal(getCanonicalProblemKey(sampleProblem), "1696B")
    assert.equal(getProblemUrlParam(sampleProblem), "1696B")
    const atcoderProblem: Problem = {
      id: "uuid-abc350-d",
      platform: "atcoder",
      platform_problem_id: "AC_abc350_d",
      contest_id: null,
      contest_code: "abc350",
      index: "D",
      name: "New Friends",
      rating: 920,
      tags: ["abc"],
      url: "https://atcoder.jp/contests/abc350/tasks/abc350_d",
      solved_count: null,
    }
    assert.equal(getCanonicalProblemKey(atcoderProblem), "abc350_d")
    assert.equal(getProblemUrlParam(atcoderProblem), "abc350_d")
    assert.equal(
      getCanonicalProblemKey({ id: "custom-1", contest_id: null, index: "" }),
      "custom-1"
    )
    assert.equal(getCanonicalProblemKey(null), "scratch")
  })

  it("saves and restores the latest active problem and language", () => {
    assert.equal(loadLastWorkspaceSession(), null)

    saveLastWorkspaceSession(sampleProblem, "python")
    const restored = loadLastWorkspaceSession()

    assert.ok(restored)
    assert.equal(restored.problemParam, "1696B")
    assert.equal(restored.canonicalKey, "1696B")
    assert.equal(restored.language, "python")
    assert.equal(restored.problem.name, "NIT Destroys the Universe")
  })

  it("persists code across canonical and legacy UUID keys without losing drafts", () => {
    const customCpp = "#include <bits/stdc++.h>\nint main() { return 0; }\n"

    // Simulate previously saved code under UUID key
    localStorage.setItem("novacp_workspace_uuid-1696b_cpp", customCpp)
    assert.equal(loadWorkspaceCode(sampleProblem, "cpp"), customCpp)
    // Migrated to canonical key automatically
    assert.equal(localStorage.getItem("novacp_workspace_1696B_cpp"), customCpp)

    // Saving under synthesized problem (before UUID resolves) shares the same canonical key
    const synthesized = { id: "1696B", contest_id: 1696, index: "B" }
    const updatedCpp = `${customCpp}// edited\n`
    saveWorkspaceCode(synthesized, "cpp", updatedCpp)
    assert.equal(loadWorkspaceCode(sampleProblem, "cpp"), updatedCpp)

    // Unused language returns default template cleanly
    assert.equal(loadWorkspaceCode(sampleProblem, "java"), DEFAULT_TEMPLATES.java)
  })

  it("persists per-problem language preference", () => {
    assert.equal(loadProblemLanguage(sampleProblem), null)
    saveProblemLanguage(sampleProblem, "python")
    assert.equal(loadProblemLanguage(sampleProblem), "python")
  })

  it("persists custom testcases and merges them after sample testcases", () => {
    const samples: TestCase[] = [
      { id: "sample-1", name: "Sample 1", input: "1\n", expected_output: "0\n" },
    ]
    const allCases: TestCase[] = [
      ...samples,
      {
        id: "custom-123",
        name: "Test 2",
        input: "3\n0 0 0\n",
        expected_output: "",
        actual_output: "0\n",
        status: "PASSED",
      },
    ]

    saveCustomTestCases(sampleProblem, allCases)
    const loadedCustom = loadCustomTestCases(sampleProblem)
    assert.equal(loadedCustom.length, 1)
    assert.equal(loadedCustom[0]?.id, "custom-123")
    assert.equal(loadedCustom[0]?.input, "3\n0 0 0\n")
    // Transient output/status fields are stripped and blank expected_output normalizes to undefined
    assert.equal(loadedCustom[0]?.expected_output, undefined)
    assert.equal(loadedCustom[0]?.actual_output, undefined)

    const merged = mergeSampleAndCustomTestCases(samples, loadedCustom)
    assert.equal(merged.length, 2)
    assert.equal(merged[0]?.id, "sample-1")
    assert.equal(merged[1]?.id, "custom-123")
  })
})
