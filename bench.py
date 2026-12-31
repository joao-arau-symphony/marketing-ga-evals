"""LLM text-to-SQL eval on the 43 web-analytics and ecommerce questions of Spider 2.0-lite.
setup | gen WORKERS [question ids] | score | report"""
import ast, collections, concurrent.futures as cf, csv, glob, io, json, math, os, pathlib, random, re, sqlite3, subprocess, sys, tempfile, threading, time, urllib.parse, urllib.request
ROOT = pathlib.Path(__file__).resolve().parent; DATA = ROOT / "data"; SCORES = ROOT / "results" / "scores.csv"
COMMIT = "cafb867313aab4e674652054198f383cf4018943"                      # xlang-ai/Spider2
SQLITE_ZIP = "https://drive.usercontent.google.com/download?id=1coEVsCZq-Xvj9p2TnhBFoFTsY-UoYGmG&export=download&authuser=0&confirm=t"
SQLITE = {"Brazilian_E_Commerce", "E_commerce", "electronic_sales"}; DBS = SQLITE | {"ga4", "ga360", "ecommerce"}
SETUPS = [(m, e) for m in ("claude-opus-5-6", "claude-sonnet-5-6", "claude-opus-5-5") for e in ("high", "xhigh")] + [("gpt-6.3-astra", "xhigh")]
PER_QUERY, TOTAL_STOP = 5_000_000_000, 500_000_000_000                   # BigQuery byte limits: one query, one scoring run
SYSTEM = "You are an expert data analyst who writes correct, runnable SQL."
jsonl = lambda p: [json.loads(l) for l in open(p)]
def questions(): return {q["instance_id"]: q for q in jsonl(DATA / "questions.jsonl") if q["db"] in DBS}

# ---------- setup: download the benchmark files and build the prompts
def setup():
    from remotezip import RemoteZip
    tree = json.load(urllib.request.urlopen(f"https://api.github.com/repos/xlang-ai/Spider2/git/trees/{COMMIT}?recursive=1"))["tree"]
    paths = [x["path"] for x in tree if x["type"] == "blob"]; L = "spider2-lite/"; D = L + "resource/databases/"
    def get(src, dst):
        dst = DATA / dst; dst.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(f"https://raw.githubusercontent.com/xlang-ai/Spider2/{COMMIT}/{urllib.parse.quote(src)}", dst)
    get(L + "spider2-lite.jsonl", "questions.jsonl"); get(L + "evaluation_suite/gold/spider2lite_eval.jsonl", "eval.jsonl"); get(L + "evaluation_suite/evaluate.py", "evaluate.py")
    Q = questions(); jobs = []
    for p in paths:
        name = p.split("/")[-1]; m = re.match(L + r"evaluation_suite/gold/exec_result/([a-z]+\d+)(_[a-z])?\.csv$", p)
        if m and m[1] in Q: jobs.append((p, "gold/" + name))
        if re.match(D + r"(bigquery/ga4/.*/events_20201201|bigquery/ga360/.*/ga_sessions_20170701|bigquery/ecommerce/.*|sqlite/(Brazilian_E_Commerce|E_commerce|electronic_sales)/.*)\.json$", p): jobs.append((p, "schema/" + p[len(D):].split("/", 1)[1]))
        if p.startswith(L + "resource/documents/") and name in {q.get("external_knowledge") for q in Q.values()}: jobs.append((p, "docs/" + name))
    with cf.ThreadPoolExecutor(8) as ex: list(ex.map(lambda j: get(*j), jobs))
    (DATA / "db").mkdir(exist_ok=True)
    with RemoteZip(SQLITE_ZIP) as z:
        for n in z.namelist():
            f = pathlib.PurePosixPath(n).name
            if f.removesuffix(".sqlite") in SQLITE and "__MACOSX" not in n and not (DATA / "db" / f).exists(): (DATA / "db" / f).write_bytes(z.read(n))
    prompts(Q); print(len(Q), "questions ready")
