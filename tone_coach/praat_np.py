from __future__ import annotations

import math

import numpy as np

SINC_DEPTH_CAP: int | None = 150
STRENGTH_DEPTH = 30
BRENT_TOL = 1e-4
PRAAT_VERSION = "6.1.38-np"
VERSION = "np"

_GOLDEN = 1.0 - 0.6180339887498949
_SQRT_EPS = math.sqrt(np.finfo(np.float64).eps)


class PraatError(Exception):
    pass


def _floor_i(x):
    return np.floor(x).astype(np.int64)


def _sinc_interp(R: np.ndarray, rows: np.ndarray, x: np.ndarray, max_depth: int) -> np.ndarray:
    n = R.shape[1]
    x = np.asarray(x, dtype=np.float64)
    out = np.empty(x.shape, dtype=np.float64)
    midleft = _floor_i(x)
    below = x < 1
    above = x > n
    exact = (x == midleft) & ~below & ~above
    out[below] = R[rows[below], 0]
    out[above] = R[rows[above], n - 1]
    out[exact] = R[rows[exact], np.clip(midleft[exact], 1, n) - 1]
    todo = ~(below | above | exact)
    if not todo.any():
        return out
    ti = np.flatnonzero(todo)
    xl = x[ti]
    ml = midleft[ti]
    mr = ml + 1
    rw = rows[ti]
    depth = np.minimum(np.minimum(max_depth, mr - 1), n - ml)
    frac = xl - ml
    res = np.zeros(len(ti))
    low = depth < 3
    if low.any():
        lo = np.flatnonzero(low)
        d = depth[lo]
        yl = R[rw[lo], ml[lo] - 1]
        yr = R[rw[lo], np.minimum(mr[lo], n) - 1]
        lin = yl + frac[lo] * (yr - yl)
        near = R[rw[lo], np.clip(np.floor(xl[lo] + 0.5).astype(np.int64), 1, n) - 1]
        res[lo] = np.where(d <= 0, near, lin)
    hi = np.flatnonzero(~low)
    if len(hi):
        dep = depth[hi]
        D = int(dep.max())
        k = np.arange(D, dtype=np.float64)
        f = frac[hi][:, None]
        dd = dep[:, None].astype(np.float64)
        A = np.concatenate([f + k, (1.0 - f) + k], axis=1)
        den = np.concatenate(
            [np.broadcast_to(f + dd, (len(hi), D)), np.broadcast_to(dd + 1.0 - f, (len(hi), D))], axis=1
        )
        sign = np.where(np.arange(D) % 2 == 0, 1.0, -1.0)
        sign = np.concatenate([sign, sign])[None, :]
        w = (0.5 * np.sin(np.pi * f) / np.pi) * sign / A * (1.0 + np.cos((np.pi * A) / den))
        if int(dep.min()) != D:
            kk = np.concatenate([np.arange(D), np.arange(D)])[None, :]
            w = np.where(kk < dep[:, None], w, 0.0)
        ki = np.arange(D)
        idx = np.concatenate([ml[hi][:, None] - ki, mr[hi][:, None] + ki], axis=1)
        np.clip(idx, 1, n, out=idx)
        flat = rw[hi][:, None] * n + idx - 1
        res[hi] = np.einsum("ij,ij->i", np.take(R.ravel(), flat), w)
    out[ti] = res
    return out


