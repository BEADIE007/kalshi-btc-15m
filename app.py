from cryptography.hazmat.primitives.asymmetric import rsa, ed25519
import json
import time
import base64
import uuid
import websocket
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
import math
from datetime import datetime, timezone
import requests
import pandas as pd
import numpy as np
import streamlit as st

st.set_page_config(page_title="BTC 15m Kalshi Predictor", page_icon="₿", layout="centered")

KALSHI = "https://external-api.kalshi.com/trade-api/v2"

def kalshi_signed_headers(method, path):
    key_id = st.secrets["KALSHI_API_KEY_ID"]
    pem = st.secrets["KALSHI_PRIVATE_KEY"]

    private_key = serialization.load_pem_private_key(
        pem.encode("utf-8"),
        password=None
    )

    timestamp = str(int(time.time() * 1000))

    message = f"{timestamp}{method.upper()}{path}".encode("utf-8")

    if isinstance(private_key, ed25519.Ed25519PrivateKey):
        signature = private_key.sign(message)

    elif isinstance(private_key, rsa.RSAPrivateKey):
        signature = private_key.sign(
            message,
            padding.PSS(
                mgf=padding.MGF1(hashes.SHA256()),
                salt_length=padding.PSS.DIGEST_LENGTH
            ),
            hashes.SHA256()
        )

    else:
        raise ValueError("Unsupported Kalshi private key type")

    encoded_signature = base64.b64encode(
        signature
    ).decode("utf-8")

    return {
        "KALSHI-ACCESS-KEY": key_id,
        "KALSHI-ACCESS-SIGNATURE": encoded_signature,
        "KALSHI-ACCESS-TIMESTAMP": timestamp
    }

def get_brti_data():
    path = "/trade-api/v2/cfbenchmarks/values"

    headers = kalshi_signed_headers("GET", path)

    response = requests.get(
        "https://external-api.kalshi.com" + path,
        params={"id": "BRTI"},
        headers=headers,
        timeout=15
    )

    response.raise_for_status()

    return response.json()

BINANCE = "https://api.binance.com/api/v3"

st.markdown("""
<style>
.block-container {max-width: 760px; padding-top: 1rem; padding-bottom: 3rem;}
[data-testid="stMetricValue"] {font-size: 1.55rem;}
div[data-testid="stAlert"] {border-radius: 12px;}
.small-note {font-size: .82rem; color: #888;}
</style>
""", unsafe_allow_html=True)

st.title("₿ Bitcoin · Kalshi 15-minute predictor")

st.subheader("Official CF Benchmarks Connection")

try:
    
st.subheader("Official CF Benchmarks Connection")

try:
    brti_response = get_brti_data()
    payload = brti_response.get("payload", [])

    if payload:
        latest = payload[-1]

        brti_price = float(latest["value"])

        brti_time = datetime.fromtimestamp(
            latest["time"] / 1000,
            tz=timezone.utc
        )

        st.success("Successfully connected to Kalshi BRTI API")

        st.metric(
            "Official BRTI Bitcoin Price",
            f"${brti_price:,.2f}"
        )

        st.caption(f"Latest benchmark reading: {brti_time}")
        st.success(f"Received {len(payload):,} benchmark readings")

    else:
        st.warning("No benchmark readings returned.")

except Exception as e:
    st.error("BRTI connection test failed")
    st.write(str(e))


    
payload = brti_response.get("payload", [])

if payload:
    latest = payload[-1]

    brti_price = float(latest["value"])

    brti_time = datetime.fromtimestamp(
        latest["time"] / 1000,
        tz=timezone.utc
    )

    st.metric(
        "Official BRTI Bitcoin Price",
        f"${brti_price:,.2f}"
    )

    st.caption(
        f"Latest benchmark reading: {brti_time}"
    )

    st.success(
        f"Received {len(payload):,} benchmark readings"
    )
else:
    st.warning("No benchmark readings returned.")

except Exception as e:
    st.error("BRTI connection test failed")
    st.write(str(e))

st.caption("Read-only research dashboard • Manual trading only • Refreshes every 15 seconds")

with st.sidebar:
    st.header("Settings")
    threshold = st.slider("Strong signal threshold", 50, 90, 70, 1)
    refresh = st.selectbox("Refresh interval", [15, 30, 60], index=0)
    st.caption("This app never places trades and does not request Kalshi credentials.")
    st.divider()
    st.caption("BTC spot feed: Binance BTCUSDT. Kalshi market data: public REST API.")

