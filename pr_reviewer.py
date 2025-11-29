import json
import os
import re
import textwrap
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple

import google.generativeai as genai
import requests


@dataclass
class Config:
    repo: str
    pr_number: int
    github_token: str
    gemini_api_key: str
    model: str = os.environ.get("PR_REVIEW_MODEL", "gemini-2.0-flash")
    max_comments: int = int(os.environ.get("PR_REVIEW_MAX_COMMENTS", "12"))
    chunk_size: int = int(os.environ.get("PR_REVIEW_CHARS_PER_CHUNK", "2500"))

    @classmethod
    def from_env(cls) -> "Config":
        repo = os.environ["GITHUB_REPOSITORY"]
        event_path = os.environ["GITHUB_EVENT_PATH"]
        github_token = os.environ["GITHUB_TOKEN"]
        gemini_api_key = os.environ["GEMINI_API_KEY"]

        with open(event_path, "r", encoding="utf-8") as fh:
            event = json.load(fh)

        pr_number = event["pull_request"]["number"]
        return cls(
            repo=repo,
            pr_number=pr_number,
            github_token=github_token,
            gemini_api_key=gemini_api_key,
        )


class GitHubClient:
    def __init__(self, repo: str, token: str) -> None:
        self.repo = repo
        self.base_url = f"https://api.github.com/repos/{repo}"
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "ai-pr-reviewer",
            }
        )

    def iter_changed_files(self, pr_number: int) -> Iterable[dict]:
        url = f"{self.base_url}/pulls/{pr_number}/files"
        while url:
            response = self.session.get(url, timeout=30)
            response.raise_for_status()
            for file_info in response.json():
                yield file_info
            url = response.links.get("next", {}).get("url")

    def submit_review(self, pr_number: int, body: str, comments: Sequence[dict]) -> None:
        payload = {
            "event": "COMMENT",
            "body": body,
            "comments": list(comments),
        }
        url = f"{self.base_url}/pulls/{pr_number}/reviews"
        response = self.session.post(url, json=payload, timeout=30)
        response.raise_for_status()


class Reviewer:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        genai.configure(api_key=cfg.gemini_api_key)
        self.model = genai.GenerativeModel(
            model_name=cfg.model,
            system_instruction=(
                "You are an experienced software reviewer. Inspect each diff chunk "
                "and report concrete issues (bugs, missing tests, security risks, "
                "style problems) using only line numbers visible in the annotated diff. "
                "Respond strictly with JSON."
            ),
        )

    def run(self) -> None:
        github = GitHubClient(self.cfg.repo, self.cfg.github_token)
        findings: List[dict] = []

        for file_info in github.iter_changed_files(self.cfg.pr_number):
            patch = file_info.get("patch")
            filename = file_info["filename"]
            if not patch:
                continue

            annotated, valid_lines = annotate_patch(patch)
            for chunk in chunk_text("\n".join(annotated), self.cfg.chunk_size):
                ai_raw = self._review_chunk(filename, chunk)
                findings.extend(parse_ai_response(ai_raw, filename, valid_lines))
                if len(findings) >= self.cfg.max_comments:
                    break
            if len(findings) >= self.cfg.max_comments:
                break

        summary_body = build_summary(findings)
        inline_comments = [
            {"path": f["path"], "line": f["line"], "side": "RIGHT", "body": f["comment"]}
            for f in findings[: self.cfg.max_comments]
        ]

        if not inline_comments:
            summary_body = summary_body or "Automated review: no issues detected."

        github.submit_review(self.cfg.pr_number, summary_body, inline_comments)

    def _review_chunk(self, filename: str, chunk: str) -> str:
        user_prompt = textwrap.dedent(
            f"""
            File: {filename}
            Annotated diff chunk:
            {chunk}

            Respond with a compact JSON array. Each entry must be:
            {{
              "line": <line number from diff>,
              "comment": "<actionable feedback>",
              "severity": "critical" | "warning" | "nit"
            }}
            Return [] if there are no meaningful findings in this chunk.
            """
        ).strip()

        response = self.model.generate_content(
            user_prompt,
            generation_config={
                "temperature": 0.1,
                "max_output_tokens": 2048,
            },
        )
        return getattr(response, "text", None) or "[]"


def annotate_patch(patch: str) -> Tuple[List[str], set]:
    annotated: List[str] = []
    valid_lines: set = set()
    current_line: Optional[int] = None
    header_pattern = re.compile(r"\+\d+(?:,\d+)?")

    for raw_line in patch.splitlines():
        if raw_line.startswith("@@"):
            match = header_pattern.search(raw_line)
            current_line = int(match.group(0)[1:].split(",")[0]) if match else None
            annotated.append(raw_line)
            continue

        prefix = raw_line[:1]
        content = raw_line[1:]

        if prefix == "+":
            line_no = f"{current_line:>6}" if current_line is not None else "     ?"
            annotated.append(f"{line_no} | +{content}")
            if current_line is not None:
                valid_lines.add(current_line)
                current_line += 1
        elif prefix == " ":
            line_no = f"{current_line:>6}" if current_line is not None else "     ?"
            annotated.append(f"{line_no} |  {content}")
            if current_line is not None:
                valid_lines.add(current_line)
                current_line += 1
        elif prefix == "-":
            annotated.append(f"       | -{content}")
        else:
            annotated.append(raw_line)

    return annotated, valid_lines


def chunk_text(text: str, limit: int) -> Iterable[str]:
    start = 0
    while start < len(text):
        yield text[start : start + limit]
        start += limit


def parse_ai_response(raw: str, default_path: str, valid_lines: set) -> List[dict]:
    # --- CHANGE START: Clean Markdown formatting ---
    clean_raw = raw.replace("```json", "").replace("```", "").strip()
    # --- CHANGE END ---
    
    try:
        data = json.loads(clean_raw)
    except json.JSONDecodeError:
        print(f"Failed to parse JSON for {default_path}. Raw output:\n{raw}") # Added logging
        return []

    findings: List[dict] = []
    # ... (Rest of the function remains the same)
    for entry in data:
        line = entry.get("line")
        comment = entry.get("comment")
        if not isinstance(line, int) or not isinstance(comment, str):
            continue
        if valid_lines and line not in valid_lines:
            continue

        findings.append(
            {
                "path": entry.get("path", default_path),
                "line": line,
                "comment": comment.strip(),
                "severity": entry.get("severity", "warning"),
            }
        )
    return findings

def build_summary(findings: Sequence[dict]) -> str:
    if not findings:
        return ""

    lines = ["Automated review findings:"]
    for item in findings:
        lines.append(
            f"- [{item['severity']}] {item['path']}:{item['line']} – {item['comment']}"
        )
    return "\n".join(lines)


def main() -> None:
    cfg = Config.from_env()
    Reviewer(cfg).run()


if __name__ == "__main__":
    main()

