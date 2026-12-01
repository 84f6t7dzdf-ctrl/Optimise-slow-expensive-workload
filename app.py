"""Workload Optimiser: Measure -> Diagnose -> Optimise -> Summary for a multi-step Claude pipeline.

Run locally:  streamlit run app.py
Claude key:   ANTHROPIC_API_KEY in .streamlit/secrets.toml (or Streamlit Cloud secrets, or env).
Without a key the app still works fully; "Suggest fixes" shows a cached example answer.
"""

from __future__ import annotations

import copy
import os

import altair as alt
import pandas as pd
import streamlit as st

import engine
import example
from claude_client import suggest_fixes, to_fix_row

st.set_page_config(page_title="Workload Optimiser", page_icon="⚡", layout="wide")

# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

STEP_COLS = ["name", "purpose", "model", "input", "output", "cached", "cache_write", "calls",
             "p50", "p95", "execution", "rpd"]
FIX_COLS = ["in_plan", "id", "step", "lever", "fix", "model", "input", "cached_share", "output", "calls",
            "p50", "execution", "batch", "extra_ms", "confidence", "effort", "risk", "notes", "source"]


def reset_state():
    st.session_state.steps = pd.DataFrame(example.STEPS)[STEP_COLS]
    st.session_state.prices = pd.DataFrame(
        [{"model": k, **{c: v[c] for c in ("input", "output", "cache_write", "cache_read")}}
         for k, v in example.PRICES.items()])
    st.session_state.overrides = {k: v[0] for k, v in example.DIAGNOSIS.items()}
    st.session_state.evidence = {k: v[1] for k, v in example.DIAGNOSIS.items()}
    st.session_state.fixes = pd.DataFrame(copy.deepcopy(example.FIXES))[FIX_COLS]
    st.session_state.v = st.session_state.get("v", 0) + 1  # new editor keys -> fresh editors
    st.session_state.claude_msg = None


if "steps" not in st.session_state:
    reset_state()
v = st.session_state.v


def get_api_key() -> str | None:
    try:
        key = st.secrets.get("ANTHROPIC_API_KEY")
    except Exception:  # no secrets.toml at all
        key = None
    return key or os.environ.get("ANTHROPIC_API_KEY")


def records(df: pd.DataFrame) -> list[dict]:
    df = df.astype(object).where(pd.notna(df), None)
    return df.to_dict("records")


money = lambda x: f"${x:,.0f}"
secs = lambda ms: f"{ms / 1000:.1f} s"

# ---------------------------------------------------------------------------
# Sidebar: assumptions and prices
# ---------------------------------------------------------------------------

with st.sidebar:
    st.header("⚡ Workload Optimiser")
    st.caption(example.WORKLOAD_NAME)
    api_key = get_api_key()
    if api_key:
        st.success("Claude API key found: live suggestions on.")
    else:
        st.info("No ANTHROPIC_API_KEY set: the app runs fully; 'Suggest fixes' shows a cached example.")
    if st.button("Reload support-ticket example", width="stretch"):
        reset_state()
        st.rerun()

    st.subheader("Assumptions")
    days = st.number_input("Days per month", 1, 31, example.ASSUMPTIONS["days"])
    latency_value = st.number_input("Value of 1 s off p50 ($/month)", 0, 1_000_000,
                                    example.ASSUMPTIONS["latency_value"], step=500,
                                    help="Converts latency savings into $ so latency-only fixes (e.g. streaming) rank with cost fixes. 0 = rank on cost only.")
    batch_discount = st.number_input("Batch API discount", 0.0, 1.0, example.ASSUMPTIONS["batch_discount"], 0.05)

    st.subheader("Prices ($ / MTok)")
    st.caption("Anthropic API list prices cached 2026-11-03. Confirm before quoting.")
    prices_df = st.data_editor(st.session_state.prices, key=f"prices_{v}", hide_index=True,
                               disabled=["model"], width="stretch")

PRICES = {r["model"]: r for r in records(prices_df)}
A = {"days": days, "batch_discount": batch_discount, "latency_value": latency_value,
     "weights": example.ASSUMPTIONS["weights"]}
MODELS = list(PRICES)

