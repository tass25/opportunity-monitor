"""
Streamlit dashboard for the Opportunity Monitor.

Shows collected opportunities, source status, and run history.
"""

import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path

import streamlit as st
from sqlalchemy import func, select

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.database import SessionLocal, init_db
from core.models import AuditLog, CollectionRun, Opportunity, Source

init_db()

st.set_page_config(
    page_title="Opportunity Monitor",
    page_icon="🔍",  # noqa: RUF001
    layout="wide",
)

st.title("Opportunity Monitor")
st.caption("Multi-source tender opportunity collector — POC")


# --- Sidebar: Controls ---
with st.sidebar:
    st.header("Controls")

    with SessionLocal() as session:
        sources = session.execute(select(Source)).scalars().all()
        source_names = {s.id: s.name for s in sources}

    selected_sources = st.multiselect(
        "Sources to collect",
        options=list(source_names.keys()),
        default=list(source_names.keys()),
        format_func=lambda x: source_names.get(x, x),
    )

    if st.button("Run Collection Now", type="primary"):
        with st.spinner("Collecting opportunities..."):
            from orchestrator.runner import run_collection

            results = asyncio.run(run_collection(selected_sources))
            for r in results:
                if r.status == "success":
                    st.success(f"{r.source_id}: {len(r.opportunities)} found ({r.duration_seconds}s)")
                else:
                    st.error(f"{r.source_id}: {r.error}")
            st.rerun()

    st.divider()
    st.header("Filters")

    source_filter = st.multiselect(
        "Filter by source",
        options=list(source_names.keys()),
        format_func=lambda x: source_names.get(x, x),
    )

    keyword_filter = st.text_input("Search in titles")

    country_filter = st.text_input("Filter by country")


# --- Main: Metrics ---
with SessionLocal() as session:
    total_opps = session.execute(select(func.count(Opportunity.id))).scalar() or 0

    total_runs = session.execute(select(func.count(CollectionRun.id))).scalar() or 0

    latest_run = session.execute(
        select(CollectionRun.started_at)
        .order_by(CollectionRun.started_at.desc())
        .limit(1)
    ).scalar()

col1, col2, col3, col4 = st.columns(4)
col1.metric("Total Opportunities", total_opps)
col2.metric("Sources", len(source_names))
col3.metric("Collection Runs", total_runs)
col4.metric(
    "Last Run",
    latest_run.strftime("%Y-%m-%d %H:%M") if latest_run else "Never",
)


# --- Tabs ---
tab_opps, tab_runs, tab_audit = st.tabs(["Opportunities", "Run History", "Audit Log"])


# --- Tab 1: Opportunities ---
with tab_opps:
    with SessionLocal() as session:
        query = select(Opportunity).order_by(Opportunity.collected_at.desc())

        if source_filter:
            query = query.where(Opportunity.source_id.in_(source_filter))
        if keyword_filter:
            query = query.where(Opportunity.title.ilike(f"%{keyword_filter}%"))
        if country_filter:
            query = query.where(Opportunity.country.ilike(f"%{country_filter}%"))

        query = query.limit(200)
        opportunities = session.execute(query).scalars().all()

    if not opportunities:
        st.info("No opportunities collected yet. Click 'Run Collection Now' to start.")
    else:
        st.subheader(f"Showing {len(opportunities)} opportunities")

        for opp in opportunities:
            with st.expander(
                f"**{opp.title[:120]}** — {opp.source_id} | {opp.country or 'N/A'}",
                expanded=False,
            ):
                cols = st.columns([2, 1, 1])
                with cols[0]:
                    if opp.description:
                        st.write(opp.description[:500])
                    if opp.url:
                        st.markdown(f"[View original notice]({opp.url})")
                with cols[1]:
                    st.write(f"**Source:** {opp.source_id}")
                    st.write(f"**Country:** {opp.country or 'N/A'}")
                    st.write(f"**Region:** {opp.region or 'N/A'}")
                    st.write(f"**Sector:** {opp.sector or 'N/A'}")
                with cols[2]:
                    st.write(f"**Buyer:** {opp.buyer or 'N/A'}")
                    st.write(f"**Deadline:** {opp.deadline.strftime('%Y-%m-%d') if opp.deadline else 'N/A'}")
                    st.write(f"**Published:** {opp.published_date.strftime('%Y-%m-%d') if opp.published_date else 'N/A'}")
                    st.write(f"**Type:** {opp.notice_type or 'N/A'}")
                    if opp.value_amount:
                        st.write(f"**Value:** {opp.value_amount:,.0f} {opp.value_currency or ''}")


# --- Tab 2: Run History ---
with tab_runs:
    with SessionLocal() as session:
        runs = session.execute(
            select(CollectionRun).order_by(CollectionRun.started_at.desc()).limit(50)
        ).scalars().all()

    if not runs:
        st.info("No collection runs yet.")
    else:
        run_data = []
        for run in runs:
            run_data.append({
                "Source": run.source_id,
                "Status": run.status.value,
                "Found": run.opportunities_found,
                "New": run.opportunities_new,
                "Started": run.started_at.strftime("%Y-%m-%d %H:%M") if run.started_at else "",
                "Error": run.error_message or "",
            })
        st.dataframe(run_data, use_container_width=True)


# --- Tab 3: Audit Log ---
with tab_audit:
    with SessionLocal() as session:
        logs = session.execute(
            select(AuditLog).order_by(AuditLog.timestamp.desc()).limit(100)
        ).scalars().all()

    if not logs:
        st.info("No audit entries yet.")
    else:
        log_data = []
        for log in logs:
            log_data.append({
                "Time": log.timestamp.strftime("%Y-%m-%d %H:%M:%S") if log.timestamp else "",
                "Source": log.source_id or "",
                "Event": log.event,
                "Details": log.details or "",
            })
        st.dataframe(log_data, use_container_width=True)
