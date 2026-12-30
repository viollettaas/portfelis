"""Asmeninis portfelis: pirkimai, pardavimai ir pelnas pagal naujausias kainas.

Portfelis saugomas tik naudotojo naršyklėje (localStorage), ne serveryje ir ne GitHub.
"""
from __future__ import annotations

import datetime as dt
import io
import uuid

import pandas as pd
import streamlit as st

import data

# Vienas įrašas – vienas pirkimas. Tuščia pardavimo data reiškia, kad akcija dar turima.
COLUMNS = ["Įsigijimo data", "VP", "Valiuta", "Kiekis", "Pirkimo kaina", "Komisas", "Biržos kom.",
           "Realizavimo data", "Pardavimo kaina", "Pardavimo komisas", "Pardavimo biržos kom.", "Div. mokestis %"]
FEES = ["Komisas", "Biržos kom.", "Pardavimo komisas", "Pardavimo biržos kom."]
TAX = "Div. mokestis %"
DEFAULT_TAX = 15.0  # JAV ir Nyderlandų įprastas tarifas pagal sutartis su Lietuva; keičiamas kiekvienam įrašui
NUMBERS = ["Kiekis", "Pirkimo kaina", "Pardavimo kaina", *FEES, TAX]
DATES = ["Įsigijimo data", "Realizavimo data"]
REFRESH = "5m"


def empty() -> pd.DataFrame:
    return clean(pd.DataFrame(columns=COLUMNS))


def clean(frame: pd.DataFrame) -> pd.DataFrame:
    """Suvienodina tipus ir patikrina įrašus. Meta ValueError su naudotojui skirtu tekstu."""
    missing = [c for c in COLUMNS[:5] if c not in frame.columns]
    if missing:
        raise ValueError(f"Trūksta stulpelių: {', '.join(missing)}.")
    out = frame.reindex(columns=COLUMNS).dropna(how="all").reset_index(drop=True)
    for c in DATES:
        given = out[c].notna() & (out[c].astype(str).str.strip() != "")
        out[c] = pd.to_datetime(out[c].where(given), errors="coerce").dt.normalize().astype("datetime64[ns]")
        if (given & out[c].isna()).any():
            raise ValueError(f"Stulpelyje „{c}“ yra neteisinga data. Rašykite taip: 2026-12-29.")
    for c in NUMBERS:
        given = out[c].notna() & (out[c].astype(str).str.strip() != "")
        text = out[c].astype(str).str.replace(r"\s", "", regex=True).str.replace(",", ".")
        out[c] = pd.to_numeric(text.where(given), errors="coerce").astype(float)
        if (given & out[c].isna()).any():
            raise ValueError(f"Stulpelyje „{c}“ yra ne skaičius.")
    out[FEES] = out[FEES].fillna(0.0)
    out[TAX] = out[TAX].fillna(DEFAULT_TAX)
    if not out[TAX].between(0, 100).all():
        raise ValueError("Dividendų mokestis turi būti nuo 0 iki 100 %.")
    for c in ("VP", "Valiuta"):
        out[c] = out[c].fillna("").astype(str).str.strip().str.upper()
    if ((out.VP == "") | (out.Valiuta == "") | out["Įsigijimo data"].isna()).any():
        raise ValueError("Kiekvienam įrašui reikia įsigijimo datos, VP ir valiutos.")
    if not ((out.Kiekis > 0) & (out["Pirkimo kaina"] >= 0)).all():
        raise ValueError("Kiekis turi būti didesnis už 0, o pirkimo kaina įrašyta.")
    if (out[FEES] < 0).any().any() or (out["Pardavimo kaina"] < 0).any():
        raise ValueError("Kainos ir komisai negali būti neigiami.")
    if (out["Realizavimo data"].notna() != out["Pardavimo kaina"].notna()).any():
        raise ValueError("Parduotai akcijai reikia ir realizavimo datos, ir pardavimo kainos. Dar turimai abu laukus palikite tuščius.")
    if (out["Realizavimo data"] < out["Įsigijimo data"]).any():
        raise ValueError("Realizavimo data negali būti ankstesnė už įsigijimo datą.")
    return out


