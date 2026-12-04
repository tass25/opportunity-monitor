"""
Streamlit dashboard — Opportunity Monitor.
Deloitte brand: green, black, white. Clean, minimal.
"""

import asyncio
import html as html_lib
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st
from sqlalchemy import func, or_, select

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.classifier import DELOITTE_SECTORS, NON_DELOITTE_SECTORS
from core.database import SessionLocal, init_db, refresh_stale_scores
from core.models import CollectionRun, Opportunity, Source

init_db()
refresh_stale_scores()

# ---------------------------------------------------------------------------
# Brand palette
# ---------------------------------------------------------------------------
GREEN = "#86BC25"
GREEN_DARK = "#2C5234"
BLACK = "#000000"
WHITE = "#FFFFFF"
GREY_200 = "#E8E8E8"
GREY_500 = "#75787B"
BLUE = "#0076A8"
ORANGE = "#ED8B00"
RED = "#D32F2F"
TEAL = "#0097A9"

SECTOR_COLORS = {
    "IT & Technology": BLUE,
    "Audit & Assurance": GREEN,
    "Consulting": GREEN_DARK,
    "Tax & Legal": ORANGE,
    "Risk Advisory": RED,
    "Financial Advisory": TEAL,
    "Human Capital": "#62B5E5",
    "Construction": GREY_500,
    "Agriculture": GREY_500,
    "Medical & Health Supplies": GREY_500,
    "Transport & Vehicles": GREY_500,
    "Supplies & Equipment": GREY_500,
    "Unclassified": "#BDBDBD",
}

# ---------------------------------------------------------------------------
# Page config & CSS
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="Opportunity Monitor — Deloitte",
    page_icon=":green_circle:",
    layout="wide",
)

