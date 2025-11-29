# AI GitHub PR Reviewer

This project ships a lightweight GitHub Action + Python bot that inspects
pull‑request diffs with Google Gemini and posts inline review comments automatically.

## How it works

- The workflow is triggered on `pull_request` events.
- `pr_reviewer.py` downloads the PR diff via the GitHub REST API, chunks each file,
  and sends the annotated patches to a Gemini model.
- The model responds with JSON findings (line number + feedback).
- The script converts the findings into GitHub review comments and submits them as
  a review.

## Getting started

1. **Create secrets**
   - `GEMINI_API_KEY`: key for the Gemini model you want to use.
   - (Optional) change `PR_REVIEW_MODEL` in the workflow to a different Gemini model ID.

2. **Dependencies**
   ```bash
   pip install -r requirements.txt
   ```

3. **Local dry run**
   ```bash
   export GITHUB_REPOSITORY=owner/repo
   export GITHUB_TOKEN=<gh_token_with_repo_scope>
   export GEMINI_API_KEY=<gemini_key>
   export GITHUB_EVENT_PATH=sample-event.json  # needs pull_request payload
   python pr_reviewer.py
   ```

## GitHub Action

The workflow file lives at `.github/workflows/pr-reviewer.yml`. It:

- Checks out the repository.
- Sets up Python 3.11.
- Installs requirements.
- Runs `python pr_reviewer.py`.

Grant the workflow access to the default `GITHUB_TOKEN` and add the `GEMINI_API_KEY`
secret in the repository settings.

## Customisation

Environment variables (can be set in the workflow):

| Variable | Default | Description |
| --- | --- | --- |
| `PR_REVIEW_MODEL` | `gemini-1.5-flash` | Gemini model for review |
| `PR_REVIEW_MAX_COMMENTS` | `12` | Cap for inline comments per review |
| `PR_REVIEW_CHARS_PER_CHUNK` | `2500` | Approximate characters per diff chunk |

## Limitations

- The bot can only comment on lines present in the diff.
- Large diffs may be truncated to stay within context limits.
- The quality of results depends on the model you configure.

Feel free to extend the reviewer logic (custom prompts, heuristics, or additional
static analysis) inside `pr_reviewer.py`.