def to_csv(lots: pd.DataFrame) -> str:
    return lots.to_csv(index=False, date_format="%Y-%m-%d")


def from_csv(text: str) -> pd.DataFrame:
    try:
        # Excel lietuviškai atskiria kabliataškiu, o programa – kableliu.
        sep = ";" if text.split("\n", 1)[0].count(";") > 3 else ","
        frame = pd.read_csv(io.StringIO(text.lstrip("\ufeff")), sep=sep, dtype=str, keep_default_na=False)
    except (pd.errors.ParserError, pd.errors.EmptyDataError):
        raise ValueError("Failo perskaityti nepavyko.") from None
    return clean(frame)


def sell(lots: pd.DataFrame, index: int, quantity: float, price: float, date, fee: float = 0.0, exchange_fee: float = 0.0) -> pd.DataFrame:
    """Parduoda visą pirkimą arba jo dalį. Parduodant dalį, pirkimo komisas padalijamas proporcingai."""
    row = lots.loc[index].copy()
    if not 0 < quantity <= row.Kiekis:
        raise ValueError(f"Galima parduoti nuo 0 iki {row.Kiekis:g} vnt.")
    share = quantity / row.Kiekis
    sold, rest = row.copy(), row.copy()
    for c in ("Komisas", "Biržos kom."):
        sold[c], rest[c] = row[c] * share, row[c] * (1 - share)
    sold["Kiekis"], rest["Kiekis"] = quantity, row.Kiekis - quantity
    sold["Realizavimo data"], sold["Pardavimo kaina"] = pd.Timestamp(date), price
    sold["Pardavimo komisas"], sold["Pardavimo biržos kom."] = fee, exchange_fee
    parts = [sold] if share == 1 else [sold, rest]
    before, after = lots.loc[:index].iloc[:-1], lots.loc[index:].iloc[1:]
    return clean(pd.concat([before, pd.DataFrame(parts), after], ignore_index=True))


def calculate(lots: pd.DataFrame, quotes: dict[str, dict]) -> pd.DataFrame:
    """Tie patys stulpeliai kaip Excel lentelėje. Turimoms akcijoms kaina imama iš rinkos, todėl pelnas – menamas."""
    out = lots.copy()
    out["sold"] = out["Realizavimo data"].notna()
    # Kaina kita valiuta duotų neteisingą pelną, todėl ji nenaudojama.
    quote = [quotes.get(t) if (quotes.get(t) or {}).get("currency") == c else None for t, c in zip(out.VP, out.Valiuta)]
    live = pd.Series([q["price"] if q else None for q in quote], index=out.index, dtype=float)
    out["Pirkta už"] = out.Kiekis * out["Pirkimo kaina"]
    out["Savikaina"] = out["Pirkta už"] + out["Komisas"] + out["Biržos kom."]
    out["Kaina"] = out["Pardavimo kaina"].where(out.sold, live)
    out["Vertė"] = out.Kiekis * out.Kaina
    out["Gauta suma"] = out["Vertė"] - out["Pardavimo komisas"] - out["Pardavimo biržos kom."]
    out["Pelnas"] = out["Gauta suma"] - out.Savikaina
    out["Proc."] = (out.Pelnas / out.Savikaina * 100).where(out.Savikaina > 0)
    out["Diena, %"] = pd.Series([(q["price"] / q["previous"] - 1) * 100 if q and q["previous"] else None for q in quote],
                                index=out.index, dtype=float).where(~out.sold)
    return out