st.markdown(f"""
<style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
    html, body, [class*="css"] {{ font-family: 'Inter', sans-serif; }}
    #MainMenu, header, footer {{ visibility: hidden; }}
    section[data-testid="stSidebar"] {{ background: {WHITE}; border-right: 1px solid {GREY_200}; }}
    div[data-testid="stVerticalBlock"] > div {{ gap: 0.4rem; }}
    .block-container {{ padding-top: 2rem; }}
    hr {{ border-color: {GREY_200} !important; }}

    .metric-card {{
        background: {WHITE}; border: 1px solid {GREY_200}; border-radius: 12px;
        padding: 18px 22px; text-align: center;
    }}
    .metric-card .value {{ font-size: 1.9rem; font-weight: 700; color: {BLACK}; line-height: 1.2; }}
    .metric-card .label {{ font-size: 0.75rem; color: {GREY_500}; text-transform: uppercase; letter-spacing: 0.8px; margin-top: 4px; }}
    .metric-card.green {{ border-left: 4px solid {GREEN}; }}
    .metric-card.blue {{ border-left: 4px solid {BLUE}; }}
    .metric-card.orange {{ border-left: 4px solid {ORANGE}; }}

    .opp-card {{
        background: {WHITE}; border: 1px solid {GREY_200}; border-left: 3px solid {GREEN};
        border-radius: 8px; padding: 14px 18px; margin-bottom: 6px;
        transition: box-shadow 0.15s ease;
    }}
    .opp-card:hover {{ box-shadow: 0 4px 12px rgba(0,0,0,0.08); }}
    .opp-title {{ font-size: 0.92rem; font-weight: 600; color: {BLACK}; line-height: 1.4; margin-bottom: 8px; }}
    .opp-title a {{ color: {BLACK}; text-decoration: none; }}
    .opp-title a:hover {{ color: {GREEN_DARK}; text-decoration: underline; }}
    .opp-meta {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 0.78rem; color: {GREY_500}; }}
    .opp-details {{ font-size: 0.74rem; color: {GREY_500}; margin-top: 6px; }}

    .tag {{ display: inline-block; padding: 2px 10px; border-radius: 100px; font-size: 0.7rem; font-weight: 600; color: {WHITE}; }}
    .src {{ display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 0.68rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.4px; background: {BLACK}; color: {WHITE}; }}
    .lang-fr {{ display: inline-block; padding: 1px 6px; border-radius: 3px; font-size: 0.68rem; font-weight: 700; background: {GREEN}22; color: {GREEN_DARK}; }}
    .lang-en {{ display: inline-block; padding: 1px 6px; border-radius: 3px; font-size: 0.68rem; font-weight: 700; background: {BLUE}22; color: {BLUE}; }}

    .dl-urgent {{ color: {RED}; font-weight: 700; }}
    .dl-soon {{ color: {ORANGE}; font-weight: 600; }}
    .dl-ok {{ color: {GREEN_DARK}; }}
    .dl-expired {{ color: {GREY_500}; text-decoration: line-through; }}
    .dl-none {{ color: #BDBDBD; }}

</style>
""", unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def esc(text: str) -> str:
    return html_lib.escape(text) if text else ""


def sector_pills(tags: str | None) -> str:
    if not tags:
        return ""
    return " ".join(
        f'<span class="tag" style="background:{SECTOR_COLORS.get(t.strip(), "#BDBDBD")}">{esc(t.strip())}</span>'
        for t in tags.split(",")
    )


def fmt_deadline(dl: datetime | None) -> str:
    if not dl:
        return '<span class="dl-none">No deadline</span>'
    days = (dl - datetime.now()).days
    d = dl.strftime("%d %b %Y")
    if days < 0:
        return f'<span class="dl-expired">{d}</span>'
    if days <= 3:
        return f'<span class="dl-urgent">{d} — {days}d left</span>'
    if days <= 14:
        return f'<span class="dl-soon">{d} — {days}d left</span>'
    return f'<span class="dl-ok">{d}</span>'


def metric(value: str, label: str, style: str = "green") -> str:
    return f'<div class="metric-card {style}"><div class="value">{value}</div><div class="label">{label}</div></div>'


def render_card(opp) -> str:
    title = esc(opp.title[:180])
    if opp.url:
        url = esc(opp.url)
        title_html = f'<a href="{url}" target="_blank">{title}</a>'
    else:
        title_html = title

    pills = sector_pills(opp.sector_tags)
    dl = fmt_deadline(opp.deadline)

    lang = ""
    if opp.language_group == "FR":
        lang = '<span class="lang-fr">FR</span>'
    elif opp.language_group == "EN":
        lang = '<span class="lang-en">EN</span>'

    details = []
    if opp.buyer:
        details.append(esc(opp.buyer))
    if opp.notice_type:
        details.append(esc(opp.notice_type))
    if opp.value_amount:
        details.append(f"{opp.value_amount:,.0f} {esc(opp.value_currency or '')}")
    if opp.published_date:
        details.append(f"Published {opp.published_date.strftime('%d %b %Y')}")
    details_html = f'<div class="opp-details">{" · ".join(details)}</div>' if details else ""

    verdict = (opp.screening_verdict or "").lower()
    border_color = {
        "high": GREEN, "medium": BLUE, "low": ORANGE, "excluded": GREY_500,
    }.get(verdict, GREEN)

    return f"""<div class="opp-card" style="border-left-color:{border_color};">
<div class="opp-title">{title_html}</div>
<div class="opp-meta">
<span class="src">{esc(opp.source_id)}</span>
<span>{esc(opp.country or 'N/A')}</span>
{lang} {pills}
<span style="margin-left:auto;">{dl}</span>
</div>
{details_html}
</div>"""


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
with SessionLocal() as session:
    sources = session.execute(select(Source)).scalars().all()
    source_names = {s.id: s.name for s in sources}

    total_opps = session.execute(select(func.count(Opportunity.id))).scalar() or 0
    deloitte_count = session.execute(
        select(func.count(Opportunity.id)).where(Opportunity.deloitte_relevant.is_(True))
    ).scalar() or 0

    now = datetime.now()
    active_count = session.execute(
        select(func.count(Opportunity.id)).where(Opportunity.deadline > now)
    ).scalar() or 0
    expired_count = session.execute(
        select(func.count(Opportunity.id)).where(
            Opportunity.deadline.isnot(None), Opportunity.deadline <= now,
        )
    ).scalar() or 0
    fr_count = session.execute(
        select(func.count(Opportunity.id)).where(Opportunity.language_group == "FR")
    ).scalar() or 0
    en_count = session.execute(
        select(func.count(Opportunity.id)).where(Opportunity.language_group == "EN")
    ).scalar() or 0
    shortlist_count = session.execute(
        select(func.count(Opportunity.id)).where(Opportunity.screening_verdict == "High")
    ).scalar() or 0

    latest_run = session.execute(
        select(CollectionRun.started_at).order_by(CollectionRun.started_at.desc()).limit(1)
    ).scalar()

    all_tags_raw = session.execute(
        select(Opportunity.sector_tags).where(Opportunity.sector_tags.isnot(None))
    ).scalars().all()

sector_counts: dict[str, int] = {}
for s in all_tags_raw:
    for t in s.split(","):
        t = t.strip()
        if t:
            sector_counts[t] = sector_counts.get(t, 0) + 1


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
with st.sidebar:
    st.markdown(f"""
    <div style="padding:1.2rem 0 0.5rem 0;">
        <span style="font-size:1.5rem; font-weight:800; color:{GREEN}; letter-spacing:2px;">DELOITTE</span>
        <div style="font-size:0.82rem; color:{GREY_500}; margin-top:2px;">Opportunity Monitor</div>
    </div>
    """, unsafe_allow_html=True)

    st.markdown("")

    with st.expander("Run Collection", expanded=False, icon=":material/play_arrow:"):
        selected_sources = st.multiselect(
            "Sources",
            options=list(source_names.keys()),
            default=list(source_names.keys()),
            format_func=lambda x: source_names.get(x, x),
        )
        if st.button("Collect Now", type="primary", use_container_width=True):
            with st.spinner("Collecting..."):
                from orchestrator.runner import run_collection
                results = asyncio.run(run_collection(selected_sources))
                for r in results:
                    if r.status == "success":
                        st.success(f"{r.source_id}: {len(r.opportunities)} found")
                    else:
                        st.error(f"{r.source_id}: {r.error}")
                st.rerun()

    st.divider()

    language_group_filter = st.radio("Language", ["All", "Francophone", "Anglophone"], horizontal=True)

    deadline_filter = st.radio("Deadline", ["All", "Active", "Urgent (< 7d)", "Expiring (< 30d)"])

    verdict_filter = st.radio(
        "Screening",
        ["All", "High", "Medium", "Low", "Excluded"],
        horizontal=True,
    )

    deloitte_only = st.toggle("Deloitte-relevant only", value=False)

    all_sectors = sorted(DELOITTE_SECTORS) + sorted(NON_DELOITTE_SECTORS) + ["Unclassified"]
    sector_filter = st.multiselect("Sectors", options=all_sectors)

    source_filter = st.multiselect(
        "Sources", options=list(source_names.keys()),
        format_func=lambda x: source_names.get(x, x),
    )

    keyword_filter = st.text_input("Search titles")
    country_filter = st.text_input("Country")


# ---------------------------------------------------------------------------
# Header + Metrics
# ---------------------------------------------------------------------------
st.markdown(f"""
<div style="display:flex; align-items:center; gap:14px; margin-bottom:4px;">
    <div style="width:4px; height:32px; background:{GREEN}; border-radius:2px;"></div>
    <span style="font-size:1.6rem; font-weight:700; color:{BLACK};">Opportunity Monitor</span>
</div>
""", unsafe_allow_html=True)
st.caption("Deloitte Conseil Tunisie — Tender Intelligence Platform")
st.markdown("")

c1, c2, c3, c4, c5, c6 = st.columns(6)
c1.markdown(metric(f"{total_opps:,}", "Total"), unsafe_allow_html=True)
c2.markdown(metric(f"{shortlist_count:,}", "Shortlisted", "green"), unsafe_allow_html=True)
c3.markdown(metric(f"{deloitte_count:,}", "Deloitte Relevant"), unsafe_allow_html=True)
c4.markdown(metric(f"{active_count:,}", "Active", "blue"), unsafe_allow_html=True)
c5.markdown(metric(f"{fr_count:,}", "Francophone"), unsafe_allow_html=True)
c6.markdown(metric(
    latest_run.strftime("%d %b") if latest_run else "—", "Last Run", "blue"
), unsafe_allow_html=True)

st.markdown("")

# ---------------------------------------------------------------------------
# Shared chart config
# ---------------------------------------------------------------------------
plotly_layout = dict(
    paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
    margin=dict(l=0, r=0, t=30, b=0),
    font=dict(family="Inter", size=12, color=GREY_500),
    height=240,
)


def _build_filtered_query(*, exclude_expired: bool = True):
    """Build the opportunity query with sidebar filters applied."""
    query = select(Opportunity).order_by(
        Opportunity.screening_score.desc().nullslast(),
        Opportunity.collected_at.desc(),
    )
    if exclude_expired:
        query = query.where(
            or_(Opportunity.deadline.is_(None), Opportunity.deadline > now)
        )
    else:
        query = query.where(
            Opportunity.deadline.isnot(None), Opportunity.deadline <= now
        )

    if verdict_filter != "All":
        query = query.where(Opportunity.screening_verdict == verdict_filter)
    if language_group_filter == "Francophone":
        query = query.where(Opportunity.language_group == "FR")
    elif language_group_filter == "Anglophone":
        query = query.where(Opportunity.language_group == "EN")
    if exclude_expired:
        if deadline_filter == "Active":
            query = query.where(Opportunity.deadline > now)
        elif deadline_filter == "Urgent (< 7d)":
            query = query.where(Opportunity.deadline > now, Opportunity.deadline <= now + timedelta(days=7))
        elif deadline_filter == "Expiring (< 30d)":
            query = query.where(Opportunity.deadline > now, Opportunity.deadline <= now + timedelta(days=30))
    if sector_filter:
        query = query.where(or_(*[Opportunity.sector_tags.contains(s) for s in sector_filter]))
    if deloitte_only:
        query = query.where(Opportunity.deloitte_relevant.is_(True))
    if source_filter:
        query = query.where(Opportunity.source_id.in_(source_filter))
    if keyword_filter:
        query = query.where(Opportunity.title.ilike(f"%{keyword_filter}%"))
    if country_filter:
        query = query.where(Opportunity.country.ilike(f"%{country_filter}%"))
    return query


def _render_cards(opps):
    if not opps:
        st.info("No opportunities match your filters.")
        return
    batch_size = 20
    for i in range(0, len(opps), batch_size):
        batch = opps[i:i + batch_size]
        st.markdown("\n".join(render_card(o) for o in batch), unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Tabs
# ---------------------------------------------------------------------------
tab_active, tab_expired = st.tabs([
    f"Active ({total_opps - expired_count:,})",
    f"Expired ({expired_count:,})",
])

# ---- Active tab ----
with tab_active:
    ch1, ch2, ch3 = st.columns(3)

    with ch1:
        with SessionLocal() as session:
            country_counts = session.execute(
                select(Opportunity.country, func.count(Opportunity.id))
                .where(
                    Opportunity.country.isnot(None), Opportunity.country != "",
                    or_(Opportunity.deadline.is_(None), Opportunity.deadline > now),
                )
                .group_by(Opportunity.country)
                .order_by(func.count(Opportunity.id).desc())
                .limit(10)
            ).all()
        if country_counts:
            df_c = pd.DataFrame(country_counts, columns=["Country", "Count"])
            fig = px.bar(df_c, x="Count", y="Country", orientation="h", color_discrete_sequence=[GREEN])
            fig.update_layout(**plotly_layout, title="Top Countries",
                              yaxis=dict(autorange="reversed"), xaxis=dict(showgrid=False))
            fig.update_traces(hovertemplate="%{y}: %{x}")
            st.plotly_chart(fig, width="stretch")

    with ch2:
        with SessionLocal() as session:
            no_deadline = session.execute(
                select(func.count(Opportunity.id)).where(Opportunity.deadline.is_(None))
            ).scalar() or 0
            urgent = session.execute(
                select(func.count(Opportunity.id)).where(
                    Opportunity.deadline > now, Opportunity.deadline <= now + timedelta(days=7)
                )
            ).scalar() or 0
            expiring = session.execute(
                select(func.count(Opportunity.id)).where(
                    Opportunity.deadline > now + timedelta(days=7),
                    Opportunity.deadline <= now + timedelta(days=30),
                )
            ).scalar() or 0
        upcoming = active_count - urgent - expiring
        if upcoming < 0:
            upcoming = 0
        df_dl = pd.DataFrame({
            "Status": ["Urgent (< 7d)", "Expiring (< 30d)", "Later", "No deadline"],
            "Count": [urgent, expiring, upcoming, no_deadline],
        })
        df_dl = df_dl[df_dl["Count"] > 0]
        dl_colors = {"Urgent (< 7d)": RED, "Expiring (< 30d)": ORANGE, "Later": GREEN, "No deadline": GREY_200}
        fig = px.pie(df_dl, names="Status", values="Count", hole=0.55,
                     color="Status", color_discrete_map=dl_colors)
        fig.update_layout(**plotly_layout, title="By Deadline",
                          showlegend=True, legend=dict(orientation="h", y=-0.1))
        fig.update_traces(textinfo="percent+value", textfont_size=11)
        st.plotly_chart(fig, width="stretch")

    with ch3:
        if sector_counts:
            top = sorted(sector_counts.items(), key=lambda x: x[1], reverse=True)[:8]
            df_sec = pd.DataFrame(top, columns=["Sector", "Count"])
            fig = px.bar(df_sec, x="Count", y="Sector", orientation="h",
                         color="Sector", color_discrete_map=SECTOR_COLORS)
            fig.update_layout(**plotly_layout, title="Top Sectors",
                              yaxis=dict(autorange="reversed"), xaxis=dict(showgrid=False),
                              showlegend=False)
            st.plotly_chart(fig, width="stretch")

    st.divider()

    with SessionLocal() as session:
        active_opps = session.execute(_build_filtered_query(exclude_expired=True)).scalars().all()
    _render_cards(active_opps)

# ---- Expired tab ----
with tab_expired:
    ech1, ech2 = st.columns(2)

    with ech1:
        with SessionLocal() as session:
            exp_country = session.execute(
                select(Opportunity.country, func.count(Opportunity.id))
                .where(
                    Opportunity.country.isnot(None), Opportunity.country != "",
                    Opportunity.deadline.isnot(None), Opportunity.deadline <= now,
                )
                .group_by(Opportunity.country)
                .order_by(func.count(Opportunity.id).desc())
                .limit(10)
            ).all()
        if exp_country:
            df_ec = pd.DataFrame(exp_country, columns=["Country", "Count"])
            fig = px.bar(df_ec, x="Count", y="Country", orientation="h", color_discrete_sequence=[GREY_500])
            fig.update_layout(**plotly_layout, title="Expired — By Country",
                              yaxis=dict(autorange="reversed"), xaxis=dict(showgrid=False))
            fig.update_traces(hovertemplate="%{y}: %{x}")
            st.plotly_chart(fig, width="stretch")

    with ech2:
        with SessionLocal() as session:
            exp_source = session.execute(
                select(Opportunity.source_id, func.count(Opportunity.id))
                .where(Opportunity.deadline.isnot(None), Opportunity.deadline <= now)
                .group_by(Opportunity.source_id)
                .order_by(func.count(Opportunity.id).desc())
            ).all()
        if exp_source:
            df_es = pd.DataFrame(exp_source, columns=["Source", "Count"])
            fig = px.bar(df_es, x="Count", y="Source", orientation="h", color_discrete_sequence=[GREY_500])
            fig.update_layout(**plotly_layout, title="Expired — By Source",
                              yaxis=dict(autorange="reversed"), xaxis=dict(showgrid=False))
            fig.update_traces(hovertemplate="%{y}: %{x}")
            st.plotly_chart(fig, width="stretch")

    st.divider()

    with SessionLocal() as session:
        expired_opps = session.execute(_build_filtered_query(exclude_expired=False)).scalars().all()
    _render_cards(expired_opps)