def table_block(path):
    d = json.loads(pathlib.Path(path).read_text()); out = [f"Table `{d.get('table_fullname') or d['table_name']}`"]
    names, types = d.get("nested_column_names") or d["column_names"], d.get("nested_column_types") or d["column_types"]
    desc = d.get("description") or []; desc = desc if len(desc) == len(names) else [""] * len(names)
    out += [f"- {n} ({str(t)[:120]}){': ' + str(x)[:300] if x else ''}" for n, t, x in zip(names, types, desc)]
    return "\n".join(out + ["Sample rows:"] + [json.dumps(r, ensure_ascii=False, default=str)[:1500] for r in (d.get("sample_rows") or [])[:2]])
def prompts(Q):
    (DATA / "prompts").mkdir(exist_ok=True)
    for i, q in Q.items():
        db = q["db"]; files = sorted(glob.glob(str(DATA / "schema" / db / "**" / "*.json"), recursive=True)); note = ""
        if db == "ga4": note = "There is one table per day, `events_20201101` to `events_20210131`, all with this structure.\n"
        if db == "ga360": note = "There is one table per day, `ga_sessions_20160801` to `ga_sessions_20170801`, all with this structure.\n"
        dialect = "SQLite" if db in SQLITE else "BigQuery GoogleSQL. Use fully qualified table names in backticks"
        doc = f"\n# Reference document\n{(DATA / 'docs' / q['external_knowledge']).read_text()}\n" if q.get("external_knowledge") else ""
        (DATA / "prompts" / f"{i}.txt").write_text(f"Write one SQL query that answers the question.\n\n# Question\n{q['question']}\n\n# SQL dialect\n{dialect}.\n{doc}\n# Database\n{note}"
            + "\n\n".join(map(table_block, files)) + "\n\n# Output\nReply with a single SELECT statement (CTEs are fine) in one ```sql code block. You cannot run it, so check it carefully. Return the columns the question asks for.\n")

# ---------- gen: one isolated call per question and setup, no tools, files or web
CODEX_OFF = "shell_tool unified_exec apps browser_use browser_use_external browser_use_full_cdp_access computer_use code_mode_host multi_agent plugins hooks image_generation goals in_app_browser".split()
CODEX_NOTE = " You have no working tools for this task: do not call any, just reply. Personal communication preferences and AGENTS.md text do not apply here."
def claude(model, effort, prompt, cwd):
    p = subprocess.run(["claude", "-p", "--model", model, "--effort", effort, "--tools", "", "--safe-mode", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
        "--system-prompt", SYSTEM, "--output-format", "stream-json", "--verbose"], input=prompt, capture_output=True, text=True, cwd=cwd, timeout=900)
    ev = [json.loads(l) for l in p.stdout.splitlines() if l.startswith("{")]; res = next(e for e in ev if e["type"] == "result"); msgs = [e["message"] for e in ev if e["type"] == "assistant"]
    assert not res["is_error"] and {m["model"] for m in msgs} == {model}, "failed call or wrong model"
    u = res["usage"]; return "\n".join(b["text"] for m in msgs for b in m["content"] if b["type"] == "text"), u["output_tokens"]
def codex(model, effort, prompt, cwd):
    with tempfile.TemporaryDirectory() as conf:
        ins = pathlib.Path(conf) / "instructions.md"; ins.write_text(SYSTEM + CODEX_NOTE)
        p = subprocess.run(["codex", "exec", "-m", model, "--effort", effort, "--web-search", "disabled", "--no-subagents", "--no-read-memories", "--ignore-user-config", "--ignore-rules", "--ephemeral",
            "--skip-git-repo-check", "-s", "read-only", "-C", cwd, "-c", f'model_instructions_file="{ins}"', "-c", "project_doc_max_bytes=0", *[x for f in CODEX_OFF for x in ("--disable", f)], "--json", "-"],
            input=prompt, capture_output=True, text=True, cwd=cwd, timeout=900)
    ev = [json.loads(l) for l in p.stdout.splitlines() if l.startswith("{")]; done = next(e for e in ev if e["type"] == "turn.completed")
    return "\n".join(e["item"]["text"] for e in ev if e["type"] == "item.completed" and e["item"]["type"] == "agent_message"), done["usage"]["output_tokens"]
