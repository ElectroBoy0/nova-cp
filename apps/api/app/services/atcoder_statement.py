from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from bs4 import BeautifulSoup, Tag
from curl_cffi import requests

logger = logging.getLogger(__name__)

_AC_STATEMENT_CACHE: dict[str, dict[str, Any]] = {}


def _clean_atcoder_html(element: Tag | None) -> str:
    """
    Sanitize an AtCoder statement section:
    - Strip section <h3> headers and copy buttons
    - Convert <var>...</var> expressions into KaTeX-compatible $...$ delimiters
    - Normalize relative image URLs to HTTPS
    """
    if not element:
        return ""

    # Clone via string round-trip so callers can inspect original tags safely if needed
    clone = BeautifulSoup(str(element), "html.parser")

    for h3 in clone.find_all("h3"):
        h3.decompose()

    for copy_btn in clone.find_all(class_="btn-copy"):
        copy_btn.decompose()

    for var_tag in clone.find_all("var"):
        inner = var_tag.get_text()
        if inner and not (inner.startswith("$") and inner.endswith("$")):
            var_tag.replace_with(f"${inner}$")
        else:
            var_tag.unwrap()

    for img in clone.find_all("img"):
        src = str(img.get("src") or "")
        if not src:
            continue
        if src.startswith("//"):
            img["src"] = f"https:{src}"
        elif src.startswith("/"):
            img["src"] = f"https://atcoder.jp{src}"
        elif src.startswith("http://"):
            img["src"] = f"https://{src[7:]}"
        img["loading"] = "lazy"
        img["referrerpolicy"] = "no-referrer"

    # Unwrap outer <section> / <div class="part">
    root = clone.find(["section", "div"])
    if root:
        return "".join(str(c) for c in root.children).strip()
    return str(clone).strip()