st.title("Workload Optimiser")
st.caption("Find where a Claude pipeline's cost and latency go, and which fixes to make first. "
           "Claude does judgement; code does every number.")

tab_m, tab_d, tab_o, tab_s = st.tabs(["1 · Measure", "2 · Diagnose", "3 · Optimise", "4 · Summary"])

# ---------------------------------------------------------------------------
# 1. Measure
# ---------------------------------------------------------------------------

with tab_m:
    st.subheader("Steps in one request")
    st.caption("One row per LLM call. Edit any cell; add or delete rows. Everything downstream recalculates.")
    steps_df = st.data_editor(
        st.session_state.steps, key=f"steps_{v}", num_rows="dynamic", hide_index=True, width="stretch",
        column_config={
            "name": st.column_config.TextColumn("Step", required=True),
            "purpose": "Purpose",
            "model": st.column_config.SelectboxColumn("Model", options=MODELS, required=True),
            "input": st.column_config.NumberColumn("Input tok/call", min_value=0, format="%d"),
            "output": st.column_config.NumberColumn("Output tok/call", min_value=0, format="%d"),
            "cached": st.column_config.NumberColumn("Cached read tok/call", min_value=0, format="%d"),
            "cache_write": st.column_config.NumberColumn("Cache-write tok/call", min_value=0, format="%d"),
            "calls": st.column_config.NumberColumn("Calls/request", min_value=0, format="%d"),
            "p50": st.column_config.NumberColumn("p50 ms", min_value=0, format="%d"),
            "p95": st.column_config.NumberColumn("p95 ms", min_value=0, format="%d"),
            "execution": st.column_config.SelectboxColumn("Execution", options=engine.EXECUTIONS, required=True),
            "rpd": st.column_config.NumberColumn("Requests/day", min_value=0, format="%d"),
        })
    steps = [s for s in records(steps_df) if s.get("name") and s.get("model") in PRICES and s.get("execution")]
    for s in steps:
        for k in ("input", "output", "cached", "cache_write", "calls", "p50", "p95", "rpd"):
            s[k] = engine._num(s.get(k))
    names = [s["name"] for s in steps]
    if len(set(names)) != len(names):
        st.error("Step names must be unique.")
        st.stop()
    if not steps:
        st.warning("Add at least one step (name, model and execution are required).")
        st.stop()

    M = engine.measure(steps, PRICES, days)
    c = st.columns(6)
    c[0].metric("Cost / request", f"${M['cost_per_request']:.4f}")
    c[1].metric("Monthly cost", money(M["monthly"]))
    c[2].metric("p50 critical path", secs(M["p50_ms"]))
    c[3].metric("p95 (upper bound)", secs(M["p95_ms"]), help="Sum of step p95s on the critical path: conservative.")
    c[4].metric("Calls / request", f"{M['calls']:.0f}")
    c[5].metric("Cache share of input", f"{M['cache_share']:.0%}")

    mdf = pd.DataFrame(M["rows"])
    top_cost = mdf.loc[mdf["monthly"].idxmax()]
    top_lat = mdf.loc[mdf["cp_p50"].idxmax()]
    st.markdown(f"**Hotspots.** Cost: **{top_cost['name']}** ({top_cost['cost_share']:.0%} of spend, "
                f"{money(top_cost['monthly'])}/month). Latency: **{top_lat['name']}** "
                f"({top_lat['latency_share']:.0%} of p50).")

    left, right = st.columns(2)
    with left:
        st.markdown("**Monthly cost by step**")
        st.altair_chart(alt.Chart(mdf).mark_bar().encode(
            x=alt.X("monthly:Q", title="$ / month"), y=alt.Y("name:N", sort="-x", title=None),
            tooltip=["name", alt.Tooltip("monthly:Q", format="$,.0f"), alt.Tooltip("cost_share:Q", format=".0%")],
        ), width="stretch")
    with right:
        st.markdown("**Critical-path latency (p50 waterfall)**")
        wf = mdf[mdf["cp_p50"] > 0][["name", "cp_p50", "execution"]].copy()
        wf["end"] = wf["cp_p50"].cumsum() / 1000
        wf["start"] = wf["end"] - wf["cp_p50"] / 1000
        st.altair_chart(alt.Chart(wf).mark_bar().encode(
            x=alt.X("start:Q", title="seconds"), x2="end:Q",
            y=alt.Y("name:N", sort=None, title=None), color=alt.Color("execution:N", legend=alt.Legend(orient="bottom")),
            tooltip=["name", "execution", alt.Tooltip("cp_p50:Q", title="ms")],
        ), width="stretch")
        bg = [s["name"] for s in steps if s["execution"] == "Background"]
        if bg:
            st.caption("Off the critical path (Background): " + ", ".join(bg))

    with st.expander("Per-step calculations"):
        st.dataframe(mdf[["name", "model", "cost_per_call", "cost_per_request", "monthly", "cost_share",
                          "cp_p50", "cp_p95", "latency_share"]], hide_index=True, width="stretch",
                     column_config={"cost_per_call": st.column_config.NumberColumn(format="$%.5f"),
                                    "cost_per_request": st.column_config.NumberColumn(format="$%.5f"),
                                    "monthly": st.column_config.NumberColumn(format="dollar"),
                                    "cost_share": st.column_config.NumberColumn(format="percent"),
                                    "latency_share": st.column_config.NumberColumn(format="percent")})
        st.caption("Cost/call = (uncached input × input price + cache reads × read price + cache writes × write price "
                   "+ output × output price) / 1M. Monthly = cost/request × requests/day × days. Critical path: "
                   "Sequential adds p50 × calls, Parallel counts once, Background counts 0.")