def totals(table: pd.DataFrame, rates: dict[str, float]) -> dict:
    """Sumos eurais šios dienos kursu. „rates“ – kiek valiutos vienetų kainuoja 1 USD."""
    to_eur = table.Valiuta.map(lambda c: rates["EUR"] / rates[c] if c in rates and "EUR" in rates else 1.0 if c == "EUR" else None).astype(float)
    known = table.Pelnas.notna() & to_eur.notna()
    held, sold = known & ~table.sold, known & table.sold
    total = lambda column, rows: float((table[column] * to_eur)[rows].sum())
    return {"cost": total("Savikaina", held), "value": total("Gauta suma", held), "profit": total("Pelnas", held),
            "realized": total("Pelnas", sold), "sold": int(table.sold.sum()), "skipped": int((~known).sum())}


def dividends(lots: pd.DataFrame, paid: dict[str, dict]) -> pd.DataFrame:
    """Išmokos, į kurias turėta teisė: pirkta prieš ex-dieną ir tą dieną rinkai atsidarant dar neparduota."""
    rows = []
    for lot in lots.to_dict("records"):
        found = paid.get(lot["VP"])
        if not found or found["currency"] != lot["Valiuta"]:
            continue
        bought, sold = lot["Įsigijimo data"].date(), lot["Realizavimo data"]
        for day, amount in found["paid"]:
            if bought < day and (pd.isna(sold) or day <= sold.date()):
                gross = lot["Kiekis"] * amount
                tax = gross * lot[TAX] / 100
                rows.append([pd.Timestamp(day), lot["VP"], lot["Valiuta"], lot["Kiekis"], amount, gross, tax, gross - tax])
    out = pd.DataFrame(rows, columns=["Ex-diena", "VP", "Valiuta", "Kiekis", "Vienai akcijai", "Prieš mokesčius", "Mokestis", "Gauta"])
    # Kelis kartus pirkta ta pati akcija rodoma viena eilute.
    out = out.groupby(["Ex-diena", "VP", "Valiuta", "Vienai akcijai"], as_index=False)[["Kiekis", "Prieš mokesčius", "Mokestis", "Gauta"]].sum()
    return out.sort_values(["Ex-diena", "VP"], ascending=[False, True], ignore_index=True)


def in_eur(amounts: pd.Series, currencies: pd.Series, rates: dict[str, float]) -> pd.Series:
    rate = currencies.map(lambda c: 1.0 if c == "EUR" else rates["EUR"] / rates[c] if c in rates and "EUR" in rates else None)
    return amounts * rate.astype(float)


# Naršyklės atmintis. Įrašoma tik po pakeitimo (naujas „stamp“), o atidarius puslapį – perskaitoma.
_browser = st.components.v2.component("portfelio_atmintis", js="""
export default function({ data, setStateValue }) {
  const KEY = "akciju_portfelis_v1";
  try {
    if (data.stamp) {
      if (window.__portfelioStamp !== data.stamp) {
        localStorage.setItem(KEY, data.text);
        window.__portfelioStamp = data.stamp;
      }
    } else if (data.waiting) {
      setStateValue("loaded", localStorage.getItem(KEY) ?? "");
    }
  } catch (e) {
    setStateValue("failed", true);
    if (data.waiting) setStateValue("loaded", "");
  }
}
""")


def _save(lots: pd.DataFrame, message: str) -> None:
    st.session_state.pf_lots = lots
    st.session_state.pf_stamp = uuid.uuid4().hex
    st.session_state.pf_message = message
    st.rerun(scope="fragment")


@st.cache_data(ttl=240, show_spinner="Kraunamos portfelio kainos…")
def _quotes(tickers: tuple[str, ...]) -> tuple[dict[str, dict], dt.datetime]:
    return data.fetch_quotes(list(tickers)), dt.datetime.now(data.VILNIUS)


# Dividendai skelbiami retai, todėl pakanka juos tikrinti kas 6 val.
@st.cache_data(ttl=21600, show_spinner="Kraunami dividendai…")
def _paid(since: tuple[tuple[str, dt.date], ...]) -> dict[str, dict]:
    found = data.fetch_dividends(dict(since))
    if len(found) < len(since):
        raise _Partial(found)  # klaida į podėlį nepatenka, todėl kitą kartą bus bandoma iš naujo
    return found


