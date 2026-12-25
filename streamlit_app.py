"""استوديو التعليق الصوتي - Streamlit edition.

Upload a voiceover, get a cleaned, levelled, edited-back version:
silence trimmed naturally, breaths reduced, noise/hum removed,
loudness normalised and peak limited. Exports WAV 24-bit + MP3 320.
"""
import os
import tempfile
import time
import uuid

import streamlit as st

import audio_clean as ac

st.set_page_config(page_title="استوديو التعليق الصوتي", page_icon="🎙️", layout="centered")

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Tajawal:wght@400;500;700;800&display=swap');
html, body, [class*="css"], .stApp { font-family:'Tajawal',-apple-system,'Segoe UI',Tahoma,sans-serif; }
.stApp { background: radial-gradient(900px 500px at 85% -10%, rgba(99,102,241,.18), transparent 60%),
  radial-gradient(800px 500px at 10% 0%, rgba(34,211,238,.10), transparent 55%), #080b12; }
h1, h2, h3 { letter-spacing:-.2px; }
.block-container { max-width: 880px; padding-top: 2.2rem; }
.hero { background:linear-gradient(180deg,#0f1520,#131b28); border:1px solid #1e2836; border-radius:18px;
  padding:20px 22px; margin-bottom:18px; }
.hero h1 { font-size:26px; margin:0 0 6px; font-weight:800; }
.hero p { color:#8b97a8; margin:0; font-size:14.5px; line-height:1.8; }
div[data-testid="stMetric"] { background:#0b111a; border:1px solid #1e2836; border-radius:12px; padding:10px 14px; }
div[data-testid="stMetricValue"] { font-size:20px; }
div[data-testid="stMetricLabel"] { color:#8b97a8; }
.stDownloadButton button, .stButton button { border-radius:12px; font-weight:800; }
.stDownloadButton button { background:linear-gradient(120deg,#818cf8,#22d3ee); color:#06121c; border:0; }
code { color:#a5b4fc !important; }
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)

st.markdown(
    """
<div class="hero">
  <h1>🎙️ استوديو التعليق الصوتي</h1>
  <p>ارفع التعليق الصوتي وارجع نزّل نسخة احترافية: الصمت بيتقص بشكل طبيعي من غير ما يقطع أواخر الكلمات،
  أنفاس النفس بتتخفف، الضوضاء والهمهمة بتتشال، والمستوى بيتوحد ويطلع WAV و MP3 جاهزين للمونتاج.</p>
</div>
""",
    unsafe_allow_html=True,
)

MAX_MB = 300
up = st.file_uploader(
    "ارفع ملف التعليق الصوتي (WAV / MP3 / M4A / AAC / OGG / FLAC)",
    type=["wav", "mp3", "m4a", "aac", "ogg", "flac", "wma", "opus"],
    accept_multiple_files=False,
)

c1, c2 = st.columns(2)
with c1:
    silence = st.selectbox("إزالة الصمت", ["natural", "tight", "verytight"],
                           format_func=lambda v: {"natural": "طبيعي (أنصح بيه)",
                                                  "tight": "مركّز", "verytight": "حاد"}[v])
    denoise = st.selectbox("تنظيف الضوضاء والهمهمة", ["on", "off"],
                           format_func=lambda v: {"on": "مفتوح", "off": "مغلق"}[v])
with c2:
    breaths = st.selectbox("أنفاس النفس", ["strong", "soft", "mute", "off"],
                           format_func=lambda v: {"strong": "قوي (أنصح بيه)", "soft": "خفيف",
                                                  "mute": "حذف تام", "off": "بدون"}[v])
    loudness = st.selectbox("مستوى الصوت النهائي", ["-16", "-14", "-18"],
                            format_func=lambda v: f"{v} LUFS")

go = st.button("نظّف التسجيل", type="primary", use_container_width=True, disabled=up is None)

if "res" not in st.session_state:
    st.session_state.res = None


def human(n):
    for u in ("بايت", "كيلو", "ميجا", "جيجا"):
        if n < 1024:
            return f"{n:.0f} {u}" if u == "بايت" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} تيرا"


def mmss(s):
    s = int(round(s or 0))
    return f"{s // 60}:{s % 60:02d}"


if go and up is not None:
    job = uuid.uuid4().hex[:12]
    work = tempfile.mkdtemp(prefix="ac_")
    ext = os.path.splitext(up.name)[1].lower() or ".audio"
    src = os.path.join(work, "source" + ext)
    with open(src, "wb") as f:
        while True:
            chunk = up.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    size = os.path.getsize(src)
    if size > MAX_MB * 1024 * 1024:
        st.error(f"الملف أكبر من {MAX_MB} ميجا")
        st.stop()

    bar = st.progress(0, text="بجهّز الملف")
    t0 = time.time()
    try:
        metrics = ac.process(src, work,
                             {"silence": silence, "breaths": breaths, "denoise": denoise,
                              "loudness": float(loudness), "compress": "on"},
                             progress=lambda p, m: bar.progress(min(99, int(p)), text=m))
        bar.progress(100, text="تم")
    except Exception as exc:  # noqa: BLE001
        st.error("حصل خطأ: " + str(exc)[:300])
        st.stop()
    took = time.time() - t0

    st.session_state.res = {"job": job, "work": work, "metrics": metrics,
                            "took": took, "name": up.name, "size": size,
                            "before_src": src}

res = st.session_state.res
if res:
    m = res["metrics"]
    st.success(f"خلصت في {res['took']:.0f} ثانية — {human(res['size'])} دخلت، "
               f"{human(m['wav_bytes'])} WAV + {human(m['mp3_bytes'])} MP3 طلعوا.")

    a1, a2, a3 = st.columns(3)
    a1.metric("المدة قبل", mmss(m["duration_in"]))
    a2.metric("المدة بعد", mmss(m["duration_out"]))
    a3.metric("صمت اتشال", f"{m['silence_pct']}%")
    b1, b2, b3 = st.columns(3)
    b1.metric("أنفاس معالَجة", m["breaths"])
    b2.metric("تقليل الضوضاء", f"{max(0, round(m['noise_gain_db']))} dB")
    b3.metric("المستوى", f"{m['lufs_after']} LUFS")

    chips = [f"الصمت: {m['silence_mode']}", f"النفس: {m['breath_mode']}",
             f"أعلى قمة {m['peak_after']} dB"]
    if m.get("hum"):
        chips.append(f"همهمة {m['hum']:.0f} هرتز اتشالت")
    st.caption(" · ".join(chips))

    st.markdown("**قبل / بعد**")
    st.area_chart({"قبل": m["wave_before"], "بعد": m["wave_after"]}, height=150)

    cc1, cc2 = st.columns(2)
    with cc1:
        st.caption("الأصلي")
        st.audio(res["before_src"])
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