# ---------------------------------------------------------------------------
# 2. Diagnose
# ---------------------------------------------------------------------------

with tab_d:
    st.subheader("Six levers, scored 0 (no waste) to 3 (severe)")
    st.caption("Auto score = the Diagnosis workbook's rules on the baseline numbers. "
               "'Your score' overrides it (blank = accept auto). Priority $ = final score ÷ 3 × step monthly cost: "
               "a ranking weight, not a saving.")
    diag = pd.DataFrame(engine.diagnose(steps, PRICES, st.session_state.overrides, days))
    diag["Evidence"] = [st.session_state.evidence.get((r.Step, r.Lever), "") for r in diag.itertuples()]
    edited = st.data_editor(
        diag[["Step", "Lever", "Signal", "Auto score", "Your score", "Evidence"]],
        key=f"diag_{v}", hide_index=True, width="stretch", height=300,
        disabled=["Step", "Lever", "Signal", "Auto score"],
        column_config={"Your score": st.column_config.NumberColumn(min_value=0, max_value=3, step=1, format="%d")})
    for r in edited.itertuples():
        key = (r.Step, r.Lever)
        st.session_state.evidence[key] = r.Evidence or ""
        if engine._blank(r[5]):  # "Your score"
            st.session_state.overrides.pop(key, None)
        else:
            st.session_state.overrides[key] = int(r[5])
    diag = pd.DataFrame(engine.diagnose(steps, PRICES, st.session_state.overrides, days))

    heat = diag.pivot(index="Step", columns="Lever", values="Final score").reindex(index=names, columns=engine.LEVERS)
    pri = diag.groupby("Step")["Priority $/month"].sum().reindex(names)
    heat_tbl = heat.copy()
    heat_tbl["Total /18"] = heat.sum(axis=1)
    heat_tbl["Priority $/month"] = pri
    heat_tbl["Worst lever"] = heat.idxmax(axis=1)
    colours = {0: "#2e7d32", 1: "#9e9d24", 2: "#ef6c00", 3: "#c62828"}
    styled = (heat_tbl.style
              .map(lambda x: f"background-color: {colours.get(int(x), '')}; color: white; font-weight: 600",
                   subset=engine.LEVERS)
              .format("{:.0f}", subset=engine.LEVERS + ["Total /18"])
              .format("${:,.0f}", subset=["Priority $/month"]))
    st.markdown("**Heatmap: final score per step and lever**")
    st.dataframe(styled, width="stretch")

    l, r = st.columns(2)
    with l:
        st.markdown("**Levers ranked by Priority $**")
        lev = diag.groupby("Lever")["Priority $/month"].sum().sort_values(ascending=False).reset_index()
        st.dataframe(lev, hide_index=True, width="stretch",
                     column_config={"Priority $/month": st.column_config.NumberColumn(format="dollar")})
    with r:
        st.markdown("**Top 3 steps to fix**")
        for i, (step, val) in enumerate(pri.sort_values(ascending=False).head(3).items(), 1):
            st.markdown(f"{i}. **{step}**: {money(val)} priority, worst lever *{heat_tbl.loc[step, 'Worst lever']}*")