class _Partial(Exception):
    pass


def _dividend_section(received: pd.DataFrame, rates: dict[str, float], missing: list[str]) -> None:
    st.subheader("Dividendai")
    if missing:
        st.warning(f"Dividendų duomenų gauti nepavyko: {', '.join(missing)}. Puslapis bandys pats.")
    if received.empty:
        if not missing:
            st.write("Nuo pirkimo dienos dividendų dar nebuvo.")
        return
    eur = in_eur(received.Gauta, received.Valiuta, rates)
    if eur.notna().all():
        years = eur.groupby(received["Ex-diena"].dt.year).sum().sort_index(ascending=False)
        st.markdown("Gauta po mokesčių: " + " · ".join(f"{y} m. **{_number(v)} €**" for y, v in years.items()))
    view = received[["Ex-diena", "VP", "Valiuta", "Kiekis", "Vienai akcijai", "Prieš mokesčius", "Mokestis", "Gauta"]].copy()
    view["Ex-diena"] = view["Ex-diena"].dt.strftime("%Y-%m-%d")
    whole = lambda v: f"{v:g}".replace(".", ",")
    st.dataframe(view.style.format(_number, subset=["Prieš mokesčius", "Mokestis", "Gauta"]).format(whole, subset=["Kiekis", "Vienai akcijai"])
                 .map(_tint, subset=["Gauta"]), hide_index=True, width="stretch")
    st.caption("Apskaičiuota pagal Yahoo Finance skelbiamas išmokas ir turėtą kiekį. Ex-diena – diena, nuo kurios nusipirkus akciją tos išmokos nebegaunama; "
               "pinigai sąskaitą paprastai pasiekia po kelių dienų ar savaičių. Mokestis – apytikslis (įprastai 15 %). "
               "Jei brokeris nuskaitė kitaip, pakeiskite „Div. mokestis %“ skiltyje „Taisyti arba ištrinti“.")


def _number(value: float, sign: bool = False) -> str:
    if pd.isna(value):
        return "–"
    return f"{value:{'+' if sign else ''},.2f}".replace(",", " ").replace(".", ",")


def _tint(value) -> str:
    return "" if pd.isna(value) or value == 0 else "color:#2fbf8f" if value > 0 else "color:#ff6b6b"


def _table(rows: pd.DataFrame, sold: bool) -> None:
    names = {"Kaina": "Pardavimo kaina" if sold else "Dabartinė kaina", "Pelnas": "Grynas pelnas" if sold else "Menamas pelnas"}
    columns = ["Įsigijimo data", "VP", "Valiuta", "Kiekis", "Pirkimo kaina", "Pirkta už", "Komisas", "Biržos kom.", "Savikaina",
               *(["Realizavimo data"] if sold else ["Diena, %"]), "Kaina", "Vertė", "Pardavimo komisas", "Pardavimo biržos kom.",
               "Gauta suma", "Pelnas", "Proc."]
    # Nuliniai komisai nerodomi, kad pelnas tilptų į ekraną.
    columns = [c for c in columns if c not in FEES or rows[c].any()]
    names |= {"Pardavimo komisas": "Pard. komisas", "Pardavimo biržos kom.": "Pard. biržos kom."}
    view = rows.drop(columns="Pardavimo kaina")[columns].rename(columns=names)
    for c in DATES:
        if c in view:
            view[c] = view[c].dt.strftime("%Y-%m-%d")
    signed = [c for c in ("Diena, %", names["Pelnas"], "Proc.") if c in view]
    plain = [c for c in view.select_dtypes("number") if c not in signed and c != "Kiekis"]
    style = (view.style.format(_number, subset=plain).format(lambda v: _number(v, True), subset=signed)
             .format(lambda v: f"{v:g}".replace(".", ","), subset=["Kiekis"]).map(_tint, subset=signed))
    st.dataframe(style, hide_index=True, width="stretch", column_config={"VP": st.column_config.TextColumn(pinned=True)})


