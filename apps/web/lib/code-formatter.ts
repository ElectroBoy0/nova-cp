import type { SupportedLanguage } from "@/types/code-execution"

type BlockKind = "brace" | "single"

interface ScanState {
  inBlockComment: boolean
  inRawString: boolean
  rawStringDelimiter: string
  parenDepth: number
  inDirectiveContinuation: boolean
}

interface LineScan {
  trimmed: string
  codeWithoutComments: string
  leadingCloseBraces: number
  startsWithOpenBrace: boolean
  openBracesAfterLeadingClose: number
  closeBracesAfterLeading: number
  parenDepthAfter: number
  isDirective: boolean
  isContinuationDirectiveLine: boolean
  endsWithBackslash: boolean
  wasInBlockComment: boolean
  wasInRawString: boolean
  nextState: ScanState
}

function scanBraceLine(rawLine: string, prevState: ScanState): LineScan {
  const trimmed = rawLine.trim()
  const wasInBlockComment = prevState.inBlockComment
  const wasInRawString = prevState.inRawString

  if (prevState.inDirectiveContinuation) {
    const endsWithBackslash = trimmed.endsWith("\\")
    return {
      trimmed,
      codeWithoutComments: "",
      leadingCloseBraces: 0,
      startsWithOpenBrace: false,
      openBracesAfterLeadingClose: 0,
      closeBracesAfterLeading: 0,
      parenDepthAfter: prevState.parenDepth,
      isDirective: false,
      isContinuationDirectiveLine: true,
      endsWithBackslash,
      wasInBlockComment,
      wasInRawString,
      nextState: {
        ...prevState,
        inDirectiveContinuation: endsWithBackslash,
      },
    }
  }

  let inBlockComment = prevState.inBlockComment
  let inRawString = prevState.inRawString
  let rawDelim = prevState.rawStringDelimiter
  let parenDepth = prevState.parenDepth

  const codeChars: string[] = []
  let inString = false
  let inChar = false
  let i = 0

  while (i < trimmed.length) {
    const ch = trimmed[i] ?? ""
    const next = i + 1 < trimmed.length ? (trimmed[i + 1] ?? "") : ""

    if (inRawString) {
      const closing = `)${rawDelim}"`
      if (trimmed.startsWith(closing, i)) {
        inRawString = false
        rawDelim = ""
        i += closing.length
        continue
      }
      i++
      continue
    }

    if (inBlockComment) {
      if (ch === "*" && next === "/") {
        inBlockComment = false
        i += 2
        continue
      }
      i++
      continue
    }

    if (inString) {
      if (ch === "\\") {
        i += 2
        continue
      }
      if (ch === '"') {
        inString = false
      }
      i++
      continue
    }

    if (inChar) {
      if (ch === "\\") {
        i += 2
        continue
      }
      if (ch === "'") {
        inChar = false
      }
      i++
      continue
    }

    if (ch === "/" && next === "/") {
      break
    }

    if (ch === "/" && next === "*") {
      inBlockComment = true
      i += 2
      continue
    }

    // Detect C++ raw string literal R"delim(...)delim"
    if (ch === "R" && next === '"') {
      const parenIdx = trimmed.indexOf("(", i + 2)
      if (parenIdx !== -1) {
        const candidateDelim = trimmed.slice(i + 2, parenIdx)
        if (/^[^\s()\\]{0,16}$/.test(candidateDelim)) {
          inRawString = true
          rawDelim = candidateDelim
          codeChars.push('"', '"')
          i = parenIdx + 1
          continue
        }
      }
    }

    if (ch === '"') {
      inString = true
      codeChars.push(ch)
      i++
      continue
    }

    if (ch === "'") {
      inChar = true
      codeChars.push(ch)
      i++
      continue
    }

    if (ch === "(") parenDepth++
    else if (ch === ")" && parenDepth > 0) parenDepth--

    codeChars.push(ch)
    i++
  }

  const codeWithoutComments = codeChars.join("").trim()
  const isDirective = !wasInBlockComment && !wasInRawString && trimmed.startsWith("#")
  const endsWithBackslash = isDirective && trimmed.endsWith("\\")

  let leadingCloseBraces = 0
  let idx = 0
  while (idx < codeWithoutComments.length && codeWithoutComments[idx] === "}") {
    leadingCloseBraces++
    idx++
  }

  const startsWithOpenBrace = codeWithoutComments.startsWith("{")
  let openBracesAfterLeadingClose = 0
  let closeBracesAfterLeading = 0

  for (let j = idx; j < codeWithoutComments.length; j++) {
    if (codeWithoutComments[j] === "{") openBracesAfterLeadingClose++
    else if (codeWithoutComments[j] === "}") closeBracesAfterLeading++
  }

  return {
    trimmed,
    codeWithoutComments,
    leadingCloseBraces,
    startsWithOpenBrace,
    openBracesAfterLeadingClose,
    closeBracesAfterLeading,
    parenDepthAfter: parenDepth,
    isDirective,
    isContinuationDirectiveLine: false,
    endsWithBackslash,
    wasInBlockComment,
    wasInRawString,
    nextState: {
      inBlockComment,
      inRawString,
      rawStringDelimiter: rawDelim,
      parenDepth,
      inDirectiveContinuation: endsWithBackslash,
    },
  }
}

