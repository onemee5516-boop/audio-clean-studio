"""Voiceover cleanup engine.

Pipeline
--------
decode -> DC + hum removal -> spectral denoise -> breath reduction ->
silence trimming -> compression -> loudness normalisation + limiter

Everything is float32 numpy. STFT work runs in frame batches so a 60 minute
recording never needs more than a few hundred MB of scratch memory.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess

import numpy as np
from scipy.ndimage import maximum_filter1d, minimum_filter1d
from scipy.signal import butter, iirnotch, lfilter, sosfilt, sosfiltfilt, tf2sos

EPS = 1e-12


def _ffmpeg_bin() -> str:
    p = shutil.which("ffmpeg")
    if p:
        return p
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return "ffmpeg"


def _ffprobe_bin():
    return shutil.which("ffprobe")


FFMPEG = _ffmpeg_bin()


def _probe_via_ffmpeg(path: str) -> dict:
    """Metadata from ffmpeg's banner when ffprobe is not installed."""
    out = subprocess.run([FFMPEG, "-hide_banner", "-i", path],
                         capture_output=True, text=True).stderr or ""
    dur = 0.0
    sr, ch = 44100, 1
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", out)
    if m:
        dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    m = re.search(r"Audio:\s*([^\n]*)", out)
    if m:
        line = m.group(1)
        hz = re.search(r"(\d+)\s*Hz", line)
        if hz:
            sr = int(hz.group(1))
        if "mono" in line:
            ch = 1
        elif "stereo" in line:
            ch = 2
        else:
            nch = re.search(r"(\d+)\s*channels", line)
            if nch:
                ch = int(nch.group(1))
    return {"duration": dur, "sr": sr, "ch": ch, "codec": None,
            "bit_rate": 0, "size": os.path.getsize(path) if os.path.exists(path) else 0}

NFFT = 1024
HOP = 256


# --------------------------------------------------------------------- io ---

def probe(path: str) -> dict:
    fp = _ffprobe_bin()
    if fp:
        p = subprocess.run([fp, "-v", "error", "-print_format", "json",
                            "-show_format", "-show_streams", path],
                           capture_output=True, text=True)
        if p.returncode == 0:
            d = json.loads(p.stdout or "{}")
            a = next((x for x in d.get("streams", []) if x.get("codec_type") == "audio"), None)
            if a is None:
                raise RuntimeError("this file has no audio track")
            fmt = d.get("format", {})
            dur = float(a.get("duration") or fmt.get("duration") or 0)
            return {"duration": dur, "sr": int(a["sample_rate"]), "ch": int(a["channels"]),
                    "codec": a.get("codec_name"), "bit_rate": int(float(fmt.get("bit_rate") or 0)),
                    "size": int(float(fmt.get("size") or 0))}
    info = _probe_via_ffmpeg(path)
    if info["duration"] <= 0:
        raise RuntimeError("cannot read this audio file")
    return info