def _add_form(search) -> None:
    query = st.text_input("Įmonės pavadinimas arba simbolis", placeholder="Pavyzdžiui: Marvell, MP, ASML", key="pf_query").strip()
    if not query:
        return
    try:
        found = {f["ticker"]: f for f in search(query)}
    except data.DataError as e:
        st.warning(str(e))
        return
    if not found:
        st.info("Nieko neradau. Pabandykite anglišką pavadinimą arba biržos simbolį.")
        return
    ticker = st.selectbox("Kuri birža", list(found), key=f"pf_found {query}",
                          format_func=lambda t: f"{t} – {found[t]['name']} ({found[t]['exchange']})")
    quote = _quotes((ticker,))[0].get(ticker)
    if not quote:
        st.warning("Šios akcijos kainos Yahoo Finance dabar neduoda. Pasirinkite kitą biržą arba bandykite vėliau.")
        return
    st.caption(f"Dabartinė kaina {_number(quote['price'])} {quote['currency']}. Jei pirkote kita valiuta, pasirinkite kitą biržą.")
    with st.form(f"pf_add {ticker}", clear_on_submit=True, border=False):
        a, b, c, d, e, f = st.columns(6)
        date = a.date_input("Įsigijimo data", value="today", max_value="today", format="YYYY-MM-DD")
        quantity = b.number_input("Kiekis", min_value=0.0, value=1.0, step=1.0, format="%g")
        price = c.number_input(f"Pirkimo kaina, {quote['currency']}", min_value=0.0, value=None, format="%.4f")
        fee = d.number_input("Komisas", min_value=0.0, value=0.0, format="%.2f")
        exchange_fee = e.number_input("Biržos kom.", min_value=0.0, value=0.0, format="%.2f")
        tax = f.number_input("Div. mokestis %", min_value=0.0, max_value=100.0, value=DEFAULT_TAX, format="%g",
                             help="Kiek procentų nuo dividendų išskaičiuojama. JAV ir Nyderlandų akcijoms įprastai 15.")
        if st.form_submit_button("Pridėti į portfelį", type="primary"):
            new = pd.DataFrame([[date, ticker, quote["currency"], quantity, price, fee, exchange_fee, tax]], columns=[*COLUMNS[:7], TAX])
            lots = st.session_state.pf_lots
            try:
                merged = clean(pd.concat([lots, new], ignore_index=True) if len(lots) else new)
            except ValueError as error:
                st.error(str(error))
            else:
                _save(merged, f"{ticker} pridėta.")


def _sell_form(lots: pd.DataFrame, table: pd.DataFrame) -> None:
    held = table[~table.sold]
    if held.empty:
        st.write("Turimų akcijų nėra.")
        return
    index = st.selectbox("Kurį pirkimą parduodate", list(held.index),
                         format_func=lambda i: f"{held.VP[i]} – {held.Kiekis[i]:g} vnt., pirkta {held['Įsigijimo data'][i]:%Y-%m-%d}")
    row = held.loc[index]
    with st.form(f"pf_sell {index} {st.session_state.get('pf_stamp')}", border=False):
        a, b, c, d, e = st.columns(5)
        date = a.date_input("Realizavimo data", value="today", max_value="today", format="YYYY-MM-DD")
        quantity = b.number_input("Kiekis", min_value=0.0, max_value=float(row.Kiekis), value=float(row.Kiekis), step=1.0, format="%g")
        price = c.number_input(f"Pardavimo kaina, {row.Valiuta}", min_value=0.0, value=None, format="%.4f")
        fee = d.number_input("Komisas", min_value=0.0, value=float(row["Pardavimo komisas"]), format="%.2f")
        exchange_fee = e.number_input("Biržos kom.", min_value=0.0, value=float(row["Pardavimo biržos kom."]), format="%.2f")
        if st.form_submit_button("Įrašyti pardavimą", type="primary"):
            try:
                if price is None:
                    raise ValueError("Įrašykite pardavimo kainą.")
                changed = sell(lots, index, quantity, price, date, fee, exchange_fee)
            except ValueError as error:
                st.error(str(error))
            else:
                _save(changed, f"{row.VP} pardavimas įrašytas.")


