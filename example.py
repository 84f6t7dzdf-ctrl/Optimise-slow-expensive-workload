"""Seed data: the support-ticket example from the three workbooks."""

# USD per million tokens. Anthropic API list prices, cached 2026-11-03 (Baseline!Pricing).
# Confirm on the Anthropic pricing page before quoting.
PRICES = {
    "Fable 5.2":  {"id": "claude-fable-5-2",  "input": 8.00, "output": 40.00, "cache_write": 10.00, "cache_read": 0.20},
    "Opus 5.5":   {"id": "claude-opus-5-5",   "input": 4.00, "output": 20.00, "cache_write": 5.00,  "cache_read": 0.20},
    "Sonnet 5.5": {"id": "claude-sonnet-5-5", "input": 2.00, "output": 10.00, "cache_write": 2.50,  "cache_read": 0.10},
    "Haiku 5.5":  {"id": "claude-haiku-5-5",  "input": 0.10, "output": 0.50,  "cache_write": 0.125, "cache_read": 0.01},
}

ASSUMPTIONS = {
    "days": 30,
    "batch_discount": 0.5,
    "latency_value": 1000,  # $/month per second of p50 saved
    "weights": {"L": 1, "M": 2, "H": 3},
}

WORKLOAD_NAME = "Support-ticket assistant (20,000 tickets / day)"

STEPS = [
    {"name": "Classify ticket", "purpose": "Route the ticket to a category and urgency", "model": "Sonnet 5.5",
     "input": 2500, "output": 60, "cached": 0, "cache_write": 0, "calls": 1, "p50": 900, "p95": 1800,
     "execution": "Sequential", "rpd": 20000},
    {"name": "Rerank retrieved docs", "purpose": "Score each of 5 retrieved KB articles for relevance", "model": "Opus 5.5",
     "input": 3500, "output": 150, "cached": 2000, "cache_write": 0, "calls": 5, "p50": 2200, "p95": 4500,
     "execution": "Parallel", "rpd": 20000},
    {"name": "Draft reply", "purpose": "Write the customer answer from ticket + top docs", "model": "Opus 5.5",
     "input": 18000, "output": 900, "cached": 6000, "cache_write": 0, "calls": 1, "p50": 11000, "p95": 19000,
     "execution": "Sequential", "rpd": 20000},
    {"name": "Quality check", "purpose": "LLM judge checks tone, accuracy and policy", "model": "Opus 5.5",
     "input": 7000, "output": 250, "cached": 0, "cache_write": 0, "calls": 1, "p50": 3500, "p95": 6500,
     "execution": "Sequential", "rpd": 20000},
    {"name": "CRM summary", "purpose": "Summarise the thread for the CRM record", "model": "Opus 5.5",
     "input": 9000, "output": 300, "cached": 0, "cache_write": 0, "calls": 1, "p50": 4000, "p95": 7000,
     "execution": "Background", "rpd": 20000},
]