def _improve_maximum(R: np.ndarray, rows: np.ndarray, ixmid: np.ndarray, depth: int, tol: float):
    m = len(ixmid)
    a = ixmid.astype(np.float64) - 1.0
    b = ixmid.astype(np.float64) + 1.0
    v = a + _GOLDEN * (b - a)
    x = v.copy()
    w = v.copy()
    fv = -_sinc_interp(R, rows, v, depth)
    fx = fv.copy()
    fw = fv.copy()
    active = np.ones(m, dtype=bool)
    for _ in range(60):
        idx = np.flatnonzero(active)
        if not len(idx):
            break
        ax, bx, xx, vx, wx = a[idx], b[idx], x[idx], v[idx], w[idx]
        fxx, fvx, fwx = fx[idx], fv[idx], fw[idx]
        middle = (ax + bx) / 2.0
        tol_act = _SQRT_EPS * np.abs(xx) + tol / 3.0
        rng = bx - ax
        done = np.abs(xx - middle) + rng / 2.0 <= 2.0 * tol_act
        active[idx[done]] = False
        keep = ~done
        if not keep.any():
            break
        idx = idx[keep]
        ax, bx, xx, vx, wx = ax[keep], bx[keep], xx[keep], vx[keep], wx[keep]
        fxx, fvx, fwx = fxx[keep], fvx[keep], fwx[keep]
        middle, tol_act = middle[keep], tol_act[keep]
        new_step = _GOLDEN * np.where(xx < middle, bx - xx, ax - xx)
        t_ = (xx - wx) * (fxx - fvx)
        q = (xx - vx) * (fxx - fwx)
        p = (xx - vx) * q - (xx - wx) * t_
        q = 2.0 * (q - t_)
        pos = q > 0.0
        p = np.where(pos, -p, p)
        q = np.where(pos, q, -q)
        ok = (
            (np.abs(xx - wx) >= tol_act)
            & (np.abs(p) < np.abs(new_step * q))
            & (p > q * (ax - xx + 2.0 * tol_act))
            & (p < q * (bx - xx - 2.0 * tol_act))
        )
        with np.errstate(divide="ignore", invalid="ignore"):
            new_step = np.where(ok, p / q, new_step)
        small = np.abs(new_step) < tol_act
        new_step = np.where(small, np.where(new_step > 0.0, tol_act, -tol_act), new_step)
        t = xx + new_step
        ft = -_sinc_interp(R, rows[idx], t, depth)
        better = ft <= fxx
        tlt = t < xx
        na, nb, nv, nw, nx_ = ax.copy(), bx.copy(), vx.copy(), wx.copy(), xx.copy()
        nfv, nfw, nfx = fvx.copy(), fwx.copy(), fxx.copy()

        nb = np.where(better & tlt, xx, nb)
        na = np.where(better & ~tlt, xx, na)
        nv = np.where(better, wx, nv)
        nw = np.where(better, xx, nw)
        nx_ = np.where(better, t, nx_)
        nfv = np.where(better, fwx, nfv)
        nfw = np.where(better, fxx, nfw)
        nfx = np.where(better, ft, nfx)

        worse = ~better
        na = np.where(worse & tlt, t, na)
        nb = np.where(worse & ~tlt, t, nb)
        c1 = worse & ((ft <= fwx) | (wx == xx))
        c2 = worse & ~c1 & ((ft <= fvx) | (vx == xx) | (vx == wx))
        nv = np.where(c1, wx, np.where(c2, t, nv))
        nw = np.where(c1, t, nw)
        nfv = np.where(c1, fwx, np.where(c2, ft, nfv))
        nfw = np.where(c1, ft, nfw)
        a[idx], b[idx], v[idx], w[idx], x[idx] = na, nb, nv, nw, nx_
        fv[idx], fw[idx], fx[idx] = nfv, nfw, nfx
    return x, -fx


def _autocorr_rows(frames: np.ndarray, nfft: int, nlags: int) -> np.ndarray:
    spec = np.fft.rfft(frames, n=nfft, axis=1)
    power = spec.real**2 + spec.imag**2
    ac = np.fft.irfft(power, n=nfft, axis=1)
    return ac[:, : nlags + 1]


class Pitch:
    def __init__(
        self, xmin, xmax, nx, dx, x1, ceiling, freq, strength, cand_freq=None, cand_strength=None, cand_n=None
    ):
        self.xmin, self.xmax, self.nx, self.dx, self.x1 = xmin, xmax, nx, dx, x1
        self.ceiling = ceiling
        self.frequencies = freq
        self.strengths = strength
        self._cf, self._cs, self._cn = cand_freq, cand_strength, cand_n

    def xs(self) -> np.ndarray:
        return self.x1 + np.arange(self.nx) * self.dx

    @property
    def selected_array(self) -> np.ndarray:
        arr = np.zeros(self.nx, dtype=[("frequency", "f8"), ("strength", "f8")])
        arr["frequency"] = self.frequencies
        arr["strength"] = self.strengths
        return arr

    def _value_at_sample(self, i: int) -> float:
        f = self.frequencies[i - 1]
        if not (f > 0.0 and f < self.ceiling):
            return math.nan
        return float(f)

    def get_value_at_time(self, time: float, unit=None, interpolation=None) -> float:
        x = float(time)
        if x < self.xmin or x > self.xmax:
            return math.nan
        index_real = (x - self.x1) / self.dx + 1.0
        left = math.floor(index_real)
        phase = index_real - left
        if phase < 0.5:
            near, far = left, left + 1
        else:
            far, near = left, left + 1
            phase = 1.0 - phase
        if near < 1 or near > self.nx:
            return math.nan
        nv = self._value_at_sample(near)
        if math.isnan(nv):
            return math.nan
        if far < 1 or far > self.nx:
            return nv
        fv = self._value_at_sample(far)
        if math.isnan(fv):
            return nv
        return nv + phase * (fv - nv)