# ---------------------------------------------------------------------------
# 3. Optimise
# ---------------------------------------------------------------------------

with tab_o:
    st.subheader("Candidate fixes")
    st.caption("Each fix sets only the fields it changes (blank = unchanged). Tick **In plan** to include it in the "
               "projection. Where two fixes change the same field on a step, the best value wins, so savings are "
               "never double-counted.")
    fixes_df = st.data_editor(
        st.session_state.fixes, key=f"fixes_{v}", num_rows="dynamic", hide_index=True, width="stretch",
        height=400,
        column_config={
            "in_plan": st.column_config.CheckboxColumn("In plan"),
            "id": "ID",
            "step": st.column_config.SelectboxColumn("Step", options=names),
            "lever": st.column_config.SelectboxColumn("Lever", options=engine.LEVERS),
            "fix": st.column_config.TextColumn("Fix", width="large"),
            "model": st.column_config.SelectboxColumn("New model", options=MODELS),
            "input": st.column_config.NumberColumn("New input tok", format="%d"),
            "cached_share": st.column_config.NumberColumn("New cache share", min_value=0.0, max_value=1.0, format="%.2f"),
            "output": st.column_config.NumberColumn("New output tok", format="%d"),
            "calls": st.column_config.NumberColumn("New calls", format="%d"),
            "p50": st.column_config.NumberColumn("New p50 ms", format="%d"),
            "execution": st.column_config.SelectboxColumn("New execution", options=engine.EXECUTIONS),
            "batch": st.column_config.CheckboxColumn("Batch API"),
            "extra_ms": st.column_config.NumberColumn("Perceived ms saved", format="%d",
                                                      help="Extra perceived latency saving, e.g. streaming."),
            "confidence": st.column_config.NumberColumn("Confidence", min_value=0.0, max_value=1.0, format="%.2f"),
            "effort": st.column_config.SelectboxColumn("Effort", options=engine.LMH),
            "risk": st.column_config.SelectboxColumn("Quality risk", options=engine.LMH),
            "notes": st.column_config.TextColumn("Validation / notes", width="medium"),
            "source": st.column_config.TextColumn("Source", disabled=True),
        })
    fixes = [f for f in records(fixes_df) if f.get("step") and f.get("fix")]
    for f in fixes:
        f["in_plan"] = bool(f.get("in_plan"))
        f["batch"] = bool(f.get("batch"))

    ranked = engine.rank_fixes(fixes, steps, PRICES, A)
    proj = engine.project(steps, fixes, PRICES, A)

    c = st.columns(4)
    c[0].metric("Monthly cost", money(proj["monthly_after"]),
                f"-{money(proj['monthly_before'] - proj['monthly_after'])} "
                f"({(proj['monthly_after'] / proj['monthly_before'] - 1) if proj['monthly_before'] else 0:.0%})",
                delta_color="inverse")
    c[1].metric("p50 latency", secs(proj["p50_after"]), f"{(proj['p50_after'] - proj['p50_before']) / 1000:+.1f} s",
                delta_color="inverse")
    c[2].metric("Calls / request", f"{proj['calls_after']:.0f}", f"{proj['calls_after'] - proj['calls_before']:+.0f}",
                delta_color="inverse")
    c[3].metric("Fixes in plan", sum(f["in_plan"] for f in fixes),
                f"{sum(r['quick_win'] for r in ranked if r['in_plan'])} quick wins", delta_color="off")

    st.markdown("**Ranked by priority** = (value × confidence) ÷ (effort × quality risk), L/M/H = 1/2/3; "
                f"value = $ saving + latency saving (s) × ${latency_value:,.0f}/month")
    rdf = pd.DataFrame([{
        "Rank": r["rank"], "In plan": "✅" if r["in_plan"] else "—", "ID": r["id"], "Step": r["step"],
        "Lever": r["lever"], "Fix": r["fix"], "$ saving/month": r["saving"], "Latency saving ms": r["lat_saving"],
        "Confidence": r["confidence"], "Effort": r["effort"], "Risk": r["risk"], "Priority": r["priority"],
        "Quick win": "⚡ quick win" if r["quick_win"] else "", "Source": r.get("source") or "",
    } for r in ranked])
    if len(rdf):
        st.dataframe(rdf, hide_index=True, width="stretch", column_config={
            "$ saving/month": st.column_config.NumberColumn(format="dollar"),
            "Latency saving ms": st.column_config.NumberColumn(format="%d"),
            "Priority": st.column_config.NumberColumn(format="%.0f"),
            "Fix": st.column_config.TextColumn(width="large")})

    st.divider()
    st.markdown("**Ask Claude for more fixes**")
    st.caption("Claude proposes structured changes for one step; the engine prices and ranks them. "
               "New fixes are added to the table (not in plan) so you can review and tick them.")
    cc = st.columns([2, 1])
    default_step = pri.sort_values(ascending=False).index[0] if len(pri) else names[0]
    target = cc[0].selectbox("Step", names, index=names.index(default_step))
    if cc[1].button("✨ Suggest fixes", type="primary", width="stretch"):
        step = next(s for s in steps if s["name"] == target)
        scores = dict(zip(heat.columns, heat.loc[target].astype(int).tolist()))
        existing = [f["fix"] for f in fixes if f["step"] == target]
        new, note = [], None
        if api_key:
            try:
                with st.spinner("Claude is proposing fixes..."):
                    new = suggest_fixes(api_key, step, scores, existing)
                note = f"Claude proposed {len(new)} fix(es) for **{target}**."
            except Exception as e:  # network, auth, refusal: fall back to the fixture
                note = f"Claude call failed ({type(e).__name__}: {str(e)[:200]}). Showing the cached example instead."
        else:
            note = "No API key set, so this is a cached example answer (add ANTHROPIC_API_KEY for live suggestions)."
        if not new:
            new = [dict(to_fix_row(f, target), source="Example (offline)")
                   for f in example.FIXTURE_SUGGESTIONS.get(target, [])]
            if not new:
                note += " No cached example exists for this step."
        n = len(fixes_df)
        for i, f in enumerate(new, 1):
            f["id"] = f"C{n + i:02d}"
        st.session_state.fixes = pd.concat([fixes_df, pd.DataFrame(new, columns=FIX_COLS)], ignore_index=True)
        st.session_state.claude_msg = (note, [f["id"] for f in new])
        st.session_state.v += 1  # fresh editor keys carrying the current edits
        st.session_state.steps = steps_df
        st.session_state.prices = prices_df
        st.rerun()
    if st.session_state.claude_msg:
        note, ids = st.session_state.claude_msg
        st.info(note)
        new_ranked = [r for r in ranked if r["id"] in ids]
        for r in new_ranked:
            st.markdown(f"- **{r['id']} · {r['fix']}** ({r['lever']}): rank **{r['rank']}** of {len(ranked)}, "
                        f"{money(r['saving'])}/month, {r['lat_saving']:,.0f} ms, effort {r['effort']}, risk {r['risk']}. "
                        f"_{r.get('notes') or ''}_")

    with st.expander("Projection by step (all in-plan fixes applied)"):
        pdf = pd.DataFrame(proj["rows"])
        st.dataframe(pdf, hide_index=True, width="stretch", column_config={
            k: st.column_config.NumberColumn(format="dollar") for k in ("Monthly before", "Monthly after", "Monthly saving")})
        chart = pdf.melt(id_vars="Step", value_vars=["Monthly before", "Monthly after"], var_name="When", value_name="$")
        st.altair_chart(alt.Chart(chart).mark_bar().encode(
            x=alt.X("$:Q", title="$ / month"), y=alt.Y("When:N", title=None), color="When:N", row=alt.Row("Step:N", title=None),
        ), width="stretch")

