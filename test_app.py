import datetime as dt

import pandas as pd
import pytest

import data
import portfelis


def ts(day, hour=14, minute=30):
    return int(dt.datetime(2026, 12, day, hour, minute, tzinfo=dt.timezone.utc).timestamp())


def chart(close, market_ts):
    n = len(close)
    return {"meta": {"exchangeTimezoneName": "America/New_York", "regularMarketTime": market_ts, "regularMarketPrice": 134.93},
            "timestamp": [ts(d) for d in (21, 22, 23)][:n],
            "indicators": {"quote": [{"open": [1.0] * n, "high": [2.0] * n, "low": [0.5] * n, "close": close, "volume": [10] * n}]}}


def lots():
    return portfelis.from_csv("Įsigijimo data;VP;Valiuta;Kiekis;Pirkimo kaina;Komisas\n2026-10-22;ASML.AS;EUR;1;1438;\n2026-11-20;ANT;USD;2;90,35;1,09\n")


def quote(price, currency, previous=None):
    return {"price": price, "previous": previous, "currency": currency}


def test_portfolio_profit_matches_the_excel_columns():
    t = portfelis.calculate(lots(), {"ASML.AS": quote(1500, "EUR", 1200), "ANT": quote(100, "USD")})
    assert t.Savikaina.tolist() == pytest.approx([1438, 181.79])
    assert t.Pelnas.tolist() == pytest.approx([62, 18.21]) and t["Proc."][0] == pytest.approx(4.3115, abs=1e-3)
    assert t["Diena, %"][0] == pytest.approx(25) and pd.isna(t["Diena, %"][1])
    s = portfelis.totals(t, {"USD": 1.0, "EUR": 0.5})
    assert s["profit"] == pytest.approx(62 + 9.105) and s["skipped"] == 0


def test_portfolio_never_mixes_currencies_or_invents_a_loss():
    t = portfelis.calculate(lots(), {"ASML.AS": quote(1500, "USD")})
    assert t.Pelnas.isna().all() and portfelis.totals(t, {"USD": 1.0, "EUR": 0.9})["skipped"] == 2


def test_partial_sale_splits_the_purchase_fee():
    t = portfelis.sell(lots(), 1, 1, 110, "2026-12-01", 1)
    r = portfelis.calculate(t, {"ANT": quote(100, "USD"), "ASML.AS": quote(1438, "EUR")})
    assert r.VP.tolist() == ["ASML.AS", "ANT", "ANT"] and r.sold.tolist() == [False, True, False]
    assert r.Pelnas.tolist() == pytest.approx([0, 110 - 1 - 90.35 - 0.545, 100 - 90.35 - 0.545])
    assert len(portfelis.sell(lots(), 1, 2, 110, "2026-12-01")) == 2
    pd.testing.assert_frame_equal(portfelis.from_csv(portfelis.to_csv(t)), t)


@pytest.mark.parametrize("change", [{"Kiekis": 0}, {"Pirkimo kaina": None}, {"Pardavimo kaina": 5}, {"VP": ""}, {"Kiekis": "du"}])
def test_bad_portfolio_rows_are_refused(change):
    with pytest.raises(ValueError):
        portfelis.clean(lots().astype(object).assign(**change))


def test_live_quote_uses_previous_day_and_pounds():
    body = chart([100.0, 120.0, 130.0], ts(23, 16, 0))
    body["meta"] |= {"currency": "GBp"}
    q = data.parse_quote(body)
    assert (q["price"], q["previous"], q["currency"]) == (pytest.approx(1.3493), 1.2, "GBP")


def test_missing_rate_is_an_error_not_a_wrong_total(monkeypatch):
    monkeypatch.setattr(data, "_fetch_chart", lambda t: None)
    with pytest.raises(data.DataError):
        data.fetch_fx(["USD", "EUR"])


def test_dividends_follow_the_ex_date():
    day = dt.date
    paid = {"ASML.AS": {"currency": "EUR", "paid": [(day(2026, 10, 22), 9.0), (day(2026, 10, 26), 1.88)]},
            "ANT": {"currency": "EUR", "paid": [(day(2026, 12, 1), 5.0)]}}
    d = portfelis.dividends(lots(), paid)  # pirkta ex-dieną – nepriklauso; kita valiuta – neskaičiuojama
    assert d.VP.tolist() == ["ASML.AS"] and d.Gauta[0] == pytest.approx(1.88 * 0.85)
    sold = lambda date: portfelis.dividends(portfelis.sell(lots(), 0, 1, 1500, date), paid)
    assert sold("2026-10-23").empty and len(sold("2026-10-26")) == 1


def test_dividends_of_two_purchases_are_added_up():
    two = portfelis.clean(pd.concat([lots().iloc[[0]], lots().iloc[[0]].assign(Kiekis=3)]))
    d = portfelis.dividends(two, {"ASML.AS": {"currency": "EUR", "paid": [(dt.date(2026, 10, 26), 1.0)]}})
    assert len(d) == 1 and d.Kiekis[0] == 4 and d.Gauta[0] == pytest.approx(3.4)


def test_old_saved_portfolio_gets_the_default_tax():
    assert lots()["Div. mokestis %"].tolist() == [15, 15]


def test_parse_dividends_in_pence():
    d = data.parse_dividends({"meta": {"currency": "GBp", "exchangeTimezoneName": "Europe/London"}, "events": {"dividends": {"x": {"date": ts(22), "amount": 50}}}})
    assert d == {"currency": "GBP", "paid": [(dt.date(2026, 12, 22), 0.5)]}
    assert data.parse_dividends({"meta": {}}) == {"currency": "", "paid": []}
