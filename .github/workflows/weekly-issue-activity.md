---
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

description: Creates weekly summary of issue activity including trends, charts, and insights every Tuesday at 12:00 PDT

timeout-minutes: 30
engine: copilot
strict: true
max-ai-credits: 150
max-daily-ai-credits: 250

on:
  schedule:
    - cron: "0 19 * * 2"
  workflow_dispatch:

permissions:
  contents: read
  issues: read
  pull-requests: read
  discussions: read
  copilot-requests: write

network:
  allowed:
    - defaults
    - python

tools:
  edit:
  bash:
    - "*"
  github:
    toolsets:
      - issues
    min-integrity: none # This workflow is allowed to examine and comment on any issues or PRs

safe-outputs:
  staged: false
  report-failed-jobs: false
  upload-asset:
  create-discussion:
    title-prefix: "[weekly-issue-activity] "
    category: "Weekly issue activity"
    fallback-to-issue: false
    close-older-discussions: true
    expires: false
    max: 1

steps:
  - name: Setup Python environment
    run: |
      mkdir -p /tmp/gh-aw/agent/charts /tmp/gh-aw/agent/data
      pip install --user --quiet numpy pandas matplotlib seaborn scipy
      python3 -c "import pandas, matplotlib, seaborn; print('Python environment ready')"
  - name: Fetch all issues
    env:
      GH_TOKEN: ${{ github.token }}
    run: |
      gh issue list --repo "$GITHUB_REPOSITORY" --state all --limit 100000 \
        --json number,title,state,author,labels,createdAt,closedAt \
        > /tmp/gh-aw/agent/data/issues.json
source: githubnext/agentics/workflows/weekly-issue-activity.md@42c2ab5b4e4c9273534c39259b2e0df7f20f07e9
---

# Weekly Issue Summary

Create a comprehensive weekly summary of issue activity for repository ${{ github.repository }}.

## Step 1: Read the Issue Data

`/tmp/gh-aw/agent/data/issues.json` holds every issue of the repository, open and closed, without pull requests. Each entry has `number`, `title`, `state`, `author.login`, `labels[].name`, `createdAt` and `closedAt` (null while the issue is open).

Compute every number in the charts and in the discussion from this file with Python. Never count from a sample or from the results of the GitHub tools.

- This week is the 168 hours before now, and last week is the 168 hours before that. Compare full UTC timestamps, not calendar dates. The weeks of Chart 1 continue back in the same steps.
- An issue is closed in a period when `closedAt` is in it. Its time to close is `closedAt` minus `createdAt`.
- An issue is open at a time when `createdAt` is before it and `closedAt` is null or after it.
- Next to each label or author count, state which issues it counts, such as opened this week or open now.

## Step 2: Generate Trend Charts

Write Python scripts to create exactly 2 high-quality trend charts and execute them via bash.

### Chart 1: Issue Activity Trends

Save data to `/tmp/gh-aw/agent/data/issue_activity.csv` with columns: `date,opened,closed,open_total`

Generate a multi-line chart:

- Issues opened per week (bar or line)
- Issues closed per week (bar or line)
- Running total of open issues (secondary line)
- X-axis: last 12 weeks, Y-axis: count
- Save as `/tmp/gh-aw/agent/charts/issue_activity_trends.png` at 300 DPI, 12×7 inches
- Use seaborn whitegrid style with a professional color palette

### Chart 2: Issue Resolution Time Trends

Save data to `/tmp/gh-aw/agent/data/issue_resolution.csv` with columns: `date,avg_days,median_days`

Generate a line chart with moving average overlay:

- Average time to close (7-day moving average line)
- Median time to close
- Shaded variance band
- X-axis: last 30 days, Y-axis: days to resolution
- Save as `/tmp/gh-aw/agent/charts/issue_resolution_trends.png` at 300 DPI, 12×7 inches

Run your Python scripts via bash and verify the charts exist before proceeding.

### Python Notes

- Use pandas for data manipulation and datetime handling
- Use `matplotlib.pyplot` and `seaborn` for visualization
- Apply `plt.tight_layout()` before saving
- Handle sparse data gracefully (use bar charts if fewer than 7 data points)
- Set `matplotlib.use('Agg')` to avoid display errors in headless environments

## Step 3: Upload Charts

Upload both chart images using the `upload-asset` safe output tool. Collect the unquoted URLs to embed in the discussion.

## Step 4: Create Weekly Discussion

Create a discussion with the title format: `Weekly Summary - [YYYY-MM-DD]`

### Formatting Guidelines

- Use `###` for main sections, `####` for subsections (discussion title is the h1)
- Wrap long lists in `<details><summary>` collapsible sections
- Keep critical information (overview, trends, statistics, recommendations) always visible
- Keep optional detail (full issue lists, verbose breakdowns) in collapsible sections

### Discussion Structure

```markdown
### 📊 Weekly Overview

[1–2 paragraphs: total issues opened and closed this week, how that compares to the previous week, key theme or pattern in the issues]

### 📈 Issue Activity Trends

#### Weekly Activity Patterns
![Issue Activity Trends]({chart_1_url})

[2–3 sentences: describe the trend  -  are issues accumulating, being resolved quickly, or holding steady?]

#### Resolution Time Analysis
![Issue Resolution Trends]({chart_2_url})

[2–3 sentences: how quickly are issues being resolved? improving or slowing down?]

### 🔑 Key Trends

[Bullet list of 3–5 notable patterns: common issue types, label distribution, new contributors filing issues, recurring topics, etc.]

### 📋 Summary Statistics

| Metric | This Week | Last Week | Trend |
|--------|-----------|-----------|-------|
| Issues Opened | X | X | ↑/↓/→ |
| Issues Closed | X | X | ↑/↓/→ |
| Currently Open | X | X | ↑/↓/→ |
| Avg Close Time | X days | X days | ↑/↓/→ |

<details>
<summary><b>Full Issue List (This Week)</b></summary>

[Numbered list of all issues opened this week with title, number, author, labels]

</details>

### 💡 Recommendations for Upcoming Week

[3–5 actionable suggestions: which issues to prioritize, patterns that suggest backlog growth, labels that need attention, etc.]
```

## Step 5: Notes

- If no issues exist this week, still create a discussion noting the quiet week
- Always create the discussion even if charts fail to generate (omit chart sections and explain)

## OCAH

If `automation.enabled` in `.github/issue-taxonomy.yml` is not true, emit
no safe outputs and stop.

This run plots repository issues from the Issues API. It does not read
GitHub Insights or Project 291 Insights.

The schedule is Tuesday 12:00 PDT. Use this Tuesday's ISO date in the
discussion title. Do not create an issue if discussion creation fails.