# Diagnosis!Scoring: engineer's score (overrides the auto-flag) and evidence note.
# (step, lever): (your score, evidence)
DIAGNOSIS = {
    ("Classify ticket", "Model fit"): (2, "Short-output classification on Sonnet; Haiku 5.5 is ~20x cheaper per token."),
    ("Classify ticket", "Input size"): (0, "2.5k tokens is reasonable for instructions + few-shot examples."),
    ("Classify ticket", "Caching"): (1, "~2k of the prompt is static instructions/examples but nothing is cached. Low $ though."),
    ("Classify ticket", "Output size"): (0, "60 tokens, label + urgency only."),
    ("Classify ticket", "Orchestration"): (1, "Runs before retrieval but retrieval doesn't need the label."),
    ("Classify ticket", "Delivery mode"): (0, "0.9 s, user-facing but fast."),
    ("Rerank retrieved docs", "Model fit"): (3, "Relevance scoring of 5 docs on Opus; a scoring task with tiny output."),
    ("Rerank retrieved docs", "Input size"): (1, "Each call resends ticket + instructions plus one doc."),
    ("Rerank retrieved docs", "Caching"): (1, "57% cached already; per-doc part is unique."),
    ("Rerank retrieved docs", "Output size"): (1, "150 tokens of explanation per doc when only a score is used."),
    ("Rerank retrieved docs", "Orchestration"): (2, "5 separate calls that share the same prefix."),
    ("Rerank retrieved docs", "Delivery mode"): (0, "Parallel fan-out, 2.2 s."),
    ("Draft reply", "Model fit"): (1, "Opus is reasonable for the customer-facing answer; Sonnet 5.5 may pass."),
    ("Draft reply", "Input size"): (3, "18k input: all 5 reranked docs plus full thread history."),
    ("Draft reply", "Caching"): (2, "Only 33% cached; policy/system prompt is stable but KB docs placed before it."),
    ("Draft reply", "Output size"): (1, "900 tokens; replies could be ~400."),
    ("Draft reply", "Orchestration"): (0, "Single call, necessarily after rerank."),
    ("Draft reply", "Delivery mode"): (2, "User waits 11 s p50 / 19 s p95 for the full reply with no streaming."),
    ("Quality check", "Model fit"): (2, "Pass/fail judge on Opus."),
    ("Quality check", "Input size"): (1, "7k input: full draft + rubric + ticket."),
    ("Quality check", "Caching"): (3, "Rubric (~5k tokens) is identical every call and 0% cached."),
    ("Quality check", "Output size"): (1, "250 tokens of commentary; only pass/fail is used."),
    ("Quality check", "Orchestration"): (2, "Adds 3.5 s sequentially after the draft."),
    ("Quality check", "Delivery mode"): (1, "Blocks the user-facing response."),
    ("CRM summary", "Model fit"): (3, "Plain summarisation on Opus; classic Haiku task."),
    ("CRM summary", "Input size"): (2, "Resends the full 9k-token thread."),
    ("CRM summary", "Caching"): (2, "Thread content overlaps the draft prompt but isn't cached."),
    ("CRM summary", "Output size"): (0, "300 tokens, appropriate."),
    ("CRM summary", "Orchestration"): (0, "Already off the critical path."),
    ("CRM summary", "Delivery mode"): (3, "Nobody waits for it, yet runs real-time at full price."),
}


def _fix(id, step, lever, fix, in_plan, conf, effort, risk, notes="", **changes):
    base = {"id": id, "in_plan": in_plan, "step": step, "lever": lever, "fix": fix,
            "model": None, "input": None, "cached_share": None, "output": None, "calls": None,
            "p50": None, "execution": None, "batch": False, "extra_ms": None,
            "confidence": conf, "effort": effort, "risk": risk, "notes": notes, "source": "Workbook"}
    base.update(changes)
    return base


