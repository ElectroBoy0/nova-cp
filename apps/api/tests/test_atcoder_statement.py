from types import SimpleNamespace
from unittest.mock import patch

import pytest
from bs4 import BeautifulSoup
from httpx import AsyncClient

from app.services.atcoder_statement import (
    _AC_STATEMENT_CACHE,
    AtCoderStatementService,
    _clean_atcoder_html,
)

SAMPLE_ATCODER_HTML = """
<!DOCTYPE html>
<html>
<body>
  <div id="main-container">
    <span class="h2">
      D - New Friends
      <a class="btn btn-default btn-sm" href="/contests/abc350/tasks/abc350_d/editorial">Editorial</a>
    </span>
    <hr />
    <p>Time Limit: 2 sec / Memory Limit: 1024 MB</p>
    <div id="task-statement">
      <span class="lang">
        <span class="lang-ja">
          <div class="part"><section><h3>問題文</h3><p>日本語テスト</p></section></div>
        </span>
        <span class="lang-en">
          <div class="part">
            <section>
              <h3>Problem Statement</h3>
              <p>There are <var>N</var> users numbered <var>1</var> to <var>N</var>.</p>
              <img src="/img/abc350/diagram.png" />
            </section>
          </div>
          <div class="part">
            <section>
              <h3>Constraints</h3>
              <ul><li><var>2 \\leq N \\leq 2 \\times 10^5</var></li></ul>
            </section>
          </div>
          <div class="part">
            <section>
              <h3>Input</h3>
              <p>Input is given from Standard Input in the following format:</p>
              <pre><var>N</var> <var>M</var></pre>
            </section>
          </div>
          <div class="part">
            <section>
              <h3>Output</h3>
              <p>Print the answer.</p>
            </section>
          </div>
          <div class="part">
            <section>
              <h3>Sample Input 1<span class="btn-copy">Copy</span></h3>
              <pre id="pre-sample0">4 3
1 2
2 3
3 4</pre>
            </section>
          </div>
          <div class="part">
            <section>
              <h3>Sample Output 1</h3>
              <pre id="pre-sample1">3</pre>
            </section>
          </div>
        </span>
      </span>
    </div>
  </div>
</body>
</html>
"""


def test_clean_atcoder_html_transforms_var_and_images():
    soup = BeautifulSoup(
        '<section><h3>Problem Statement</h3><p><var>N</var> items</p><img src="//img.atcoder.jp/a.png" /></section>',
        "html.parser",
    )
    cleaned = _clean_atcoder_html(soup.find("section"))
    assert "<h3>" not in cleaned
    assert "$N$" in cleaned
    assert 'src="https://img.atcoder.jp/a.png"' in cleaned
    assert 'referrerpolicy="no-referrer"' in cleaned


def test_parse_atcoder_statement_soup():
    soup = BeautifulSoup(SAMPLE_ATCODER_HTML, "html.parser")
    parsed = AtCoderStatementService._parse_statement_soup(soup, "abc350", "abc350_d")

    assert parsed["title"] == "D - New Friends"
    assert parsed["time_limit"] == "2 sec"
    assert parsed["memory_limit"] == "1024 MB"
    assert "$N$" in parsed["description"]
    assert "Constraints" in parsed["description"]
    assert "https://atcoder.jp/img/abc350/diagram.png" in parsed["description"]
    assert "Standard Input" in parsed["input_specification"]
    assert "Print the answer." in parsed["output_specification"]
    assert len(parsed["sample_tests"]) == 1
    assert parsed["sample_tests"][0]["input"].startswith("4 3\n")
    assert parsed["sample_tests"][0]["expected_output"] == "3\n"


@pytest.mark.asyncio
async def test_atcoder_statement_route_and_fallback(client: AsyncClient):
    _AC_STATEMENT_CACHE.clear()

    fake_resp = SimpleNamespace(status_code=200, text=SAMPLE_ATCODER_HTML)
    with patch("app.services.atcoder_statement.requests.get", return_value=fake_resp):
        res = await client.get("/api/v1/problems/abc350_d/statement")
        assert res.status_code == 200
        data = res.json()
        assert data["platform"] == "atcoder"
        assert data["contest_code"] == "abc350"
        assert data["contest_id"] is None
        assert data["index"] == "D"
        assert data["is_fallback"] is False
        assert len(data["sample_tests"]) == 1
        assert "atcoder.jp/contests/abc350/tasks/abc350_d" in data["atcoder_url"]

    # Fallback on fetch error when uncached
    _AC_STATEMENT_CACHE.clear()
    with patch(
        "app.services.atcoder_statement.requests.get",
        side_effect=RuntimeError("network unreachable"),
    ):
        res_fb = await client.get("/api/v1/problems/arc180_a/statement")
        assert res_fb.status_code == 200
        fb = res_fb.json()
        assert fb["platform"] == "atcoder"
        assert fb["is_fallback"] is True
        assert fb["sample_tests"] == []
        assert "arc180_a" in fb["atcoder_url"]
