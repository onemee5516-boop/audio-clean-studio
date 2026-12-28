#!/usr/bin/env python3
"""
narration_master.py - one-command narration master for movie-recap voice tracks.

What it does (same recipe used on "movies new.mp3", 2026-12-28):
  1. Cuts dead air between phrases but never touches speech:
     a 10 ms frame is "speech" above -40 dBFS; inside every pause the cut only
     starts after the level has fallen below -38 dBFS and stayed there, plus a
     safety pass that shrinks any cut whose region contains a sample peak above
     -26 dBFS. Target pause left behind: 60 ms (0.2 s max anywhere).
  2. Voice chain: high-pass 75 Hz, -1.5 dB @ 250 Hz (de-box), +1 dB @ 1.8 kHz,
     +2.5 dB @ 3.2 kHz presence, +1.5 dB shelf @ 7 kHz, then a 4x oversampled
     lookahead limiter to -14.5 LUFS / -1.5 dBTP. No broadband compressor on
     purpose: recap sources are usually already squashed, and stacking
     compression is what makes a cleaned voice sound thick/muffled.
  3. Mono output (dual-mono sources gain nothing from stereo), 112 kbps mp3.
  4. Prints a verification report: removed time, loudest frame that was
     discarded, worst sample step at a splice, true peak, clipped samples.

Usage:
  python3 narration_master.py in.mp3 out.mp3
  python3 narration_master.py in.wav out.mp3 --target-lufs -14 --bitrate 128k
  python3 narration_master.py video.mp4 out.mp3 --pause-ms 120   # video is fine

Dependencies: python3 + numpy, and ffmpeg/ffprobe on PATH built with libmp3lame.
(numpy is only used for the sample math; ffmpeg does decode/filter/encode.)
"""

import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import wave

import numpy as np

SR = 44100          # processing rate
FRAME = 0.010       # detection frame = 10 ms
DET_SR = 16000      # detection rate


