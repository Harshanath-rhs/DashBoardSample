# -*- coding: utf-8 -*-
"""
FIMS Dashboard — Berendina Development Services (Gte) Ltd., MEAL Unit.
Field Issue Management System.

UI layer: HTML/CSS (see style.css).
"""

from __future__ import annotations

import base64
import hashlib
import html as _html
import io
import re
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots
from PIL import Image

try:
    from st_aggrid import AgGrid, GridOptionsBuilder
    _AGGRID_OK = True
except ImportError:   # app still works (without column filters) if the package is missing
    _AGGRID_OK = False

from data_utils import (
    load_data, apply_filters, build_export_table, build_leaderboards, get_last_refresh_time,
    get_priority_records, build_monthly_trend,
    build_open_issue_age_buckets, build_monthly_status_trend,
    AGE_BUCKET_COLORS,
    STATUS_ORDER, STATUS_COLORS, REGION_ORDER,
    CATEGORY_COLORS, ISSUE_FLAG_ORDER, RECORD_CATEGORY_ORDER,
    CLEAN_LABEL, FOLLOWUP_LABEL, ATTENTION_LABEL, UNFLAGGED_LABEL,
)
import ai_utils

# ---------------------------------------------------------------- assets
BASE_DIR = Path(__file__).parent


def _page_icon():
    """Browser-tab icon: logo.ico (falls back to an emoji if the file is missing)."""
    try:
        return Image.open(BASE_DIR / "logo.ico")
    except Exception:
        return "📊"


@st.cache_data(show_spinner=False)
def img_data_uri(filename: str, max_px: int = 320) -> str:
    """Local image -> small base64 data URI so it can be used inside HTML. '' if missing."""
    try:
        img = Image.open(BASE_DIR / filename).convert("RGBA")
        img.thumbnail((max_px, max_px))
        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return ""


# ---------------------------------------------------------------- page setup
st.set_page_config(
    page_title="FIMS Dashboard | Berendina MEAL Unit",
    page_icon=_page_icon(),
    layout="wide",
    initial_sidebar_state="expanded",
)