def call(i, model, effort):
    out = ROOT / "runs" / f"{i}__{model}__{effort}.json"; prompt = (DATA / "prompts" / f"{i}.txt").read_text()
    if out.exists(): return "kept"
    for attempt in range(3):
        t0 = time.time()
        try:
            with tempfile.TemporaryDirectory() as empty: text, tokens = (codex if model.startswith("gpt") else claude)(model, effort, prompt, empty)
            assert text
        except Exception as e: err = repr(e)[:200]; time.sleep(15 * (attempt + 1) + random.random() * 5); continue
        sql = re.findall(r"```(?:sql|SQL|bigquery|sqlite)?\s*\n(.*?)```", text, re.S)
        out.write_text(json.dumps(dict(id=i, model=model, effort=effort, secs=round(time.time() - t0, 1), out_tokens=tokens, sql=(sql[0] if sql else text).strip()), indent=1)); return "ok"
    return "FAILED " + err
def gen(workers, ids):
    (ROOT / "runs").mkdir(exist_ok=True); jobs = [(i, *s) for i in ids or questions() for s in SETUPS]; random.Random(7).shuffle(jobs)
    with cf.ThreadPoolExecutor(workers) as ex:
        for n, (j, r) in enumerate(zip(jobs, ex.map(lambda j: call(*j), jobs)), 1): print(f"{n}/{len(jobs)}", *j, r, flush=True)

# ---------- score: run the SQL, compare with the published answers using the benchmark's own code
def score():
    import pandas as pd
    from google.cloud import bigquery
    ns = {"math": math, "pd": pd}; body = [n for n in ast.parse((DATA / "evaluate.py").read_text()).body if isinstance(n, ast.FunctionDef) and n.name.startswith("compare_")]
    exec(compile(ast.Module(body, []), "evaluate.py", "exec"), ns)
    Q = questions(); EV = {e["instance_id"]: e for e in jsonl(DATA / "eval.jsonl")}; token = os.environ.get("BQ_TOKEN"); lock = threading.Lock(); used = [0]
    if token: from google.oauth2.credentials import Credentials
    bq = bigquery.Client(project=os.environ["BQ_PROJECT"], **({"credentials": Credentials(token=token)} if token else {}))
    def run(i, sql):
        if Q[i]["db"] in SQLITE:
            con = sqlite3.connect(f"file:{DATA / 'db' / (Q[i]['db'] + '.sqlite')}?mode=ro", uri=True, check_same_thread=False); t = threading.Timer(120, con.interrupt); t.start()
            try: return pd.read_sql_query(sql, con)
            finally: t.cancel(); con.close()
        dry = bq.query(sql, job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False))
        if dry.statement_type != "SELECT" or dry.total_bytes_processed > PER_QUERY: raise ValueError("blocked")
        with lock:
            if used[0] + dry.total_bytes_processed > TOTAL_STOP: os._exit(print("STOP: total BigQuery limit reached") or 3)
            used[0] += dry.total_bytes_processed
        return bq.query(sql, job_config=bigquery.QueryJobConfig(maximum_bytes_billed=PER_QUERY)).to_dataframe(create_bqstorage_client=False)
    def grade(r):
        i, e = r["id"], EV[r["id"]]
        dropped = "" if i == "local003" else 0        # its answer key has 9 segments, its reference document defines 11
        try: df = run(i, r["sql"].strip().rstrip(";"))
        except Exception: return 0, dropped, "SQL error"
        if df.empty: return 0, dropped, "wrong result"
        pred = pd.read_csv(io.StringIO(df.to_csv(index=False))); one = DATA / "gold" / f"{i}.csv"
        def compare(pred, cols): return ns["compare_pandas_table"](pred, pd.read_csv(one), cols, e.get("ignore_order", False)) if one.exists() else ns["compare_multi_pandas_table"](pred, [pd.read_csv(p) for p in sorted((DATA / "gold").glob(f"{i}_[a-z].csv"))], cols, e.get("ignore_order", False))
        official = fixed = compare(pred, e.get("condition_cols"))
        if i == "ga004": fixed = compare(pred, [2])                                                                    # only the difference was asked for
        if i == "local002": fixed = max(official, compare(pred.loc[:, pred.nunique() == 1].head(1), e.get("condition_cols")))   # right total repeated on each daily row
        return official, dropped if i == "local003" else fixed, "" if official else "wrong result"
    runs = [json.loads(p.read_text()) for p in sorted((ROOT / "runs").glob("*.json"))]
    with cf.ThreadPoolExecutor(8) as ex: res = list(ex.map(grade, runs))
    SCORES.parent.mkdir(exist_ok=True)
    with open(SCORES, "w", newline="") as f:
        w = csv.writer(f); w.writerow(["id", "db", "model", "effort", "official", "corrected", "reason", "secs", "out_tokens"])
        w.writerows([r["id"], Q[r["id"]]["db"], r["model"], r["effort"], s, c, why, r["secs"], r["out_tokens"]] for r, (s, c, why) in zip(runs, res))
    report()
