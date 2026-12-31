# marketing-ga-evals

Which model writes the most correct SQL? 43 web-analytics and ecommerce questions from [Spider 2.0-lite](https://github.com/xlang-ai/Spider2), scored against its published answers. One run each, so gaps this small are noise.

| Model | Effort | Correct | Avg time |
|---|---|---|---|
| claude-opus-5-6 | high | 28/43 (65%) | 12s |
| claude-sonnet-5-6 | xhigh | 28/43 (65%) | 19s |
| claude-sonnet-5-6 | high | 27/43 (63%) | 13s |
| claude-opus-5-6 | xhigh | 27/43 (63%) | 17s |
| gpt-6.3-astra | xhigh | 27/43 (63%) | 21s |
| claude-opus-5-5 | high | 26/43 (60%) | 14s |
| claude-opus-5-5 | xhigh | 26/43 (60%) | 23s |

## Run it

Needs Python 3.10+, the `claude` and `codex` CLIs (logged in), and a Google Cloud project with BigQuery.

```sh
pip install pandas google-cloud-bigquery db-dtypes pyarrow remotezip
gcloud auth application-default login
export BQ_PROJECT=your-project

python bench.py setup    # download questions, answers and databases
python bench.py gen 8    # ask the models, 8 at a time (delete runs/ first to start over)
python bench.py score    # run the SQL and print the table
```