# ---------------------------------------------------------------------------
# 4. Summary card
# ---------------------------------------------------------------------------

with tab_s:
    S = engine.summary(proj, ranked)
    P = S["proj"]
    pct = lambda a, b: (b / a - 1) if a else 0

    metrics = [
        ("Monthly cost", money(P["monthly_before"]), money(P["monthly_after"]),
         f"−{money(S['saving_month'])} ({pct(P['monthly_before'], P['monthly_after']):+.0%})"),
        ("Annual cost", f"${P['monthly_before'] * 12 / 1e6:.2f}M", f"${P['monthly_after'] * 12 / 1e6:.2f}M",
         f"−${S['saving_month'] * 12 / 1e6:.2f}M"),
        ("Cost per request", f"${P['cpr_before']:.3f}", f"${P['cpr_after']:.3f}", f"{pct(P['cpr_before'], P['cpr_after']):+.0%}"),
        ("p50 latency", secs(P["p50_before"]), secs(P["p50_after"]), f"{pct(P['p50_before'], P['p50_after']):+.0%}"),
        ("LLM calls / request", f"{P['calls_before']:.0f}", f"{P['calls_after']:.0f}",
         f"{P['calls_after'] - P['calls_before']:+.0f}"),
    ]
    held = S["held_back"]
    held_txt = (f" {len(held)} fix(es) held back for more evidence: " + "; ".join(f"{r['fix']} ({r['step']})" for r in held) + ".") if held else ""
    decision = (f"Approve the {S['quick_wins']} quick wins now; approve model and prompt changes subject to eval "
                f"results.{held_txt}")

    md = [f"# Optimisation plan: {example.WORKLOAD_NAME}", "",
          "| Metric | Current | Projected | Change |", "|---|---|---|---|"]
    md += [f"| {m} | {a} | {b} | {d} |" for m, a, b, d in metrics]
    md += ["", f"**Saving:** {money(S['saving_month'])}/month ({money(S['saving_month'] * 12)}/year). "
           f"**Fixes in plan:** {S['in_plan']} ({S['quick_wins']} quick wins), {len(held)} held back."]
    if S["streaming_ms"]:
        md += [f"Streaming also cuts perceived wait by a further {secs(S['streaming_ms'])}."]
    md += ["", "## Top 5 fixes", "| # | Fix | Step | $ saving/month | Latency saving | Effort / risk |", "|---|---|---|---|---|---|"]
    md += [f"| {i} | {r['fix']} | {r['step']} | {money(r['saving'])} | {r['lat_saving'] / 1000:.1f} s | {r['effort']} / {r['risk']} |"
           for i, r in enumerate(S["top5"], 1)]
    md += ["", "## Assumptions and risks",
           "- Single-fix savings overlap; the projection recomputes each step with all planned fixes, so totals are not double-counted.",
           "- Where two fixes change the same field, the best value is used, so combined latency may be slightly optimistic.",
           "- Model downgrades and prompt trims carry quality risk: each needs an eval pass before rollout (accept if quality drops ≤ 2 points).",
           f"- Anthropic API list prices (USD, cached 2026-11-03); Batch API at {batch_discount:.0%} off; {days} days/month; "
           f"latency valued at ${latency_value:,.0f}/month per second. Latency figures are estimates until re-measured.",
           "", "## Decision needed", decision]
    md_text = "\n".join(md)

    st.subheader(f"Optimisation plan: {example.WORKLOAD_NAME}")
    k = st.columns(3)
    k[0].metric("Monthly cost", money(P["monthly_after"]), f"-{money(S['saving_month'])} ({pct(P['monthly_before'], P['monthly_after']):+.0%})",
                delta_color="inverse")
    k[1].metric("p50 latency", secs(P["p50_after"]), f"{pct(P['p50_before'], P['p50_after']):+.0%} from {secs(P['p50_before'])}",
                delta_color="inverse")
    k[2].metric("Fixes in plan", S["in_plan"], f"{S['quick_wins']} quick wins · {len(held)} held back", delta_color="off")
    st.markdown(md_text.split("\n", 2)[2])  # card body without the H1
    st.markdown("**Copy as Markdown**")
    st.code(md_text, language="markdown")
    st.download_button("Download summary (.md)", md_text, file_name="optimisation_summary.md", mime="text/markdown")
    st.caption("To save as PDF, use your browser's Print → Save as PDF on this tab.")