def _editor(lots: pd.DataFrame) -> None:
    st.caption("Spustelėkite langelį ir pakeiskite. Norėdami ištrinti eilutę, pažymėkite ją kairėje ir spauskite šiukšliadėžę. "
               "Turimai akcijai galite įrašyti numatomą pardavimo komisą: jis bus atimtas iš menamo pelno.")
    number = st.column_config.NumberColumn
    changed = st.data_editor(lots, num_rows="dynamic", hide_index=True, width="stretch", key=f"pf_edit {st.session_state.get('pf_stamp')}",
                             column_config={**{c: st.column_config.DateColumn(c, format="YYYY-MM-DD") for c in DATES},
                                            **{c: number(c, min_value=0.0, format="%g") for c in NUMBERS}})
    if st.button("Išsaugoti pakeitimus", type="primary"):
        try:
            checked = clean(changed)
        except ValueError as error:
            st.error(str(error))
        else:
            _save(checked, "Pakeitimai išsaugoti.")


def _backup(lots: pd.DataFrame) -> None:
    st.caption("Portfelis saugomas tik šioje naršyklėje, todėl telefone ar kitame kompiuteryje jo nematysite, o išvalius naršyklės duomenis jis dings. "
               "Atsisiųskite kopiją po didesnių pakeitimų. Tą patį failą įkėlę kitur, matysite tą patį portfelį.")
    if len(lots):
        st.download_button("Atsisiųsti kopiją", ("\ufeff" + to_csv(lots)).encode(), "portfelis.csv", "text/csv", on_click="ignore")
    file = st.file_uploader("Įkelti portfelį iš failo (CSV)", type="csv", key=f"pf_file {st.session_state.get('pf_stamp')}")
    if file:
        try:
            loaded = from_csv(file.getvalue().decode("utf-8-sig"))
        except UnicodeDecodeError:
            st.error("Failo koduotė netinka. Excel programoje rinkitės „CSV UTF-8“.")
        except ValueError as error:
            st.error(str(error))
        else:
            st.write(f"Faile yra {len(loaded)} įrašai (-ų)." + (f" Jie pakeis dabartinius {len(lots)}." if len(lots) else ""))
            if st.button("Pakeisti portfelį šiuo failu" if len(lots) else "Įkelti", type="primary"):
                _save(loaded, "Portfelis įkeltas.")