@st.cache_data(ttl=10, show_spinner=False)
def get_markets():
    r = requests.get(
        f"{KALSHI}/markets",
        params={"series_ticker": "KXBTC15M", "status": "open", "limit": 100},
        timeout=12,
        headers={"User-Agent": "BTC15mResearchDashboard/1.0"}
    )
    r.raise_for_status()
    return r.json().get("markets", [])


@st.cache_data(ttl=10, show_spinner=False)
def get_klines():
    url = "https://api.exchange.coinbase.com/products/BTC-USD/candles"

    params = {
        "granularity": 60
    }

    headers = {
        "Accept": "application/json",
        "User-Agent": "BTC15mResearchDashboard/1.0"
    }

    r = requests.get(
        url,
        params=params,
        headers=headers,
        timeout=12
    )

    r.raise_for_status()
    data = r.json()

    if not data or not isinstance(data, list):
        raise ValueError("No Coinbase candle data returned")

    df = pd.DataFrame(
        data,
        columns=[
            "open_time",
            "low",
            "high",
            "open",
            "close",
            "volume"
        ]
    )

    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df["open_time"] = pd.to_numeric(df["open_time"])

    # Coinbase returns newest candles first.
    # Sort oldest to newest for indicator calculations.
    df = df.sort_values("open_time")

    return df.tail(100).reset_index(drop=True)


def parse_dt(value):
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))

def rsi(series, period=14):
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))

def logistic(x):
    return 1 / (1 + math.exp(-max(-8, min(8, x))))

def analyze(df, market):
    close = df["close"]
    volume = df["volume"]
    ema9 = close.ewm(span=9, adjust=False).mean()
    ema21 = close.ewm(span=21, adjust=False).mean()
    rsi_now = float(rsi(close).iloc[-1])
    ret1 = float(close.iloc[-1] / close.iloc[-2] - 1)
    ret5 = float(close.iloc[-1] / close.iloc[-6] - 1)
    ema_gap = float((ema9.iloc[-1] / ema21.iloc[-1] - 1))
    vol_now = float(volume.iloc[-1])
    vol_base = float(volume.iloc[-21:-1].median()) if len(volume) >= 22 else vol_now
    vol_ratio = vol_now / vol_base if vol_base > 0 else 1.0

    # The listed market's floor_strike is used as the displayed target when present.
    target = market.get("floor_strike")
    try:
        target = float(target) if target is not None else None
    except (TypeError, ValueError):
        target = None

    spot = float(close.iloc[-1])
    distance_pct = ((spot / target) - 1) * 100 if target and target > 0 else None

    # Heuristic directional score only; NOT trained or calibrated probability.
    # Standardized bounded inputs prevent a single noisy candle dominating.
    m1 = max(-1.0, min(1.0, ret1 * 10000 / 8))
    m5 = max(-1.0, min(1.0, ret5 * 10000 / 18))
    eg = max(-1.0, min(1.0, ema_gap * 10000 / 12))
    rsi_signal = max(-1.0, min(1.0, (rsi_now - 50) / 20))
    vol_signal = (1 if ret1 > 0 else -1 if ret1 < 0 else 0) * max(0, min(1, (vol_ratio - 0.8) / 1.5))
    score = 0.25*m1 + 0.30*m5 + 0.20*eg + 0.15*rsi_signal + 0.10*vol_signal
    p_up = 0.5 + 0.49 * (2*logistic(score*2.4)-1)
    p_down = 1-p_up

    return {
        "spot": spot, "target": target, "distance_pct": distance_pct,
        "rsi": rsi_now, "ret1": ret1*100, "ret5": ret5*100,
        "ema9": float(ema9.iloc[-1]), "ema21": float(ema21.iloc[-1]),
        "vol_ratio": vol_ratio, "score": score,
        "p_up": p_up, "p_down": p_down
    }

def money(v):
    try:
        return f"${float(v):,.2f}"
    except (TypeError, ValueError):
        return "—"