class AtCoderStatementService:
    @classmethod
    async def get_statement(
        cls,
        contest_code: str,
        problem_id: str,
        problem_name: str | None = None,
    ) -> dict[str, Any]:
        clean_contest = contest_code.strip().lower()
        clean_problem = problem_id.strip().lower()
        cache_key = f"ac:{clean_problem}"
        task_url = f"https://atcoder.jp/contests/{clean_contest}/tasks/{clean_problem}"

        if cache_key in _AC_STATEMENT_CACHE:
            return _AC_STATEMENT_CACHE[cache_key]

        try:
            from app.redis import redis_client

            cached_str = await redis_client.get(f"stmt:{cache_key}")
            if cached_str:
                data = json.loads(cached_str)
                _AC_STATEMENT_CACHE[cache_key] = data
                return data
        except Exception as redis_err:
            logger.debug("Redis AtCoder statement cache miss/error: %s", redis_err)

        headers = {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": "https://atcoder.jp/",
        }

        def _do_fetch() -> dict[str, Any] | None:
            try:
                r = requests.get(task_url, headers=headers, impersonate="chrome120", timeout=5.0)
                if r.status_code == 200:
                    soup = BeautifulSoup(r.text, "html.parser")
                    if soup.find("div", id="task-statement"):
                        return cls._parse_statement_soup(soup, clean_contest, clean_problem)
            except Exception as exc:
                logger.debug("AtCoder statement fetch failed for %s: %s", task_url, exc)
            return None

        try:
            parsed = await asyncio.wait_for(asyncio.to_thread(_do_fetch), timeout=6.0)
        except TimeoutError:
            logger.info("AtCoder statement fetch timed out for %s", clean_problem)
            parsed = None

        if parsed:
            parsed["is_fallback"] = False
            parsed["atcoder_url"] = task_url
            _AC_STATEMENT_CACHE[cache_key] = parsed
            try:
                from app.redis import redis_client

                await redis_client.setex(f"stmt:{cache_key}", 86400 * 14, json.dumps(parsed))
            except Exception:
                pass
            return parsed

        logger.warning(
            "AtCoder statement fetch failed for %s. Serving graceful fallback.",
            clean_problem,
        )
        return {
            "title": problem_name or clean_problem,
            "time_limit": "2 sec",
            "memory_limit": "1024 MB",
            "description": "",
            "input_specification": "",
            "output_specification": "",
            "sample_tests": [],
            "note": "",
            "is_fallback": True,
            "atcoder_url": task_url,
        }

    @classmethod
    def _parse_statement_soup(
        cls,
        soup: BeautifulSoup,
        contest_code: str,
        problem_id: str,
    ) -> dict[str, Any]:
        # Title: <span class="h2">A - Title ...</span> (strip Editorial link)
        title = problem_id
        h2 = soup.find("span", class_="h2")
        if h2:
            h2_clone = BeautifulSoup(str(h2), "html.parser")
            for a in h2_clone.find_all("a"):
                a.decompose()
            extracted_title = " ".join(h2_clone.get_text().split()).strip()
            if extracted_title:
                title = extracted_title

        # Limits: "Time Limit: 2 sec / Memory Limit: 1024 MB"
        time_limit = "2 sec"
        memory_limit = "1024 MB"
        for p in soup.find_all("p"):
            text = p.get_text(" ", strip=True)
            if "Time Limit:" in text or "Memory Limit:" in text:
                t_match = re.search(r"Time Limit:\s*([^/\n]+)", text, re.IGNORECASE)
                m_match = re.search(r"Memory Limit:\s*([^/\n]+)", text, re.IGNORECASE)
                if t_match:
                    time_limit = t_match.group(1).strip()
                if m_match:
                    memory_limit = m_match.group(1).strip()
                break

        stmt_root = soup.find("div", id="task-statement")
        lang_container: Tag | None = None
        if stmt_root:
            lang_container = stmt_root.find("span", class_="lang-en") or stmt_root

        description_parts: list[str] = []
        input_spec = ""
        output_spec = ""
        note_parts: list[str] = []
        sample_inputs: dict[str, str] = {}
        sample_outputs: dict[str, str] = {}

        if lang_container:
            sections = lang_container.find_all("section")
            if not sections:
                sections = lang_container.find_all("div", class_="part")

            for sec in sections:
                h3 = sec.find("h3")
                heading = h3.get_text(" ", strip=True).lower() if h3 else ""
                # Remove Copy button text from heading if present
                heading = re.sub(r"\bcopy\b", "", heading).strip()

                sample_in_match = re.match(r"sample\s+input\s*(\d*)", heading)
                sample_out_match = re.match(r"sample\s+output\s*(\d*)", heading)

                if sample_in_match:
                    idx_key = sample_in_match.group(1) or str(len(sample_inputs) + 1)
                    pre = sec.find("pre")
                    if pre:
                        sample_inputs[idx_key] = pre.get_text().strip("\r\n") + "\n"
                    continue

                if sample_out_match:
                    idx_key = sample_out_match.group(1) or str(len(sample_outputs) + 1)
                    pre = sec.find("pre")
                    if pre:
                        sample_outputs[idx_key] = pre.get_text().strip("\r\n") + "\n"
                    continue

                cleaned = _clean_atcoder_html(sec)
                if not cleaned:
                    continue

                if "problem statement" in heading:
                    description_parts.append(cleaned)
                elif "constraints" in heading:
                    description_parts.append(
                        f'<div class="constraints mt-4"><h4>Constraints</h4>{cleaned}</div>'
                    )
                elif heading == "input" or "input format" in heading:
                    input_spec = cleaned
                elif heading == "output" or "output format" in heading:
                    output_spec = cleaned
                elif "note" in heading or "partial score" in heading:
                    note_parts.append(cleaned)
                else:
                    description_parts.append(cleaned)

        sample_tests: list[dict[str, str]] = []
        ordered_keys = sorted(
            sample_inputs.keys(),
            key=lambda k: int(k) if k.isdigit() else 999,
        )
        for idx, key in enumerate(ordered_keys):
            sample_tests.append(
                {
                    "id": f"sample-{idx + 1}",
                    "name": f"Sample {idx + 1}",
                    "input": sample_inputs[key],
                    "expected_output": sample_outputs.get(key, ""),
                }
            )

        return {
            "title": title,
            "time_limit": time_limit,
            "memory_limit": memory_limit,
            "description": "\n".join(description_parts).strip(),
            "input_specification": input_spec,
            "output_specification": output_spec,
            "sample_tests": sample_tests,
            "note": "\n".join(note_parts).strip(),
        }
