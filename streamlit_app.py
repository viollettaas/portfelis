"""Mano akcijų portfelis. Paleidimas: streamlit run streamlit_app.py"""
import streamlit as st

import data
import portfelis

st.set_page_config(page_title="Portfelis", page_icon="💼", layout="wide")


@st.cache_data(ttl=3600, show_spinner="Ieškoma…")
def get_search(query: str) -> list[dict]:
    return data.search_stocks(query)


@st.cache_data(ttl=3600, show_spinner=False)
def get_rates(currencies: tuple[str, ...]) -> dict[str, float]:
    return data.fetch_fx(list(currencies))


st.title("Mano portfelis")
portfelis.show(get_search, get_rates)