class Intensity:
    def __init__(self, xmin, xmax, nx, dx, x1, values):
        self.xmin, self.xmax, self.nx, self.dx, self.x1 = xmin, xmax, nx, dx, x1
        self.values = values

    def xs(self) -> np.ndarray:
        return self.x1 + np.arange(self.nx) * self.dx

    def get_value(self, time: float, interpolation=None) -> float:
        x = float(time)
        left_edge = self.x1 - 0.5 * self.dx
        right_edge = left_edge + self.nx * self.dx
        if x < left_edge or x > right_edge:
            return math.nan
        y = self.values
        n = self.nx
        xi = (x - self.x1) / self.dx + 1.0
        if xi < 1:
            return float(y[0])
        if xi > n:
            return float(y[n - 1])
        ml = math.floor(xi)
        if xi == ml:
            return float(y[ml - 1])
        mr = ml + 1
        depth = min(2, mr - 1, n - ml)
        if depth <= 0:
            return float(y[math.floor(xi + 0.5) - 1])
        if depth == 1:
            return float(y[ml - 1] + (xi - ml) * (y[mr - 1] - y[ml - 1]))
        yl, yr = y[ml - 1], y[mr - 1]
        dyl = 0.5 * (yr - y[ml - 2])
        dyr = 0.5 * (y[mr] - yl)
        fil = xi - ml
        fir = mr - xi
        return float(yl * fir + yr * fil - fil * fir * (0.5 * (dyr - dyl) + (fil - 0.5) * (dyl + dyr - 2 * (yr - yl))))


def _short_term_analysis(dx, nx, x1, window_duration, time_step):
    duration = dx * nx
    if window_duration > duration:
        return None
    nframes = int(math.floor((duration - window_duration) / time_step)) + 1
    mid = x1 - 0.5 * dx + 0.5 * duration
    first = mid - 0.5 * nframes * time_step + 0.5 * time_step
    return nframes, first


class Sound:
    def __init__(self, values, sampling_frequency: float = 44100.0, start_time: float = 0.0):
        v = np.asarray(values, dtype=np.float64)
        if v.ndim == 2:
            v = v.mean(axis=0) if v.shape[0] <= v.shape[1] else v.mean(axis=1)
        self.values = np.ascontiguousarray(v.ravel())
        self.sampling_frequency = float(sampling_frequency)
        self.dx = 1.0 / self.sampling_frequency
        self.nx = len(self.values)
        self.xmin = float(start_time)
        self.xmax = self.xmin + self.nx * self.dx
        self.x1 = self.xmin + 0.5 * self.dx

    def get_total_duration(self) -> float:
        return self.xmax - self.xmin

    @property
    def dt(self):
        return self.dx

    def to_pitch_ac(
        self,
        time_step=None,
        pitch_floor=75.0,
        max_number_of_candidates=15,
        very_accurate=False,
        silence_threshold=0.03,
        voicing_threshold=0.45,
        octave_cost=0.01,
        octave_jump_cost=0.35,
        voiced_unvoiced_cost=0.14,
        pitch_ceiling=600.0,
    ) -> Pitch:
        if not very_accurate:
            raise NotImplementedError("only very_accurate=True (Gaussian window) is implemented")
        return _sound_to_pitch_gauss(
            self,
            time_step or 0.0,
            pitch_floor,
            3.0,
            max_number_of_candidates,
            silence_threshold,
            voicing_threshold,
            octave_cost,
            octave_jump_cost,
            voiced_unvoiced_cost,
            pitch_ceiling,
        )

    def to_intensity(self, minimum_pitch=100.0, time_step=None, subtract_mean=True) -> Intensity:
        return _sound_to_intensity(self, minimum_pitch, time_step or 0.0, subtract_mean)


