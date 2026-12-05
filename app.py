"""Streamlit entry point for the London Schools Energy Benchmark app.

Run with `make app`. Each page lives in `app_pages/`.
"""

import streamlit as st

from app_pages.shared import BENCHMARKS_PATH, QA_SUMMARY_PATH


def main() -> None:
    st.set_page_config(
        page_title="London Schools Energy",
        page_icon=":material/bolt:",
        layout="wide",
    )

    if not BENCHMARKS_PATH.exists() or not QA_SUMMARY_PATH.exists():
        st.error("Processed CSVs not found. Run `make run-london` first.")
        st.stop()

    nav = st.navigation(
        [
            st.Page(
                "app_pages/about.py",
                title="About",
                icon=":material/info:",
                default=True,
            ),
            st.Page(
                "app_pages/data_overview.py",
                title="Data overview",
                icon=":material/account_tree:",
            ),
            st.Page(
                "app_pages/dashboard.py",
                title="Dashboard",
                icon=":material/monitoring:",
            ),
        ]
    )
    st.sidebar.caption(
        ":material/dark_mode: Dark mode: open the menu (⋮, top right) and choose Dark."
    )
    nav.run()


if __name__ == "__main__":
    main()
