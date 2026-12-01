"""Deterministic calculation engine for the Workload Optimiser.

Every $ and ms figure in the app comes from these pure functions, ported from
the three workbooks (LLM_Workload_Baseline / _Diagnosis / _Optimise.xlsx).
Claude never produces a number: it proposes structured changes and this code
prices them.
"""

from __future__ import annotations

import math

LEVERS = ["Model fit", "Input size", "Caching", "Output size", "Orchestration", "Delivery mode"]
EXECUTIONS = ["Sequential", "Parallel", "Background"]
LMH = ["L", "M", "H"]


def _num(x, default=0.0) -> float:
    """Coerce a cell to float; blanks/NaN -> default."""
    if x is None:
        return default
    try:
        f = float(x)
    except (TypeError, ValueError):
        return default
    return default if math.isnan(f) else f


def _blank(x) -> bool:
    if x is None:
        return True
    if isinstance(x, str):
        return x.strip() == ""
    try:
        return math.isnan(float(x))
    except (TypeError, ValueError):
        return False


# ---------------------------------------------------------------------------
# Measure (Baseline workbook)
# ---------------------------------------------------------------------------

def cost_per_call(model, input_t, output_t, cached_t, cache_write_t, prices, batch=False, batch_discount=0.5) -> float:
    """$ per call. Baseline!M: uncached input at input price, cache reads at
    read price, cache writes at write price, output at output price."""
    p = prices[model]
    uncached = max(input_t - cached_t - cache_write_t, 0)
    cost = (uncached * p["input"] + cached_t * p["cache_read"] + cache_write_t * p["cache_write"]
            + output_t * p["output"]) / 1_000_000
    return cost * (1 - batch_discount) if batch else cost


def critical_path_ms(p50, calls, execution) -> float:
    """Baseline!Q / Projection!Y: Background or 0 calls = 0, Sequential = p50 x calls,
    Parallel fan-out counts once at its own p50."""
    if execution == "Background" or calls == 0:
        return 0.0
    if execution == "Sequential":
        return p50 * calls
    return p50


def measure_step(s: dict, prices: dict, days: int = 30) -> dict:
    cpc = cost_per_call(s["model"], _num(s["input"]), _num(s["output"]), _num(s["cached"]),
                        _num(s.get("cache_write")), prices)
    calls = _num(s["calls"])
    cpr = cpc * calls
    return {
        "cost_per_call": cpc,
        "cost_per_request": cpr,
        "monthly": cpr * _num(s["rpd"]) * days,
        "cp_p50": critical_path_ms(_num(s["p50"]), calls, s["execution"]),
        "cp_p95": critical_path_ms(_num(s["p95"]), calls, s["execution"]),
    }


def measure(steps: list[dict], prices: dict, days: int = 30) -> dict:
    rows = []
    for s in steps:
        m = measure_step(s, prices, days)
        rows.append({**s, **m})
    tot_month = sum(r["monthly"] for r in rows)
    tot_p50 = sum(r["cp_p50"] for r in rows)
    tot_in = sum(_num(r["input"]) * _num(r["calls"]) for r in rows)
    tot_cached = sum(_num(r["cached"]) * _num(r["calls"]) for r in rows)
    for r in rows:
        r["cost_share"] = r["monthly"] / tot_month if tot_month else 0
        r["latency_share"] = r["cp_p50"] / tot_p50 if tot_p50 else 0
    return {
        "rows": rows,
        "cost_per_request": sum(r["cost_per_request"] for r in rows),
        "monthly": tot_month,
        "p50_ms": tot_p50,
        "p95_ms": sum(r["cp_p95"] for r in rows),
        "calls": sum(_num(r["calls"]) for r in rows),
        "cache_share": tot_cached / tot_in if tot_in else 0,
    }


# ---------------------------------------------------------------------------
# Diagnose (Diagnosis workbook, Signals sheet auto-flag rules)
# ---------------------------------------------------------------------------

TIER = {"Fable 5.2": 3, "Opus 5.5": 2, "Sonnet 5.5": 1, "Haiku 5.5": 0}