try:
    markets = get_markets()
    now = datetime.now(timezone.utc)
    valid = []
    for m in markets:
        close_time = parse_dt(m.get("close_time"))
        if close_time and close_time > now:
            valid.append((close_time, m))
    valid.sort(key=lambda x: x[0])
    if not valid:
        st.warning("No currently open KXBTC15M market was returned by Kalshi. Try refreshing shortly.")
        st.stop()
    close_time, market = valid[0]
    df = get_klines()
    if len(df) < 30:
        st.error("Not enough BTC candles to calculate indicators.")
        st.stop()
    a = analyze(df, market)
except requests.RequestException as e:
    st.error(f"Could not load live market data: {e}")
    st.info("Check your connection and refresh. Public API availability and rate limits can vary.")
    st.stop()
except Exception as e:
    st.error(f"Data parsing issue: {e}")
    st.stop()

seconds_left = max(0, int((close_time - datetime.now(timezone.utc)).total_seconds()))
mins, secs = divmod(seconds_left, 60)
st.subheader(market.get("title") or market.get("ticker", "Current BTC market"))
st.caption(f"Market: {market.get('ticker','—')}  ·  Closes: {close_time.astimezone().strftime('%I:%M:%S %p %Z')}")

c1, c2 = st.columns(2)
c1.metric("BTC spot (Coinbase)", money(a["spot"]))
c2.metric("Time remaining", f"{mins:02d}:{secs:02d}")

if a["target"] is not None:
    st.metric("Kalshi target / floor strike", money(a["target"]),
              delta=f'{a["distance_pct"]:+.4f}% vs target' if a["distance_pct"] is not None else None)
else:
    st.warning("Kalshi did not return a numeric floor_strike for this market. Verify the target in the Kalshi contract rules before relying on the signal.")

st.divider()
st.subheader("Directional estimate")
p_up = a["p_up"] * 100
p_down = a["p_down"] * 100
left, right = st.columns(2)
left.metric("UP estimate", f"{p_up:.1f}%")
right.metric("DOWN estimate", f"{p_down:.1f}%")
st.progress(int(round(max(p_up, p_down))))

if p_up >= threshold:
    st.success(f"UP bias crosses your {threshold}% heuristic threshold.")
elif p_down >= threshold:
    st.error(f"DOWN bias crosses your {threshold}% heuristic threshold.")
else:
    st.info(f"No strong signal: neither direction reaches your {threshold}% threshold.")

st.warning(
    "Important: these percentages are a provisional heuristic score transformed into a display estimate. "
    "They are NOT calibrated probabilities, verified win rates, or a trading edge. "
    "The BTC feed is Binance spot, not Kalshi's CF Benchmarks BRTI settlement index."
)

st.divider()
st.subheader("Technical readings")
rows = [
    ("1-minute momentum", f'{a["ret1"]:+.4f}%'),
    ("5-minute momentum", f'{a["ret5"]:+.4f}%'),
    ("RSI (14)", f'{a["rsi"]:.1f}'),
    ("EMA 9", money(a["ema9"])),
    ("EMA 21", money(a["ema21"])),
    ("Last-candle volume vs 20-candle median", f'{a["vol_ratio"]:.2f}×'),
    ("Directional score", f'{a["score"]:+.3f}'),
]
st.table(pd.DataFrame(rows, columns=["Indicator", "Reading"]))

st.subheader("Kalshi market prices")
price_rows = []
for label, key in [
    ("YES bid", "yes_bid_dollars"), ("YES ask", "yes_ask_dollars"),
    ("NO bid", "no_bid_dollars"), ("NO ask", "no_ask_dollars"),
    ("Last traded", "last_price_dollars")
]:
    val = market.get(key)
    price_rows.append((label, f"${float(val):.3f}" if val not in (None, "") else "—"))
st.table(pd.DataFrame(price_rows, columns=["Quote", "Price"]))

st.caption(f"Last data refresh: {datetime.now().astimezone().strftime('%Y-%m-%d %I:%M:%S %p %Z')}")
st.caption("Use the market's own rules and target as the authority. Do not trade solely from this dashboard.")
st.caption("No orders are submitted. No Kalshi API key or account access is used.")

# Streamlit rerun cadence; available in recent Streamlit releases.
try:
    from streamlit_autorefresh import st_autorefresh
    st_autorefresh(interval=refresh * 1000, key="btc_refresh")
except ImportError:
    st.caption("For automatic refresh, install streamlit-autorefresh (included in requirements.txt).")