def decode(path: str, sr: int, ch: int, tmpdir: str, max_seconds: float = None) -> np.ndarray:
    """Decode to float32 through a temp file, streaming blocks into one array.

    Nothing larger than the final array is resident: no second copy and no
    full-file memory map (whose pages would count against RSS).
    """
    raw = os.path.join(tmpdir, "in.f32")
    cmd = [FFMPEG, "-v", "error", "-y", "-i", path, "-vn"]
    if max_seconds:
        cmd += ["-t", f"{float(max_seconds):.3f}"]
    cmd += ["-f", "f32le", "-acodec", "pcm_f32le", "-ar", str(sr), "-ac", str(ch), raw]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError("cannot decode this audio file: " + (p.stderr or "").strip()[:200])
    try:
        nbytes = os.path.getsize(raw)
        n = nbytes // (4 * ch)
        if n < 1:
            raise RuntimeError("the file is empty")
        keep = list(range(ch))
        if ch == 2:
            off = max(0, n // 2 - sr * 30) * 4 * ch
            with open(raw, "rb") as f:
                f.seek(off)
                buf = f.read(min(nbytes - off, sr * 60 * 4 * ch))
            seg = np.frombuffer(buf, dtype="<f4").reshape(-1, 2)
            if len(seg):
                ref = float(np.mean(np.abs(seg[:, 0]))) + 1e-9
                if float(np.mean(np.abs(seg[:, 0] - seg[:, 1]))) / ref < 0.02:
                    keep = [0]
        x = np.empty((n, len(keep)), dtype=np.float32)
        pos = 0
        with open(raw, "rb") as f:
            while pos < n:
                k = min(4_000_000, n - pos)
                buf = f.read(k * 4 * ch)
                if not buf:
                    break
                k = len(buf) // (4 * ch)
                if k <= 0:
                    break
                block = np.frombuffer(buf, dtype="<f4", count=k * ch).reshape(k, ch)
                for j, c in enumerate(keep):
                    x[pos:pos + k, j] = block[:, c]
                pos += k
        if pos < n:
            x = x[:pos]
    finally:
        try:
            os.remove(raw)
        except OSError:
            pass
    return x


def encode(x: np.ndarray, sr: int, out_path: str, fmt: str, tmpdir: str = None) -> None:
    ch = x.shape[1]
    codec = ["-c:a", "pcm_s24le"] if fmt == "wav" else ["-c:a", "libmp3lame", "-b:a", "320k"]
    tmpdir = tmpdir or os.path.dirname(out_path) or "."
    raw = os.path.join(tmpdir, "out_" + fmt + ".f32")
    with open(raw, "wb") as f:
        step = 4_000_000
        for s0 in range(0, len(x), step):
            f.write(np.ascontiguousarray(x[s0:s0 + step], dtype="<f4").tobytes())
    cmd = [FFMPEG, "-v", "error", "-y", "-f", "f32le", "-ar", str(sr), "-ac", str(ch),
           "-i", raw, *codec, out_path]
    p = subprocess.run(cmd, capture_output=True)
    try:
        os.remove(raw)
    except OSError:
        pass
    if p.returncode != 0:
        raise RuntimeError("export failed: " + (p.stderr or b"").decode("utf-8", "ignore").strip()[:200])


# --------------------------------------------------------------- analysis ---

def frame_db(x: np.ndarray, sr: int, win_s: float = 0.02, hop_s: float = 0.01):
    """Frame level in dBFS (mean power per frame), 10 ms hop. Blockwise."""
    win = max(16, int(win_s * sr))
    hop = max(1, int(hop_s * sr))
    n = 1 + max(0, (len(x) - win)) // hop
    out = np.empty(max(n, 1), dtype=np.float32)
    fpb = 20000
    for f0 in range(0, n, fpb):
        f1 = min(n, f0 + fpb)
        seg = x[f0 * hop: f1 * hop + win]
        if seg.ndim > 1:
            seg = seg.mean(axis=1)
        seg = seg.astype(np.float32, copy=False)
        cs = np.cumsum(seg * seg, dtype=np.float64)
        cs = np.concatenate(([0.0], cs))
        starts = np.arange(f0, f1) * hop - f0 * hop
        out[f0:f1] = 10.0 * np.log10((cs[starts + win] - cs[starts]) / win + EPS)
    return out, hop


def detect_hum(x: np.ndarray, sr: int):
    """Return (fundamental, ratio) when a mains hum is clearly present."""
    mono = x[:, 0] if x.ndim > 1 else x
    mid = len(mono) // 2
    a = max(0, mid - int(10 * sr))
    seg = mono[a: min(len(mono), a + int(20 * sr))]
    if len(seg) < sr:
        return None
    n = 1 << int(math.ceil(math.log2(len(seg))))
    spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg)), n=n))
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    best = None
    for f0 in (50.0, 60.0):
        if f0 * 4 > sr / 2:
            continue

        def band(a, b):
            m = (freqs >= a) & (freqs <= b)
            return float(spec[m].max()) if m.any() else 0.0

        peak = band(f0 - 1.5, f0 + 1.5)
        neigh = max(band(f0 - 7, f0 - 3), band(f0 + 3, f0 + 7), 1e-9)
        ratio = peak / neigh
        if best is None or ratio > best[1]:
            best = (f0, ratio)
    if best and best[1] > 5.0:
        return best
    return None


