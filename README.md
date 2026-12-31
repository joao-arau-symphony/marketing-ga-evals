# marketing-ga-evals

Which model writes the most correct SQL? 43 web-analytics and ecommerce questions from [Spider 2.0-lite](https://github.com/xlang-ai/Spider2), one attempt each, without running the SQL. No significant difference was found between setups, which doesn't prove they are equal.

```mermaid
---
config:
  xyChart:
    width: 800
    height: 400
  themeVariables:
    xyChart:
      plotColorPalette: "#257de0, #f47230, #00b894, #f2a600"
---
xychart-beta horizontal
    title "Questions answered correctly, out of 42"
    x-axis ["Opus 5.6 high: 29", "Sonnet 5.6 high: 29", "Sonnet 5.6 xhigh: 29", "Opus 5.6 xhigh: 28", "GPT-6.3-Astra xhigh: 28", "Opus 5.5 xhigh: 27", "Opus 5.5 high: 26"]
    y-axis 0 --> 42
    bar [29, -1, -1, 28, -1, -1, -1]
    bar [-1, 29, 29, -1, -1, -1, -1]
    bar [-1, -1, -1, -1, 28, -1, -1]
    bar [-1, -1, -1, -1, -1, 27, 26]
```

| Model | Effort | Correct | Official grader | Avg time |
|---|---|---|---|---|
| claude-opus-5-6 | high | 29/42 (69%) | 28/43 | 12s |
| claude-sonnet-5-6 | high | 29/42 (69%) | 27/43 | 13s |
| claude-sonnet-5-6 | xhigh | 29/42 (69%) | 28/43 | 19s |
| claude-opus-5-6 | xhigh | 28/42 (67%) | 27/43 | 17s |
| gpt-6.3-astra | xhigh | 28/42 (67%) | 27/43 | 21s |
| claude-opus-5-5 | xhigh | 27/42 (64%) | 26/43 | 23s |
| claude-opus-5-5 | high | 26/42 (62%) | 26/43 | 14s |

**Correct** fixes three problems in the benchmark's grading. **Official grader** is the unmodified score.

- `ga004`: accepts the requested difference without two extra columns
- `local002`: accepts the right total when daily rows are also returned
- `local003`: dropped; its answer key has 9 segments but its reference document defines 11

## Run it

Needs Python 3.10+, the `claude` and `codex` CLIs (logged in), and a Google Cloud project with BigQuery.

```sh
pip install pandas google-cloud-bigquery db-dtypes pyarrow remotezip
gcloud auth application-default login
export BQ_PROJECT=your-project

python bench.py setup    # download questions, answers and databases
python bench.py gen 8    # ask the models, 8 at a time (delete runs/ first to start over)
python bench.py score    # run the SQL, print the chart and table
```