@st.fragment(run_every=REFRESH)
def show(search, get_rates) -> None:
    """Visas portfelio puslapis. Kas 5 min. atsinaujina pats."""
    state = st.session_state
    memory = _browser(key="pf_browser", data={"waiting": "pf_lots" not in state, "stamp": state.get("pf_stamp"),
                                              "text": to_csv(state.pf_lots) if state.get("pf_stamp") else ""},
                      on_loaded_change=lambda: None, on_failed_change=lambda: None)
    if "pf_lots" not in state:
        if memory.loaded is None:
            st.caption("Atidaromas portfelis…")
            return
        try:
            state.pf_lots = from_csv(memory.loaded) if memory.loaded else empty()
        except ValueError as error:
            state.pf_lots = empty()
            st.error(f"Išsaugoto portfelio perskaityti nepavyko. {error} Įkelkite atsarginę kopiją.")
    lots = state.pf_lots
    if message := state.pop("pf_message", None):
        st.toast(message)
    if memory.failed:
        st.warning("Naršyklė neleidžia išsaugoti portfelio (pavyzdžiui, privatus langas). Prieš uždarydami atsisiųskite kopiją.")

    if lots.empty:
        st.info("Portfelis tuščias. Pridėkite pirmą akciją arba įkelkite failą.")
        table = calculate(lots, {})
    else:
        held = tuple(sorted(lots.VP[lots["Realizavimo data"].isna()].unique()))
        quotes, loaded_at = _quotes(held) if held else ({}, None)
        table = calculate(lots, quotes)
        try:
            rates = get_rates(tuple(sorted({"EUR", *lots.Valiuta})))
        except data.DataError:
            rates = {}
        sums = totals(table, rates)
        since = tuple((t, d.date()) for t, d in lots.groupby("VP")["Įsigijimo data"].min().items())
        try:
            paid = _paid(since)
        except _Partial as partial:
            paid = partial.args[0]
        received = dividends(lots, paid)
        received_eur = in_eur(received.Gauta, received.Valiuta, rates)
        columns = st.columns(5)
        columns[0].metric("Investuota (savikaina)", f"{_number(sums['cost'])} €")
        columns[1].metric("Dabartinė vertė", f"{_number(sums['value'])} €")
        columns[2].metric("Menamas pelnas", f"{_number(sums['profit'], True)} €",
                          f"{_number(sums['profit'] / sums['cost'] * 100, True)} %" if sums["cost"] else None)
        columns[3].metric("Realizuotas pelnas", f"{_number(sums['realized'], True)} €" if sums["sold"] else "–")
        columns[4].metric("Dividendai po mokesčių", f"{_number(received_eur.sum(), True)} €" if len(received) and received_eur.notna().all() else "–")
        st.caption("Bendros sumos perskaičiuotos eurais šios dienos kursu, todėl valiutos kurso pokytis nuo pirkimo dienos neįskaičiuotas. Pelnas – prieš mokesčius, dividendai į jį neįskaičiuoti ir rodomi atskirai.")
        if sums["skipped"]:
            st.warning(f"Į bendras sumas neįtraukta įrašų: {sums['skipped']}, nes trūksta kainos arba valiutos kurso.")
        for ticker in held:
            wanted = set(lots.Valiuta[(lots.VP == ticker) & lots["Realizavimo data"].isna()])
            if ticker not in quotes:
                st.warning(f"{ticker}: kainos gauti nepavyko. Pasitikrinkite simbolį arba palaukite, puslapis bandys pats.")
            elif wanted != {quotes[ticker]["currency"]}:
                st.warning(f"{ticker} biržoje prekiaujama {quotes[ticker]['currency']}, o portfelyje įrašyta {', '.join(sorted(wanted))}. "
                           "Pasirinkite tos biržos simbolį, kurioje pirkote (pvz., ASML eurais yra ASML.AS).")
        if held:
            left, right = st.columns([5, 1], vertical_alignment="bottom")
            left.subheader("Turimos akcijos")
            if right.button("Atnaujinti dabar", width="stretch", key="pf_refresh"):
                _quotes.clear()
                st.rerun(scope="fragment")
            _table(table[~table.sold], sold=False)
            times = [f"{t} {quotes[t]['time']:%m-%d %H:%M}" for t in held if t in quotes]
            st.caption(f"Kainos iš Yahoo Finance, tikrinta {loaded_at:%H:%M}, tikrinama kas 5 min. Kai kurių biržų kainos vėluoja apie 15 min. "
                       f"Paskutinis sandoris Vilniaus laiku: {', '.join(times) or 'nėra'}.")
        if table.sold.any():
            st.subheader("Parduotos akcijos")
            _table(table[table.sold], sold=True)
        _dividend_section(received, rates, [t for t, _ in since if t not in paid])

    with st.expander("Pridėti akciją", expanded=lots.empty, icon=":material/add:"):
        _add_form(search)
    if len(lots):
        with st.expander("Įrašyti pardavimą", icon=":material/sell:"):
            _sell_form(lots, table)
        with st.expander("Taisyti arba ištrinti", icon=":material/edit:"):
            _editor(lots)
    with st.expander("Atsarginė kopija ir įkėlimas", expanded=lots.empty, icon=":material/save:"):
        _backup(lots)