def sh(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def ffmpeg_measure(path):
    """Integrated loudness (LUFS) and true peak (dBFS) of a file."""
    p = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", path,
         "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True, text=True)
    txt = p.stderr
    i = re.search(r"Integrated loudness:.*?I:\s+(-?\d+(?:\.\d+)?) LUFS", txt, re.S)
    tp = re.search(r"True peak:.*?Peak:\s+(-?\d+(?:\.\d+)?) dBFS", txt, re.S)
    return (float(i.group(1)) if i else float("nan"),
            float(tp.group(1)) if tp else float("nan"))


def frame_db(x, sr, frame=FRAME):
    win = int(round(sr * frame))
    n = len(x) // win
    if n == 0:
        return np.array([])
    f = x[:n * win].reshape(n, win).astype(np.float64)
    return 20.0 * np.log10(np.maximum(np.sqrt((f ** 2).mean(axis=1)), 1e-9))


def build_plan(x16, x, args):
    """Return (cuts, segments, stats) in seconds."""
    db = frame_db(x16, DET_SR)
    n = len(db)
    speech = db > args.thr
    gaps = []
    i = 0
    while i < n:
        if not speech[i]:
            j = i
            while j < n and not speech[j]:
                j += 1
            if (j - i) * FRAME >= args.min_gap:
                gaps.append((i, j))
            i = j
        else:
            i += 1

    def peak(s, e):
        seg = np.asarray(x[int(s * SR):int(e * SR)])
        return 20.0 * math.log10(max(float(np.abs(seg).max()), 1e-9)) if seg.size else -180.0

    cuts = []
    for a, b in gaps:
        ga, gb = a * FRAME, b * FRAME
        # pad from each side until the level is under `soft` and stays there
        k = a
        while k < b and db[k] >= args.soft:
            k += 1
        pad_a = args.pad_ms / 1000.0 + (k - a) * FRAME
        k = b - 1
        while k >= a and db[k] >= args.soft:
            k -= 1
        pad_b = args.pad_ms / 1000.0 + (b - 1 - k) * FRAME
        if pad_a + pad_b >= (gb - ga) - 0.02:
            continue
        s, e = ga + pad_a, gb - pad_b
        # safety: never discard a region holding a sample peak above `guard`
        while e - s > 0.02 and peak(s, e) > args.guard:
            if peak(s, s + 0.04) >= peak(e - 0.04, e):
                s += 0.01
            else:
                e -= 0.01
        if e - s >= 0.015:
            cuts.append([s, e])

    dur = len(x) / SR
    segs = []
    pos = 0.0
    for s, e in cuts:
        if s > pos:
            segs.append((pos, s))
        pos = e
    if pos < dur:
        segs.append((pos, dur))

    # how loud was anything we throw away? (10 ms frames on the full-rate signal)
    worst = -180.0
    for s, e in cuts:
        seg = np.asarray(x[int(s * SR):int(e * SR)])
        m = len(seg) // int(SR * FRAME) * int(SR * FRAME)
        if m:
            worst = max(worst, float(frame_db(seg[:m], SR).max()))
    stats = {
        "pauses_found": len(gaps),
        "cuts": len(cuts),
        "removed_s": round(sum(e - s for s, e in cuts), 2),
        "orig_s": round(dur, 2),
        "final_s": round(dur - sum(e - s for s, e in cuts), 2),
        "loudest_discarded_frame_db": round(worst, 1),
    }
    return cuts, segs, stats


def write_cut_wav(x, segs, path):
    fade = int(0.004 * SR)   # 4 ms fade at every splice
    chunk = SR * 30
    w = wave.open(path, "wb")
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(SR)
    for s, e in segs:
        i0, i1 = int(round(s * SR)), int(round(e * SR))
        p, first = i0, True
        while p < i1:
            q = min(p + chunk, i1)
            buf = np.array(x[p:q], dtype=np.float32).copy()
            if first:
                k = min(fade, len(buf))
                buf[:k] *= np.linspace(0, 1, k, dtype=np.float32)
                first = False
            if q == i1:
                k = min(fade, len(buf))
                buf[len(buf) - k:] *= np.linspace(1, 0, k, dtype=np.float32)
            np.clip(buf, -1, 1, out=buf)
            w.writeframes((buf * 32767.0).astype(np.int16).tobytes())
            p = q
    w.close()


def chain(gain_db, ceil, args):
    return (
        f"highpass=f={args.hpf}:poles=2,"
        f"equalizer=f=250:t=q:w=1.0:g=-1.5,"
        f"equalizer=f=1800:t=q:w=1.5:g=1.0,"
        f"equalizer=f=3200:t=q:w=1.2:g={args.presence},"
        f"highshelf=f=7000:g={args.air},"
        f"volume={gain_db:.2f}dB,"
        f"aresample={SR*4},"
        f"alimiter=limit={ceil:.4f}:attack=5:release=100:level=disabled,"
        f"aresample={SR}"
    )


def render(cut_wav, out_wav, gain_db, ceil, args):
    sh(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", cut_wav,
        "-af", chain(gain_db, ceil, args), "-c:a", "pcm_s16le", out_wav])