def _sound_to_pitch_gauss(
    snd: Sound,
    dt,
    min_pitch,
    periods_per_window,
    maxn,
    silence_thr,
    voicing_thr,
    octave_cost,
    jump_cost,
    vuv_cost,
    ceiling,
) -> Pitch:
    dx, nx = snd.dx, snd.nx
    x = snd.values
    if maxn < ceiling / min_pitch:
        maxn = int(math.floor(ceiling / min_pitch))
    if dt <= 0.0:
        dt = periods_per_window / min_pitch / 4.0
    periods_per_window *= 2.0
    interpolation_depth = 0.25
    duration = dx * nx
    if min_pitch < periods_per_window / duration:
        raise PraatError(
            f"To analyse this Sound, “minimum pitch” must not be less than {periods_per_window / duration} Hz."
        )
    nsamp_period = int(math.floor(1.0 / dx / min_pitch))
    halfnsamp_period = nsamp_period // 2 + 1
    ceiling = min(ceiling, 0.5 / dx)
    dt_window = periods_per_window / min_pitch
    nsamp_window = int(math.floor(dt_window / dx))
    halfnsamp_window = nsamp_window // 2 - 1
    if halfnsamp_window < 2:
        raise PraatError("Analysis window too short.")
    nsamp_window = halfnsamp_window * 2
    maximum_lag = min(int(math.floor(nsamp_window / periods_per_window)) + 2, nsamp_window)
    st = _short_term_analysis(dx, nx, snd.x1, dt_window, dt)
    if st is None:
        raise PraatError("The pitch analysis would give zero pitch frames.")
    nframes, t1 = st

    mean_all = x.mean()
    global_peak = float(np.max(np.abs(x - mean_all))) if nx else 0.0
    freq_sel = np.zeros(nframes)
    str_sel = np.zeros(nframes)
    if global_peak == 0.0:
        return Pitch(snd.xmin, snd.xmax, nframes, dt, t1, ceiling, freq_sel, str_sel)

    nfft = 1
    while nfft < nsamp_window * (1 + interpolation_depth):
        nfft *= 2
    ixmax = int(math.floor(nsamp_window * interpolation_depth))
    i1 = np.arange(1, nsamp_window + 1, dtype=np.float64)
    imid = 0.5 * (nsamp_window + 1)
    edge = math.exp(-12.0)
    window = (np.exp(-48.0 * (i1 - imid) ** 2 / (nsamp_window + 1) / (nsamp_window + 1)) - edge) / (1.0 - edge)
    wr = _autocorr_rows(window[None, :], nfft, ixmax)[0]
    wr = wr / wr[0]

    t = t1 + np.arange(nframes) * dt
    left_s = np.floor((t - snd.x1) / dx + 1.0).astype(np.int64)
    right_s = left_s + 1
    csum = np.concatenate([[0.0], np.cumsum(x)])
    a0 = right_s - nsamp_period
    a1 = left_s + nsamp_period
    local_mean = (csum[a1] - csum[a0 - 1]) / (2 * nsamp_period)
    start0 = right_s - halfnsamp_window - 1
    view = np.lib.stride_tricks.sliding_window_view(x, nsamp_window)
    frames = (view[start0] - local_mean[:, None]) * window[None, :]

    ps = max(halfnsamp_window + 1 - halfnsamp_period, 1)
    pe = min(halfnsamp_window + halfnsamp_period, nsamp_window)
    local_peak = np.abs(frames[:, ps - 1 : pe]).max(axis=1)
    intensity = np.where(local_peak > global_peak, 1.0, local_peak / global_peak)

    r_half = np.empty((nframes, ixmax + 1))
    chunk = 256
    for s in range(0, nframes, chunk):
        ac = _autocorr_rows(frames[s : s + chunk], nfft, ixmax)
        with np.errstate(divide="ignore", invalid="ignore"):
            rr = ac / (ac[:, :1] * wr[None, :])
        rr[:, 0] = 1.0
        r_half[s : s + chunk] = rr
    r_half = np.nan_to_num(r_half, nan=0.0, posinf=0.0, neginf=0.0)
    R = np.concatenate([r_half[:, :0:-1], r_half], axis=1)

    ihi = min(maximum_lag - 1, ixmax - 1)
    lag = np.arange(2, ihi + 1)
    rc = r_half[:, 2 : ihi + 1]
    rl = r_half[:, 1:ihi]
    rr_ = r_half[:, 3 : ihi + 2]
    ismax = (rc > 0.5 * voicing_thr) & (rc > rl) & (rc >= rr_) & (local_peak[:, None] > 0.0)
    fi, li = np.nonzero(ismax)
    ilag = lag[li]
    rim1, ri, rip1 = r_half[fi, ilag - 1], r_half[fi, ilag], r_half[fi, ilag + 1]
    dr = 0.5 * (rip1 - rim1)
    d2r = 2.0 * ri - rim1 - rip1
    with np.errstate(divide="ignore", invalid="ignore"):
        lag_real0 = ilag + dr / d2r
        freq0 = 1.0 / dx / lag_real0
    bad = ~np.isfinite(freq0) | (freq0 <= 0)
    if bad.any():
        keepb = ~bad
        fi, ilag, freq0 = fi[keepb], ilag[keepb], freq0[keepb]
    pos1 = 1.0 / dx / freq0 + ixmax + 1.0
    strength0 = _sinc_interp(R, fi, pos1, STRENGTH_DEPTH)
    strength0 = np.where(strength0 > 1.0, 1.0 / strength0, strength0)

    counts = np.bincount(fi, minlength=nframes)
    starts = np.concatenate([[0], np.cumsum(counts)])
    pos = np.arange(len(fi)) - starts[fi]
    keep_mask = np.ones(len(fi), dtype=bool)
    for f in np.flatnonzero(counts > maxn - 1):
        s, e = int(starts[f]), int(starts[f + 1])
        cf = [0.0] * (maxn + 1)
        cs = [0.0] * (maxn + 1)
        orig = [-1] * (maxn + 1)
        ncand = 1
        for j in range(s, e):
            if ncand < maxn:
                ncand += 1
                place = ncand
            else:
                weakest = 2.0
                place = 0
                for iw in range(2, maxn + 1):
                    loc = cs[iw] - octave_cost * math.log2(min_pitch / cf[iw])
                    if loc < weakest:
                        weakest = loc
                        place = iw
                if strength0[j] - octave_cost * math.log2(min_pitch / freq0[j]) <= weakest:
                    place = 0
            if place:
                cf[place], cs[place], orig[place] = freq0[j], strength0[j], j
        keep_mask[s:e] = False
        for p_ in range(2, ncand + 1):
            if orig[p_] >= 0:
                keep_mask[orig[p_]] = True
                pos[orig[p_]] = p_ - 2
    sel = np.flatnonzero(keep_mask)
    depth_cap = 700 if SINC_DEPTH_CAP is None else min(700, SINC_DEPTH_CAP)
    xm, ym = _improve_maximum(R, fi[sel], (ilag[sel] + ixmax + 1).astype(np.float64), depth_cap, BRENT_TOL)
    lag_m = xm - ixmax - 1.0
    with np.errstate(divide="ignore", invalid="ignore"):
        cfreq = 1.0 / dx / lag_m
    ym = np.where(ym > 1.0, 1.0 / ym, ym)
    K = maxn
    cand_f = np.zeros((nframes, K))
    cand_s = np.zeros((nframes, K))
    cand_n = np.ones(nframes, dtype=np.int64)
    cand_f[fi[sel], pos[sel] + 1] = cfreq
    cand_s[fi[sel], pos[sel] + 1] = ym
    np.add.at(cand_n, fi[sel], 1)

    tsc = 0.01 / dt
    jump = jump_cost * tsc
    vuv = vuv_cost * tsc
    valid = np.arange(K)[None, :] < cand_n[:, None]
    voiced_c = (cand_f > 0.0) & (cand_f < ceiling) & valid
    unv = np.zeros(nframes)
    if silence_thr > 0:
        unv = 2.0 - intensity / (silence_thr / (1.0 + voicing_thr))
    unv = voicing_thr + np.maximum(0.0, unv)
    with np.errstate(divide="ignore", invalid="ignore"):
        voiced_delta = cand_s - octave_cost * np.log2(ceiling / np.where(cand_f > 0, cand_f, 1.0))
    delta = np.where(voiced_c, voiced_delta, unv[:, None])
    delta = np.where(valid, delta, -1e300)
    logf = np.log2(np.where(voiced_c, cand_f, 1.0))
    psi = np.zeros((nframes, K), dtype=np.int64)
    NEG = -1e300
    for it in range(1, nframes):
        vp, vc = voiced_c[it - 1], voiced_c[it]
        trans = np.where(
            vc[None, :],
            np.where(vp[:, None], jump * np.abs(logf[it - 1][:, None] - logf[it][None, :]), vuv),
            np.where(vp[:, None], vuv, 0.0),
        )
        val = delta[it - 1][:, None] - trans + delta[it][None, :]
        val = np.where(valid[it - 1][:, None], val, NEG * 10)
        best = np.argmax(val, axis=0)
        delta[it] = np.where(valid[it], val[best, np.arange(K)], NEG)
        psi[it] = best
    place = int(np.argmax(delta[nframes - 1]))
    chosen = np.zeros(nframes, dtype=np.int64)
    for it in range(nframes - 1, -1, -1):
        chosen[it] = place
        place = int(psi[it, place])
    ar = np.arange(nframes)
    freq_sel = cand_f[ar, chosen]
    str_sel = cand_s[ar, chosen]
    return Pitch(snd.xmin, snd.xmax, nframes, dt, t1, ceiling, freq_sel, str_sel, cand_f, cand_s, cand_n)