def remove_dc_hum(x: np.ndarray, sr: int) -> tuple[np.ndarray, dict]:
    """DC + mains hum + rumble in one streamed pass (memory flat)."""
    info = {"hum": None, "hum_db": 0.0}
    x -= x.mean(axis=0, keepdims=True)
    hum = detect_hum(x, sr)
    sections = [butter(2, 70.0 / (sr / 2), btype="highpass", output="sos")]
    if hum:
        f0, ratio = hum
        info["hum"] = f0
        info["hum_db"] = round(20 * math.log10(max(ratio, 1e-9)), 1)
        for k in range(1, 9):
            f = f0 * k
            if f >= sr / 2 - 150:
                break
            b, a = iirnotch(f / (sr / 2), 30.0)
            sections.append(tf2sos(b, a))
    sos = np.vstack(sections)
    if len(x) <= 4_000_000:
        x = sosfilt(sos, x, axis=0).astype(np.float32, copy=False)
    else:
        zi = np.zeros((sos.shape[0], 2, x.shape[1]))
        step = int(20 * sr)
        for s0 in range(0, len(x), step):
            s1 = min(len(x), s0 + step)
            y, zi = sosfilt(sos, x[s0:s1], axis=0, zi=zi)
            x[s0:s1] = y
    return x, info