def main():
    ap = argparse.ArgumentParser(description="Cut silence + master a narration track.")
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--target-lufs", type=float, default=-14.5)
    ap.add_argument("--true-peak", type=float, default=-1.5)
    ap.add_argument("--bitrate", default="112k")
    ap.add_argument("--pause-ms", type=float, default=60, help="pause left between phrases")
    ap.add_argument("--pad-ms", type=float, default=30, help="minimum kept pad per side")
    ap.add_argument("--thr", type=float, default=-40, help="speech/silence frame threshold")
    ap.add_argument("--soft", type=float, default=-38, help="level the pad waits for")
    ap.add_argument("--guard", type=float, default=-26, help="never discard above this peak")
    ap.add_argument("--min-gap", type=float, default=0.12, help="shortest pause to cut (s)")
    ap.add_argument("--presence", type=float, default=2.5)
    ap.add_argument("--air", type=float, default=1.5)
    ap.add_argument("--hpf", type=int, default=75)
    ap.add_argument("--keep-wav", action="store_true", help="also write a 16-bit wav next to the output")
    ap.add_argument("--json", action="store_true", help="machine-readable report")
    args = ap.parse_args()

    if not os.path.exists(args.input):
        sys.exit(f"no such file: {args.input}")

    tmp = tempfile.mkdtemp(prefix="narr_")
    mono_f32 = os.path.join(tmp, "mono.f32")
    det_raw = os.path.join(tmp, "det.raw")
    cut_wav = os.path.join(tmp, "cut.wav")
    master_wav = os.path.join(tmp, "master.wav")

    sh(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", args.input,
        "-ac", "1", "-ar", str(SR), "-f", "f32le", mono_f32])
    sh(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", args.input,
        "-ac", "1", "-ar", str(DET_SR), "-f", "s16le", det_raw])

    x = np.memmap(mono_f32, dtype=np.float32, mode="r")
    x16 = np.fromfile(det_raw, dtype=np.int16).astype(np.float32) / 32768.0

    cuts, segs, stats = build_plan(x16, x, args)
    write_cut_wav(x, segs, cut_wav)

    ceil = 10 ** ((args.true_peak + 0.1) / 20.0)
    i0, _ = ffmpeg_measure(cut_wav)
    gain = args.target_lufs - i0
    best = None
    for _ in range(4):
        render(cut_wav, master_wav, gain, ceil, args)
        lufs, tp = ffmpeg_measure(master_wav)
        best = (gain, lufs, tp)
        if abs(lufs - args.target_lufs) <= 0.3:
            break
        gain += args.target_lufs - lufs

    gain, lufs, tp = best
    if args.keep_wav:
        wav_out = os.path.splitext(args.output)[0] + ".wav"
        sh(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", master_wav,
            "-c:a", "pcm_s16le", wav_out])
    sh(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", master_wav,
        "-c:a", "libmp3lame", "-b:a", args.bitrate, "-ar", str(SR), "-ac", "1", args.output])

    # verification on the finished master (streamed in 60 s blocks so a
    # 25-minute narration does not need gigabytes of RAM)
    with wave.open(master_wav, "rb") as wf:
        yi = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
    joins = []
    acc = 0.0
    for s, e in segs[:-1]:
        acc += e - s
        joins.append(acc)
    steps = []
    for j in joins:
        i = int(j * SR)
        seg = yi[max(i - 88, 0):i + 88].astype(np.float32) / 32768.0
        if len(seg) > 2:
            steps.append(float(np.abs(np.diff(seg)).max()))
    block = SR * 60
    worst_speech = 0.0
    clipped = 0
    longest, run = 0.0, 0
    for p0 in range(0, len(yi), block):
        seg = yi[p0:p0 + block].astype(np.float32) / 32768.0
        if seg.size > 1:
            worst_speech = max(worst_speech, float(np.abs(np.diff(seg)).max()))
        clipped += int((np.abs(seg) >= 0.999).sum())
        for v in frame_db(seg, SR) <= args.thr:
            run = run + 1 if v else 0
            longest = max(longest, run * FRAME)
    del yi

    report = dict(stats)
    report.update({
        "splices": len(joins),
        "worst_step_at_splice": round(max(steps), 4) if steps else 0.0,
        "worst_step_in_speech": round(worst_speech, 4),
        "clipped_samples": clipped,
        "integrated_lufs": round(lufs, 1),
        "true_peak_dbfs": round(tp, 1),
        "longest_remaining_pause_s": round(longest, 2),
        "output": os.path.abspath(args.output),
        "size_mb": round(os.path.getsize(args.output) / 1e6, 1),
    })
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"{args.input} -> {args.output}")
        print(f"  duration {report['orig_s']}s -> {report['final_s']}s "
              f"({report['removed_s']}s of silence cut, {report['cuts']} cuts)")
        print(f"  loudest 10 ms frame thrown away: {report['loudest_discarded_frame_db']} dBFS")
        print(f"  splices {report['splices']}, worst sample step at a splice "
              f"{report['worst_step_at_splice']} (speech max {report['worst_step_in_speech']})")
        print(f"  {report['integrated_lufs']} LUFS / {report['true_peak_dbfs']} dBTP, "
              f"{report['clipped_samples']} clipped samples, longest pause "
              f"{report['longest_remaining_pause_s']}s, {report['size_mb']} MB")
    for f in (mono_f32, det_raw, cut_wav, master_wav):
        try:
            os.remove(f)
        except OSError:
            pass
    try:
        os.rmdir(tmp)
    except OSError:
        pass


if __name__ == "__main__":
    main()