function isSingleStatementHeader(codeWithoutComments: string): boolean {
  if (!codeWithoutComments) return false
  if (/[{};:,\\]$/.test(codeWithoutComments)) return false
  if (/^else\b/.test(codeWithoutComments)) return true
  if (/^do\b/.test(codeWithoutComments)) return true
  if (/^(?:if|for|while)\s*\(/.test(codeWithoutComments) && codeWithoutComments.endsWith(")")) {
    return true
  }
  return false
}

function isLabelLine(codeWithoutComments: string): boolean {
  return /^(?:case\b.*:|default\s*:|(?:public|private|protected)\s*:)\s*$/.test(codeWithoutComments)
}

function formatBraceCode(code: string, tabSize: number): string {
  const indentUnit = " ".repeat(tabSize)
  const hadTrailingNewline = code.endsWith("\n")
  const rawLines = code.replace(/\r\n?/g, "\n").split("\n")

  const blockStack: BlockKind[] = []
  let scanState: ScanState = {
    inBlockComment: false,
    inRawString: false,
    rawStringDelimiter: "",
    parenDepth: 0,
    inDirectiveContinuation: false,
  }

  const outLines: string[] = []

  const popTrailingSingles = () => {
    while (blockStack.length > 0 && blockStack[blockStack.length - 1] === "single") {
      blockStack.pop()
    }
  }

  for (let lineIdx = 0; lineIdx < rawLines.length; lineIdx++) {
    const rawLine = rawLines[lineIdx] ?? ""
    const prevParenDepth = scanState.parenDepth
    const scan = scanBraceLine(rawLine, scanState)
    scanState = scan.nextState

    // Inside a multi-line raw string literal: keep content verbatim
    if (scan.wasInRawString) {
      outLines.push(rawLine)
      continue
    }

    // Blank line: strip stray whitespace
    if (scan.trimmed.length === 0) {
      // Preserve single empty line only if not the artificial element after final \n
      if (hadTrailingNewline && lineIdx === rawLines.length - 1) {
        continue
      }
      outLines.push("")
      continue
    }

    // Preprocessor directive always aligns to column 0
    if (scan.isDirective) {
      outLines.push(scan.trimmed)
      continue
    }

    // Macro continuation line
    if (scan.isContinuationDirectiveLine) {
      outLines.push(indentUnit + scan.trimmed)
      continue
    }

    // Allman opening brace cancels pending single-statement indent
    if (scan.startsWithOpenBrace) {
      popTrailingSingles()
    }

    // Leading closing braces close brace blocks (and any enclosing single-statement wrappers)
    for (let c = 0; c < scan.leadingCloseBraces; c++) {
      popTrailingSingles()
      if (blockStack.length > 0 && blockStack[blockStack.length - 1] === "brace") {
        blockStack.pop()
      }
    }

    // `else` after an unbraced single-statement `if` aligns with the matching `if`
    if (/^else\b/.test(scan.codeWithoutComments) && scan.leadingCloseBraces === 0) {
      popTrailingSingles()
    }

    let indentLevel = blockStack.length
    if (prevParenDepth > 0) {
      indentLevel += 1
    } else if (isLabelLine(scan.codeWithoutComments) && indentLevel > 0) {
      indentLevel -= 1
    }

    // Multi-line block comment continuation lines (` * ...` or `*/`) get a clean 1-space alignment
    const commentPrefix =
      scan.wasInBlockComment && (scan.trimmed.startsWith("*") || scan.trimmed.startsWith("*/"))
        ? " "
        : ""

    outLines.push(indentUnit.repeat(Math.max(0, indentLevel)) + commentPrefix + scan.trimmed)

    // Update block stack after emitting this line
    if (!scan.wasInBlockComment) {
      for (let o = 0; o < scan.openBracesAfterLeadingClose; o++) {
        blockStack.push("brace")
      }
      for (let c = 0; c < scan.closeBracesAfterLeading; c++) {
        popTrailingSingles()
        if (blockStack.length > 0 && blockStack[blockStack.length - 1] === "brace") {
          blockStack.pop()
        }
      }

      const netBraceChange = scan.openBracesAfterLeadingClose - scan.closeBracesAfterLeading
      if (netBraceChange === 0 && scan.parenDepthAfter === 0) {
        if (isSingleStatementHeader(scan.codeWithoutComments)) {
          blockStack.push("single")
        } else if (
          scan.codeWithoutComments.endsWith(";") ||
          (scan.leadingCloseBraces > 0 && !/^else\b/.test(scan.codeWithoutComments))
        ) {
          popTrailingSingles()
        }
      }
    }
  }

  return outLines.join("\n") + (hadTrailingNewline ? "\n" : "")
}

function formatPythonCode(code: string, tabSize: number): string {
  const indentUnit = " ".repeat(tabSize)
  const hadTrailingNewline = code.endsWith("\n")
  const rawLines = code.replace(/\r\n?/g, "\n").split("\n")

  const formatted = rawLines
    .filter((_, idx) => !(hadTrailingNewline && idx === rawLines.length - 1))
    .map((line) => {
      const trimmedEnd = line.replace(/[ \t]+$/, "")
      if (!trimmedEnd) return ""
      return trimmedEnd.replace(/^\t+/, (tabs) => indentUnit.repeat(tabs.length))
    })

  return formatted.join("\n") + (hadTrailingNewline ? "\n" : "")
}

/**
 * Formats code indentation for C++, Java, and Python while preserving undo-friendly
 * line structure and string/comment contents.
 */
export function formatCodeIndentation(
  code: string,
  language: SupportedLanguage,
  tabSize = 4
): string {
  if (!code) return code
  if (language === "python") {
    return formatPythonCode(code, tabSize)
  }
  return formatBraceCode(code, tabSize)
}
