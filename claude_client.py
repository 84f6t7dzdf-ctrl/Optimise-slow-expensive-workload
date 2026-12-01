"""The one live Claude call: propose fixes for a step as structured changes.

Claude returns *changes* (new model, tokens, cache share, calls, execution,
batch) plus confidence/effort/risk. It never returns a dollar figure; the
engine prices every suggestion.
"""

from __future__ import annotations

import json
from typing import List, Literal, Optional

from pydantic import BaseModel

MODEL_ID = "claude-opus-5-5"

ModelName = Literal["Fable 5.2", "Opus 5.5", "Sonnet 5.5", "Haiku 5.5"]
Lever = Literal["Model fit", "Input size", "Caching", "Output size", "Orchestration", "Delivery mode"]
LMH = Literal["L", "M", "H"]


class SuggestedFix(BaseModel):
    lever: Lever
    fix: str
    new_model: Optional[ModelName] = None
    new_input_tokens: Optional[int] = None
    new_cached_share: Optional[float] = None
    new_output_tokens: Optional[int] = None
    new_calls_per_request: Optional[int] = None
    new_p50_ms: Optional[int] = None
    new_execution: Optional[Literal["Sequential", "Parallel", "Background"]] = None
    use_batch_api: bool = False
    extra_perceived_latency_saving_ms: Optional[int] = None
    confidence: float
    effort: LMH
    quality_risk: LMH
    rationale: str


class Suggestions(BaseModel):
    fixes: List[SuggestedFix]


# Stable system prompt, cached across calls (dogfooding the caching advice).
SYSTEM = """You are an LLM cost and latency optimisation engineer. You review one step of a \
multi-step Claude pipeline and propose concrete, independent fixes.

Levers: Model fit (smaller model), Input size (trim context), Caching (cache stable prefix), \
Output size (shorter/structured output), Orchestration (merge/parallelise/drop calls), \
Delivery mode (stream user-facing output, Batch API at 50% off for background work).

Rules:
- Propose 1 to 3 fixes, focused on levers scored 2 or more.
- Each fix is a structured change: set ONLY the fields the fix changes, leave the rest null.
- new_cached_share is a fraction of input tokens (0 to 1). Latencies are in ms.
- Do not repeat fixes already in the plan for this step.
- Never state dollar amounts; the calling code prices each change.
- confidence is 0 to 1; effort and quality_risk are L, M or H.
- Prefer changes a team could ship this week. Be specific in `fix` (under 15 words)."""


def _step_brief(step: dict, scores: dict, existing: list[str]) -> str:
    return json.dumps({
        "step": step,
        "lever_scores_0_to_3": scores,
        "fixes_already_listed_for_this_step": existing,
        "available_models": ["Fable 5.2", "Opus 5.5", "Sonnet 5.5", "Haiku 5.5"],
    }, indent=2, default=str)


def suggest_fixes(api_key: str, step: dict, scores: dict, existing: list[str]) -> list[dict]:
    """Call Claude; return fixes in the app's fix-row shape. Raises on any failure."""
    import anthropic

    client = anthropic.Anthropic(api_key=api_key, timeout=120)
    resp = client.beta.messages.parse(
        model=MODEL_ID,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # route to a fallback model if a safety classifier declines
        output_config={"effort": "medium"},
        system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": "Propose fixes for this step:\n\n" + _step_brief(step, scores, existing)}],
        output_format=Suggestions,
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("Claude declined this request (refusal).")
    parsed = resp.parsed_output
    if parsed is None:
        raise RuntimeError(f"No structured output (stop_reason={resp.stop_reason}).")
    return [to_fix_row(f.model_dump(), step["name"]) for f in parsed.fixes]


def to_fix_row(f: dict, step_name: str) -> dict:
    """Map Claude's schema (or a fixture) onto a fix row the engine understands."""
    g = lambda *ks: next((f[k] for k in ks if f.get(k) is not None), None)
    share = g("new_cached_share", "cached_share")
    if share is not None:
        share = max(0.0, min(1.0, float(share)))
    conf = g("confidence")
    conf = 0.5 if conf is None else max(0.0, min(1.0, float(conf)))
    return {
        "id": "", "in_plan": False, "step": step_name, "lever": f.get("lever"), "fix": f.get("fix", ""),
        "model": g("new_model", "model"), "input": g("new_input_tokens", "input"),
        "cached_share": share, "output": g("new_output_tokens", "output"),
        "calls": g("new_calls_per_request", "calls"), "p50": g("new_p50_ms", "p50"),
        "execution": g("new_execution", "execution"),
        "batch": bool(f.get("use_batch_api") or f.get("batch")),
        "extra_ms": g("extra_perceived_latency_saving_ms", "extra_ms"),
        "confidence": conf, "effort": g("effort") or "M", "risk": g("quality_risk", "risk") or "M",
        "notes": f.get("rationale", ""), "source": "Claude",
    }