# Optimise!Fixes: 18 candidate fixes. Blank change fields = unchanged.
FIXES = [
    _fix("F01", "Quality check", "Caching", "Cache the rubric prefix (identical every call)", True, 0.9, "L", "L",
         "Check cache_read_input_tokens > 0 in usage logs.", cached_share=0.7),
    _fix("F02", "Draft reply", "Caching", "Reorder prompt: system + policy first, cache_control after it; docs + ticket after",
         True, 0.8, "L", "L", "Confirm cache hit rate; output must be unchanged.", cached_share=0.55, p50=10000),
    _fix("F03", "Draft reply", "Input size", "Send top 2 docs (not 5) and a summary of thread history", True, 0.7, "M", "M",
         "Eval answer accuracy; watch for missing context.", input=9000, p50=9000),
    _fix("F04", "Draft reply", "Delivery mode", "Stream the reply to the agent UI", True, 0.95, "L", "L",
         "Perceived wait drops to ~1.5 s to first token; total time unchanged.", extra_ms=9500),
    _fix("F05", "Draft reply", "Output size", "Length guidance (~450 tokens) and lower effort", True, 0.7, "L", "M",
         "Eval completeness and tone of shorter replies.", output=450, p50=6000),
    _fix("F06", "Draft reply", "Model fit", "Use Sonnet 5.5 for drafting", False, 0.5, "M", "H",
         "Customer-facing: needs A/B eval vs Opus before including.", model="Sonnet 5.5", p50=7000),
    _fix("F07", "Rerank retrieved docs", "Model fit", "Move reranking to Haiku 5.5", True, 0.7, "L", "M",
         "Compare ranking against Opus on 200 tickets (recall@2).", model="Haiku 5.5", p50=900),
    _fix("F08", "Rerank retrieved docs", "Orchestration", "Score all 5 docs in one call instead of 5", True, 0.75, "M", "M",
         "Check per-doc scores stay consistent.", input=9500, output=100, calls=1, p50=2500, execution="Sequential"),
    _fix("F09", "Rerank retrieved docs", "Output size", "Structured output: {doc_id, score} only", True, 0.9, "L", "L",
         "Downstream only reads the score.", output=30),
    _fix("F10", "Quality check", "Model fit", "Run the judge on Sonnet 5.5", True, 0.7, "L", "M",
         "Calibrate judge vs human labels (agreement > 90%).", model="Sonnet 5.5", p50=2500),
    _fix("F11", "Quality check", "Output size", "Structured output: {pass, reason_code}", True, 0.9, "L", "L",
         "", output=40, p50=3000),
    _fix("F12", "Quality check", "Orchestration", "Fold checks into the draft prompt and drop the step", False, 0.5, "M", "H",
         "Loses independent check; only if eval shows no quality drop.", calls=0),
    _fix("F13", "CRM summary", "Delivery mode", "Send CRM summaries through the Batch API (50% off)", True, 0.95, "L", "L",
         "CRM record can lag up to 24 h; confirm with ops.", execution="Background", batch=True),
    _fix("F14", "CRM summary", "Model fit", "Summarise with Haiku 5.5", True, 0.8, "L", "M",
         "Spot-check 50 summaries.", model="Haiku 5.5"),
    _fix("F15", "CRM summary", "Input size", "Summarise from the draft step's thread summary, not the full thread", True, 0.6, "M", "M",
         "Depends on F03 producing a history summary.", input=3000),
    _fix("F16", "Classify ticket", "Model fit", "Classify with Haiku 5.5", True, 0.8, "L", "L",
         "Eval on 200 labelled tickets (accuracy within 1 pt).", model="Haiku 5.5", p50=500),
    _fix("F17", "Classify ticket", "Orchestration", "Run classify in parallel with retrieval and rerank", True, 0.85, "L", "L",
         "Takes it off the critical path; label needed only at the draft step.", execution="Background"),
    _fix("F18", "Classify ticket", "Caching", "Cache the instructions + examples prefix", True, 0.6, "L", "L",
         "Prefix may be below the model's minimum cacheable length.", cached_share=0.8),
]

# Offline fallback: one cached "Suggest fixes" answer per example step, shown when
# no API key is set or the API call fails, so the demo never breaks.
FIXTURE_SUGGESTIONS = {
    "Classify ticket": [
        {"lever": "Output size", "fix": "Return {category, urgency} as enum JSON via structured outputs",
         "output": 15, "confidence": 0.9, "effort": "L", "risk": "L",
         "rationale": "Downstream only reads two labels; enums remove any free text."}],
    "Rerank retrieved docs": [
        {"lever": "Input size", "fix": "Send a 300-token excerpt per doc instead of the full article",
         "input": 2000, "confidence": 0.7, "effort": "L", "risk": "M",
         "rationale": "Relevance can be judged from title + first paragraph."}],
    "Draft reply": [
        {"lever": "Caching", "fix": "Cache the top-50 KB articles as a shared prefix after the policy block",
         "cached_share": 0.75, "p50": 9500, "confidence": 0.6, "effort": "M", "risk": "L",
         "rationale": "Most tickets hit the same few articles; a stable docs prefix can be cached."}],
    "Quality check": [
        {"lever": "Input size", "fix": "Send only the draft + relevant policy excerpt, not the full ticket thread",
         "input": 4000, "p50": 2800, "confidence": 0.7, "effort": "L", "risk": "M",
         "rationale": "The judge needs the reply and the rules, not the full history."}],
    "CRM summary": [
        {"lever": "Output size", "fix": "Write structured CRM fields instead of a prose summary",
         "output": 120, "confidence": 0.85, "effort": "L", "risk": "L",
         "rationale": "The CRM stores fields; prose is reformatted anyway."}],
}