def _sound_to_intensity(snd: Sound, min_pitch: float, time_step: float, subtract_mean: bool) -> Intensity:
    if min_pitch <= 0 or time_step < 0:
        raise PraatError("Invalid intensity parameters.")
    dx, nx = snd.dx, snd.nx
    logical = 3.2 / min_pitch
    if time_step == 0.0:
        time_step = logical / 4.0
    physical = 2.0 * logical
    half_dur = 0.5 * physical
    hw = int(math.floor(half_dur / dx))
    wn = 2 * hw + 1
    centre = hw + 1
    xx = (np.arange(1, wn + 1) - centre) * dx / half_dur
    root = np.sqrt(np.maximum(0.0, 1.0 - xx * xx))
    window = np.i0((2.0 * np.pi * np.pi + 0.5) * root)
    st = _short_term_analysis(dx, nx, snd.x1, physical, time_step)
    if st is None:
        raise PraatError(
            f"The physical duration of the sound in an intensity analysis should be at least {physical} s, instead of {nx * dx} s."
        )
    nframes, first = st
    mid = first + np.arange(nframes) * time_step
    cs = np.floor((mid - snd.x1) / dx + 1.0 + 0.5).astype(np.int64)
    left = cs - hw
    right = cs + hw
    x = snd.values
    out = np.empty(nframes)
    full = (left >= 1) & (right <= nx)
    fi = np.flatnonzero(full)
    if len(fi):
        view = np.lib.stride_tricks.sliding_window_view(x, wn)
        sw = window.sum()
        step = 512
        for s in range(0, len(fi), step):
            ii = fi[s : s + step]
            seg = view[left[ii] - 1]
            if subtract_mean:
                seg = seg - seg.mean(axis=1, keepdims=True)
            out[ii] = (seg * seg) @ window / sw
    for i in np.flatnonzero(~full):
        lo, hi = max(1, left[i]), min(nx, right[i])
        if hi < lo:
            raise PraatError("Unexpected edge case in intensity analysis.")
        off = centre - cs[i]
        seg = x[lo - 1 : hi]
        wpart = window[off + lo - 1 : off + hi]
        if subtract_mean:
            seg = seg - seg.mean()
        out[i] = float((seg * seg * wpart).sum() / wpart.sum())
    ratio = out / (2.0e-5**2)
    with np.errstate(divide="ignore"):
        db = np.where(ratio < 1.0e-30, -300.0, 10.0 * np.log10(np.maximum(ratio, 1e-300)))
    return Intensity(snd.xmin, snd.xmax, nframes, time_step, first, db)
