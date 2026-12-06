"""Unit tests for the research helpers (the bugs here silently produce wrong statistics)."""
import math

import numpy as np
import pandas as pd
import pytest

from scripts.evaluate import barrier_prob, brier, cluster_ci, flow_features, logit, parse_question


@pytest.mark.parametrize("q,expected", [
    ("Will Bitcoin reach $150,000 by December 31, 2026?", ("touch_up", 150000)),
    ("Will Bitcoin dip to $62,000 on August 3?", ("touch_down", 62000)),
    ("Will the price of Ethereum be above $2,600 on October 4?", ("above", 2600)),
    ("Bitcoin above $118K on September 5?", ("above", 118000)),
    ("Will the price of XRP be greater than $2.90 on October 27?", ("above", 2.9)),
    ("Will the price of Bitcoin be less than $98000 on May 16?", ("below", 98000)),
    ("Will Dogecoin reach $0.50 before December?", ("touch_up", 0.5)),
    ("Bitcoin Up or Down - December 6, 1:05PM-1:10PM ET", (None, None)),
    ("Will Bitcoin be between $104K and $106K on June 5?", (None, None)),
    ("Will Satoshi move any Bitcoin in 2026?", (None, None)),
])
def test_parse_question(q, expected):
    assert parse_question(q) == expected


def test_barrier_prob_sanity():
    # at-the-money terminal ~ 50%; deep OTM tiny; deep ITM large; touch >= terminal for same strike
    assert barrier_prob("above", 100, 100, 0.6, 1 / 365) == pytest.approx(0.5, abs=0.02)
    assert barrier_prob("above", 100, 150, 0.6, 1 / 365) == 0.01
    assert barrier_prob("above", 100, 50, 0.6, 1 / 365) == 0.99
    assert barrier_prob("below", 100, 150, 0.6, 3 / 365) > 0.9
    up_touch = barrier_prob("touch_up", 100, 105, 0.6, 7 / 365)
    up_term = barrier_prob("above", 100, 105, 0.6, 7 / 365)
    assert up_touch > up_term and 0.01 < up_touch < 0.99
    assert barrier_prob("touch_up", 100, 90, 0.6, 7 / 365) == 0.99  # already through the barrier
    assert barrier_prob("above", 100, 100, 0.0, 1 / 365) is None


def test_flow_features_point_in_time():
    T = 10 * 86400
    h = np.array([T - 3 * 86400, T - 36 * 3600, T - 5 * 3600, T - 3600, T - 1800, T + 7200])  # last two: partial / after T
    # columns: n, yes_buy, yes_sell, no_buy, no_sell, big, wallets
    v = np.array([[1, 50, 0, 0, 0, 0, 1], [2, 100, 0, 0, 0, 0, 1], [4, 300, 100, 0, 0, 200, 2], [1, 0, 0, 100, 0, 0, 1],
                  [9, 999, 0, 0, 0, 0, 9], [9, 999, 0, 0, 0, 0, 9]], float)
    f = flow_features({"m": (h, v)}, "m", T)
    # buckets inside [T-24h, T-1h]: rows 2 and 3 -> gross 500, signed = (300 - 100) - (100) = +100
    assert f["f_imb"] == pytest.approx(100 / 501)
    assert f["f_vol"] == pytest.approx(math.log1p(500))
    assert f["f_big"] == pytest.approx(200 / 501)
    assert f["f_spike"] == pytest.approx(math.log(501 / 101))  # previous 24h = row 1 only (gross 100)
    assert flow_features({}, "x", T) == {}  # no trade data -> no features (never zeros)


def test_cluster_bootstrap_widens_with_correlation():
    rng = np.random.default_rng(0)
    # 40 clusters x 25 identical-outcome rows: effective n is 40, not 1000
    df = pd.DataFrame({"cluster": np.repeat(np.arange(40), 25)})
    vals = np.repeat(rng.normal(0, 1, 40), 25)
    m, lo, hi, n = cluster_ci(df, vals)
    iid = np.random.default_rng(1).normal(0, 1, 1000)
    _, lo2, hi2, _ = cluster_ci(pd.DataFrame({"cluster": np.arange(1000)}), iid)
    assert n == 40 and (hi - lo) > 2 * (hi2 - lo2)


def test_metrics():
    assert brier(np.array([0.5]), np.array([1])) == pytest.approx(0.25)
    assert logit(np.array([0.5]))[0] == pytest.approx(0.0)
    assert np.isfinite(logit(np.array([0.0, 1.0]))).all()  # clipped, never inf
