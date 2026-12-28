"""استوديو التعليق الصوتي — Streamlit edition.

ارفع التعليق الصوتي، جرّب الإعدادات على أول ٢٠ ثانية في ثواني، وبعد ما تعتمدها
طبّقها على الملف كله ونزّل WAV + MP3.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

import streamlit as st

import audio_clean as ac

st.set_page_config(page_title="استوديو التعليق الصوتي", page_icon="🎙️", layout="centered")
RTL_CSS = """
<style>
html, body, .stApp { direction: rtl; }
:root, .stApp {
  --primary-color: #6366f1;
  --background-color: #080b12;
  --secondary-background-color: #0f1520;
  --text-color: #e8edf5;
}
[data-testid="stAppViewContainer"], [data-testid="stHeader"], section.main { background-color: #080b12 !important; }
[data-testid="stSlider"] div[class*="efbyxod5"] { background-image: none !important; background-color: #2b3648 !important; }
[data-testid="stSlider"] div[class*="efbyxod3"] { background-color: #22d3ee !important; }
[data-testid="stSlider"] [data-testid="stSliderThumbValue"] { color: #e8edf5 !important; }
[data-testid="stSelectbox"] .react-aria-ComboBox > div[role="group"] { background-color: #0b111a !important; border-color: #1e2836 !important; }
[data-testid="stSelectbox"] input { color: #e8edf5 !important; }
[data-testid="stSelectbox"] svg { color: #9aa7b8 !important; fill: #9aa7b8 !important; }
.react-aria-Popover, [role="listbox"] { background-color: #0f1520 !important; }
[role="option"] { color: #e8edf5 !important; }
[role="option"][data-focused="true"], [role="option"][data-hovered="true"] { background-color: #1b2432 !important; }
[data-baseweb="select"] > div { background-color: #0b111a !important; border-color: #1e2836 !important; }
[data-baseweb="select"] div, [data-baseweb="select"] span, [data-baseweb="select"] input { color: #e8edf5 !important; }
[data-baseweb="popover"], [data-baseweb="popover"] ul, [data-baseweb="menu"] { background-color: #0f1520 !important; }
[role="option"] { color: #e8edf5 !important; }
[data-testid="stWidgetLabel"], [data-testid="stWidgetLabel"] p { color: #9aa7b8 !important; }
[data-testid="stFileUploaderDropzone"] { background-color: #0b111a !important; border-color: #2b3648 !important; }
[data-testid="stFileUploaderDropzone"] button { background-color: #1b2432 !important; border-color: #2b3648 !important; }
[data-testid="stFileUploaderDropzone"] button, [data-testid="stFileUploaderDropzone"] span { color: #e8edf5 !important; }
button[kind="primary"] { background: linear-gradient(120deg, #818cf8, #22d3ee) !important; border: 0 !important; }
button[kind="primary"], button[kind="primary"] * { color: #06121c !important; }
[data-testid="stSlider"] [role="slider"] { background-color: #22d3ee !important; }
[data-testid="stSlider"] div[data-baseweb="slider"] div { background-color: #22d3ee !important; }
[data-testid="stAppViewContainer"], [data-testid="stMain"], section.main, .main, .block-container,
[data-testid="stVerticalBlock"], [data-testid="stHorizontalBlock"], [data-testid="stTabs"] { direction: rtl; }
.stMarkdown, .stMarkdown p, .stMarkdown li, .stMarkdown h1, .stMarkdown h2, .stMarkdown h3,
[data-testid="stWidgetLabel"], label, [data-testid="stCaptionContainer"], [data-testid="stMetricLabel"],
[data-testid="stMetricValue"], [data-testid="stAlert"], .stAlert { direction: rtl; text-align: right; }
input, textarea, [data-baseweb="select"] { direction: rtl; text-align: right; }
[data-testid="stSliderTickBar"] { direction: rtl; }
[data-testid="stFileUploaderDropzoneInstructions"] small { display: none !important; }
.stButton button, .stDownloadButton button { direction: rtl; }
</style>
"""
st.markdown(RTL_CSS, unsafe_allow_html=True)


CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Tajawal:wght@400;500;700;800&display=swap');
html, body, [class*="css"], .stApp { font-family:'Tajawal',-apple-system,'Segoe UI',Tahoma,sans-serif; }
.stApp { background: radial-gradient(900px 500px at 85% -10%, rgba(99,102,241,.18), transparent 60%),
  radial-gradient(800px 500px at 10% 0%, rgba(34,211,238,.10), transparent 55%), #080b12; }
.block-container { max-width: 900px; padding-top: 2rem; }
.hero { background:linear-gradient(180deg,#0f1520,#131b28); border:1px solid #1e2836; border-radius:18px;
  padding:20px 22px; margin-bottom:18px; }
.hero h1 { font-size:26px; margin:0 0 6px; font-weight:800; }
.hero p { color:#8b97a8; margin:0; font-size:14.5px; line-height:1.8; }
div[data-testid="stMetric"] { background:#0b111a; border:1px solid #1e2836; border-radius:12px; padding:10px 14px; }
div[data-testid="stMetricValue"] { font-size:20px; }
div[data-testid="stMetricLabel"] { color:#8b97a8; }
.stDownloadButton button { background:linear-gradient(120deg,#818cf8,#22d3ee) !important; border:0 !important;
  border-radius:12px !important; font-weight:800 !important; }
.stDownloadButton button, .stDownloadButton button * { color:#06121c !important; }
.stButton button { border-radius:12px; font-weight:800; }
code { color:#a5b4fc !important; }
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)

st.markdown(
    """
<div class="hero">
  <h1>🎙️ استوديو التعليق الصوتي</h1>
  <p>ارفع التعليق الصوتي، وجرّب الإعدادات على أول عشرين ثانية قبل ما تعالج الملف كله.<br>
  الصمت بيتقص بشكل طبيعي، والأنفاس بتتخفف، والضوضاء والهمهمة بتتشال، والمستوى بيتوحد.</p>
</div>
""",
    unsafe_allow_html=True,
)

MAX_MB = 300

if "src" not in st.session_state:
    st.session_state.src = None
if "res" not in st.session_state:
    st.session_state.res = None
if "preview" not in st.session_state:
    st.session_state.preview = None
if "cine_prev" not in st.session_state:
    st.session_state.cine_prev = None
if "cine_res" not in st.session_state:
    st.session_state.cine_res = None



def wave_svg(vals, color="#22d3ee", h=72, w=800):
    vals = list(vals or [])
    if not vals:
        return ""
    n = len(vals)
    mid = h / 2.0
    top, bot = [], []
    for i, v in enumerate(vals):
        x = i * w / max(1, n - 1)
        amp = max(0.5, float(v) * (mid - 4))
        top.append(f"{x:.1f},{mid - amp:.1f}")
        bot.append(f"{x:.1f},{mid + amp:.1f}")
    pts = " ".join(top + bot[::-1])
    return (f'<svg viewBox="0 0 {w} {h}" preserveAspectRatio="none" '
            f'style="width:100%;height:{h}px;display:block">'
            f'<polygon points="{pts}" fill="{color}" fill-opacity="0.85"/></svg>')


def iso(txt):
    """Isolate a Latin/numeric token inside Arabic text (U+2066 … U+2069)."""
    return "\u2066" + str(txt) + "\u2069"


def human(n):
    n = float(n)
    for u in ("بايت", "كيلو", "ميجا", "جيجا"):
        if n < 1024:
            return f"{n:.0f} {u}" if u == "بايت" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} تيرا"


def mmss(s):
    s = int(round(s or 0))
    return f"{s // 60}:{s % 60:02d}"


up = st.file_uploader(
    "ارفع ملف التعليق الصوتي",
    type=["wav", "mp3", "m4a", "aac", "ogg", "flac", "wma", "opus"],
    accept_multiple_files=False,
)

st.markdown(
    '<div style="direction:rtl;text-align:right;color:#8b97a8;font-size:12.5px;margin:-4px 0 12px">'
    'لحد ٣٠٠ ميجا للملف · <span dir="ltr" style="unicode-bidi:isolate">'
    'WAV / MP3 / M4A / AAC / OGG / FLAC</span></div>',
    unsafe_allow_html=True,
)

if up is not None:
    key = f"{up.name}:{up.size}"
    if st.session_state.src is None or st.session_state.src.get("key") != key:
        d = tempfile.mkdtemp(prefix="ac_")
        ext = os.path.splitext(up.name)[1].lower() or ".audio"
        path = os.path.join(d, "source" + ext)
        with open(path, "wb") as f:
            while True:
                chunk = up.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
        size = os.path.getsize(path)
        if size > MAX_MB * 1024 * 1024:
            st.error(f"الملف أكبر من {MAX_MB} ميجا")
            st.stop()
        st.session_state.src = {"key": key, "dir": d, "path": path, "size": size, "name": up.name}
        st.session_state.res = None
        st.session_state.preview = None
        st.session_state.cine_prev = None
        st.session_state.cine_res = None
    src = st.session_state.src
    st.caption(f"📁 {iso(src['name'])} · {human(src['size'])}")


SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "narration_master.py")
CINEMA_NOTE = ("قص الصمت بيبدأ بس بعد ما الصوت يهدى خالص ويثبت، وفيه حارس مايسمحش "
               "بحذف أي جزء فيه كلام أعلى من المستوى المسموح، فالوقفة اللي بتفضل حوالي ٦٠ مللي ثانية.")


def ffmpeg_exe():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return "ffmpeg"


def ffmpeg_env():
    """Put an `ffmpeg` on PATH so narration_master.py can call it by name."""
    exe = ffmpeg_exe()
    env = dict(os.environ)
    if os.path.sep in exe:
        d = os.path.join(tempfile.gettempdir(), "ffbin")
        os.makedirs(d, exist_ok=True)
        link = os.path.join(d, "ffmpeg")
        if not os.path.exists(link):
            try:
                os.symlink(exe, link)
            except OSError:
                shutil.copy2(exe, link)
                os.chmod(link, 0o755)
        env["PATH"] = d + os.pathsep + env.get("PATH", "")
    return env


def run_narration(inp, work, max_seconds=None, on_tick=None):
    """Run narration_master.py (the movies-new recipe) and return its report."""
    os.makedirs(work, exist_ok=True)
    src = inp
    if max_seconds:
        clip = os.path.join(work, "clip.wav")
        subprocess.run([ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y",
                        "-i", inp, "-t", str(max_seconds), "-c:a", "pcm_s16le", clip],
                       check=True)
        src = clip
    out = os.path.join(work, "clean.mp3")
    cmd = [sys.executable, SCRIPT, src, out, "--json", "--keep-wav"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, env=ffmpeg_env())
    t0 = time.time()
    while p.poll() is None:
        if on_tick:
            on_tick(time.time() - t0)
        time.sleep(0.4)
    out_txt, err_txt = p.communicate()
    if p.returncode != 0:
        raise RuntimeError(((err_txt or "") + " " + (out_txt or "")).strip()[-400:] or "failed")
    rep = json.loads(out_txt.strip())
    rep["took"] = time.time() - t0
    return rep


def show_cinema(rep, work, title, key):
    st.markdown("**" + title + "**")
    st.audio(os.path.join(work, "clean.mp3"))
    a1, a2, a3, a4 = st.columns(4)
    a1.metric("المدة قبل", iso(mmss(rep["orig_s"])))
    a2.metric("المدة بعد", iso(mmss(rep["final_s"])))
    a3.metric("صمت اتشال", iso(mmss(rep["removed_s"])))
    a4.metric("أطول وقفة باقية", iso(format(rep["longest_remaining_pause_s"], ".2f")) + " ثانية")
    chips = [
        "المستوى " + iso(format(rep["integrated_lufs"], ".1f").replace("-", "\u2212") + " LUFS"),
        "أعلى قمة " + iso(format(rep["true_peak_dbfs"], ".1f").replace("-", "\u2212") + " dBTP"),
        "أعلى إطار اتشال " + iso(format(rep["loudest_discarded_frame_db"], ".1f").replace("-", "\u2212") + " dBFS"),
        "وصلات " + iso(rep["splices"]),
        "أسوأ خطوة عند الوصلة " + iso(format(rep["worst_step_at_splice"], ".2f")),
        "عيّنات مقصوصة " + iso(rep["clipped_samples"]),
        "اتعملت في " + iso(format(rep["took"], ".0f")) + " ثانية",
    ]
    st.caption(" · ".join(chips))
    d1, d2 = st.columns(2)
    with d1:
        with open(os.path.join(work, "clean.wav"), "rb") as f:
            st.download_button("⬇️ تنزيل WAV (جودة كاملة)", f.read(),
                               file_name="narration-master.wav", mime="audio/wav",
                               use_container_width=True, key=key + "_wav")
    with d2:
        with open(os.path.join(work, "clean.mp3"), "rb") as f:
            st.download_button("⬇️ تنزيل MP3 (أحادي)", f.read(),
                               file_name="narration-master.mp3", mime="audio/mpeg",
                               use_container_width=True, key=key + "_mp3")


mode = st.selectbox(
    "طريقة المعالجة",
    ["cinema", "custom"],
    format_func=lambda v: {"cinema": "🎬 تعليق ملخصات الأفلام — زي آخر مرة",
                           "custom": "⚙️ إعداد مخصص"}[v],
)

if mode == "custom":
    c1, c2 = st.columns(2)
    with c1:
        silence = st.selectbox("إزالة الصمت", ["natural", "tight", "verytight"],
                               format_func=lambda v: {"natural": "طبيعي",
                                                      "tight": "مركّز", "verytight": "حاد"}[v])
        denoise = st.selectbox("تنظيف الضوضاء والهمهمة", ["on", "off"],
                               format_func=lambda v: {"on": "مفتوح", "off": "مغلق"}[v])
    with c2:
        breaths = st.selectbox("أنفاس النفس", ["strong", "soft", "mute", "off"],
                               format_func=lambda v: {"strong": "قوي", "soft": "خفيف",
                                                      "mute": "حذف تام", "off": "بدون"}[v])
        loudness = st.selectbox("مستوى الصوت النهائي", ["-16", "-14", "-18"],
                                format_func=lambda v: iso("\u2212" + v[1:] + " LUFS"))

    gap = st.slider("مدة الفاصل بين الجمل (ثانية)", 0.0, 0.5, 0.05, 0.01,
                    help="صفر يعني جملة ورا جملة على طول. القيمة الافتراضية صغيرة. كبّرها لو عايز نفس أطول بين الجمل.")

    params = {"silence": silence, "breaths": breaths, "denoise": denoise,
              "loudness": float(loudness), "compress": "on", "gap": float(gap)}

    b1, b2 = st.columns(2)
    preview_clicked = b1.button("👂 معاينة أول ٢٠ ثانية", use_container_width=True,
                                disabled=up is None)
    full_clicked = b2.button("⚡ طبّق على الملف كله", type="primary", use_container_width=True,
                             disabled=up is None)

    if preview_clicked and up is not None:
        src = st.session_state.src
        work = os.path.join(src["dir"], "preview")
        os.makedirs(work, exist_ok=True)
        ph = st.empty()
        bar = ph.progress(0, text="بجهّز المعاينة")
        t0 = time.time()
        try:
            m = ac.process(src["path"], work, dict(params, max_seconds=20),
                           progress=lambda p, msg: bar.progress(min(99, int(p)), text=msg))
            ph.empty()
            st.session_state.preview = {"metrics": m, "work": work, "params": dict(params),
                                        "took": time.time() - t0}
        except Exception as exc:  # noqa: BLE001
            ph.empty()
            st.error("حصل خطأ في المعاينة: " + str(exc)[:300])

    pv = st.session_state.preview
    if pv:
        m = pv["metrics"]
        st.markdown("**المعاينة (أول ٢٠ ثانية بالإعدادات الحالية)**")
        st.audio(os.path.join(pv["work"], "clean.mp3"))
        x1, x2, x3, x4 = st.columns(4)
        x1.metric("المدة", iso(mmss(m['duration_out']) + " / " + mmss(m['duration_in'])))
        x2.metric("صمت اتشال", iso(str(m['silence_pct']) + "%"))
        x3.metric("أنفاس", iso(m["breaths"]))
        x4.metric("المستوى", iso(str(m['lufs_after']) + " LUFS"))
        st.caption("اتعملت في " + iso(format(pv['took'], '.1f')) + " ثانية. غيّر الإعدادات ثم اضغط «معاينة»، ولما تعجبك اضغط «طبّق على الملف كله».")

    if full_clicked and up is not None:
        src = st.session_state.src
        work = os.path.join(src["dir"], "full")
        os.makedirs(work, exist_ok=True)
        ph = st.empty()
        bar = ph.progress(0, text="بجهّز الملف كله")
        t0 = time.time()
        try:
            m = ac.process(src["path"], work, dict(params),
                           progress=lambda p, msg: bar.progress(min(99, int(p)), text=msg))
            ph.empty()
            st.session_state.res = {"metrics": m, "work": work, "took": time.time() - t0,
                                    "src": src["path"], "size": src["size"]}
        except Exception as exc:  # noqa: BLE001
            ph.empty()
            st.error("حصل خطأ: " + str(exc)[:300])

    res = st.session_state.res
    if res:
        m = res["metrics"]
        st.success("خلصت في " + iso(format(res['took'], '.0f')) + " ثانية — "
                   + iso(mmss(m['duration_in'])) + " بقت " + iso(mmss(m['duration_out'])) + ".")
        a1, a2, a3 = st.columns(3)
        a1.metric("المدة قبل", iso(mmss(m["duration_in"])))
        a2.metric("المدة بعد", iso(mmss(m["duration_out"])))
        a3.metric("صمت اتشال", iso(str(m['silence_pct']) + "%"))
        b3, b4, b5 = st.columns(3)
        b3.metric("أنفاس معالَجة", iso(m["breaths"]))
        b4.metric("تقليل الضوضاء", iso(str(max(0, round(m['noise_gain_db']))) + " dB"))
        b5.metric("المستوى", iso(str(m['lufs_after']) + " LUFS"))

        chips = [f"الفاصل {iso(m['gap'])} ثانية",
                 "النفس: " + {"strong": "قوي", "soft": "خفيف", "mute": "حذف تام", "off": "بدون"}.get(m["breath_mode"], m["breath_mode"]),
                 "أعلى قمة " + iso(str(m['peak_after']) + ' dB')]
        if m.get("hum"):
            chips.append(f"همهمة {iso(format(m['hum'], '.0f'))} هرتز اتشالت")
        st.caption(" · ".join(chips))

        st.markdown("**قبل / بعد**")
        st.markdown(
            '<div style="background:#0b111a;border:1px solid #1e2836;border-radius:12px;padding:10px 12px;margin-bottom:10px">'
            '<div style="color:#8b97a8;font-size:12px;margin-bottom:4px">قبل</div>'
            + wave_svg(m.get("wave_before"), "#64748b")
            + '</div><div style="background:#0b111a;border:1px solid #1e2836;border-radius:12px;padding:10px 12px">'
            '<div style="color:#8b97a8;font-size:12px;margin-bottom:4px">بعد</div>'
            + wave_svg(m.get("wave_after"), "#22d3ee")
            + "</div>",
            unsafe_allow_html=True,
        )
        cc1, cc2 = st.columns(2)
        with cc1:
            st.caption("الأصلي")
            st.audio(res["src"])
        with cc2:
            st.caption("النظيف")
            st.audio(os.path.join(res["work"], "clean.mp3"))

        d1, d2 = st.columns(2)
        with d1:
            with open(os.path.join(res["work"], "clean.wav"), "rb") as f:
                st.download_button("⬇️ تنزيل WAV (جودة كاملة)", f.read(),
                                   file_name="voiceover-clean.wav", mime="audio/wav",
                                   use_container_width=True)
        with d2:
            with open(os.path.join(res["work"], "clean.mp3"), "rb") as f:
                st.download_button("⬇️ تنزيل MP3 320", f.read(),
                                   file_name="voiceover-clean.mp3", mime="audio/mpeg",
                                   use_container_width=True)


else:
    st.markdown(
        '<div style="background:#0b111a;border:1px solid #1e2836;border-radius:12px;padding:12px 14px;'
        'margin-bottom:12px;direction:rtl;text-align:right">'
        '<div style="color:#e8edf5;font-weight:700;margin-bottom:6px">🎬 إعداد تعليق ملخصات الأفلام</div>'
        '<div style="color:#8b97a8;font-size:13px;line-height:1.9">'
        'نفس الإعداد اللي اتعمل بيه التعليق اللي بعتّه آخر مرة: معادل خفيف من غير ضغط، '
        'ومستوى نهائي ' + iso("\u221214.5 LUFS") + ' وأعلى قمة ' + iso("\u22121.5 dBTP") + '، ومخرج أحادي. '
        + CINEMA_NOTE + '</div></div>',
        unsafe_allow_html=True,
    )

    c1, c2 = st.columns(2)
    cine_prev = c1.button("👂 معاينة أول ٢٠ ثانية", use_container_width=True,
                          disabled=up is None, key="cine_prev_btn")
    cine_full = c2.button("⚡ نظّف الملف كله", type="primary", use_container_width=True,
                          disabled=up is None, key="cine_full_btn")

    ph = st.empty()

    def _tick(t):
        ph.info("بشتغل… " + iso(format(t, ".0f")) + " ثانية")

    if cine_prev and up is not None:
        src = st.session_state.src
        work = os.path.join(src["dir"], "cine_prev")
        try:
            rep = run_narration(src["path"], work, max_seconds=20, on_tick=_tick)
            ph.empty()
            st.session_state.cine_prev = {"rep": rep, "work": work}
        except Exception as exc:  # noqa: BLE001
            ph.empty()
            st.error("حصل خطأ في المعاينة: " + str(exc)[:300])

    if cine_full and up is not None:
        src = st.session_state.src
        work = os.path.join(src["dir"], "cine_full")
        try:
            rep = run_narration(src["path"], work, on_tick=_tick)
            ph.empty()
            st.session_state.cine_res = {"rep": rep, "work": work, "src": src["path"]}
        except Exception as exc:  # noqa: BLE001
            ph.empty()
            st.error("حصل خطأ: " + str(exc)[:300])

    cp = st.session_state.cine_prev
    if cp:
        show_cinema(cp["rep"], cp["work"], "المعاينة (أول ٢٠ ثانية بالإعداد ده)", "cinepv")

    cr = st.session_state.cine_res
    if cr:
        rep = cr["rep"]
        st.success("خلصت — " + iso(mmss(rep["orig_s"])) + " بقت " + iso(mmss(rep["final_s"]))
                   + "، واتشال " + iso(mmss(rep["removed_s"])) + " صمت.")
        cc1, cc2 = st.columns(2)
        with cc1:
            st.caption("الأصلي")
            st.audio(cr["src"])
        with cc2:
            st.caption("النظيف")
            st.audio(os.path.join(cr["work"], "clean.mp3"))
        show_cinema(rep, cr["work"], "النتيجة النهائية", "cinefull")
