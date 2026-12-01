# Workload Optimiser

A Streamlit app that profiles a multi-step Claude workload, shows where its cost and latency go, and ranks
concrete fixes with their $ and latency savings. It follows **Measure → Diagnose → Optimise → Summary**, and it
loads a 5-step support-ticket pipeline by default.

On the example it reproduces the workbooks exactly: **$116,880 → $19,249 / month (−84%)**, **p50 17.6 s → 9.4 s**,
9 → 5 LLM calls per request, 16 fixes in plan (9 quick wins), 2 held back.

Claude handles the judgement and code handles every number. The one live Claude call ("Suggest fixes" on the
Optimise tab) returns structured changes (model, tokens, cache share, calls, execution, batch), and the engine
prices and ranks them. Claude never returns a dollar figure.

## Run it

```bash
pip install -r requirements.txt
streamlit run app.py
pytest -q          # golden tests against the workbook figures
```

## Claude API key (optional)

The app works fully without a key. If no key is set, or the call fails, "Suggest fixes" shows a cached example answer.

* **Streamlit Community Cloud:** go to App settings, then Secrets, and add
  `ANTHROPIC_API_KEY = "sk-ant-..."`
* **Local:** copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml`, or export `ANTHROPIC_API_KEY`.

## Files

| File | What it does |
|---|---|
| `app.py` | Streamlit UI: four tabs plus a sidebar for assumptions and prices |
| `engine.py` | Pure, deterministic maths ported from the Baseline, Diagnosis and Optimise workbooks |
| `example.py` | Seed data: prices, the 5 steps, diagnosis scores and evidence, 18 fixes, offline fixture |
| `claude_client.py` | The "Suggest fixes" call (Claude Opus 5.5, structured output, cached system prompt) |
| `test_engine.py` | Golden tests: $116,880, 17.6 s, auto-flags, Priority $, fix priorities, $19,249 and 9.4 s |

## The maths

* **Cost per call** = (uncached input × input price + cache reads × read price + cache writes × write price
  + output × output price) / 1M. Batch API = × (1 − 50%).
* **Monthly** = cost/call × calls/request × requests/day × 30.
* **Critical path:** Sequential steps add p50 × calls, a Parallel fan-out counts once, and Background counts 0.
  p95 is the sum of step p95s, which is a conservative upper bound.
* **Diagnose auto-flags** (Diagnosis workbook rules):
  * Model fit = tier (Fable 3, Opus 2, Sonnet 1, Haiku 0) +1 if output ≤ 300 tokens, otherwise −1, capped 0–3.
  * Input size: >15k = 3, >8k = 2, >4k = 1.
  * Caching (input ≥ 1,024): cached share <10% = 3, <40% = 2, <70% = 1.
  * Output size: >1,500 = 3, >800 = 2, >400 = 1.
  * Orchestration: Sequential with ≥3 calls = 3, Sequential with 2 = 2; Parallel with ≥3 = 2, Parallel with 2 = 1.
  * Delivery mode: Background = 3, else p50 >8 s = 2, >4 s = 1.
  * The engineer's score overrides any of these. Priority $ = final ÷ 3 × step monthly cost.
* **Fix priority** = (value × confidence) ÷ (effort × quality risk), with L/M/H = 1/2/3, and
  value = $ saving + latency saving (s) × $1,000/month. A quick win is effort L and risk L.
* **Projection** applies every in-plan fix. Where fixes overlap on a field, the best value wins (min tokens,
  calls and p50, max cache share, first model and execution), so nothing is double-counted.

Prices are Anthropic API list prices cached 2026-11-03. You can edit them in the sidebar; confirm them before quoting.
