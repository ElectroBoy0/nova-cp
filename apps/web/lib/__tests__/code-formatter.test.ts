import { describe, it } from "node:test"
import assert from "node:assert/strict"
import { formatCodeIndentation } from "../code-formatter"

describe("formatCodeIndentation", () => {
  it("indents standard C++ competitive programming code cleanly", () => {
    const messy = [
      "#include <bits/stdc++.h>",
      "using namespace std;",
      "",
      "void solve() {",
      "int n;",
      "cin >> n;",
      "for (int i = 0; i < n; i++) {",
      "if (i % 2 == 0) {",
      "cout << i << endl;",
      "} else {",
      "cout << -i << endl;",
      "}",
      "}",
      "}",
      "",
      "int main() {",
      "solve();",
      "return 0;",
      "}",
      "",
    ].join("\n")

    const expected = [
      "#include <bits/stdc++.h>",
      "using namespace std;",
      "",
      "void solve() {",
      "    int n;",
      "    cin >> n;",
      "    for (int i = 0; i < n; i++) {",
      "        if (i % 2 == 0) {",
      "            cout << i << endl;",
      "        } else {",
      "            cout << -i << endl;",
      "        }",
      "    }",
      "}",
      "",
      "int main() {",
      "    solve();",
      "    return 0;",
      "}",
      "",
    ].join("\n")

    assert.equal(formatCodeIndentation(messy, "cpp"), expected)
  })

  it("handles Allman braces and single-statement if/else/for without braces", () => {
    const messy = [
      "void solve()",
      "{",
      "if (a > 0)",
      "for (int i = 0; i < n; i++) {",
      "ans++;",
      "}",
      "else",
      "ans--;",
      "done();",
      "}",
    ].join("\n")

    const expected = [
      "void solve()",
      "{",
      "    if (a > 0)",
      "        for (int i = 0; i < n; i++) {",
      "            ans++;",
      "        }",
      "    else",
      "        ans--;",
      "    done();",
      "}",
    ].join("\n")

    assert.equal(formatCodeIndentation(messy, "cpp"), expected)
  })

  it("ignores braces inside comments, strings, and raw strings", () => {
    const messy = [
      "int main() {",
      'string s = "{{{}}}";',
      "// }}}} fake close",
      "/* {",
      "* still comment }",
      "*/",
      'string r = R"(hello } { world)";',
      "return 0;",
      "}",
    ].join("\n")

    const expected = [
      "int main() {",
      '    string s = "{{{}}}";',
      "    // }}}} fake close",
      "    /* {",
      "     * still comment }",
      "     */",
      '    string r = R"(hello } { world)";',
      "    return 0;",
      "}",
    ].join("\n")

    assert.equal(formatCodeIndentation(messy, "cpp"), expected)
  })

  it("indents Java classes and access labels/switch cases properly", () => {
    const messy = [
      "public class Main {",
      "public static void main(String[] args) {",
      "int x = 1;",
      "switch (x) {",
      "case 1:",
      "System.out.println(1);",
      "break;",
      "default:",
      "break;",
      "}",
      "}",
      "}",
    ].join("\n")

    const expected = [
      "public class Main {",
      "    public static void main(String[] args) {",
      "        int x = 1;",
      "        switch (x) {",
      "        case 1:",
      "            System.out.println(1);",
      "            break;",
      "        default:",
      "            break;",
      "        }",
      "    }",
      "}",
    ].join("\n")

    assert.equal(formatCodeIndentation(messy, "java"), expected)
  })

  it("normalizes Python tabs and trailing spaces without altering block structure", () => {
    const messy = "def solve():\n\tif True:   \n\t\tprint(1)\t\n"
    const expected = "def solve():\n    if True:\n        print(1)\n"
    assert.equal(formatCodeIndentation(messy, "python"), expected)
  })
})