CSS_PATH = Path(__file__).parent / "style.css"
st.markdown(f"<style>{CSS_PATH.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)


# ---------------------------------------------------------------- UI helpers
def _pretty_label(name) -> str:
    """'BackgroundSituation' -> 'Background Situation', 'DateOfVisit' -> 'Date of Visit',
    'NameofResponsibleStaff' -> 'Name of Responsible Staff', 'MEALOfficer' -> 'MEAL Officer'."""
    s = str(name).replace("_", " ")
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", s)          # fooBar  -> foo Bar
    s = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", s)        # MEALOfficer -> MEAL Officer
    s = re.sub(r"\b(Name|Date|Number|Type|Place|Mode|Level|Reason)(of|to|for)\b", r"\1 \2", s)
    s = re.sub(r"(?<= )(Of|To|For|And)(?= )", lambda m: m.group(1).lower(), s)
    return re.sub(r"\s+", " ", s).strip()


def esc(v) -> str:
    return _html.escape("" if v is None else str(v))


def html(s: str) -> None:
    """Render raw HTML. Lines are stripped & joined so Markdown never treats indented HTML as code."""
    st.markdown("".join(line.strip() for line in s.splitlines()), unsafe_allow_html=True)


def rich(text: str) -> str:
    """Escape text, keep **bold** and line breaks (for AI chat answers)."""
    t = esc(text)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    return t.replace("\n", "<br>")


def section(icon: str, title: str, sub: str = "", anchor: str = "") -> None:
    sub_html = f'<div class="sec-sub">{esc(sub)}</div>' if sub else ""
    id_attr = f' id="{anchor}"' if anchor else ""
    html(
        f'<div class="sec"{id_attr}><div class="sec-icon">{icon}</div>'
        f'<div><div class="sec-title">{esc(title)}</div>{sub_html}</div>'
        f'<div class="sec-line"></div></div>'
    )


def chart_head(title: str, sub: str = "") -> None:
    sub_html = f'<div class="ch-sub">{esc(sub)}</div>' if sub else ""
    html(f'<div class="ch">{esc(title)}</div>{sub_html}')


def hint(text: str) -> None:
    html(f'<div class="hint">{esc(text)}</div>')


def html_table(df: pd.DataFrame) -> str:
    if df is None or df.empty:
        return '<div class="hint">No rows.</div>'
    head = "".join(f"<th>{esc(c)}</th>" for c in df.columns)
    body = "".join(
        "<tr>" + "".join(f"<td>{esc(v)}</td>" for v in row) + "</tr>"
        for row in df.itertuples(index=False, name=None)
    )
    return f'<div class="tbl-wrap"><table class="tbl"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def record_issues_html(issue_df: pd.DataFrame) -> str:
    """Colour-coded table of ONE record's issues: Open = red, Escalated = orange, Closed = green."""
    palette = {   # status -> (label, row background, accent, pill text)
        "Issue": ("Open", "#FEE2E2", "#DC2626"),
        "Escalated": ("Escalated", "#FFEDD5", "#F97316"),
        "Closed": ("Closed", "#DCFCE7", "#16A34A"),
    }
    order = {"Issue": 0, "Escalated": 1, "Closed": 2}
    today = pd.Timestamp.today().normalize()

    def _d(ts):
        return ts.strftime("%d %b %Y, %I:%M %p") if pd.notna(ts) else "—"

    df = issue_df.copy()
    df["_o"] = df["Status"].map(order).fillna(0)
    df = df.sort_values(["_o", "Created"])

    th_style = "padding:9px 10px;text-align:left;background:#6D28D9;color:#fff;font-weight:600;white-space:nowrap;"
    head = "".join(
        f'<th style="{th_style}">{c}</th>'
        for c in ["#", "Issue", "Status", "Severity", "Officer comment",
                  "Identified on", "Action taken on", "Days"]
    )
    td = "padding:8px 10px;vertical-align:top;border-bottom:1px solid rgba(0,0,0,.08);color:#1f2937;"
    rows = []
    for i, r in enumerate(df.itertuples(), 1):
        label, bg, accent = palette.get(r.Status, palette["Issue"])
        pill = (
            f'<span style="background:{accent};color:#fff;padding:2px 10px;border-radius:999px;'
            f'font-weight:600;font-size:12px;white-space:nowrap;">{label}</span>'
        )
        sev_color = CATEGORY_COLORS.get(r.Flag, "#9CA3AF")
        sev = f'<span style="color:{sev_color};font-size:15px;">●</span> {esc(r.Flag)}'
        comment = esc(r.Comment).replace("\n", "<br>") if str(r.Comment).strip() else "—"
        if r.Status == "Issue":
            days = f"{max((today - r.Created.normalize()).days, 0)}d open" if pd.notna(r.Created) else "—"
            action_on = "—"
        else:
            days = (f"{max((r.Modified - r.Created).days, 0)}d to act"
                    if pd.notna(r.Created) and pd.notna(r.Modified) else "—")
            action_on = _d(r.Modified)
        rows.append(
            f'<tr style="background:{bg};border-left:5px solid {accent};">'
            f'<td style="{td}border-left:5px solid {accent};">{i}</td>'
            f'<td style="{td}min-width:200px;">{esc(r.IssueName)}</td>'
            f'<td style="{td}">{pill}</td>'
            f'<td style="{td}white-space:nowrap;">{sev}</td>'
            f'<td style="{td}min-width:240px;">{comment}</td>'
            f'<td style="{td}white-space:nowrap;">{_d(r.Created)}</td>'
            f'<td style="{td}white-space:nowrap;">{action_on}</td>'
            f'<td style="{td}white-space:nowrap;">{days}</td>'
            "</tr>"
        )
    return (
        '<div style="overflow-x:auto;border-radius:10px;border:1px solid rgba(0,0,0,.1);">'
        '<table style="width:100%;border-collapse:collapse;font-size:13px;">'
        f"<thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


def style_fig(fig, **layout):
    """Design-only: transparent plot surfaces + brand font. Data is untouched."""
    fig.update_layout(
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Inter, Segoe UI, sans-serif", color="#334155"),
        **layout,
    )
    return fig


# ---------------------------------------------------------------- helpers (data logic — unchanged)
def _filter_signature(years, months, regions, districts, interventions, officers, staff, statuses, flags) -> str:
    """Stable hash of the current filter selection so AI state can reset when filters change."""
    payload = "|".join([
        ",".join(map(str, sorted(years or []))),
        ",".join(sorted(months or [])),
        ",".join(sorted(regions or [])),
        ",".join(sorted(districts or [])),
        ",".join(sorted(interventions or [])),
        ",".join(sorted(officers or [])),
        ",".join(sorted(staff or [])),
        ",".join(sorted(statuses or [])),
        ",".join(sorted(flags or [])),
    ])
    return hashlib.md5(payload.encode("utf-8")).hexdigest()


def build_ai_context(f_records, f_merged, n_issue, n_escalated, n_closed, resolution_rate, clean_visits) -> str:
    """Compact numeric + priority snapshot of the CURRENTLY FILTERED data.
    The model never sees the full raw tables — only aggregates and a small
    sample of already-visible priority records."""
    today = pd.Timestamp.today().normalize()
    reg = f_records.groupby("Region")["RecordID"].nunique().to_dict()
    sev = f_records["SeverityCategory"].value_counts().to_dict()
    flag_counts = f_merged["Flag"].value_counts().to_dict()
    top_issues = f_merged["IssueName"].value_counts().head(5).to_dict()
    interv = f_merged.groupby("Intervention").size().sort_values(ascending=False).head(5).to_dict()

    # Ageing of open issues
    open_iss = f_merged[(f_merged["Status"] == "Issue") & f_merged["Created"].notna()]
    if not open_iss.empty:
        ages = (today - open_iss["Created"]).dt.days
        oldest_open_days = int(ages.max())
        median_open_days = int(ages.median())
        n_open_with_age = int(len(ages))
    else:
        oldest_open_days = 0
        median_open_days = 0
        n_open_with_age = 0

    age_df, _n_no_date = build_open_issue_age_buckets(f_merged)
    age_line = ", ".join(f"{r.Age}: {r.Issues}" for r in age_df.itertuples())

    n_attention = int((f_records["MapCategory"] == ATTENTION_LABEL).sum())
    n_followup = int((f_records["MapCategory"] == FOLLOWUP_LABEL).sum())

    # Top staff by open issues
    open_by_staff = (
        f_merged[f_merged["Status"] == "Issue"]
        .groupby("NameofResponsibleStaff")
        .size()
        .sort_values(ascending=False)
        .head(5)
        .to_dict()
    )

    # Priority sample (same ranking the UI shows) so AI can name them
    priority_df = get_priority_records(f_records, f_merged, top_n=5)
    if priority_df.empty:
        priority_lines = "None — no records currently need immediate attention."
    else:
        priority_lines = priority_df.to_string(index=False)

    # Sample of open issues with comments (for richer Q&A, still capped)
    commented = f_merged[
        (f_merged["Status"] == "Issue") & (f_merged["Comment"].astype(str).str.strip() != "")
    ].head(8)
    if commented.empty:
        sample_comments = "No open issues with officer comments in this filter."
    else:
        sample_comments = "\n".join(
            f"- [{r.Flag}] {r.IssueName} (Beneficiary: {r.BeneficiaryName}): {r.Comment}"
            for r in commented.itertuples()
        )

    lines = [
        f"Total visits: {f_records['RecordID'].nunique()}",
        f"Clean visits (no issues): {clean_visits}",
        f"Open issues: {n_issue}, Escalated: {n_escalated}, Closed: {n_closed}, "
        f"Resolution rate: {resolution_rate:.1f}%",
        f"Records needing immediate attention (map): {n_attention}",
        f"Records needing follow-up (map): {n_followup}",
        f"Open issues with known age: {n_open_with_age}; "
        f"oldest open issue age: {oldest_open_days} days; median open age: {median_open_days} days",
        f"Open issues by age (days since created): {age_line}",
        f"Visits by region: {reg}",
        f"Records by severity category: {sev}",
        f"Issues by severity flag: {flag_counts}",
        f"Top 5 issue types (by count): {top_issues}",
        f"Top 5 interventions by issue count: {interv}",
        f"Top 5 staff by open issue count: {open_by_staff}",
        "",
        "Priority records (need immediate attention, oldest first):",
        priority_lines,
        "",
        "Sample open issues that have officer comments:",
        sample_comments,
    ]
    return "\n".join(lines)


def _active_filter_chips(sel_years, sel_months, sel_regions, sel_districts,
                         sel_interventions, sel_officers, sel_staff, sel_status, sel_flag):
    chips = []
    if sel_years:
        chips.append(f"Year: {', '.join(map(str, sel_years))}")
    if sel_months:
        chips.append(f"Month: {', '.join(sel_months)}")
    if sel_regions:
        chips.append(f"Region: {', '.join(sel_regions)}")
    if sel_districts:
        chips.append(f"District: {', '.join(sel_districts)}")
    if sel_interventions:
        chips.append(f"Intervention: {', '.join(sel_interventions[:3])}{'…' if len(sel_interventions) > 3 else ''}")
    if sel_officers:
        chips.append(f"MEAL: {', '.join(sel_officers[:2])}{'…' if len(sel_officers) > 2 else ''}")
    if sel_staff:
        chips.append(f"Staff: {', '.join(sel_staff[:2])}{'…' if len(sel_staff) > 2 else ''}")
    if sel_status:
        chips.append(f"Status: {', '.join(sel_status)}")
    if sel_flag:
        chips.append(f"Flag: {', '.join(sel_flag)}")
    if not chips:
        return
    html('<div class="chip-row">' + "".join(f'<span class="chip">{esc(c)}</span>' for c in chips) + "</div>")


# ---------------------------------------------------------------- load data
records, issues, merged, notes = load_data()
last_refresh = get_last_refresh_time()
ai_on = ai_utils.is_available()

html('<div id="sec-top"></div>')

# ---------------------------------------------------------------- consistent emoji look (Chrome = Edge)
# Emojis are drawn by whatever emoji font each browser/OS picks, so they look different from browser to
# browser. We load ONE emoji font (Noto Color Emoji) and list it right after the normal text fonts on every
# element that shows emojis. Normal letters/digits are still drawn by Inter/Segoe UI/Arial, never by the emoji font.
html(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Noto+Color+Emoji&display=swap');
    </style>
    <style>
    .lb-badge, .lb-title, .kpi-icon, .sec-icon, .sb-brand-icon, .sb-btn, .notice, .chip, .legend,
    .empty-state .big, .ai-pill, .hint, .hero-text, .pill,
    .stApp [data-testid="stExpander"] summary p,
    .stApp [data-baseweb="tab"] p,
    .stApp button p,
    .stApp [data-testid="stLinkButton"] p,
    .stApp [data-testid="stBaseLinkButton-secondary"] p,
    .stApp .stCheckbox label p {
        font-family: Inter, "Segoe UI", Arial, "Noto Color Emoji", sans-serif !important;
    }
    </style>
    """
)

# ---------------------------------------------------------------- Hero header
FIMS_URI = img_data_uri("logo.png")
FIMS_IMG = f'<img src="{FIMS_URI}" class="hero-logo" alt="FIMS logo">' if FIMS_URI else ""
HERO_DIV = '<span class="hero-div"></span>' if FIMS_URI else ""
SB_ICON = (
    f'<img src="{FIMS_URI}" class="sb-brand-logo" alt="FIMS">' if FIMS_URI
    else '<div class="sb-brand-icon">🔍</div>'
)
FOOT_IMG = f'<img src="{FIMS_URI}" alt="FIMS">' if FIMS_URI else ""

ai_pill = (
    '<span class="pill">BDS MEAL AI · Connected</span>' if ai_on
    else '<span class="pill off">BDS MEAL AI · Not connected</span>'
)
html(
    f"""
    <div class="hero-wrap"><div class="hero">
        <div class="hero-logos">
            {FIMS_IMG}{HERO_DIV}
            <img src="https://i.imgur.com/bxd87em.jpeg" class="hero-logo" alt="Berendina logo">
        </div>
        <div class="hero-text">
            <div class="hero-title">FIMS Dashboard</div>
            <div class="hero-tag">Field Issue Management System</div>
            <div class="hero-sub">Berendina Development Services (Gte) Ltd. — MEAL Unit</div>
        </div>
        <div class="hero-meta">
            <span class="pill time">Data refreshed · {esc(last_refresh)}</span>
            {ai_pill}
        </div>
    </div></div>
    """
)

# ---------------------------------------------------------------- Sidebar
with st.sidebar:
    html(
        f"""
        <div class="sb-brand">
            {SB_ICON}
            <div>
                <div class="sb-brand-title">Filters</div>
                <div class="sb-brand-sub">Last refresh · {esc(last_refresh)}</div>
            </div>
        </div>
        """
    )

    years = sorted([y for y in records["Year"].dropna().unique().tolist()])
    month_order = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    months_present = [m for m in month_order if m in records["MonthName"].unique()]

    html('<div class="sb-group">Period</div>')
    sel_years = st.multiselect("Year", years, default=[])
    sel_months = st.multiselect("Month", months_present, default=[])

    html('<div class="sb-group">Location & Programme</div>')
    sel_regions = st.multiselect("Region", REGION_ORDER, default=[])
    sel_districts = st.multiselect("District", sorted(records["District"].dropna().unique().tolist()), default=[])
    sel_interventions = st.multiselect("Intervention", sorted(records["Intervention"].dropna().unique().tolist()), default=[])
    sel_officers = st.multiselect("MEAL Officer", sorted(records["MEALOfficer"].dropna().unique().tolist()), default=[])
    sel_staff = st.multiselect(
        "Responsible Officer", sorted(records["NameofResponsibleStaff"].dropna().unique().tolist()), default=[]
    )

    html('<div class="sb-group">Issues</div>')
    sel_status = st.multiselect("Issue Status", STATUS_ORDER, default=[])
    sel_flag = st.multiselect("Severity Flag", ISSUE_FLAG_ORDER, default=[])

    _contact_msg = "Hi, I'm reaching out about the FIMS Dashboard (data refresh / access)."
    _whatsapp_url = f"https://wa.me/94703370007?text={quote(_contact_msg)}"
    _email_url = f"mailto:Harshanath@bds.berendina.org?subject={quote('FIMS Dashboard')}&body={quote(_contact_msg)}"

    html('<div class="sb-group">Need help?</div>')
    html(
        f"""
        <div class="sb-note">Need a data refresh or access help? Contact MEAL Unit, Berendina Development Services (Gte) Ltd.</div>
        <div class="sb-btns">
            <a class="sb-btn wa" href="{esc(_whatsapp_url)}" target="_blank" rel="noopener">💬 WhatsApp</a>
            <a class="sb-btn em" href="{esc(_email_url)}">✉️ Email</a>
        </div>
        """
    )

# Active filter chips
_active_filter_chips(
    sel_years, sel_months, sel_regions, sel_districts,
    sel_interventions, sel_officers, sel_staff, sel_status, sel_flag,
)

f_records, f_merged = apply_filters(
    records, merged, sel_years, sel_months, sel_regions, sel_districts, sel_interventions,
    sel_officers, sel_staff, sel_status, sel_flag,
)

if f_records.empty:
    html(
        '<div class="empty-state"><div class="big">🔎</div><h3>No records match</h3>'
        '<div class="hint">No records match the selected filters. Try removing a filter.</div></div>'
    )
    st.stop()

# Filter signature — used to reset AI chat / generated content when filters change
_filter_sig = _filter_signature(
    sel_years, sel_months, sel_regions, sel_districts,
    sel_interventions, sel_officers, sel_staff, sel_status, sel_flag,
)
if st.session_state.get("_ai_filter_sig") != _filter_sig:
    st.session_state["_ai_filter_sig"] = _filter_sig
    for k in ("ai_chat_history", "ai_exec_summary", "ai_priority_brief", "ai_themes", "ai_themes_err", "ai_trend_note"):
        st.session_state.pop(k, None)

status_counts = f_merged["Status"].value_counts()
n_issue = int(status_counts.get("Issue", 0))
n_escalated = int(status_counts.get("Escalated", 0))
n_closed = int(status_counts.get("Closed", 0))
n_total_issues = n_issue + n_escalated + n_closed
resolution_rate = (n_closed / n_total_issues * 100) if n_total_issues else 0

records_with_issues = f_merged["RecordID1"].nunique()
clean_visits = f_records["RecordID"].nunique() - records_with_issues

# ---------------------------------------------------------------- KPI row
def kpi_card(css_class, icon, label, value, sub, extra=""):
    return (
        f'<div class="kpi {css_class}"><div class="kpi-icon">{icon}</div>'
        f'<div class="kpi-label">{esc(label)}</div><div class="kpi-value">{esc(value)}</div>'
        f'<div class="kpi-sub">{esc(sub)}</div>{extra}</div>'
    )


rate_bar = f'<div class="kpi-bar"><span style="width:{min(max(resolution_rate, 0), 100):.1f}%"></span></div>'
html(
    '<div class="kpi-wrap"><div class="kpi-grid">'
    + kpi_card("kpi-total", "📋", "Total Visits", f"{f_records['RecordID'].nunique():,}", "Intervention visits")
    + kpi_card("kpi-clean", "✅", "Clean", f"{clean_visits:,}", "No issues found")
    + kpi_card("kpi-open", "⏳", "Open Issues", f"{n_issue:,}", "Not yet attended")
    + kpi_card("kpi-escalated", "🚨", "Escalated", f"{n_escalated:,}", "Cannot be resolved")
    + kpi_card("kpi-closed", "🔒", "Closed", f"{n_closed:,}", "Action taken")
    + kpi_card("kpi-rate", "📈", "Resolution Rate", f"{resolution_rate:.0f}%", "Of all logged issues", rate_bar)
    + "</div></div>"
)

# ---------------------------------------------------------------- BDS MEAL AI Insights
html('<div class="gap-md" id="sec-ai"></div>')
with st.container(key="wrap_ai"):
    with st.expander("⚗️  BDS MEAL AI Insights", expanded=False):
        if not ai_on:
            html(f'<div class="ai-banner"><span class="ai-pill">Setup needed</span>{esc(ai_utils.NOT_CONFIGURED_MSG)}</div>')
        else:
            ai_context = build_ai_context(
                f_records, f_merged, n_issue, n_escalated, n_closed, resolution_rate, clean_visits
            )

            ai_tab1, ai_tab2, ai_tab3, ai_tab4, ai_tab5 = st.tabs(
                ["📝 Executive Summary", "💬 Ask BDS MEAL AI", "🎯 Priority Radar", "🗂️ Comment Themes", "📈 Trend Insight"]
            )

            # ---- Executive Summary ----
            with ai_tab1:
                hint("An AI-written narrative of the currently filtered data.")
                if st.button("Generate Executive Summary", key="ai_exec_summary_btn"):
                    with st.spinner("BDS MEAL AI is analyzing..."):
                        st.session_state["ai_exec_summary"] = ai_utils.generate_executive_summary(ai_context)
                if "ai_exec_summary" in st.session_state:
                    with st.container(key="ai_out_exec"):
                        st.markdown(st.session_state["ai_exec_summary"])

            # ---- Ask BDS MEAL AI ----
            with ai_tab2:
                hint(
                    "Ask a question about the currently filtered data. Answers are grounded in the numbers and "
                    "priority sample above. Chat resets when you change filters."
                )
                if "ai_chat_history" not in st.session_state:
                    st.session_state["ai_chat_history"] = []

                with st.form("ai_ask_form", clear_on_submit=True):
                    q = st.text_input(
                        "Your question",
                        placeholder="e.g. Which region needs the most attention right now?",
                    )
                    col_ask, col_clear = st.columns([3, 1])
                    with col_ask:
                        asked = st.form_submit_button("Ask", use_container_width=True)
                    with col_clear:
                        clear_chat = st.form_submit_button("Clear chat", use_container_width=True)

                if clear_chat:
                    st.session_state["ai_chat_history"] = []
                    st.rerun()

                if asked and q.strip():
                    with st.spinner("BDS MEAL AI is thinking..."):
                        answer = ai_utils.answer_question(q.strip(), ai_context)
                    st.session_state["ai_chat_history"].append((q.strip(), answer))

                history = st.session_state.get("ai_chat_history", [])
                if history:
                    turns = "".join(
                        f'<div class="chat-turn"><div class="chat-q">Q: {esc(hq)}</div>'
                        f'<div class="chat-a">{rich(ha)}</div></div>'
                        for hq, ha in reversed(history)
                    )
                    html(f'<div class="chat-scroll">{turns}</div>')
                    hint(f"{len(history)} question(s) in this filter session.")

            # ---- Priority Radar ----
            with ai_tab3:
                hint(
                    "Top open records deterministically ranked by how long they've needed immediate attention "
                    "(oldest first) — AI only writes the suggested next steps below, it does not decide the ranking."
                )
                priority_df = get_priority_records(f_records, f_merged, top_n=5)
                if priority_df.empty:
                    html('<div class="notice ok">🎉 No records currently flagged as needing immediate attention.</div>')
                else:
                    html(html_table(priority_df))
                    if st.button("Get AI Priority Briefing", key="ai_priority_btn"):
                        records_str = priority_df.to_string(index=False)
                        with st.spinner("BDS MEAL AI is analyzing..."):
                            st.session_state["ai_priority_brief"] = ai_utils.generate_priority_narrative(records_str)
                    if "ai_priority_brief" in st.session_state:
                        with st.container(key="ai_out_priority"):
                            st.markdown(st.session_state["ai_priority_brief"])

            # ---- Comment Themes ----
            with ai_tab4:
                hint("AI-clustered themes across officer comments logged on issues.")
                comments_series = f_merged.loc[f_merged["Comment"].astype(str).str.strip() != "", "Comment"]
                if comments_series.empty:
                    hint("No officer comments in the current filter selection.")
                else:
                    if len(comments_series) > 150:
                        hint(f"Only the first 150 of {len(comments_series)} comments in this filter are analyzed.")
                    if st.button("Analyze Comment Themes", key="ai_theme_btn"):
                        sample = [str(c)[:300] for c in comments_series.head(150).tolist()]
                        comments_str = "\n".join(f"- {c}" for c in sample)
                        with st.spinner("BDS MEAL AI is reading comments..."):
                            st.session_state["ai_themes"], st.session_state["ai_themes_err"] = (
                                ai_utils.summarize_comment_themes(comments_str)
                            )
                    themes = st.session_state.get("ai_themes")
                    if themes:
                        theme_df = pd.DataFrame(sorted(themes.items(), key=lambda x: -x[1]), columns=["Theme", "Count"])
                        fig = px.bar(
                            theme_df, x="Count", y="Theme", orientation="h",
                            color="Count", color_continuous_scale="Purples",
                        )
                        style_fig(
                            fig,
                            height=max(300, 32 * len(theme_df)),
                            margin=dict(t=8, b=8, l=8, r=8),
                            showlegend=False, coloraxis_showscale=False,
                            yaxis_title="", xaxis_title="Comments",
                        )
                        fig.update_yaxes(autorange="reversed")
                        st.plotly_chart(fig, use_container_width=True)
                    elif "ai_themes" in st.session_state:
                        hint(
                            "Couldn't extract themes — please try again. Details: "
                            + str(st.session_state.get("ai_themes_err") or "unknown error")
                        )

            # ---- Trend Insight ----
            with ai_tab5:
                hint(
                    "AI narrative on the monthly trend: issues reported, closed, escalated and action taken, "
                    "with cumulative totals (the same figures as the Monthly Issues & Actions chart)."
                )
                trend_for_ai = build_monthly_status_trend(f_merged)
                if trend_for_ai.empty:
                    hint("No dated issues in the current filter selection.")
                elif st.button("Get AI Trend Insight", key="ai_trend_btn"):
                    visits_by_month = build_monthly_trend(f_records, f_merged)[["Period", "Visits"]]
                    trend_display = trend_for_ai.merge(visits_by_month, on="Period", how="left")
                    trend_display["Visits"] = trend_display["Visits"].fillna(0).astype(int)
                    trend_display["Gap"] = trend_display["CumIssues"] - trend_display["CumActionTaken"]
                    trend_display["Period"] = trend_display["Period"].dt.strftime("%b %Y")
                    trend_display = trend_display[[
                        "Period", "Visits", "Issues", "Closed", "Escalated", "ActionTaken",
                        "CumIssues", "CumClosed", "CumEscalated", "CumActionTaken", "Gap",
                    ]]
                    with st.spinner("BDS MEAL AI is analyzing the trend..."):
                        st.session_state["ai_trend_note"] = ai_utils.explain_trend(trend_display.to_string(index=False))
                if "ai_trend_note" in st.session_state:
                    with st.container(key="ai_out_trend"):
                        st.markdown(st.session_state["ai_trend_note"])

# ---------------------------------------------------------------- Staff Leaderboard
section("🏆", "Staff Leaderboard", "Quick problem solvers & best responders", anchor="sec-leaderboard")

all_staff = sorted(f_records["NameofResponsibleStaff"].dropna().unique().tolist())
solvers_df, responders_df = build_leaderboards(f_merged, all_staff)

TOP_N = 3


def leaderboard_html(df: pd.DataFrame, top_n: int = TOP_N) -> str:
    ranked = df[df["Rank"].notna()]
    ranked = ranked[ranked["Rank"] <= top_n]
    if ranked.empty:
        return '<div class="lb-empty">No one has qualified for ranking yet.</div>'
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    out = []
    for _, row in ranked.iterrows():
        rank = int(row["Rank"])
        badge = medals.get(rank, f"#{rank}")
        cls = f"r{rank}" if rank in medals else ""
        out.append(
            f'<div class="lb-card {cls}"><div class="lb-badge">{badge}</div>'
            f'<div class="lb-info"><div class="lb-name">{esc(row["NameofResponsibleStaff"])}</div>'
            f'<div class="lb-metric">{esc(row["MetricDisplay"])}</div></div></div>'
        )
    return "".join(out)


lb1, lb2 = st.columns(2)
with lb1:
    with st.container(key="card_lb1"):
        html('<div class="lb-title">⚡ Top Quick Problem Solvers</div>' + leaderboard_html(solvers_df))
with lb2:
    with st.container(key="card_lb2"):
        html('<div class="lb-title">🤝 Top Best Responders</div>' + leaderboard_html(responders_df))

with st.expander("📋  View full staff leaderboard", expanded=False):
    display_cols = {"Rank": "Rank", "NameofResponsibleStaff": "Staff", "MetricDisplay": "Result"}

    def _display_ready(df):
        out = df[list(display_cols)].rename(columns=display_cols).copy()
        out["Rank"] = out["Rank"].apply(lambda r: f"#{int(r)}" if pd.notna(r) else "—")
        return out

    fl1, fl2 = st.columns(2)
    with fl1:
        with st.container(key="card_fl1"):
            chart_head("Quick Problem Solvers — full ranking")
            html(html_table(_display_ready(solvers_df)))
    with fl2:
        with st.container(key="card_fl2"):
            chart_head("Best Responders — full ranking")
            html(html_table(_display_ready(responders_df)))

# ---------------------------------------------------------------- Charts
section("📊", "Analytics", "Visits, severity and issue distribution", anchor="sec-analytics")

# Row 1
c1, c2, c_age = st.columns(3)

with c1:
    with st.container(key="card_region"):
        chart_head("Visits by Region")
        reg_counts = f_records.groupby("Region")["RecordID"].nunique().reset_index(name="Visits")
        fig = px.pie(
            reg_counts, names="Region", values="Visits", hole=0.48,
            category_orders={"Region": REGION_ORDER},
            color_discrete_sequence=px.colors.qualitative.Set2,
        )
        fig.update_traces(
            textposition="inside",
            textinfo="label+value",
            textfont_size=12,
            hovertemplate="<b>%{label}</b><br>Visits: %{value}<br>Percentage: %{percent}<extra></extra>",
        )
        style_fig(fig, margin=dict(t=8, b=8, l=8, r=8), height=360, showlegend=False)
        st.plotly_chart(fig, use_container_width=True)

with c2:
    with st.container(key="card_sevcat"):
        chart_head("Intervention Category by Severity")
        sev_counts = (
            f_records.groupby("SeverityCategory")["RecordID"]
            .nunique()
            .reindex(RECORD_CATEGORY_ORDER)
            .dropna()
            .reset_index()
        )
        sev_counts.columns = ["Category", "Records"]
        fig = px.pie(
            sev_counts, names="Category", values="Records", hole=0.48,
            category_orders={"Category": RECORD_CATEGORY_ORDER},
            color="Category", color_discrete_map=CATEGORY_COLORS,
        )
        fig.update_traces(
            textposition="inside",
            textinfo="value",
            textfont_size=13,
            hovertemplate="<b>%{label}</b><br>Records: %{value}<br>Percentage: %{percent}<extra></extra>",
        )
        style_fig(
            fig,
            margin=dict(t=8, b=8, l=8, r=8),
            height=360,
            showlegend=True,
            legend=dict(orientation="h", yanchor="bottom", y=-0.18, xanchor="center", x=0.5),
        )
        st.plotly_chart(fig, use_container_width=True)

with c_age:
    with st.container(key="card_issue_age"):
        chart_head("Open Issues by Age")
        age_df, n_age_missing = build_open_issue_age_buckets(f_merged)
        n_open_aged = int(age_df["Issues"].sum())
        if n_open_aged > 0:
            fig = go.Figure(go.Pie(
                labels=age_df["Age"], values=age_df["Issues"], hole=0.48,
                sort=False, direction="clockwise",
                marker=dict(colors=[AGE_BUCKET_COLORS[a] for a in age_df["Age"]]),
                text=[str(v) if v else "" for v in age_df["Issues"]],
                textinfo="text", textposition="inside", textfont_size=13,
                customdata=age_df[["Oldest", "Attention"]].values,
                hovertemplate=(
                    "<b>%{label}</b><br>Open issues: %{value}<br>Percentage: %{percent}"
                    "<br>Oldest in this group: %{customdata[0]} days"
                    "<br>Need immediate attention: %{customdata[1]}<extra></extra>"
                ),
            ))
            fig.add_annotation(
                text=f"<b>{n_open_aged}</b><br>open", x=0.5, y=0.5, showarrow=False, font=dict(size=15),
            )
            style_fig(
                fig,
                margin=dict(t=8, b=8, l=8, r=8),
                height=360,
                showlegend=True,
                legend=dict(orientation="h", yanchor="bottom", y=-0.2, xanchor="center", x=0.5),
            )
            st.plotly_chart(fig, use_container_width=True)
            if n_age_missing:
                hint(f"{n_age_missing} open issue(s) have no Created date and are not shown.")
        else:
            hint("No open issues with a Created date for the current filter selection.")

# Row 2
c3, c4 = st.columns([1.35, 1])

with c3:
    with st.container(key="card_sunburst"):
        chart_head("Issues by Region → District → Status")
        sb_df = f_merged.dropna(subset=["Region", "District", "Status"])
        if not sb_df.empty:
            fig = px.sunburst(
                sb_df, path=["Region", "District", "Status"],
                color="Status", color_discrete_map=STATUS_COLORS,
            )
            fig.update_traces(textinfo="label+value", insidetextorientation="radial")
            style_fig(fig, margin=dict(t=8, b=8, l=8, r=8), height=420)
            st.plotly_chart(fig, use_container_width=True)
        else:
            hint("No issues logged for the current filter selection.")

with c4:
    with st.container(key="card_sev2"):
        chart_head("Issues by Severity")
        sev2_counts = f_merged["Flag"].value_counts().reindex(ISSUE_FLAG_ORDER).dropna().reset_index()
        sev2_counts.columns = ["Flag", "Count"]
        if not sev2_counts.empty:
            fig = px.pie(
                sev2_counts, names="Flag", values="Count", hole=0.48,
                category_orders={"Flag": ISSUE_FLAG_ORDER},
                color="Flag", color_discrete_map=CATEGORY_COLORS,
            )
            fig.update_traces(
                textposition="inside",
                textinfo="value",
                textfont_size=13,
                hovertemplate="<b>%{label}</b><br>Count: %{value}<br>Percentage: %{percent}<extra></extra>",
            )
            style_fig(
                fig,
                margin=dict(t=8, b=8, l=8, r=8),
                height=420,
                showlegend=True,
                legend=dict(orientation="h", yanchor="bottom", y=-0.18, xanchor="center", x=0.5),
            )
            st.plotly_chart(fig, use_container_width=True)
        else:
            hint("No issues logged for the current filter selection.")

# Row 3
with st.container(key="card_staffstatus"):
    chart_head("Issue Status by Responsible Officer")
    staff_status = f_merged.groupby(["NameofResponsibleStaff", "Status"]).size().reset_index(name="Count")
    if not staff_status.empty:
        totals = staff_status.groupby("NameofResponsibleStaff")["Count"].sum()
        order = totals.sort_values(ascending=True).index.tolist()

        _local_status_name = {"Issue": "Open", "Escalated": "Escalated", "Closed": "Closed"}
        fig = go.Figure()
        for s in STATUS_ORDER:
            sub = staff_status[staff_status["Status"] == s].set_index("NameofResponsibleStaff").reindex(order).fillna(0)
            fig.add_trace(go.Bar(
                y=order, x=sub["Count"], name=_local_status_name[s], orientation="h",
                marker_color=STATUS_COLORS[s],
                text=[int(v) if v else "" for v in sub["Count"]],
                textposition="inside",
            ))

        for name in order:
            fig.add_annotation(
                y=name, x=totals[name], text=f"<b>{int(totals[name])}</b>",
                showarrow=False, xanchor="left", xshift=6, font=dict(size=12),
            )

        style_fig(
            fig,
            barmode="stack",
            height=max(400, 30 * len(order)),
            margin=dict(t=10, b=10, l=10, r=45),
            yaxis_title="",
            xaxis_title="Number of issues",
            legend_title="Status",
        )
        st.plotly_chart(fig, use_container_width=True)
    else:
        hint("No issues logged for the current filter selection.")

# Row 4 – Map
section("🗺️", "Field Map", "Geo-tagged monitoring visits", anchor="sec-map")
with st.container(key="card_map"):
    chart_head("Map of Monitoring Visits")
    show_names = st.checkbox("Show beneficiary names on map", value=False)
    label_kwargs = dict(text="BeneficiaryName") if show_names else {}

    map_df = f_records.dropna(subset=["Latitude", "Longitude"]).copy()
    map_df["UnsolvedIssuesDisplay"] = map_df["UnsolvedIssues"].replace("", "None")

    if not map_df.empty:
        fig = px.scatter_map(
            map_df, lat="Latitude", lon="Longitude", color="MapCategory",
            category_orders={"MapCategory": RECORD_CATEGORY_ORDER},
            color_discrete_map=CATEGORY_COLORS,
            hover_name="BeneficiaryName",
            hover_data={
                "Intervention": True, "GND": True, "UnsolvedIssuesDisplay": True,
                "Region": True, "District": True, "Latitude": False, "Longitude": False, "MapCategory": False,
            },
            center=dict(lat=7.87, lon=80.77),   # Sri Lanka
            zoom=7.4, height=620, **label_kwargs,
        )
        fig.update_layout(
            map_style="open-street-map",
            margin=dict(t=0, b=0, l=0, r=0),
            showlegend=False,
            paper_bgcolor="rgba(0,0,0,0)",
        )
        if show_names:
            fig.update_traces(mode="markers+text", textposition="top center", textfont=dict(size=10))
        st.plotly_chart(fig, use_container_width=True)
        html(
            '<div class="legend">'
            '<span style="color:#22c55e"><i style="background:#22c55e"></i>Clean Interventions</span>'
            '<span style="color:#f59e0b"><i style="background:#f59e0b"></i>Need Follow-up</span>'
            '<span style="color:#ef4444"><i style="background:#ef4444"></i>Need immediate attention</span>'
            '<span style="color:#94a3b8"><i style="background:#94a3b8"></i>Unflagged</span>'
            '</div>'
        )
    else:
        hint("No geo-tagged records for the current filter selection.")

# Row 5
c5, c6 = st.columns([1.35, 1])

with c5:
    with st.container(key="card_interv"):
        chart_head("Issue Count by Intervention")
        interv_counts = f_merged.groupby(["Intervention", "Flag"]).size().reset_index(name="Issues")
        if not interv_counts.empty:
            order = interv_counts.groupby("Intervention")["Issues"].sum().sort_values().index.tolist()
            fig = px.bar(
                interv_counts, x="Issues", y="Intervention", color="Flag", orientation="h",
                category_orders={"Intervention": order, "Flag": ISSUE_FLAG_ORDER},
                color_discrete_map=CATEGORY_COLORS,
            )
            style_fig(
                fig,
                height=max(380, 28 * len(order)),
                margin=dict(t=8, b=8, l=8, r=8),
                yaxis_title="", barmode="stack",
            )
            st.plotly_chart(fig, use_container_width=True)
        else:
            hint("No issues logged for the current filter selection.")

with c6:
    with st.container(key="card_types"):
        chart_head("Most Frequent Issue Types")
        top_names = f_merged["IssueName"].value_counts().head(10).index.tolist()
        top_df = (
            f_merged[f_merged["IssueName"].isin(top_names)]
            .groupby(["IssueName", "Flag"])
            .size()
            .reset_index(name="Count")
        )
        if not top_df.empty:
            order = top_df.groupby("IssueName")["Count"].sum().sort_values().index.tolist()
            fig = px.bar(
                top_df, x="Count", y="IssueName", color="Flag", orientation="h",
                category_orders={"IssueName": order, "Flag": ISSUE_FLAG_ORDER},
                color_discrete_map=CATEGORY_COLORS,
            )
            style_fig(
                fig,
                height=380,
                margin=dict(t=8, b=8, l=8, r=8),
                yaxis_title="", barmode="stack",
            )
            st.plotly_chart(fig, use_container_width=True)
        else:
            hint("No issues logged for the current filter selection.")

# Row 6 – monthly trend (full width: 4 bar series + 4 cumulative lines need the room)
with st.container(key="card_trend"):
    chart_head(
        "Monthly Issues & Actions — with Cumulative Trends",
        "Bars: monthly figures (left axis) · Dotted lines: running totals (right axis)",
    )
    trend = build_monthly_status_trend(f_merged)
    if not trend.empty:
        months = trend["Period"].dt.strftime("%b %Y").tolist()
        trend_series = [
            ("Issues", "Issues reported", "#EF4444"),
            ("Closed", "Closed", "#22C55E"),
            ("Escalated", "Escalated", "#F59E0B"),
            ("ActionTaken", "Action taken (Closed + Escalated)", "#3B82F6"),
        ]
        fig = make_subplots(specs=[[{"secondary_y": True}]])
        for col, label, color in trend_series:
            total = float(trend[col].sum())
            pct = trend[col] / total * 100 if total else trend[col] * 0.0
            fig.add_trace(go.Bar(
                x=months, y=trend[col], name=label, marker_color=color, opacity=0.85,
                customdata=pct,
                hovertemplate=(
                    f"<b>%{{x}}</b><br>{label}: %{{y}}"
                    "<br>Share of period total: %{customdata:.1f}%<extra></extra>"
                ),
            ), secondary_y=False)
        for col, label, color in trend_series:
            total = float(trend[col].sum())
            cum = trend[f"Cum{col}"]
            cum_pct = cum / total * 100 if total else cum * 0.0
            fig.add_trace(go.Scatter(
                x=months, y=cum, name=f"{label} (cumulative)", mode="lines+markers",
                line=dict(color=color, width=2.6, dash="dot"), marker=dict(size=6),
                customdata=cum_pct,
                hovertemplate=(
                    f"<b>%{{x}}</b><br>{label} - cumulative: %{{y}}"
                    "<br>Share of period total: %{customdata:.1f}%<extra></extra>"
                ),
            ), secondary_y=True)
        fig.update_xaxes(type="category", categoryorder="array", categoryarray=months)
        fig.update_yaxes(title_text="Monthly count", rangemode="tozero", secondary_y=False)
        fig.update_yaxes(title_text="Cumulative count", rangemode="tozero", showgrid=False, secondary_y=True)
        style_fig(
            fig,
            barmode="group",
            height=470,
            margin=dict(t=10, b=10, l=10, r=10),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        )
        st.plotly_chart(fig, use_container_width=True)
    else:
        hint("No dated issues for the current filter selection.")

# Row 7
c8, c9 = st.columns(2)

with c8:
    with st.container(key="card_resrate"):
        chart_head("Resolution Rate by Region")
        reg_status = f_merged.groupby(["Region", "Status"]).size().unstack(fill_value=0)
        for s in STATUS_ORDER:
            if s not in reg_status.columns:
                reg_status[s] = 0
        reg_status["Total"] = reg_status[STATUS_ORDER].sum(axis=1)
        reg_status = reg_status[reg_status["Total"] > 0].reindex([r for r in REGION_ORDER if r in reg_status.index])
        if not reg_status.empty:
            for s in STATUS_ORDER:
                reg_status[f"{s}_pct"] = reg_status[s] / reg_status["Total"] * 100
            fig = go.Figure()
            status_display_names = {"Issue": "Open", "Escalated": "Escalated", "Closed": "Closed"}

            for s in STATUS_ORDER:
                display_name = status_display_names.get(s, s)
                fig.add_trace(go.Bar(
                    y=reg_status.index,
                    x=reg_status[f"{s}_pct"],
                    name=display_name,
                    orientation="h",
                    marker_color=STATUS_COLORS[s],
                    customdata=reg_status[s],
                    hovertemplate=(
                        "<b>%{y}</b><br>" + display_name + ": %{x:.2f}%"
                        "<br>Count: %{customdata:.0f}<extra></extra>"
                    ),
                ))
            style_fig(
                fig,
                barmode="stack",
                height=380,
                margin=dict(t=10, b=10, l=10, r=10),
                xaxis_title="% of issues",
                legend_title="Status",
            )
            st.plotly_chart(fig, use_container_width=True)
        else:
            hint("No issues logged for the current filter selection.")


with c9:
    with st.container(key="card_stafftype"):
        chart_head("Visits by Responsible Staff Type (CDC / YDC)")
        type_counts = f_records.groupby("ResponsibleStaff")["RecordID"].nunique().reset_index(name="Visits")
        fig = px.bar(
            type_counts, x="ResponsibleStaff", y="Visits", color="ResponsibleStaff",
            color_discrete_sequence=px.colors.qualitative.Pastel,
        )
        style_fig(
            fig,
            height=380,
            margin=dict(t=8, b=8, l=8, r=8),
            showlegend=False,
            xaxis_title="",
        )
        st.plotly_chart(fig, use_container_width=True)

# ---------------------------------------------------------------- Data quality
section("🧪", "Data Quality", "Duplicates, orphans and unmapped issues", anchor="sec-dq")
with st.expander("🧪  View data quality notes", expanded=False):
    with st.container(key="plain_dq"):
        has_duplicates = notes["duplicate_records_dropped"] > 0
        has_orphans = not notes["orphan_issues"].empty
        has_unflagged = bool(notes["unflagged_issue_texts"])

        if not (has_duplicates or has_orphans or has_unflagged):
            html('<div class="notice ok">✨ No data quality issues detected — no duplicates, no orphaned records, no unflagged issues.</div>')
        else:
            if has_duplicates:
                html(
                    f'<div class="notice warn">{notes["duplicate_records_dropped"]} duplicate Record ID row(s) were dropped '
                    "(kept first occurrence). Recommend removing these from SharePoint:</div>"
                )
                html(html_table(notes["duplicate_record_rows"]))

            if has_orphans:
                html(
                    f'<div class="notice warn" style="margin-top:12px">{len(notes["orphan_issues"])} issue row(s) reference a RecordID '
                    "that doesn't exist in the Records list (likely deleted/mistyped records or test entries). "
                    "These were excluded from the dashboard. Recommend removing them from SharePoint:</div>"
                )
                html(html_table(notes["orphan_issues"]))

            if has_unflagged:
                chips = "".join(f'<span class="chip">{esc(t)}</span>' for t in notes["unflagged_issue_texts"])
                html(
                    '<div class="notice warn" style="margin-top:12px">These issue texts didn\'t match the Issue-to-Flag '
                    "mapping sheet, so they are shown as <strong>Unflagged</strong> (likely a mismatched entry in SharePoint):</div>"
                    f'<div class="chip-row" style="margin-top:10px">{chips}</div>'
                )

            if ai_on and (has_duplicates or has_orphans or has_unflagged):
                if st.button("Explain in plain English (BDS MEAL AI)", key="ai_dq_btn"):
                    dq_lines = []
                    if has_duplicates:
                        dq_lines.append(f"{notes['duplicate_records_dropped']} duplicate RecordIDs dropped.")
                    if has_orphans:
                        dq_lines.append(f"{len(notes['orphan_issues'])} issues reference a RecordID that doesn't exist.")
                    if has_unflagged:
                        dq_lines.append(f"{len(notes['unflagged_issue_texts'])} issue texts didn't match the flag mapping sheet.")
                    with st.spinner("BDS MEAL AI is analyzing..."):
                        st.session_state["ai_dq_note"] = ai_utils.explain_data_quality("\n".join(dq_lines))
                if "ai_dq_note" in st.session_state:
                    with st.container(key="ai_out_dq"):
                        st.markdown(st.session_state["ai_dq_note"])

# ---------------------------------------------------------------- Explore & Export
section("🧭", "Explore & Export Data", "Search the filtered records and download as CSV", anchor="sec-explore")
with st.container(key="card_export"):
    search = st.text_input("Search (beneficiary, staff, intervention, district, issue text, comment)", "")

    export_df = build_export_table(f_records, f_merged)
    base_df = export_df          # option lists for the value pickers come from this (stable)
    if search:
        s = search.strip().lower()
        mask = export_df.astype(str).apply(lambda col: col.str.lower().str.contains(s, na=False)).any(axis=1)
        export_df = export_df[mask]

    # ---- Excel-style "tick the values you want" filters (searchable lists) ----
    def _as_text(series: pd.Series) -> pd.Series:
        if pd.api.types.is_datetime64_any_dtype(series):
            return series.dt.strftime("%Y-%m-%d").fillna("")
        return series.fillna("").astype(str)

    _pickable = []
    for _c in base_df.columns:
        _t = _as_text(base_df[_c])
        if _t.nunique() <= 2000 and _t.str.len().max() <= 80:   # skip long free-text columns
            _pickable.append(_c)

    with st.expander("▽  Pick values to filter", expanded=False):
        hint("Choose a column, then tick the values you want. Type inside a list to search it.")
        _default_cols = [c for c in ["BeneficiaryName", "Intervention", "District"] if c in _pickable]
        pick_cols = st.multiselect("Columns to filter by", _pickable, default=_default_cols, key="vf_cols")
        for _c in pick_cols:
            _opts = sorted(_as_text(base_df[_c]).unique().tolist())
            _sig = hashlib.md5("|".join(_opts).encode("utf-8")).hexdigest()[:8]
            _chosen = st.multiselect(_c, _opts, key=f"vf_{_c}_{_sig}")
            if _chosen:
                export_df = export_df[_as_text(export_df[_c]).isin(_chosen)]

    shown_df = export_df
    if _AGGRID_OK:
        # Excel-style per-column filters (typed filter under every header + filter menu).
        # Dates -> plain text so the grid filters them cleanly.
        grid_df = export_df.copy()
        for _c in grid_df.select_dtypes(include=["datetime", "datetimetz"]).columns:
            grid_df[_c] = grid_df[_c].dt.strftime("%Y-%m-%d")

        gb = GridOptionsBuilder.from_dataframe(grid_df)
        gb.configure_default_column(
            filter=True, floatingFilter=True, sortable=True, resizable=True, minWidth=130,
        )
        gb.configure_pagination(paginationAutoPageSize=False, paginationPageSize=25)

        # Long text columns (issues, comments...): wrap the text, grow the row to fit,
        # and show the full text in a tooltip on hover.
        _long_cols = [
            c for c in grid_df.columns
            if not pd.api.types.is_numeric_dtype(grid_df[c])
            and grid_df[c].fillna("").astype(str).str.len().max() > 60
        ]
        for _c in grid_df.columns:
            _col_opts = dict(header_name=_pretty_label(_c))      # nicely spaced column titles
            if _c in _long_cols:
                _col_opts.update(wrapText=True, autoHeight=True, width=380, tooltipField=_c)
            gb.configure_column(_c, **_col_opts)
        gb.configure_grid_options(tooltipShowDelay=300, enableCellTextSelection=True)
        # click a row -> full details appear under the table
        gb.configure_selection("single", use_checkbox=False)

        grid = AgGrid(
            grid_df,
            gridOptions=gb.build(),
            height=560,
            theme="streamlit",
            update_on=["filterChanged", "sortChanged", "selectionChanged"],
            data_return_mode="FILTERED_AND_SORTED",   # only rows left after column filters
            fit_columns_on_grid_load=False,
            key="export_grid",
        )
        _grid_data = grid["data"] if grid is not None else None
        shown_df = pd.DataFrame(_grid_data) if _grid_data is not None else grid_df
        hint(
            f"Showing {len(shown_df):,} of {len(grid_df):,} records (column filters applied). "
            "Click any row to read its full details below."
        )

        # ---- full details of the clicked row ----
        _sel = grid["selected_rows"] if grid is not None else None
        _sel_df = pd.DataFrame(_sel) if _sel is not None else pd.DataFrame()
        if not _sel_df.empty:
            _row = _sel_df.iloc[0]
            _rid = str(_row.get("RecordID", "row"))
            with st.container(key="card_row_detail"):
                html('<div id="sec-details"></div>')
                _bname = str(_row.get("BeneficiaryName") or "").strip() or _rid
                _interv = str(_row.get("Intervention") or "").strip()
                chart_head(f"Record Details : {_bname}", _interv)

                # ---- Google Maps navigation to the beneficiary's GPS point ----
                _lat = pd.to_numeric(_row.get("Latitude"), errors="coerce")
                _lon = pd.to_numeric(_row.get("Longitude"), errors="coerce")
                if pd.notna(_lat) and pd.notna(_lon) and -90 <= _lat <= 90 and -180 <= _lon <= 180:
                    _dest = f"{_lat:.6f},{_lon:.6f}"
                    _b1, _b2, _ = st.columns([1.2, 1, 3])
                    with _b1:
                        st.link_button(
                            "📍 Navigate in Google Maps",
                            f"https://www.google.com/maps/dir/?api=1&destination={_dest}&travelmode=driving",
                            use_container_width=True,
                        )
                    with _b2:
                        st.link_button(
                            "🗺️ View location",
                            f"https://www.google.com/maps/search/?api=1&query={_dest}",
                            use_container_width=True,
                        )
                else:
                    hint("No valid GPS coordinates recorded for this beneficiary, so the map link isn't available.")

                # the issue table below replaces these two rolled-up text columns
                # (name / intervention are in the title; coordinates are behind the map buttons)
                _skip_cols = {
                    "Issues (Name [Status/Flag])", "Officer Comments",
                    "BeneficiaryName", "Intervention", "Latitude", "Longitude",
                    "UnsolvedIssues",   # the issues table above already shows every issue with its status
                }
                _short, _long = [], []
                for _c, _v in _row.items():
                    if str(_c).startswith("_") or _c in _skip_cols or pd.isna(_v) or str(_v).strip() == "":
                        continue
                    (_long if (_c in _long_cols or len(str(_v)) > 80) else _short).append((str(_c), str(_v)))
                _short = [(_pretty_label(k), v) for k, v in _short]
                if _short:
                    html(html_table(pd.DataFrame(_short, columns=["Field", "Value"])))

                # ---- issues of this record (always the FULL list, ignoring sidebar status/flag filters) ----
                rec_issues = merged[merged["RecordID1"] == _rid]
                chart_head("Issues logged for this record")
                if rec_issues.empty:
                    html('<div class="notice ok">✨ No issues were logged for this record — clean visit.</div>')
                else:
                    _n = rec_issues["Status"].value_counts()
                    html(
                        '<div class="chip-row">'
                        f'<span class="chip">{len(rec_issues)} issue(s)</span>'
                        f'<span class="chip" style="border-color:#DC2626;">🔴 Open: {int(_n.get("Issue", 0))}</span>'
                        f'<span class="chip" style="border-color:#F97316;">🟠 Escalated: {int(_n.get("Escalated", 0))}</span>'
                        f'<span class="chip" style="border-color:#16A34A;">🟢 Closed: {int(_n.get("Closed", 0))}</span>'
                        "</div>"
                    )
                    html(record_issues_html(rec_issues))
                for _c, _v in _long:
                    st.text_area(
                        _pretty_label(_c), _v, height=min(400, 80 + 22 * (len(_v) // 90 + _v.count("\n"))),
                        key=f"detail_{_rid}_{_c}", disabled=True,
                    )
    else:
        # Fallback if streamlit-aggrid isn't installed: plain table, no column filters
        st.dataframe(export_df, use_container_width=True)

    st.download_button(
        "⬇️ Download filtered data as CSV",
        data=shown_df.to_csv(index=False).encode("utf-8-sig"),
        file_name="fims_dashboard_export.csv",
        mime="text/csv",
    )

html(
    f'<div class="foot">{FOOT_IMG}<div>FIMS Dashboard — Berendina Development Services (Gte) Ltd., '
    'MEAL Unit. Internal use only.</div></div>'
)