def estimate_noise_psd(x: np.ndarray, sr: int, max_frames: int = 400) -> np.ndarray:
    db, hop = frame_db(x, sr)
    lo = float(np.percentile(db, 12))
    cand = np.where(db <= lo)[0]
    if len(cand) == 0:
        return np.full(NFFT // 2 + 1, 1e-5, dtype=np.float32)
    if len(cand) > max_frames:
        cand = cand[np.linspace(0, len(cand) - 1, max_frames).astype(int)]
    mono = x.mean(axis=1) if x.ndim > 1 else x
    win = np.hanning(NFFT).astype(np.float32)
    acc = []
    for i in cand:
        s = int(i) * hop
        seg = mono[s: s + NFFT]
        if len(seg) < NFFT:
            continue
        acc.append(np.abs(np.fft.rfft(seg * win)))
    if not acc:
        return np.full(NFFT // 2 + 1, 1e-5, dtype=np.float32)
    return np.median(np.asarray(acc), axis=0).astype(np.float32)


def _ola(frames: np.ndarray, hop: int, nfft: int, length: int) -> np.ndarray:
    nf = frames.shape[0]
    fr = frames.reshape(nf, nfft // hop, hop)
    out = np.zeros(nf * hop + nfft, dtype=np.float32)
    for j in range(nfft // hop):
        out[j * hop: j * hop + nf * hop] += fr[:, j, :].reshape(-1)
    return out[:length]


def _movavg(a: np.ndarray, axis: int, k: int) -> np.ndarray:
    if k <= 1:
        return a
    pad = [(0, 0)] * a.ndim
    pad[axis] = (k // 2, k - 1 - k // 2)
    ap = np.pad(a, pad, mode="edge")
    c = np.cumsum(ap, axis=axis, dtype=np.float32)
    z = np.zeros_like(np.take(c, [0], axis=axis))
    c = np.concatenate((z, c), axis=axis)
    hi = [slice(None)] * a.ndim
    lo = [slice(None)] * a.ndim
    hi[axis] = slice(k, None)
    lo[axis] = slice(0, -k)
    return ((c[tuple(hi)] - c[tuple(lo)]) / k).astype(np.float32)


def denoise(x: np.ndarray, sr: int, noise_psd: np.ndarray,
            strength: float = 1.5, floor_db: float = -20.0,
            out_path: str = None) -> np.ndarray:
    n = len(x)
    if n < NFFT * 2:
        return x
    ch = x.shape[1]
    win = np.hanning(NFFT).astype(np.float32)
    probe_len = NFFT * 8
    ones = np.zeros(probe_len + NFFT, dtype=np.float32)
    nf_t = 1 + (probe_len - NFFT) // HOP
    w2 = (win * win).reshape(NFFT // HOP, HOP)
    for j in range(NFFT // HOP):
        ones[j * HOP: j * HOP + nf_t * HOP] += np.tile(w2[j], nf_t)
    cola = float(ones[probe_len // 2]) or 1.0

    fh = open(out_path, "wb") if out_path else None
    y = None if fh else np.zeros_like(x)
    pending = np.zeros((NFFT, ch), dtype=np.float32)
    nf_total = 1 + (n - NFFT) // HOP
    fpb = 3000
    gmin = 10.0 ** (floor_db / 20.0)
    for f0 in range(0, nf_total, fpb):
        f1 = min(nf_total, f0 + fpb)
        starts = np.arange(f0, f1) * HOP
        idx = starts[:, None] + np.arange(NFFT)[None, :]
        frames = x[idx]
        S = np.fft.rfft(frames * win[:, None], axis=1)
        M = np.abs(S)
        Mg = M.max(axis=2) if ch > 1 else M[:, :, 0]
        g = 1.0 - strength * noise_psd[None, :] / np.maximum(Mg, EPS)
        np.clip(g, gmin, 1.0, out=g)
        g = _movavg(g, 1, 3)
        g = _movavg(g, 0, 3)
        rec = np.fft.irfft(S * g[:, :, None], n=NFFT, axis=1).astype(np.float32) * win[:, None]
        out = np.zeros(((f1 - f0) * HOP + NFFT, ch), dtype=np.float32)
        nfb = f1 - f0
        for c in range(ch):
            rr = rec[:, :, c].reshape(nfb, NFFT // HOP, HOP)
            for j in range(NFFT // HOP):
                out[j * HOP: j * HOP + nfb * HOP, c] += rr[:, j, :].reshape(-1)
        out /= cola
        out[:NFFT] += pending
        last = f1 >= nf_total
        if last:
            chunk = out
        else:
            chunk = out[:-NFFT]
            pending = out[-NFFT:].copy()
        if fh:
            fh.write(np.ascontiguousarray(chunk, dtype="<f4").tobytes())
        else:
            base = f0 * HOP
            end_i = min(n, base + len(chunk))
            y[base:end_i] += chunk[: end_i - base]
    if fh:
        fh.close()
        return None
    return y


# ------------------------------------------------------------- edit plan ---

def plan_edits(x: np.ndarray, sr: int, silence_mode: str = "natural",
               breath_mode: str = "strong", gap_s: float = None) -> dict:
    """Decide which parts are speech, which are breaths, which are silence."""
    db, hop = frame_db(x, sr)
    n = len(db)
    floor = float(np.percentile(db, 8))
    speech = float(np.percentile(db, 97))
    span = max(speech - floor, 1.0)
    thr = floor + max(6.0, min(0.35 * span, span - 6.0))
    voiced = db > thr

    # close tiny holes inside words
    voiced = _bool_dilate(voiced, 3) & _bool_erode(voiced, 1)

    if gap_s is not None:
        gap_s = max(0.0, min(0.5, float(gap_s)))
        keep_gap = gap_s
        pad = max(0.04, gap_s / 2.0)
    else:
        keep_gap = {"natural": 0.38, "tight": 0.22, "verytight": 0.12}.get(silence_mode, 0.38)
        pad = {"natural": 0.13, "tight": 0.09, "verytight": 0.06}.get(silence_mode, 0.13)

    segs = _runs(voiced)
    segs = _merge_runs(segs, int(keep_gap * sr / hop))
    # never cut where there is still audible energy (quiet word tails)
    edge = floor + 4.0
    grown = []
    for a, b in segs:
        ga, gb = a, b
        lim = int(0.2 * sr / hop)
        while ga > 0 and a - ga < lim and db[ga - 1] > edge:
            ga -= 1
        while gb < n - 1 and gb - b < lim and db[gb + 1] > edge:
            gb += 1
        grown.append((ga, gb))
    segs = _merge_runs(grown, int(keep_gap * sr / hop))

    # trim each region a little so it starts on the word, then pad back
    regions = []
    for a, b in segs:
        a2 = max(0, a - int(pad * sr / hop))
        b2 = min(n - 1, b + int(pad * sr / hop))
        if regions and a2 <= regions[-1][1] + 1:
            regions[-1] = (regions[-1][0], max(regions[-1][1], b2))
        else:
            regions.append((a2, b2))

    # breaths: audible but well under speech level, bounded by speech
    att_db = {"off": 0.0, "soft": -9.0, "strong": -20.0, "mute": -60.0}.get(breath_mode, -20.0)
    breath_runs = []
    if att_db < 0:
        lo = floor + 3.0
        hi = min(thr - 1.0, speech - 9.0)
        cand = (db > lo) & (db < hi)
        # protect 60 ms around every speech frame
        cand = cand & ~_bool_dilate(voiced, 6)
        for a, b in _runs(cand):
            dur = (b - a + 1) * hop / sr
            if 0.05 <= dur <= 1.1:
                breath_runs.append((a, b))

    return {
        "db": db, "nframes": n, "hop": hop, "floor": floor, "speech": speech, "thr": thr,
        "regions": regions, "breaths": breath_runs, "att_db": att_db,
        "keep_gap": keep_gap, "pad": pad,
    }


def _runs(mask: np.ndarray):
    if not mask.any():
        return []
    m = np.concatenate(([False], mask, [False]))
    d = np.diff(m.astype(np.int8))
    starts = np.where(d == 1)[0]
    ends = np.where(d == -1)[0] - 1
    return list(zip(starts.tolist(), ends.tolist()))


def _merge_runs(runs, max_gap_frames: int):
    if not runs:
        return []
    out = [list(runs[0])]
    for a, b in runs[1:]:
        if a - out[-1][1] <= max_gap_frames:
            out[-1][1] = b
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def _bool_dilate(mask: np.ndarray, k: int) -> np.ndarray:
    if k <= 1:
        return mask
    return maximum_filter1d(mask.astype(np.uint8), size=k).astype(bool)


def _bool_erode(mask: np.ndarray, k: int) -> np.ndarray:
    if k <= 1:
        return mask
    return (~maximum_filter1d((~mask).astype(np.uint8), size=k)).astype(bool)


def apply_breath_gain(x: np.ndarray, sr: int, plan: dict) -> np.ndarray:
    att = plan["att_db"]
    if att >= 0 or not plan["breaths"]:
        return x
    hop = plan["hop"]
    n = len(x)
    nfr = plan.get("nframes") or len(plan["db"])
    g = np.ones(nfr + 2, dtype=np.float32)
    ramp = max(1, int(0.03 * sr / hop))
    for a, b in plan["breaths"]:
        lo = max(0, a - ramp)
        hi = min(len(g) - 1, b + ramp)
        g[a:b + 1] = 10.0 ** (att / 20.0)
        # cosine ramps so nothing clicks
        for i in range(ramp):
            t = 0.5 - 0.5 * math.cos(math.pi * (i + 1) / ramp)
            if lo + i < a:
                g[lo + i] = min(g[lo + i], 1.0 + (g[a] - 1.0) * t)
            if hi - i > b:
                g[hi - i] = min(g[hi - i], 1.0 + (g[b] - 1.0) * t)
    centers = np.arange(len(g)) * hop
    blk = 4_000_000
    for s0 in range(0, n, blk):
        s1 = min(n, s0 + blk)
        gi = np.interp(np.arange(s0, s1), centers, g).astype(np.float32)
        x[s0:s1] *= gi[:, None]
    return x


def trim(x: np.ndarray, sr: int, plan: dict) -> tuple[np.ndarray, float]:
    hop = plan["hop"]
    regions = plan["regions"]
    if not regions:
        return x, 0.0
    fade = max(10, int(0.014 * sr))
    spans = []
    for a, b in regions:
        s = max(0, a * hop)
        e = min(len(x), b * hop + hop)
        if e - s >= fade * 2:
            spans.append((s, e))
    if not spans:
        return x, 0.0
    total = sum(e - s for s, e in spans)
    ch = x.shape[1]
    out = np.empty((total, ch), dtype=np.float32)
    pos = 0
    for s, e in spans:
        n = e - s
        out[pos:pos + n] = x[s:e]
        w = np.linspace(0.0, 1.0, min(fade, n // 2), dtype=np.float32)
        out[pos:pos + len(w)] *= w[:, None]
        out[pos + n - len(w):pos + n] *= w[::-1, None]
        pos += n
    removed = max(0.0, (len(x) - len(out)) / sr)
    return out, removed


# ------------------------------------------------------------------ level ---

def _k_filters(sr: int):
    """ITU-R BS.1770 K-weighting as two biquad stages."""
    f0, G, Q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    K = math.tan(math.pi * f0 / sr)
    Vh = 10.0 ** (G / 20.0)
    Vb = Vh ** 0.4996667741545416
    a0 = 1.0 + K / Q + K * K
    b1 = np.array([(Vh + Vb * K / Q + K * K) / a0, 2.0 * (K * K - Vh) / a0,
                   (Vh - Vb * K / Q + K * K) / a0])
    a1 = np.array([1.0, 2.0 * (K * K - 1.0) / a0, (1.0 - K / Q + K * K) / a0])
    f0, Q = 38.13547087602444, 0.5003270373238773
    K = math.tan(math.pi * f0 / sr)
    a0 = 1.0 + K / Q + K * K
    b2 = np.array([1.0, -2.0, 1.0])
    a2 = np.array([1.0, 2.0 * (K * K - 1.0) / a0, (1.0 - K / Q + K * K) / a0])
    return (b1, a1), (b2, a2)


def lufs(x: np.ndarray, sr: int) -> float:
    (b1, a1), (b2, a2) = _k_filters(sr)
    seg = max(1, int(0.1 * sr))
    n = len(x)
    if n == 0:
        return -70.0
    nseg = 1 + (n - 1) // seg
    seg_ms = np.zeros(nseg, dtype=np.float64)
    nch = x.shape[1] if x.ndim > 1 else 1
    zi1 = np.zeros((max(len(a1), len(b1)) - 1, nch))
    zi2 = np.zeros_like(zi1)
    blk = int(10 * sr)
    for s0 in range(0, n, blk):
        s1 = min(n, s0 + blk)
        y, zi1 = lfilter(b1, a1, x[s0:s1], axis=0, zi=zi1)
        y, zi2 = lfilter(b2, a2, y, axis=0, zi=zi2)
        y2 = y * y
        p = y2.sum(axis=1) if y2.ndim > 1 else y2
        i0 = s0 // seg
        nseg_b = (len(p) + seg - 1) // seg
        pad = nseg_b * seg - len(p)
        if pad:
            p = np.concatenate([p, np.zeros(pad)])
        sums = p.reshape(nseg_b, seg).sum(axis=1)
        j1 = min(nseg, i0 + nseg_b)
        seg_ms[i0:j1] += sums[: j1 - i0]
    seg_ms /= seg
    nb = nseg - 3
    if nb < 1:
        ms = float(np.mean(seg_ms)) if nseg else 0.0
        return -70.0 if ms <= 0 else 10 * math.log10(ms) - 0.691
    block = (seg_ms[0:nb] + seg_ms[1:nb + 1] + seg_ms[2:nb + 2] + seg_ms[3:nb + 3]) / 4.0
    l = -0.691 + 10 * np.log10(np.maximum(block, 1e-12))
    gated = l[l > -70.0]
    if gated.size == 0:
        return -70.0
    rel = 10 * math.log10(float(np.mean(10 ** (gated / 10.0)))) - 10.0
    keep = gated[gated > rel]
    if keep.size == 0:
        keep = gated
    return float(10 * math.log10(float(np.mean(10 ** (keep / 10.0)))) - 0.691)


def _peak_curve(x: np.ndarray, sr: int, hop_s: float = 0.01) -> np.ndarray:
    """Max |sample| per hop frame, computed in blocks (small array)."""
    hop = max(1, int(hop_s * sr))
    n = len(x)
    nf = 1 + (n - 1) // hop
    out = np.zeros(nf, dtype=np.float32)
    blk = 8_000_000
    for s0 in range(0, n, blk):
        s1 = min(n, s0 + blk)
        seg = x[s0:s1]
        p = np.abs(seg).max(axis=1) if seg.ndim > 1 else np.abs(seg)
        f0 = s0 // hop
        nfb = (len(p) + hop - 1) // hop
        pad = nfb * hop - len(p)
        if pad:
            p = np.concatenate([p, np.zeros(pad, dtype=np.float32)])
        fr = p.reshape(nfb, hop).max(axis=1)
        j = max(0, min(nfb, nf - f0))
        out[f0:f0 + j] = np.maximum(out[f0:f0 + j], fr[:j])
    return out


def _apply_curve(x: np.ndarray, sr: int, g: np.ndarray, hop_s: float = 0.01) -> np.ndarray:
    hop = max(1, int(hop_s * sr))
    centers = np.arange(len(g)) * hop + hop / 2.0
    n = len(x)
    blk = 8_000_000
    for s0 in range(0, n, blk):
        s1 = min(n, s0 + blk)
        gi = np.interp(np.arange(s0, s1), centers, g).astype(np.float32)
        if x.ndim > 1:
            x[s0:s1] *= gi[:, None]
        else:
            x[s0:s1] *= gi
    return x


def compress(x: np.ndarray, sr: int, thr_db: float = -24.0,
             ratio: float = 2.0, smooth_s: float = 0.045) -> np.ndarray:
    """Gentle leveller driven by a 100 Hz peak envelope (memory flat)."""
    env = _peak_curve(x, sr)
    k = max(3, int(smooth_s / 0.01))
    env = _movavg(env, 0, k)
    env_db = 20 * np.log10(np.maximum(env, 1e-7))
    over = np.maximum(env_db - thr_db, 0.0)
    gain_db = -over * (1.0 - 1.0 / ratio)
    g = (10 ** (gain_db / 20.0)).astype(np.float32)
    g = _movavg(g, 0, max(3, k // 3))
    return _apply_curve(x, sr, g)


def limit(x: np.ndarray, sr: int, ceiling_db: float = -1.5) -> np.ndarray:
    ceil = 10 ** (ceiling_db / 20.0)
    peak = _peak_curve(x, sr, 0.002)
    look = max(1, int(0.006 / 0.002))
    env = maximum_filter1d(peak, size=look)
    g = np.minimum(1.0, ceil / np.maximum(env, 1e-9)).astype(np.float32)
    g = minimum_filter1d(g, size=look)
    g = _movavg(g, 0, max(3, look // 2))
    _apply_curve(x, sr, g, 0.002)
    blk = 8_000_000
    for s0 in range(0, len(x), blk):
        s1 = min(len(x), s0 + blk)
        np.clip(x[s0:s1], -ceil, ceil, out=x[s0:s1])
    return x


def peak_db(x: np.ndarray) -> float:
    if not len(x):
        return -120.0
    p = 0.0
    step = 8_000_000
    for s0 in range(0, len(x), step):
        v = float(np.abs(x[s0:s0 + step]).max())
        if v > p:
            p = v
    return 20 * math.log10(p) if p > 0 else -120.0


def noise_floor_db(x: np.ndarray, sr: int) -> float:
    db, _ = frame_db(x, sr)
    return float(np.percentile(db, 8))


def envelope(x: np.ndarray, points: int = 700):
    n = len(x)
    if n == 0:
        return [0.0] * points
    edges = np.linspace(0, n, points + 1).astype(int)
    out = []
    for i in range(points):
        a, b = edges[i], max(edges[i] + 1, edges[i + 1])
        blk = x[a:b]
        out.append(float(np.abs(blk).max()) if blk.size else 0.0)
    m = max(out) or 1.0
    return [round(v / m, 4) for v in out]


# ---------------------------------------------------------------- process ---

MODES = {
    "silence": {"natural": "طبيعي", "tight": "مركّز", "verytight": "حاد"},
    "breaths": {"off": "بدون", "soft": "خفيف", "strong": "قوي", "mute": "حذف تام"},
}


def process(src: str, out_dir: str, params: dict, progress=None) -> dict:
    def step(pct, msg):
        if progress:
            progress(pct, msg)

    info = probe(src)
    if info["duration"] <= 0:
        raise RuntimeError("this file has no usable audio")
    if info["duration"] > 90 * 60:
        raise RuntimeError("الملف أطول من 90 دقيقة — قسّمه لجزئين")

    sr = info["sr"] if info["sr"] <= 48000 else 48000
    ch = 1 if info["ch"] == 1 else 2

    step(4, "فك الترميز")
    max_seconds = params.get("max_seconds")
    x = decode(src, sr, ch, out_dir, max_seconds=max_seconds)
    if len(x) * x.shape[1] * 4 * 3 > 1.6e9 and x.shape[1] == 2:
        x = np.ascontiguousarray(x.mean(axis=1, keepdims=True, dtype=np.float32))
        ch = 1
    if len(x) * x.shape[1] * 4 * 3 > 1.9e9:
        raise RuntimeError("الملف طويل جدًا للمعالجة مرة واحدة — قسّمه لجزئين")
    ch = x.shape[1]
    dur_in = len(x) / sr
    wave_before = envelope(x, 700)

    step(10, "إزالة الضوضاء والهمهمة")
    x, hum = remove_dc_hum(x, sr)
    nf_pre = noise_floor_db(x, sr)
    l_pre = lufs(x, sr)

    denoise_on = params.get("denoise", "on") != "off"
    if denoise_on:
        psd = estimate_noise_psd(x, sr)
        strength = float(params.get("denoise_strength", 1.5))
        dn_path = os.path.join(out_dir, "dn.f32")
        denoise(x, sr, psd, strength=strength, floor_db=-20.0, out_path=dn_path)
        del x
        x = np.fromfile(dn_path, dtype="<f4")
        x = x[: (x.size // ch) * ch].reshape(-1, ch)
        nf_post = noise_floor_db(x, sr)
        l_post = lufs(x, sr)
        noise_gain = (nf_pre - l_pre) - (nf_post - l_post)
    else:
        noise_gain = 0.0

    step(38, "تحليل الكلام والنفس")
    gap = params.get("gap")
    plan = plan_edits(x, sr, params.get("silence", "natural"), params.get("breaths", "strong"),
                      gap_s=None if gap is None else float(gap))
    db = plan.pop("db", None)
    del db

    step(52, "إزالة أنفاس النفس")
    x = apply_breath_gain(x, sr, plan)

    step(62, "قص الصمت")
    x, removed = trim(x, sr, plan)
    if len(x) < sr * 0.2:
        raise RuntimeError("لم أجد كلاماً واضحاً في التسجيل")

    step(72, "قياس المستوى")
    lufs_before = lufs(x, sr)
    peak_before = peak_db(x)
    nf_before = noise_floor_db(x, sr)

    if params.get("compress", "on") != "off":
        step(78, "تسوية المستوى")
        x = compress(x, sr)

    target = float(params.get("loudness", -16.0))
    for _ in range(4):
        g = target - lufs(x, sr)
        if abs(g) >= 0.3:
            g = max(-24.0, min(24.0, g))
            x = (x * (10 ** (g / 20.0))).astype(np.float32, copy=False)
        x = limit(x, sr, ceiling_db=-1.5)
        if abs(g) < 0.3:
            break

    lufs_after = lufs(x, sr)
    peak_after = peak_db(x)
    nf_after = noise_floor_db(x, sr)

    step(88, "تصدير الملفات")
    wav = os.path.join(out_dir, "clean.wav")
    mp3 = os.path.join(out_dir, "clean.mp3")
    encode(x, sr, wav, "wav", out_dir)
    encode(x, sr, mp3, "mp3", out_dir)
    try:
        os.remove(os.path.join(out_dir, "dn.f32"))
    except OSError:
        pass

    step(96, "رسم الموجة")
    metrics = {
        "duration_in": round(dur_in, 2),
        "duration_out": round(len(x) / sr, 2),
        "silence_removed": round(removed, 2),
        "silence_pct": round(100.0 * removed / dur_in, 1) if dur_in else 0.0,
        "breaths": len(plan["breaths"]),
        "breath_seconds": round(sum((b - a + 1) * plan["hop"] for a, b in plan["breaths"]) / sr, 2),
        "breath_mode": params.get("breaths", "strong"),
        "breath_att_db": plan["att_db"],
        "silence_mode": params.get("silence", "natural"),
        "gap": round(plan["keep_gap"], 3),
        "hum": hum["hum"],
        "hum_db": hum["hum_db"],
        "lufs_before": round(lufs_before, 1),
        "lufs_after": round(lufs_after, 1),
        "peak_before": round(peak_before, 1),
        "peak_after": round(peak_after, 1),
        "noise_before": round(nf_before, 1),
        "noise_after": round(nf_after, 1),
        "noise_rel_before": round(nf_pre - l_pre, 1),
        "noise_rel_after": round(nf_pre - l_pre - noise_gain, 1),
        "noise_gain_db": round(noise_gain, 1),
        "gain_db": round(target - lufs_before, 1),
        "sr": sr,
        "channels": ch,
        "source_sr": info["sr"],
        "source_ch": info["ch"],
        "source_size": info["size"],
        "wav_bytes": os.path.getsize(wav),
        "mp3_bytes": os.path.getsize(mp3),
        "wave_before": wave_before,
        "wave_after": envelope(x, 700),
    }
    step(100, "تم")
    return metrics