def auto_scores(s: dict) -> dict:
    """Rule-based 0-3 score per lever, exactly as Diagnosis!Signals J:O."""
    inp, out, cached = _num(s["input"]), _num(s["output"]), _num(s["cached"])
    calls, p50, ex = _num(s["calls"]), _num(s["p50"]), s["execution"]
    tier = TIER.get(s["model"], 0)

    model_fit = max(0, min(3, tier + 1 if out <= 300 else tier - 1))
    input_size = 3 if inp > 15000 else 2 if inp > 8000 else 1 if inp > 4000 else 0
    if inp < 1024:
        caching = 0
    else:
        share = cached / inp
        caching = 3 if share < 0.1 else 2 if share < 0.4 else 1 if share < 0.7 else 0
    output_size = 3 if out > 1500 else 2 if out > 800 else 1 if out > 400 else 0
    if ex == "Sequential":
        orch = 3 if calls >= 3 else 2 if calls == 2 else 0
    elif ex == "Parallel":
        orch = 2 if calls >= 3 else 1 if calls == 2 else 0
    else:
        orch = 0
    delivery = 3 if ex == "Background" else 2 if p50 > 8000 else 1 if p50 > 4000 else 0
    return dict(zip(LEVERS, [model_fit, input_size, caching, output_size, orch, delivery]))


def signal_text(s: dict, lever: str) -> str:
    inp, out, cached = _num(s["input"]), _num(s["output"]), _num(s["cached"])
    if lever == "Model fit":
        return f"{s['model']}, {out:,.0f} output tokens"
    if lever == "Input size":
        return f"{inp:,.0f} input tokens / call"
    if lever == "Caching":
        return "no input" if inp == 0 else f"{cached / inp:.0%} of input cached"
    if lever == "Output size":
        return f"{out:,.0f} output tokens / call"
    if lever == "Orchestration":
        return f"{_num(s['calls']):.0f} call(s), {s['execution']}"
    return f"{s['execution']}, p50 {_num(s['p50']):,.0f} ms"


def diagnose(steps: list[dict], prices: dict, overrides: dict, days: int = 30) -> list[dict]:
    """One row per step x lever. overrides: {(step, lever): score}.
    Final score = override if set, else rule score. Priority $ = final / 3 x step monthly cost."""
    rows = []
    for s in steps:
        monthly = measure_step(s, prices, days)["monthly"]
        auto = auto_scores(s)
        for lever in LEVERS:
            ov = overrides.get((s["name"], lever))
            final = int(ov) if not _blank(ov) else auto[lever]
            rows.append({
                "Step": s["name"], "Lever": lever, "Signal": signal_text(s, lever),
                "Auto score": auto[lever], "Your score": None if _blank(ov) else int(ov),
                "Final score": final, "Step $/month": monthly,
                "Priority $/month": final / 3 * monthly,
            })
    return rows


# ---------------------------------------------------------------------------
# Optimise (Optimise workbook, Fixes + Projection sheets)
# ---------------------------------------------------------------------------

FIX_FIELDS = ["model", "input", "cached_share", "output", "calls", "p50", "execution"]


def _state(s: dict) -> dict:
    inp = _num(s["input"])
    return {
        "model": s["model"], "input": inp,
        "cached_share": _num(s["cached"]) / inp if inp else 0.0,
        "output": _num(s["output"]), "calls": _num(s["calls"]),
        "p50": _num(s["p50"]), "execution": s["execution"],
    }


def _state_cost_monthly(st: dict, s: dict, prices: dict, batch: bool, days: int, batch_discount: float) -> float:
    cached = st["input"] * st["cached_share"]
    cpc = cost_per_call(st["model"], st["input"], st["output"], cached, _num(s.get("cache_write")),
                        prices, batch, batch_discount)
    return cpc * st["calls"] * _num(s["rpd"]) * days


def apply_fix(st: dict, f: dict) -> dict:
    """A fix sets only the fields it changes (blank = unchanged)."""
    new = dict(st)
    for k in FIX_FIELDS:
        v = f.get(k)
        if not _blank(v):
            new[k] = v if k in ("model", "execution") else _num(v)
    return new


def weight(lmh, weights) -> float:
    return weights.get(lmh, 0)


