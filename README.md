# Portfelis

Streamlit programėlė akcijų portfeliui: pirkimai, pardavimai, menamas ir realizuotas pelnas, gauti dividendai.
Kainos iš Yahoo Finance, atsinaujina kas 5 min. Tai informacija, ne finansinė rekomendacija.

Portfelis saugomas tik lankytojo naršyklėje, ne GitHub ir ne serveryje. Atsarginę kopiją (CSV) galima atsisiųsti programėlėje.

## Paleidimas per Streamlit Community Cloud

<https://share.streamlit.io> → **Create app** → ši repozitorija, šaka `main`, failas `streamlit_app.py` → **Deploy**. Raktų nereikia.

## Paleidimas savo kompiuteryje

```
pip install -r requirements.txt
streamlit run streamlit_app.py
```

Testai: `pip install pytest`, tada `python -m pytest`.
