"""Causal indicators: the value at index i only uses data up to i."""
from __future__ import annotations

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view


def _nan(n):
    return np.full(n, np.nan)


def sma(x, n):
    out = _nan(len(x))
    if len(x) >= n:
        cs = np.cumsum(np.insert(x, 0, 0.0))
        out[n - 1:] = (cs[n:] - cs[:-n]) / n
    return out


def ema(x, n):
    out = _nan(len(x))
    if len(x) < n:
        return out
    k = 2 / (n + 1)
    v = float(np.mean(x[:n]))
    out[n - 1] = v
    for i in range(n, len(x)):
        v += k * (x[i] - v)
        out[i] = v
    return out


def rolling_max(x, n):
    out = _nan(len(x))
    if len(x) >= n:
        out[n - 1:] = sliding_window_view(x, n).max(1)
    return out


def rolling_min(x, n):
    out = _nan(len(x))
    if len(x) >= n:
        out[n - 1:] = sliding_window_view(x, n).min(1)
    return out


def rolling_std(x, n):
    out = _nan(len(x))
    if len(x) >= n:
        out[n - 1:] = sliding_window_view(x, n).std(1)
    return out


def _wilder(x, n):
    out = _nan(len(x))
    if len(x) <= n:
        return out
    v = float(np.mean(x[1:n + 1]))
    out[n] = v
    for i in range(n + 1, len(x)):
        v += (x[i] - v) / n
        out[i] = v
    return out


def atr(h, l, c, n=14):
    prev = np.concatenate(([c[0]] if len(c) else [], c[:-1]))
    tr = np.maximum(h - l, np.maximum(abs(h - prev), abs(l - prev)))
    return _wilder(tr, n)


def rsi(c, n=14):
    d = np.diff(c, prepend=c[:1])
    up, dn = _wilder(np.maximum(d, 0), n), _wilder(np.maximum(-d, 0), n)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = 100 - 100 / (1 + up / dn)
    return np.where((dn == 0) & ~np.isnan(up), 100.0, out)


def roc(c, n):
    out = _nan(len(c))
    if len(c) > n:
        out[n:] = c[n:] / c[:-n] - 1
    return out


def shift(x, n=1):
    out = _nan(len(x))
    out[n:] = x[:-n]
    return out