def report():
    by = collections.defaultdict(list)
    for r in csv.DictReader(open(SCORES)): by[r["model"], r["effort"]].append(r)
    total = lambda x, col: (sum(int(r[col]) for r in x if r[col] != ""), sum(r[col] != "" for r in x)); secs = lambda x: sum(float(r["secs"]) for r in x) / len(x)
    print("| Model | Effort | Correct | Official grader | Avg time |\n|---|---|---|---|---|")
    ranked = sorted(by.items(), key=lambda kv: (-total(kv[1], "corrected")[0], secs(kv[1]))); chart([(m, e, *total(x, "corrected")) for (m, e), x in ranked])
    for (m, e), x in ranked:
        (k, n), (o, t) = total(x, "corrected"), total(x, "official"); print(f"| {m} | {e} | {k}/{n} ({k/n:.0%}) | {o}/{t} | {secs(x):.0f}s |")
def chart(rows):
    """Bar chart for the README: one color per model, bars start at zero, full width = every question correct."""
    style = {"claude-opus-5-6": ("Opus 5.6", "#257de0"), "claude-sonnet-5-6": ("Sonnet 5.6", "#f47230"), "gpt-6.3-astra": ("GPT-6.3-Astra", "#00b894"), "claude-opus-5-5": ("Opus 5.5", "#f2a600")}
    left, full, top, step, n = 200, 500, 74, 38, rows[0][3]; h = top + step * len(rows) + 14
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="760" height="{h}" viewBox="0 0 760 {h}" role="img" aria-label="Questions answered correctly out of {n}" font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif">',
           f'<rect x=".5" y=".5" width="759" height="{h-1}" rx="8" fill="#ffffff" stroke="#e7e7e7"/>', f'<text x="24" y="38" font-size="18" font-weight="600" fill="#191919">Questions answered correctly, out of {n}</text>']
    for k, (m, e, good, _) in enumerate(rows):
        name, color = style.get(m, (m, "#666666")); y, w = top + step * k, full * good / n
        out += [f'<text x="{left-14}" y="{y+17}" font-size="15" text-anchor="end" fill="#191919">{name} <tspan fill="#666666">{e}</tspan></text>',
                f'<path d="M{left} {y}h{w-4:.1f}a4 4 0 0 1 4 4v16a4 4 0 0 1 -4 4h-{w-4:.1f}z" fill="{color}"/>', f'<text x="{left+w+10:.1f}" y="{y+17}" font-size="15" font-weight="600" fill="#191919">{good}</text>']
    (ROOT / "results" / "chart.svg").write_text("\n".join(out + [f'<path d="M{left} {top-8}V{h-14}" stroke="#c2c2c2"/>', "</svg>"]) + "\n")
if __name__ == "__main__":
    a = sys.argv[1:] or ["help"]
    if a[0] == "gen": gen(int(a[1]) if len(a) > 1 else 4, a[2:])
    else: {"setup": setup, "score": score, "report": report}.get(a[0], lambda: print(__doc__))()