def evaluate_fix(f: dict, steps_by_name: dict, prices: dict, a: dict) -> dict | None:
    """Price one fix on its own against the current step (Fixes!S:Z)."""
    s = steps_by_name.get(f["step"])
    if s is None or (not _blank(f.get("model")) and f["model"] not in prices):
        return None
    now_state = _state(s)
    fixed = apply_fix(now_state, f)
    batch = bool(f.get("batch"))
    now = _state_cost_monthly(now_state, s, prices, False, a["days"], a["batch_discount"])
    with_fix = _state_cost_monthly(fixed, s, prices, batch, a["days"], a["batch_discount"])
    lat_now = critical_path_ms(now_state["p50"], now_state["calls"], now_state["execution"])
    lat_fix = critical_path_ms(fixed["p50"], fixed["calls"], fixed["execution"])
    lat_saving = lat_now - lat_fix + _num(f.get("extra_ms"))
    saving = now - with_fix
    value = saving + lat_saving / 1000 * a["latency_value"]
    w = a["weights"]
    eff, risk = f.get("effort"), f.get("risk")
    if eff in w and risk in w:
        priority = value * _num(f.get("confidence")) / (w[eff] * w[risk])
    else:
        priority = 0.0
    return {
        "now": now, "with_fix": with_fix, "saving": saving,
        "lat_now": lat_now, "lat_fix": lat_fix, "lat_saving": lat_saving,
        "value": value, "priority": priority,
        "quick_win": eff == "L" and risk == "L",
    }


def rank_fixes(fixes: list[dict], steps: list[dict], prices: dict, a: dict) -> list[dict]:
    by_name = {s["name"]: s for s in steps}
    out = []
    for i, f in enumerate(fixes):
        ev = evaluate_fix(f, by_name, prices, a)
        if ev is None:
            continue
        out.append({**f, **ev, "_order": i})
    out.sort(key=lambda r: (-r["priority"], r["_order"]))
    for rank, r in enumerate(out, 1):
        r["rank"] = rank
    return out


def project(steps: list[dict], fixes: list[dict], prices: dict, a: dict) -> dict:
    """Apply every in-plan fix. Where several fixes change the same field on a step
    the best value wins (fewest tokens/calls, lowest p50, highest cache share;
    first listed model/execution), so savings are never double-counted."""
    rows = []
    for s in steps:
        now = _state(s)
        plan = [f for f in fixes if f.get("in_plan") and f["step"] == s["name"]]
        after = dict(now)
        for k, best in (("input", min), ("output", min), ("calls", min), ("p50", min), ("cached_share", max)):
            vals = [_num(f[k]) for f in plan if not _blank(f.get(k))]
            if vals:
                after[k] = best(vals)
        for k in ("model", "execution"):
            vals = [f[k] for f in plan if not _blank(f.get(k))]
            if vals and (k != "model" or vals[0] in prices):
                after[k] = vals[0]
        batch = any(bool(f.get("batch")) for f in plan)
        before_m = _state_cost_monthly(now, s, prices, False, a["days"], a["batch_discount"])
        after_m = _state_cost_monthly(after, s, prices, batch, a["days"], a["batch_discount"])
        rpd_days = _num(s["rpd"]) * a["days"]
        rows.append({
            "Step": s["name"],
            "Model": now["model"], "Model after": after["model"],
            "Input after": after["input"], "Cached share after": after["cached_share"],
            "Output after": after["output"], "Calls before": now["calls"], "Calls after": after["calls"],
            "Execution after": after["execution"], "Batch": "Y" if batch else "N",
            "Cost/request before": before_m / rpd_days if rpd_days else 0,
            "Cost/request after": after_m / rpd_days if rpd_days else 0,
            "Monthly before": before_m, "Monthly after": after_m,
            "Monthly saving": before_m - after_m,
            "p50 before (ms)": critical_path_ms(now["p50"], now["calls"], now["execution"]),
            "p50 after (ms)": critical_path_ms(after["p50"], after["calls"], after["execution"]),
            "Fixes applied": len(plan),
        })
    tot = lambda k: sum(r[k] for r in rows)
    return {
        "rows": rows,
        "monthly_before": tot("Monthly before"), "monthly_after": tot("Monthly after"),
        "cpr_before": tot("Cost/request before"), "cpr_after": tot("Cost/request after"),
        "p50_before": tot("p50 before (ms)"), "p50_after": tot("p50 after (ms)"),
        "calls_before": tot("Calls before"), "calls_after": tot("Calls after"),
    }


def summary(proj: dict, ranked: list[dict]) -> dict:
    in_plan = [r for r in ranked if r.get("in_plan")]
    held = [r for r in ranked if not r.get("in_plan")]
    return {
        "proj": proj,
        "saving_month": proj["monthly_before"] - proj["monthly_after"],
        "in_plan": len(in_plan),
        "quick_wins": sum(1 for r in in_plan if r["quick_win"]),
        "held_back": held,
        "top5": in_plan[:5],
        "streaming_ms": sum(_num(r.get("extra_ms")) for r in in_plan),
    }
