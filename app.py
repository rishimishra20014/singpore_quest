import base64
import html
import io
import json
import os
import random
import textwrap
import time
import streamlit as st
import streamlit.components.v1 as components
from PIL import Image, ImageDraw, ImageFont
from questions import QUESTION_BANK, STAGE_TITLES, get_replacement_question

st.set_page_config(page_title="Singapore Quest", page_icon="🍜", layout="wide")

BASE_TIME_LIMIT = 15
TOTAL_QUESTIONS = 8
MAX_STAGE = 8
BELLS_URL = "https://bells.sg/"
BELLS_ABOUT = (
    "BELLS Institute of Higher Learning is one of Singapore's trusted names in adult learning, "
    "empowering learners with practical, future-ready skills across BELLS Tech (AI, data, software "
    "& digital marketing), BELLS Baking Studio, and corporate training across Singapore."
)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ASSETS_DIR = os.path.join(BASE_DIR, "assets")


def resolve_asset_path(filename: str) -> str | None:
    direct_path = os.path.join(ASSETS_DIR, filename)
    if os.path.exists(direct_path):
        return direct_path
    stem = os.path.splitext(filename)[0]
    for ext in (".png", ".PNG", ".jpg", ".JPG", ".jpeg", ".JPEG", ".webp"):
        candidate = os.path.join(ASSETS_DIR, stem + ext)
        if os.path.exists(candidate):
            return candidate
    return None


def resolve_audio_path() -> str | None:
    """Finds assets/bgm.mp3, assets/bgm.ogg, or assets/bgm.wav automatically."""
    for ext in (".mp3", ".MP3", ".ogg", ".OGG", ".wav", ".WAV"):
        candidate = os.path.join(ASSETS_DIR, "bgm" + ext)
        if os.path.exists(candidate):
            return candidate
    return None


@st.cache_data(show_spinner=False)
def _encode_audio_uri(path: str, mtime: float) -> str:
    with open(path, "rb") as f:
        data = base64.b64encode(f.read()).decode("ascii")
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    mime_map = {"mp3": "audio/mpeg", "ogg": "audio/ogg", "wav": "audio/wav"}
    mime = mime_map.get(ext, "audio/mpeg")
    return f"data:{mime};base64,{data}"


def get_bgm_uri() -> str:
    path = resolve_audio_path()
    if not path:
        return ""
    return _encode_audio_uri(path, os.path.getmtime(path))


@st.cache_data(show_spinner=False)
def _encode_display_image(path: str, mtime: float, max_w: int, keep_png: bool) -> str:
    """
    Compresses high-res assets in memory once into lightweight JPEG display copies (~80-120 KB)
    so images ALWAYS render reliably (zero 404s) and transfer over localhost in milliseconds,
    while keeping your original high-res PNGs in assets/ untouched for the Souvenir download.
    """
    try:
        with Image.open(path) as im:
            buf = io.BytesIO()
            if keep_png:
                if im.width > max_w:
                    new_h = int(im.height * (max_w / im.width))
                    im = im.resize((max_w, new_h), Image.Resampling.NEAREST)
                im.save(buf, format="PNG", optimize=True)
                mime = "png"
            else:
                if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                    bg = Image.new("RGB", im.size, (7, 25, 30))  # #07191E stage background
                    rgba = im.convert("RGBA")
                    bg.paste(rgba, mask=rgba.split()[3])
                    im = bg
                elif im.mode != "RGB":
                    im = im.convert("RGB")
                if im.width > max_w:
                    new_h = int(im.height * (max_w / im.width))
                    im = im.resize((max_w, new_h), Image.Resampling.LANCZOS)
                im.save(buf, format="JPEG", quality=82, optimize=True)
                mime = "jpeg"
            data = base64.b64encode(buf.getvalue()).decode("ascii")
            return f"data:image/{mime};base64,{data}"
    except Exception:
        with open(path, "rb") as f:
            data = base64.b64encode(f.read()).decode("ascii")
        ext = os.path.splitext(path)[1].lower().lstrip(".")
        mime = "jpeg" if ext in ("jpg", "jpeg") else (ext or "png")
        return f"data:image/{mime};base64,{data}"


def get_image_src(filename: str) -> str:
    """Returns a lightweight, cached data URI that never fails with 404s."""
    path = resolve_asset_path(filename)
    if not path:
        return ""
    stem = os.path.splitext(filename)[0]
    if stem == "bells_qr":
        return _encode_display_image(path, os.path.getmtime(path), max_w=360, keep_png=True)
    if stem == "agent_bells":
        return _encode_display_image(path, os.path.getmtime(path), max_w=280, keep_png=False)
    return _encode_display_image(path, os.path.getmtime(path), max_w=1280, keep_png=False)


def warm_image_cache():
    """Pre-warms the in-memory display cache once on startup so gameplay clicks have zero image-processing delay."""
    if st.session_state.get("_img_cache_warmed"):
        return
    for i in range(MAX_STAGE + 1):
        get_image_src(f"state_{i}.png")
    for extra in ("agent_bells.png", "bells_qr.png"):
        get_image_src(extra)
    st.session_state["_img_cache_warmed"] = True


# --- Permanent Parent-Window Audio Engine (Injected into parent <head> so toggle NEVER dies) ---
def bootstrap_audio_engine_once():
    """
    Injects a permanent <script> into window.parent.document.head so the BGM player,
    3-state volume toggle (High / Low / Off), and Web Audio SFX (including a soft
    celebratory winning chime on quest completion) stay 100% responsive across all reruns.
    """
    if st.session_state.get("_audio_bootstrapped"):
        return
    bgm_uri = get_bgm_uri()
    bgm_json = json.dumps(bgm_uri)

    parent_script = r"""
    (function() {
        if (window.__sqAudioV5Ready) return;
        window.__sqAudioV5Ready = true;

        // Clean up any stale firecracker timers or old controls from earlier versions
        if (window.__sqFireworkTimer) {
            clearTimeout(window.__sqFireworkTimer);
            window.__sqFireworkTimer = null;
        }
        const oldBtn = document.getElementById("sq-mute-btn");
        if (oldBtn) oldBtn.remove();

        window.__sqVolLevel = window.__sqVolLevel || "high"; // "high" | "low" | "off"
        window.__sqMode = window.__sqMode || "welcome";
        window.__sqLastEventId = -1;
        window.__sqLastTickKey = "";

        // 1. Persistent looping BGM <audio> element (plays ONLY during active quiz)
        let bgm = document.getElementById("sq-bgm");
        if (!bgm) {
            bgm = document.createElement("audio");
            bgm.id = "sq-bgm";
            bgm.loop = true;
            bgm.preload = "auto";
            document.body.appendChild(bgm);
        }
        if (window.__sqPendingBgmSrc) {
            bgm.src = window.__sqPendingBgmSrc;
        }

        function getVolScale() {
            if (window.__sqVolLevel === "off") return 0;
            if (window.__sqVolLevel === "low") return 0.35;
            return 1.0;
        }

        // 2. Web Audio API Synthesizer (SFX + Soft Celebratory Winning Chime)
        function getCtx() {
            if (!window.__sqAudioCtx) {
                const AC = window.AudioContext || window.webkitAudioContext;
                if (AC) window.__sqAudioCtx = new AC();
            }
            if (window.__sqAudioCtx && window.__sqAudioCtx.state === "suspended") {
                window.__sqAudioCtx.resume().catch(() => {});
            }
            return window.__sqAudioCtx;
        }

        function tone(freq, startOffset, dur, type, gainVal) {
            const scale = getVolScale();
            if (scale <= 0) return;
            const ctx = getCtx();
            if (!ctx) return;
            const now = ctx.currentTime + startOffset;
            const osc = ctx.createOscillator();
            const gain = ctx.createGain();
            osc.type = type || "sine";
            osc.frequency.setValueAtTime(freq, now);
            gain.gain.setValueAtTime(0.0001, now);
            gain.gain.exponentialRampToValueAtTime(Math.max(0.0002, gainVal * scale), now + 0.02);
            gain.gain.exponentialRampToValueAtTime(0.0001, now + dur);
            osc.connect(gain);
            gain.connect(ctx.destination);
            osc.start(now);
            osc.stop(now + dur + 0.03);
        }

        window.__sqPlaySfx = function(kind) {
            if (getVolScale() <= 0 || !kind) return;
            if (kind === "correct") {
                tone(523.25, 0.00, 0.16, "triangle", 0.16);
                tone(659.25, 0.09, 0.22, "triangle", 0.18);
                tone(783.99, 0.18, 0.28, "sine", 0.16);
            } else if (kind === "wrong" || kind === "timeout") {
                tone(260.0, 0.00, 0.18, "sawtooth", 0.08);
                tone(195.0, 0.14, 0.28, "triangle", 0.12);
            } else if (kind === "lifeline") {
                tone(587.33, 0.00, 0.10, "sine", 0.12);
                tone(880.00, 0.07, 0.14, "sine", 0.14);
                tone(1174.66, 0.14, 0.20, "triangle", 0.12);
            } else if (kind === "result") {
                // Soft, warm celebratory winning fanfare (gentle ascending chime + resolving major chord)
                tone(523.25, 0.00, 0.35, "sine",     0.11); // C5
                tone(659.25, 0.12, 0.38, "sine",     0.11); // E5
                tone(783.99, 0.24, 0.42, "sine",     0.12); // G5
                tone(987.77, 0.36, 0.45, "triangle", 0.09); // B5
                tone(1046.50, 0.48, 1.35, "sine",    0.13); // C6 (warm peak)
                // Soft resolving harmonic pad chord (C4 + G4 + E5)
                tone(261.63, 0.48, 1.50, "sine",     0.07);
                tone(392.00, 0.48, 1.50, "sine",     0.06);
                tone(659.25, 0.48, 1.45, "triangle", 0.06);
            } else if (kind === "tick") {
                tone(920.0, 0.00, 0.045, "sine", 0.06);
            }
        };

        window.__sqApplyAudioState = function() {
            const el = document.getElementById("sq-bgm");
            const scale = getVolScale();

            if (el && el.src) {
                el.muted = (scale <= 0);
                // Instrumental BGM plays ONLY during active quiz; stops completely on result & welcome
                if (scale > 0 && window.__sqMode === "quiz") {
                    el.volume = 0.26 * scale;
                    if (el.paused) el.play().catch(() => {});
                } else {
                    el.pause();
                    try { el.currentTime = 0; } catch (e) {}
                }
            }
        };

        window.__sqSyncAudio = function(mode, sfx, eventId) {
            window.__sqMode = mode;
            window.__sqApplyAudioState();
            if (sfx && eventId !== window.__sqLastEventId) {
                window.__sqLastEventId = eventId;
                window.__sqPlaySfx(sfx);
            }
        };

        window.__sqPlayTick = function(tickKey) {
            if (tickKey && tickKey !== window.__sqLastTickKey) {
                window.__sqLastTickKey = tickKey;
                window.__sqPlaySfx("tick");
            }
        };

        document.addEventListener("pointerdown", function() {
            if (getVolScale() > 0 && window.__sqMode === "quiz") {
                window.__sqApplyAudioState();
            }
        }, { passive: true });

        // 3. Permanent 3-State Volume Control Pill (High / Low / Off) in Top-Right
        let bar = document.getElementById("sq-audio-bar");
        if (!bar) {
            bar = document.createElement("div");
            bar.id = "sq-audio-bar";
            Object.assign(bar.style, {
                position: "fixed",
                top: "10px",
                right: "14px",
                zIndex: "999999",
                display: "flex",
                gap: "4px",
                padding: "4px",
                background: "rgba(7, 25, 30, 0.92)",
                border: "1.5px solid #D4A446",
                borderRadius: "999px",
                boxShadow: "0 4px 14px rgba(0,0,0,0.5)",
                backdropFilter: "blur(6px)",
                fontFamily: "sans-serif"
            });

            const levels = [
                { id: "high", label: "🔊 High" },
                { id: "low",  label: "🔉 Low"  },
                { id: "off",  label: "🔇 Off"  }
            ];

            function refreshBarStyles() {
                bar.querySelectorAll("button").forEach(function(b) {
                    const active = b.dataset.level === window.__sqVolLevel;
                    b.style.background = active ? "linear-gradient(180deg, #F6D365 0%, #DCA02E 100%)" : "transparent";
                    b.style.color = active ? "#1A1205" : "#D6E2E6";
                    b.style.fontWeight = active ? "800" : "600";
                });
            }

            levels.forEach(function(lv) {
                const b = document.createElement("button");
                b.type = "button";
                b.dataset.level = lv.id;
                b.innerText = lv.label;
                Object.assign(b.style, {
                    border: "none",
                    borderRadius: "999px",
                    padding: "4px 10px",
                    fontSize: "12px",
                    cursor: "pointer",
                    transition: "all 0.15s ease"
                });
                b.addEventListener("click", function(ev) {
                    ev.stopPropagation();
                    window.__sqVolLevel = lv.id;
                    refreshBarStyles();
                    window.__sqApplyAudioState();
                });
                bar.appendChild(b);
            });

            refreshBarStyles();
            document.body.appendChild(bar);
        }

        // 4. Universal Modal Dark-Surface Guard (prevents white dialog boxes in browser Light Mode)
        function styleDialogSurface(node) {
            if (!node || node.nodeType !== 1) return;
            const targets = [];
            if (node.matches && node.matches('[role="dialog"], [aria-modal="true"]')) {
                targets.push(node);
            }
            if (node.querySelectorAll) {
                node.querySelectorAll('[role="dialog"], [aria-modal="true"]').forEach(function(el) {
                    targets.push(el);
                });
            }
            targets.forEach(function(dlg) {
                dlg.style.setProperty("background-color", "#0A2229", "important");
                dlg.style.setProperty("background", "#0A2229", "important");
                dlg.style.setProperty("color", "#F6F1E3", "important");
                dlg.style.setProperty("border", "2px solid #D4A446", "important");
                dlg.style.setProperty("border-radius", "16px", "important");
                dlg.style.setProperty("box-shadow", "0 16px 48px rgba(0, 0, 0, 0.75)", "important");
                if (dlg.firstElementChild) {
                    const cs = window.getComputedStyle(dlg.firstElementChild);
                    if (cs && (cs.backgroundColor === "rgb(255, 255, 255)" || cs.backgroundColor === "rgb(240, 242, 246)")) {
                        dlg.firstElementChild.style.setProperty("background-color", "#0A2229", "important");
                    }
                }
                // Make Close (X) button unmistakably visible in both Light and Dark mode
                dlg.querySelectorAll('button[aria-label="Close"], button[data-testid="stDialogCloseButton"]').forEach(function(btn) {
                    btn.style.setProperty("color", "#F6F1E3", "important");
                    btn.style.setProperty("background-color", "rgba(232, 184, 75, 0.18)", "important");
                    btn.style.setProperty("border", "1.5px solid #D4A446", "important");
                    btn.style.setProperty("border-radius", "50%", "important");
                    btn.style.setProperty("width", "32px", "important");
                    btn.style.setProperty("height", "32px", "important");
                    btn.style.setProperty("opacity", "1", "important");
                    btn.querySelectorAll("svg, path, line").forEach(function(el) {
                        el.style.setProperty("fill", "#F6F1E3", "important");
                        el.style.setProperty("stroke", "#F6F1E3", "important");
                        el.style.setProperty("color", "#F6F1E3", "important");
                    });
                });
                // Ensure headings & inline code inside modals never revert to dark/white Light Mode defaults
                dlg.querySelectorAll("h1, h2, h3, h4, h5, h6").forEach(function(h) {
                    h.style.setProperty("color", "#F6D365", "important");
                });
                dlg.querySelectorAll("code").forEach(function(c) {
                    c.style.setProperty("background-color", "#11333D", "important");
                    c.style.setProperty("color", "#F6D365", "important");
                    c.style.setProperty("border", "1px solid rgba(212, 164, 70, 0.55)", "important");
                });
            });
        }
        styleDialogSurface(document.body);
        if (!window.__sqModalObserver) {
            window.__sqModalObserver = new MutationObserver(function(mutations) {
                for (const m of mutations) {
                    for (const n of m.addedNodes) {
                        styleDialogSurface(n);
                    }
                }
            });
            window.__sqModalObserver.observe(document.body, { childList: true, subtree: true });
        }
    })();
    """

    parent_script_json = json.dumps(parent_script)

    components.html(
        f"""
        <script>
        (function() {{
            try {{
                const p = window.parent;
                const doc = p.document;
                p.__sqPendingBgmSrc = {bgm_json};
                if (!p.__sqAudioV5Ready) {{
                    const s = doc.createElement("script");
                    s.id = "sq-audio-engine-script-v5";
                    s.textContent = {parent_script_json};
                    doc.head.appendChild(s);
                }} else {{
                    const el = doc.getElementById("sq-bgm");
                    if (el && !el.src && p.__sqPendingBgmSrc) {{
                        el.src = p.__sqPendingBgmSrc;
                    }}
                }}
            }} catch (e) {{}}
        }})();
        </script>
        """,
        height=0,
    )
    st.session_state["_audio_bootstrapped"] = True


def sync_audio_state(mode: str):
    """Only emits the tiny JS sync iframe when screen mode or SFX actually changes (eliminates Page 0 toggle lag)."""
    sfx = st.session_state.get("_pending_sfx", "")
    event_id = st.session_state.get("_sfx_event_id", 0)
    last_mode = st.session_state.get("_last_audio_mode", "")
    if mode == last_mode and not sfx:
        return

    st.session_state["_last_audio_mode"] = mode
    st.session_state["_pending_sfx"] = ""
    components.html(
        f"""
        <script>
        try {{
            if (window.parent && window.parent.__sqSyncAudio) {{
                window.parent.__sqSyncAudio({json.dumps(mode)}, {json.dumps(sfx)}, {int(event_id)});
            }}
        }} catch (e) {{}}
        </script>
        """,
        height=0,
    )


def trigger_sfx(kind: str):
    st.session_state["_sfx_event_id"] = st.session_state.get("_sfx_event_id", 0) + 1
    st.session_state["_pending_sfx"] = kind


def generate_8q_session():
    """Shuffles and picks 4 Easy -> 2 Medium -> 2 Hard questions (8 total) with no repeats."""
    easy = random.sample(QUESTION_BANK["Easy"], 4)
    medium = random.sample(QUESTION_BANK["Medium"], 2)
    hard = random.sample(QUESTION_BANK["Hard"], 2)
    return easy + medium + hard


# --- Language Helper ---
def is_singlish() -> bool:
    return st.session_state.get("language", "en") == "sg"


def get_q_text(q: dict) -> str:
    return q.get("question_sg", q["question"]) if is_singlish() else q["question"]


def get_q_options(q: dict) -> dict:
    return q.get("options_sg", q["options"]) if is_singlish() else q["options"]


def get_q_explanation(q: dict) -> str:
    return q.get("explanation_sg", q["explanation"]) if is_singlish() else q["explanation"]


# --- Souvenir Progress Report Generator (Uses Full-Resolution Original Assets) ---
def _load_font(size: int, bold: bool = False):
    candidates = (
        ["segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
        if bold
        else ["segoeui.ttf", "arial.ttf", "DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    )
    for name in candidates:
        try:
            return ImageFont.truetype(name, size=size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def generate_souvenir_png(score: int, stage: int, history: list, lifelines_used: int, lang_label: str, band_title: str, band_msg: str) -> bytes:
    """Generates a downloadable PNG souvenir progress report with final stall visual, score, Agent BELLS logo, QR & BELLS info."""
    W, H = 1200, 1480
    BG = (10, 34, 41)        # #0A2229
    PANEL = (17, 51, 61)     # #11333D
    DARK = (7, 25, 30)       # #07191E
    GOLD = (212, 164, 70)    # #D4A446
    GOLD_LT = (246, 211, 101)
    CREAM = (246, 241, 227)  # #F6F1E3
    MUTED = (186, 206, 212)

    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)

    f_title = _load_font(48, bold=True)
    f_sub = _load_font(22, bold=True)
    f_h2 = _load_font(30, bold=True)
    f_metric = _load_font(44, bold=True)
    f_body = _load_font(22, bold=False)
    f_body_b = _load_font(22, bold=True)
    f_small = _load_font(19, bold=False)
    f_badge = _load_font(20, bold=True)

    # Outer Gold Border
    draw.rounded_rectangle([24, 24, W - 24, H - 24], radius=24, outline=GOLD, width=4)

    # Header
    draw.text((W // 2, 68), "SINGAPORE QUEST", fill=CREAM, font=f_title, anchor="mm")
    draw.text((W // 2, 112), "OFFICIAL VISITOR SOUVENIR & PROGRESS REPORT", fill=GOLD_LT, font=f_sub, anchor="mm")

    # 8-Segment Progress Bar
    bar_x0, bar_y0, bar_x1, bar_y1 = 260, 138, W - 260, 168
    draw.rounded_rectangle([bar_x0, bar_y0, bar_x1, bar_y1], radius=15, fill=DARK, outline=GOLD, width=2)
    seg_gap = 8
    inner_w = (bar_x1 - bar_x0 - 20)
    seg_w = (inner_w - seg_gap * (TOTAL_QUESTIONS - 1)) / TOTAL_QUESTIONS
    for i in range(TOTAL_QUESTIONS):
        sx0 = bar_x0 + 10 + i * (seg_w + seg_gap)
        sx1 = sx0 + seg_w
        fill_c = GOLD_LT if i < stage else (23, 60, 71)
        draw.rounded_rectangle([sx0, bar_y0 + 6, sx1, bar_y1 - 6], radius=6, fill=fill_c)

    # Final Hawker Stall Visual
    stall_box = [64, 192, W - 64, 712]
    draw.rounded_rectangle(stall_box, radius=18, fill=DARK, outline=GOLD, width=3)
    stall_path = resolve_asset_path(f"state_{stage}.png")
    if stall_path:
        with Image.open(stall_path).convert("RGB") as s_img:
            bw = stall_box[2] - stall_box[0] - 8
            bh = stall_box[3] - stall_box[1] - 8
            s_img.thumbnail((bw, bh), Image.Resampling.LANCZOS)
            px = stall_box[0] + 4 + (bw - s_img.width) // 2
            py = stall_box[1] + 4 + (bh - s_img.height) // 2
            img.paste(s_img, (px, py))

    # Score & Agent BELLS Summary Panel
    panel_box = [64, 738, W - 64, 1085]
    draw.rounded_rectangle(panel_box, radius=18, fill=PANEL, outline=GOLD, width=2)

    # Agent BELLS Mascot Logo
    bells_path = resolve_asset_path("agent_bells.png")
    if bells_path:
        with Image.open(bells_path).convert("RGB") as b_img:
            b_img.thumbnail((170, 190), Image.Resampling.LANCZOS)
            bx = panel_box[0] + 28
            by = panel_box[1] + 28
            draw.rounded_rectangle([bx - 4, by - 4, bx + b_img.width + 4, by + b_img.height + 4], radius=14, outline=GOLD, width=3)
            img.paste(b_img, (bx, by))

    # Score Metrics & Band Text
    tx = panel_box[0] + 230
    clean_band = band_title.encode("ascii", "ignore").decode("ascii").strip()
    draw.text((tx, panel_box[1] + 32), clean_band, fill=GOLD_LT, font=f_h2)

    # Metric pills
    m1_box = [tx, panel_box[1] + 78, tx + 240, panel_box[1] + 158]
    m2_box = [tx + 260, panel_box[1] + 78, tx + 540, panel_box[1] + 158]
    m3_box = [tx + 560, panel_box[1] + 78, panel_box[2] - 28, panel_box[1] + 158]
    for box, lbl, val in [
        (m1_box, "FINAL SCORE", f"{score} / {TOTAL_QUESTIONS}"),
        (m2_box, "HAWKER STAGE", f"State {stage} / {MAX_STAGE}"),
        (m3_box, "MODE / LIFELINES", f"{lang_label} | {lifelines_used}/3"),
    ]:
        draw.rounded_rectangle(box, radius=12, fill=DARK, outline=(42, 91, 105), width=2)
        draw.text(((box[0] + box[2]) // 2, box[1] + 22), lbl, fill=GOLD, font=f_small, anchor="mm")
        val_font = f_body_b if "MODE" in lbl else f_metric
        draw.text(((box[0] + box[2]) // 2, box[1] + 54), val, fill=CREAM, font=val_font, anchor="mm")

    wrapped_msg = textwrap.fill(band_msg, width=64)
    draw.multiline_text((tx, panel_box[1] + 174), wrapped_msg, fill=CREAM, font=f_small, spacing=6)

    # 8-Question Journey Strip inside Panel
    j_y0, j_y1 = panel_box[1] + 258, panel_box[3] - 22
    j_x0, j_x1 = panel_box[0] + 28, panel_box[2] - 28
    j_gap = 12
    node_w = (j_x1 - j_x0 - j_gap * (TOTAL_QUESTIONS - 1)) / TOTAL_QUESTIONS
    for i in range(TOTAL_QUESTIONS):
        status = history[i] if i < len(history) else "wrong"
        nx0 = j_x0 + i * (node_w + j_gap)
        nx1 = nx0 + node_w
        if status == "correct":
            bg_c, bd_c, tx_c, sym = (20, 74, 52), (52, 211, 153), (167, 243, 208), "OK"
        elif status == "timeout":
            bg_c, bd_c, tx_c, sym = (74, 53, 16), (251, 191, 36), (253, 230, 138), "TIME"
        else:
            bg_c, bd_c, tx_c, sym = (76, 29, 36), (248, 113, 113), (254, 202, 202), "X"
        draw.rounded_rectangle([nx0, j_y0, nx1, j_y1], radius=10, fill=bg_c, outline=bd_c, width=2)
        draw.text(((nx0 + nx1) / 2, j_y0 + 20), f"Q{i+1}", fill=CREAM, font=f_badge, anchor="mm")
        draw.text(((nx0 + nx1) / 2, j_y0 + 46), sym, fill=tx_c, font=f_small, anchor="mm")

    # Footer: About BELLS + QR Code
    foot_box = [64, 1110, W - 64, H - 56]
    draw.rounded_rectangle(foot_box, radius=18, fill=DARK, outline=GOLD, width=2)

    draw.text((foot_box[0] + 32, foot_box[1] + 34), "ABOUT BELLS INSTITUTE OF HIGHER LEARNING", fill=GOLD_LT, font=f_sub)
    wrapped_about = textwrap.fill(BELLS_ABOUT, width=64)
    draw.multiline_text((foot_box[0] + 32, foot_box[1] + 72), wrapped_about, fill=CREAM, font=f_body, spacing=8)
    draw.text((foot_box[0] + 32, foot_box[3] - 46), f"Explore courses & programmes:  {BELLS_URL}", fill=GOLD_LT, font=f_body_b)

    qr_path = resolve_asset_path("bells_qr.png")
    if qr_path:
        with Image.open(qr_path).convert("RGB") as q_img:
            q_size = 210
            q_img = q_img.resize((q_size, q_size), Image.Resampling.NEAREST)
            qx = foot_box[2] - q_size - 34
            qy = foot_box[1] + (foot_box[3] - foot_box[1] - q_size) // 2 - 10
            draw.rounded_rectangle([qx - 10, qy - 10, qx + q_size + 10, qy + q_size + 10], radius=12, fill=(255, 255, 255), outline=GOLD, width=3)
            img.paste(q_img, (qx, qy))
            draw.text((qx + q_size // 2, qy + q_size + 26), "Scan for bells.sg", fill=MUTED, font=f_small, anchor="mm")

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


# --- Global CSS: LOCKED Kiosk Proportions + Fixes for Ghosting, Glow & Disabled Lifelines ---
st.markdown(
    """
    <style>
    /* Hide Streamlit default header, toolbar, footer, and zero-height audio iframes */
    header[data-testid="stHeader"],
    [data-testid="stToolbar"],
    [data-testid="stDecoration"],
    footer {
        display: none !important;
    }
    iframe[height="0"] {
        display: none !important;
        height: 0 !important;
        margin: 0 !important;
        padding: 0 !important;
    }

    /* Lock color scheme so browser Light/Dark/Auto mode never breaks contrast */
    :root {
        color-scheme: dark !important;
    }

    /* Rich Theatrical Radial Spotlight Background */
    .stApp,
    [data-testid="stAppViewContainer"],
    [data-testid="stMain"] {
        background: radial-gradient(ellipse at 50% 20%, #143F4D 0%, #0A2229 52%, #051318 100%) !important;
        color: #F6F1E3 !important;
    }

    /* Force readable light text on all native Streamlit markdown, captions, and metrics */
    .stApp p,
    .stApp li,
    .stApp h1,
    .stApp h2,
    .stApp h3,
    .stApp h4,
    .stApp h5,
    .stApp h6,
    div[data-testid="stMarkdownContainer"] p,
    div[data-testid="stMarkdownContainer"] li,
    div[data-testid="stMarkdownContainer"] strong,
    div[data-testid="stCaptionContainer"] p,
    div[data-testid="stImageCaption"] p {
        color: #F6F1E3 !important;
    }
    div[data-testid="stMetricLabel"] p,
    div[data-testid="stMetricLabel"] label {
        color: #E8B84B !important;
        font-weight: 700 !important;
    }
    div[data-testid="stMetricValue"] div {
        color: #F6F1E3 !important;
    }

    /* Theme-independent Custom Banners (100% immune to browser Light/Dark mode) */
    .sq-banner {
        border-radius: 10px;
        padding: 0.72rem 0.95rem;
        margin: 0.35rem 0 0.55rem 0;
        font-size: 0.95rem;
        line-height: 1.45;
        color: #F6F1E3 !important;
        box-shadow: 0 3px 10px rgba(0, 0, 0, 0.3);
    }
    .sq-banner * {
        color: #F6F1E3 !important;
    }
    .sq-banner-success {
        background: linear-gradient(180deg, rgba(20, 74, 52, 0.95) 0%, rgba(14, 54, 38, 0.98) 100%);
        border: 1.5px solid #34D399;
    }
    .sq-banner-info {
        background: linear-gradient(180deg, rgba(17, 56, 72, 0.95) 0%, rgba(11, 39, 51, 0.98) 100%);
        border: 1.5px solid #38BDF8;
    }
    .sq-banner-warning {
        background: linear-gradient(180deg, rgba(74, 53, 16, 0.95) 0%, rgba(54, 38, 10, 0.98) 100%);
        border: 1.5px solid #FBBF24;
    }
    .sq-banner-error {
        background: linear-gradient(180deg, rgba(84, 28, 36, 0.95) 0%, rgba(61, 19, 26, 0.98) 100%);
        border: 1.5px solid #F87171;
    }

    /* Fallback override for any native Streamlit alert containers */
    div[data-testid="stAlert"],
    div[data-testid="stAlertContainer"],
    div[role="alert"] {
        background-color: #11333D !important;
        border: 1.5px solid rgba(212, 164, 70, 0.55) !important;
        border-radius: 10px !important;
        color: #F6F1E3 !important;
    }
    div[data-testid="stAlert"] *,
    div[data-testid="stAlertContainer"] *,
    div[role="alert"] * {
        color: #F6F1E3 !important;
    }

    /* Theme-independent Hardcoded Dark Surface for ALL Dialogs (@st.dialog) & Toasts */
    div[data-testid="stDialog"] div[role="dialog"],
    div[data-testid="stModal"] div[role="dialog"],
    div[data-baseweb="modal"] div[role="dialog"],
    div[role="dialog"],
    div[aria-modal="true"] {
        background-color: #0A2229 !important;
        background: #0A2229 !important;
        border: 2px solid #D4A446 !important;
        border-radius: 16px !important;
        color: #F6F1E3 !important;
    }
    div[role="dialog"] p,
    div[role="dialog"] li,
    div[role="dialog"] h1,
    div[role="dialog"] h2,
    div[role="dialog"] h3,
    div[role="dialog"] h4,
    div[role="dialog"] strong,
    div[role="dialog"] span,
    div[role="dialog"] div[data-testid="stHeadingWithActionElements"] *,
    div[aria-modal="true"] p,
    div[aria-modal="true"] li,
    div[aria-modal="true"] h1,
    div[aria-modal="true"] h2,
    div[aria-modal="true"] h3,
    div[aria-modal="true"] h4,
    div[aria-modal="true"] strong,
    div[aria-modal="true"] span {
        color: #F6F1E3 !important;
    }
    /* Inline code pills inside dialogs (e.g. English, Singlish, https://bells.sg/) */
    div[role="dialog"] code,
    div[aria-modal="true"] code,
    .stApp code {
        background-color: #11333D !important;
        color: #F6D365 !important;
        border: 1px solid rgba(212, 164, 70, 0.45) !important;
        padding: 1px 6px !important;
        border-radius: 5px !important;
    }
    div[role="dialog"] button[aria-label="Close"],
    div[aria-modal="true"] button[aria-label="Close"],
    button[data-testid="stDialogCloseButton"] {
        color: #F6F1E3 !important;
        background: rgba(232, 184, 75, 0.18) !important;
        border: 1.5px solid #D4A446 !important;
        border-radius: 50% !important;
        opacity: 1 !important;
    }
    div[role="dialog"] button[aria-label="Close"]:hover,
    div[aria-modal="true"] button[aria-label="Close"]:hover,
    button[data-testid="stDialogCloseButton"]:hover {
        background: rgba(232, 184, 75, 0.35) !important;
    }
    div[role="dialog"] button[aria-label="Close"] svg,
    div[role="dialog"] button[aria-label="Close"] svg path,
    div[aria-modal="true"] button[aria-label="Close"] svg,
    div[aria-modal="true"] button[aria-label="Close"] svg path,
    button[data-testid="stDialogCloseButton"] svg,
    button[data-testid="stDialogCloseButton"] svg path {
        fill: #F6F1E3 !important;
        stroke: #F6F1E3 !important;
        color: #F6F1E3 !important;
    }
    div[data-testid="stToast"] {
        background-color: #11333D !important;
        border: 1.5px solid #D4A446 !important;
        color: #F6F1E3 !important;
    }
    div[data-testid="stToast"] p {
        color: #F6F1E3 !important;
    }

    /* Immediately hide stale elements from previous screens so Page 0 NEVER ghosts onto Page 1 */
    [data-stale="true"] {
        opacity: 0 !important;
        pointer-events: none !important;
        transition: none !important;
    }

    @keyframes sqFadeIn {
        from { opacity: 0.72; transform: translateY(2px); }
        to   { opacity: 1;    transform: translateY(0); }
    }

    @keyframes sqFloat {
        0%, 100% { transform: translateY(0px); }
        50%      { transform: translateY(-5px); }
    }

    @keyframes sqShimmer {
        0%   { background-position: -180% 0; }
        100% { background-position: 180% 0; }
    }

    /* Alternating keyframes guarantee the golden glow restarts on EVERY correct answer */
    @keyframes sqStagePulseA {
        0%   { box-shadow: 0 0 0 rgba(246, 211, 101, 0.0), 0 8px 26px rgba(0,0,0,0.52); border-color: #D4A446; }
        30%  { box-shadow: 0 0 38px rgba(246, 211, 101, 1.0), 0 0 16px rgba(255, 244, 194, 0.95); border-color: #FFF4C2; }
        100% { box-shadow: 0 8px 26px rgba(0,0,0,0.52); border-color: #D4A446; }
    }
    @keyframes sqStagePulseB {
        0%   { box-shadow: 0 0 0 rgba(246, 211, 101, 0.0), 0 8px 26px rgba(0,0,0,0.52); border-color: #D4A446; }
        30%  { box-shadow: 0 0 38px rgba(246, 211, 101, 1.0), 0 0 16px rgba(255, 244, 194, 0.95); border-color: #FFF4C2; }
        100% { box-shadow: 0 8px 26px rgba(0,0,0,0.52); border-color: #D4A446; }
    }

    @keyframes sqUrgentPulse {
        0%, 100% { filter: drop-shadow(0 0 6px rgba(255, 90, 95, 0.55)); transform: scale(1.0); }
        50%      { filter: drop-shadow(0 0 14px rgba(255, 90, 95, 0.95)); transform: scale(1.03); }
    }

    .block-container {
        padding-top: 0.6rem !important;
        padding-bottom: 0.6rem !important;
        padding-left: 1.4rem !important;
        padding-right: 1.4rem !important;
        max-width: 1360px !important;
    }

    /* Metallic Gold-to-Cream Title */
    .sq-welcome-title {
        text-align: center;
        font-size: 2.35rem;
        font-weight: 900;
        letter-spacing: 3.5px;
        background: linear-gradient(180deg, #FFFDF5 0%, #F6D365 68%, #D49B2A 100%);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        filter: drop-shadow(0 2px 12px rgba(232, 184, 75, 0.45));
        margin: 0.1rem 0 0.35rem 0;
        line-height: 1.15;
    }

    /* 8-Segment Golden Progress Bar with Animated Shimmer */
    .sq-progress-wrap {
        display: flex;
        gap: 6px;
        justify-content: center;
        margin: 0 auto;
        width: 100%;
        max-width: 560px;
        padding: 5px 8px;
        background: rgba(7, 25, 30, 0.90);
        border: 2px solid #D4A446;
        border-radius: 999px;
        box-shadow: 0 3px 14px rgba(0, 0, 0, 0.55), inset 0 1px 3px rgba(255,255,255,0.08);
    }
    .sq-seg {
        flex: 1;
        height: 11px;
        border-radius: 5px;
        background: #173C47;
    }
    .sq-seg.filled {
        background: linear-gradient(110deg, #E8A838 0%, #F6D365 35%, #FFF4C2 50%, #F6D365 65%, #E8A838 100%);
        background-size: 240% 100%;
        animation: sqShimmer 3.2s linear infinite;
        box-shadow: 0 0 10px rgba(246, 211, 101, 0.85);
    }

    /* Gameplay Top Visual Stage — LOCKED DIMENSIONS + Guaranteed Stage Glow */
    .sq-hero-stage {
        position: relative;
        width: 100%;
        height: 54vh;
        min-height: 310px;
        max-height: 540px;
        border-radius: 14px;
        border: 2px solid #D4A446;
        overflow: hidden;
        background-color: #07191E;
        box-shadow: 0 8px 26px rgba(0, 0, 0, 0.52);
        margin-bottom: 14px;
    }
    .sq-hero-stage.upgraded-a {
        animation: sqStagePulseA 1.05s ease-out;
    }
    .sq-hero-stage.upgraded-b {
        animation: sqStagePulseB 1.05s ease-out;
    }
    .sq-hero-img {
        width: 100%;
        height: 100%;
        object-fit: contain;
        object-position: center;
        display: block;
    }
    .sq-hero-overlay {
        position: absolute;
        top: 0;
        left: 0;
        right: 0;
        padding: 10px 16px 16px 16px;
        background: linear-gradient(180deg, rgba(5, 19, 24, 0.92) 0%, rgba(5, 19, 24, 0.42) 68%, rgba(5, 19, 24, 0) 100%);
        display: flex;
        flex-direction: column;
        align-items: center;
        pointer-events: none;
    }
    .sq-hero-title {
        font-size: 1.65rem;
        font-weight: 900;
        letter-spacing: 3px;
        background: linear-gradient(180deg, #FFFDF5 0%, #F6D365 72%, #D49B2A 100%);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        filter: drop-shadow(0 2px 8px rgba(0, 0, 0, 0.9));
        margin-bottom: 5px;
        line-height: 1.1;
    }

    /* Welcome / Result Static Visual Frame */
    .sq-static-stage {
        width: 100%;
        border-radius: 14px;
        border: 2px solid #D4A446;
        overflow: hidden;
        background-color: #07191E;
        box-shadow: 0 8px 24px rgba(0, 0, 0, 0.48);
    }
    .sq-static-stage img {
        width: 100%;
        height: auto;
        max-height: 62vh;
        object-fit: contain;
        display: block;
    }

    /* Frosted Glassmorphic Bottom Console Dock */
    .sq-console-spacer {
        height: 10px;
        width: 100%;
    }
    div[data-testid="stVerticalBlock"]:has(> div .sq-console-dock-marker) {
        background: linear-gradient(180deg, rgba(13, 41, 50, 0.86) 0%, rgba(6, 22, 27, 0.94) 100%);
        border: 1.5px solid rgba(212, 164, 70, 0.45);
        border-top: 2.5px solid #E8B84B;
        border-radius: 16px;
        padding: 12px 16px 10px 16px;
        box-shadow: 0 10px 28px rgba(0, 0, 0, 0.48), inset 0 1px 0 rgba(255, 245, 200, 0.14);
        backdrop-filter: blur(8px);
    }

    .sq-qnum {
        text-align: center;
        font-size: 1.38rem;
        font-weight: 800;
        color: #F6D365;
        letter-spacing: 1px;
        margin: 2px 0 4px 0;
        line-height: 1.1;
        text-shadow: 0 1px 6px rgba(232, 184, 75, 0.35);
    }

    /* Live Draining SVG Circular Timer */
    .sq-svg-timer-wrap {
        width: 94px;
        height: 94px;
        margin: 2px auto 6px auto;
        display: flex;
        align-items: center;
        justify-content: center;
    }
    .sq-svg-timer-wrap.urgent {
        animation: sqUrgentPulse 0.85s ease-in-out infinite;
    }
    .sq-score-pill {
        text-align: center;
        font-size: 0.85rem;
        font-weight: 700;
        color: #F6F1E3;
        background: rgba(17, 51, 61, 0.92);
        border: 1px solid rgba(212, 164, 70, 0.55);
        border-radius: 999px;
        padding: 3px 12px;
        margin: 2px auto 0 auto;
        width: fit-content;
        box-shadow: 0 2px 6px rgba(0,0,0,0.3);
    }

    .sq-question-card {
        background: linear-gradient(180deg, #FFFDF7 0%, #F4ECDA 100%);
        color: #161616;
        padding: 0.8rem 1.15rem;
        border-radius: 12px;
        border: 2px solid #D4A446;
        font-size: 1.08rem;
        font-weight: 700;
        line-height: 1.35;
        margin-top: 2px;
        margin-bottom: 0.55rem;
        box-shadow: 0 4px 14px rgba(0, 0, 0, 0.38), inset 0 1px 0 rgba(255,255,255,0.85);
        animation: sqFadeIn 140ms ease-out;
    }

    .sq-direct-banner {
        background: linear-gradient(90deg, #3D2E08 0%, #59430C 100%);
        color: #FFF4D2;
        border: 1.5px solid #F6D365;
        border-radius: 8px;
        padding: 0.45rem 0.75rem;
        font-size: 0.92rem;
        font-weight: 700;
        margin-bottom: 0.45rem;
    }

    .sq-bells-bubble {
        position: relative;
        background: linear-gradient(180deg, #FFFDF7 0%, #F4ECDA 100%);
        color: #1A1A1A;
        padding: 0.7rem 0.9rem;
        border-radius: 12px;
        border: 2px solid #D4A446;
        font-size: 0.93rem;
        font-weight: 600;
        box-shadow: 0 4px 12px rgba(0, 0, 0, 0.35);
    }

    /* Agent BELLS Gentle Floating Animation */
    .sq-bells-avatar {
        width: 100%;
        max-width: 112px;
        border-radius: 14px;
        border: 2px solid #D4A446;
        display: block;
        margin: 0 auto;
        box-shadow: 0 6px 16px rgba(0, 0, 0, 0.45), 0 0 12px rgba(232, 184, 75, 0.28);
        animation: sqFloat 3.2s ease-in-out infinite;
    }

    /* End-of-Quiz 8-Step Visitor Progress Visual Strip */
    .sq-journey-wrap {
        display: grid;
        grid-template-columns: repeat(8, 1fr);
        gap: 6px;
        margin: 8px 0 10px 0;
        padding: 8px;
        background: rgba(7, 25, 30, 0.9);
        border: 1.5px solid rgba(212, 164, 70, 0.45);
        border-radius: 10px;
    }
    .sq-j-node {
        text-align: center;
        padding: 5px 2px;
        border-radius: 7px;
        font-size: 0.76rem;
        font-weight: 800;
        line-height: 1.25;
    }
    .sq-j-node.correct {
        background: #144A34;
        color: #A7F3D0;
        border: 1px solid #34D399;
    }
    .sq-j-node.wrong {
        background: #4C1D24;
        color: #FECACA;
        border: 1px solid #F87171;
    }
    .sq-j-node.timeout {
        background: #4A3510;
        color: #FDE68A;
        border: 1px solid #FBBF24;
    }

    /* End-of-Quiz QR Card */
    .sq-qr-box {
        background: #FFFFFF;
        padding: 8px;
        border-radius: 10px;
        border: 2px solid #D4A446;
        display: inline-block;
        width: 100%;
        max-width: 135px;
        box-shadow: 0 4px 12px rgba(0,0,0,0.4);
    }
    .sq-qr-box img {
        width: 100%;
        display: block;
    }

    /* Sleek Game-Show Buttons with Full Multi-Line Wrapping (never cuts off long answers) */
    div.stButton > button,
    div.stDownloadButton > button {
        border-radius: 10px;
        font-weight: 700;
        height: auto !important;
        min-height: 44px !important;
        padding: 0.42rem 0.78rem !important;
        font-size: 0.94rem !important;
        white-space: normal !important;
        word-break: break-word !important;
        overflow: visible !important;
        line-height: 1.28 !important;
        transition: transform 0.14s ease, border-color 0.14s ease, box-shadow 0.14s ease !important;
    }
    div.stButton > button p,
    div.stButton > button div,
    div.stButton > button span,
    div.stDownloadButton > button p,
    div.stDownloadButton > button div {
        white-space: normal !important;
        overflow: visible !important;
        text-overflow: clip !important;
        word-break: break-word !important;
        line-height: 1.28 !important;
        text-align: center !important;
    }
    div.stButton > button[kind="secondary"]:not(:disabled) {
        background: linear-gradient(180deg, #163E4B 0%, #0D2933 100%) !important;
        border: 1.5px solid #2F6878 !important;
        color: #F6F1E3 !important;
        box-shadow: 0 3px 8px rgba(0, 0, 0, 0.32);
    }
    div.stButton > button[kind="secondary"]:hover:not(:disabled) {
        border-color: #F6D365 !important;
        color: #FFF4C2 !important;
        transform: translateY(-1px);
        box-shadow: 0 5px 14px rgba(232, 184, 75, 0.32);
    }
    div.stButton > button[kind="primary"]:not(:disabled),
    div.stDownloadButton > button[kind="primary"]:not(:disabled) {
        background: linear-gradient(180deg, #F6D365 0%, #DCA02E 100%) !important;
        border: 1.5px solid #FFF0B3 !important;
        color: #1A1205 !important;
        box-shadow: 0 4px 14px rgba(232, 184, 75, 0.38);
    }
    div.stButton > button[kind="primary"]:hover:not(:disabled),
    div.stDownloadButton > button[kind="primary"]:hover:not(:disabled) {
        transform: translateY(-1px);
        box-shadow: 0 6px 18px rgba(246, 211, 101, 0.55);
    }

    /* Lock button inner text colors against Light/Dark mode overrides */
    div.stButton > button[kind="secondary"]:not(:disabled) p,
    div.stButton > button[kind="secondary"]:not(:disabled) span {
        color: #F6F1E3 !important;
    }
    div.stButton > button[kind="primary"]:not(:disabled) p,
    div.stButton > button[kind="primary"]:not(:disabled) span,
    div.stDownloadButton > button[kind="primary"]:not(:disabled) p,
    div.stDownloadButton > button[kind="primary"]:not(:disabled) span {
        color: #1A1205 !important;
    }

    /* Keep dark ink inside cream question card & Agent BELLS speech bubble */
    .sq-question-card,
    .sq-question-card *,
    .sq-bells-bubble,
    .sq-bells-bubble * {
        color: #161616 !important;
    }

    /* Completely Dimmed State for Used Lifelines & Eliminated Options */
    div.stButton > button:disabled,
    div.stButton > button[disabled] {
        background: rgba(6, 18, 22, 0.42) !important;
        border: 1.5px dashed rgba(120, 145, 155, 0.28) !important;
        color: rgba(160, 178, 185, 0.34) !important;
        opacity: 0.34 !important;
        filter: grayscale(100%) !important;
        box-shadow: none !important;
        transform: none !important;
        cursor: not-allowed !important;
    }
    div.stButton > button:disabled p,
    div.stButton > button[disabled] p {
        color: rgba(160, 178, 185, 0.34) !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


# --- Session State & Callbacks ---
def init_session():
    defaults = {
        "screen": "welcome",
        "language": "en",  # "en" or "sg"
        "questions": [],
        "used_question_ids": set(),
        "question_history": [],  # list of "correct" | "wrong" | "timeout"
        "q_index": 0,
        "score": 0,
        "visual_stage": 0,
        "upgrade_pulse_count": 0,
        "stage_just_upgraded": False,
        "lifelines": {"50_50": True, "direct_answer": True, "flip": True},
        "eliminated_options": [],
        "direct_answer_shown": False,
        "q_start_time": time.time(),
        "answer_locked": False,
        "last_outcome": None,  # "wrong" or "timeout"
        "selected_option": None,
        "toast_msg": None,
        "_pending_sfx": "",
        "_sfx_event_id": 0,
        "_last_audio_mode": "",
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v


def set_language_cb(lang_code: str):
    st.session_state.language = lang_code


def reset_question_state():
    st.session_state.eliminated_options = []
    st.session_state.direct_answer_shown = False
    st.session_state.q_start_time = time.time()
    st.session_state.answer_locked = False
    st.session_state.last_outcome = None
    st.session_state.selected_option = None


def start_quest_cb():
    session_qs = generate_8q_session()
    st.session_state.questions = session_qs
    st.session_state.used_question_ids = {q["id"] for q in session_qs}
    st.session_state.question_history = []
    st.session_state.q_index = 0
    st.session_state.score = 0
    st.session_state.visual_stage = 0
    st.session_state.upgrade_pulse_count = 0
    st.session_state.stage_just_upgraded = False
    st.session_state.lifelines = {"50_50": True, "direct_answer": True, "flip": True}
    st.session_state.toast_msg = None
    reset_question_state()
    st.session_state.screen = "quiz"


def advance_to_next_question(expected_index: int | None = None):
    """Idempotent step forward: never skips multiple questions or ends the quiz early."""
    if expected_index is not None and st.session_state.q_index != expected_index:
        return
    if st.session_state.q_index + 1 >= len(st.session_state.questions):
        st.session_state.answer_locked = False
        st.session_state.last_outcome = None
        st.session_state.screen = "result"
        trigger_sfx("result")
    else:
        st.session_state.q_index += 1
        reset_question_state()


def handle_answer_cb(choice: str | None):
    if st.session_state.answer_locked:
        return
    current_idx = st.session_state.q_index
    current_q = st.session_state.questions[current_idx]

    # RIGHT ANSWER -> Record progress, upgrade visual, trigger alternating glow, play chime & auto-advance
    if choice is not None and choice == current_q["correct"]:
        st.session_state.score += 1
        st.session_state.visual_stage = min(MAX_STAGE, st.session_state.score)
        st.session_state.upgrade_pulse_count += 1
        st.session_state.stage_just_upgraded = True
        st.session_state.question_history.append("correct")
        if is_singlish():
            st.session_state.toast_msg = f"✅ Steady lah! Hawker Centre upgraded to State {st.session_state.visual_stage}!"
        else:
            st.session_state.toast_msg = f"✅ Correct! Hawker Centre upgraded to State {st.session_state.visual_stage}!"
        trigger_sfx("correct")
        advance_to_next_question(expected_index=current_idx)
        return

    # WRONG ANSWER OR TIMEOUT -> Record progress, play gentle cue, lock & open Agent BELLS Fact Check dialog
    outcome = "timeout" if choice is None else "wrong"
    st.session_state.stage_just_upgraded = False
    st.session_state.question_history.append(outcome)
    st.session_state.answer_locked = True
    st.session_state.selected_option = choice
    st.session_state.last_outcome = outcome
    trigger_sfx(outcome)


def use_5050_cb():
    if not st.session_state.lifelines["50_50"] or st.session_state.answer_locked:
        return
    current_q = st.session_state.questions[st.session_state.q_index]
    wrong_keys = [k for k in current_q["options"] if k != current_q["correct"]]
    st.session_state.eliminated_options = random.sample(wrong_keys, 2)
    st.session_state.lifelines["50_50"] = False
    trigger_sfx("lifeline")


def use_direct_answer_cb():
    if not st.session_state.lifelines["direct_answer"] or st.session_state.answer_locked:
        return
    current_q = st.session_state.questions[st.session_state.q_index]
    st.session_state.direct_answer_shown = True
    st.session_state.eliminated_options = [
        k for k in current_q["options"] if k != current_q["correct"]
    ]
    st.session_state.lifelines["direct_answer"] = False
    trigger_sfx("lifeline")


def use_flip_cb():
    if not st.session_state.lifelines["flip"] or st.session_state.answer_locked:
        return
    current_q = st.session_state.questions[st.session_state.q_index]
    replacement = get_replacement_question(
        current_q["difficulty"], st.session_state.used_question_ids
    )
    if replacement:
        st.session_state.questions[st.session_state.q_index] = replacement
        st.session_state.used_question_ids.add(replacement["id"])
        st.session_state.lifelines["flip"] = False
        reset_question_state()
        trigger_sfx("lifeline")
        if is_singlish():
            st.session_state.toast_msg = "🔄 Question flipped already! Fresh 15s timer—chiong ah!"
        else:
            st.session_state.toast_msg = "🔄 Question flipped immediately! Fresh 15s timer started."


def reset_booth_cb():
    preserved = {"_img_cache_warmed", "_audio_bootstrapped", "_sfx_event_id"}
    for key in list(st.session_state.keys()):
        if key not in preserved:
            del st.session_state[key]
    init_session()


# --- Render Helpers ---
def build_progress_html(stage: int) -> str:
    segs = "".join(
        f'<div class="sq-seg {"filled" if i < stage else ""}"></div>'
        for i in range(TOTAL_QUESTIONS)
    )
    return f'<div class="sq-progress-wrap">{segs}</div>'


def build_journey_visual_html(history: list) -> str:
    nodes = []
    for i in range(TOTAL_QUESTIONS):
        status = history[i] if i < len(history) else "wrong"
        icon = "✓" if status == "correct" else ("⏱" if status == "timeout" else "✕")
        nodes.append(f'<div class="sq-j-node {status}">Q{i+1}<br/>{icon}</div>')
    return f'<div class="sq-journey-wrap">{"".join(nodes)}</div>'


def build_svg_timer_html(remaining: int, paused: bool = False) -> str:
    radius = 39
    circumference = 2 * 3.14159265 * radius
    if paused:
        ring_color = "#4B6B75"
        dashoffset = circumference
        label_main = "--"
        label_sub = "PAUSED"
        urgent_cls = ""
    else:
        pct = max(0.0, min(1.0, remaining / BASE_TIME_LIMIT))
        dashoffset = circumference * (1.0 - pct)
        if remaining <= 5:
            ring_color = "#FF5A5F"
            urgent_cls = "urgent"
        elif remaining <= 8:
            ring_color = "#F59E0B"
            urgent_cls = ""
        else:
            ring_color = "#E8B84B"
            urgent_cls = ""
        label_main = f"{remaining}s"
        label_sub = "LEFT"

    return f"""
    <div class="sq-svg-timer-wrap {urgent_cls}">
      <svg width="94" height="94" viewBox="0 0 94 94">
        <circle cx="47" cy="47" r="{radius}" fill="#07191E" stroke="#183D49" stroke-width="6" />
        <circle cx="47" cy="47" r="{radius}" fill="none" stroke="{ring_color}" stroke-width="6"
                stroke-linecap="round"
                stroke-dasharray="{circumference:.2f}"
                stroke-dashoffset="{dashoffset:.2f}"
                transform="rotate(-90 47 47)"
                style="transition: stroke-dashoffset 0.85s linear, stroke 0.25s ease;" />
        <text x="47" y="47" text-anchor="middle" dominant-baseline="central"
              fill="#F6F1E3" font-size="23" font-weight="800" font-family="sans-serif">{label_main}</text>
        <text x="47" y="67" text-anchor="middle" dominant-baseline="central"
              fill="{ring_color}" font-size="9.5" font-weight="700" letter-spacing="1.2" font-family="sans-serif">{label_sub}</text>
      </svg>
    </div>
    """


def render_gameplay_hero(stage: int, upgraded: bool = False, pulse_count: int = 0):
    img_uri = get_image_src(f"state_{stage}.png")
    progress_html = build_progress_html(stage)
    if upgraded:
        up_cls = "upgraded-a" if (pulse_count % 2 == 1) else "upgraded-b"
    else:
        up_cls = ""
    st.markdown(
        f"""
        <div class="sq-hero-stage {up_cls}" data-pulse="{pulse_count}">
            <img src="{img_uri}" class="sq-hero-img" decoding="sync" alt="Hawker Stage {stage}" />
            <div class="sq-hero-overlay">
                <div class="sq-hero-title">SINGAPORE QUEST</div>
                {progress_html}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_static_visual(stage: int):
    img_uri = get_image_src(f"state_{stage}.png")
    st.markdown(
        f'<div class="sq-static-stage"><img src="{img_uri}" decoding="sync" alt="Hawker Stage {stage}" /></div>',
        unsafe_allow_html=True,
    )


def render_banner(kind: str, html_body: str):
    """Renders a hardcoded dark-surface alert banner that never washes out in browser Light Mode."""
    st.markdown(f'<div class="sq-banner sq-banner-{kind}">{html_body}</div>', unsafe_allow_html=True)


def get_result_band(score: int):
    if is_singlish():
        if score >= 7:
            return (
                "🏆 Hawker Legend — Confirm Power Lah!",
                "Wah, your stall got long queue and whole hawker centre super happening! Agent BELLS salute your Singapore knowledge!",
                "success",
            )
        elif score >= 5:
            return (
                "🔥 Lively Hawker Hero — Steady Pom Pi Pi!",
                "Your stall already neighbourhood favourite, tables filling up and everyone enjoying their makan!",
                "success",
            )
        elif score >= 3:
            return (
                "🍜 Rising Hawker — Not Bad Leh!",
                "Your stall open for business and diners already coming in. Play one more round to pack the whole centre!",
                "info",
            )
        else:
            return (
                "💡 Apprentice Hawker — Good Try Lah!",
                "Stall just started warming up! Try again to bring the whole hawker centre to life!",
                "warning",
            )
    else:
        if score >= 7:
            return (
                "🏆 Hawker Legend — Excellent Performance!",
                "Thriving stall, long queues, and a vibrant hawker centre bursting with energy. Agent BELLS salutes your Singapore mastery!",
                "success",
            )
        elif score >= 5:
            return (
                "🔥 Lively Hawker Hero — Strong Performance!",
                "Your stall is a neighbourhood favourite with steady queues and bustling tables all around.",
                "success",
            )
        elif score >= 3:
            return (
                "🍜 Rising Hawker — Solid Performance!",
                "Your stall is open and serving happy diners with moderate activity across the centre.",
                "info",
            )
        else:
            return (
                "💡 Apprentice Hawker — Great Start!",
                "Your stall is up and running with early visitors stopping by. Play again to bring the whole hawker centre to life!",
                "warning",
            )


# --- Agent BELLS Automatic Correction Dialog (Wrong Answer / Timeout ONLY) ---
@st.dialog("🔔 Agent BELLS — Quick Fact Check")
def show_bells_correction(current_q, q_idx, outcome, selected_opt):
    correct_key = current_q["correct"]
    opts = get_q_options(current_q)
    correct_text = opts[correct_key]
    explanation_text = get_q_explanation(current_q)
    bells_uri = get_image_src("agent_bells.png")

    c_img, c_msg = st.columns([1, 3])
    with c_img:
        if bells_uri:
            st.markdown(f'<img src="{bells_uri}" class="sq-bells-avatar" />', unsafe_allow_html=True)
        else:
            st.markdown("# 🔔")
    with c_msg:
        if outcome == "timeout":
            msg = "⏱️ Alamak, time's up lah! Here's the right answer." if is_singlish() else "⏱️ Time's up! Here is the right answer."
            render_banner("warning", html.escape(msg))
        else:
            safe_opt = html.escape(str(selected_opt))
            msg_html = (
                f"Alamak, not quite lah! You picked <strong>{safe_opt}</strong>."
                if is_singlish()
                else f"Not quite! You chose <strong>{safe_opt}</strong>."
            )
            render_banner("error", msg_html)
        st.markdown(
            f"<div style='font-size:1.18rem; font-weight:800; color:#F6D365; margin:6px 0 8px 0;'>Correct Answer: {html.escape(correct_key)}. {html.escape(correct_text)}</div>",
            unsafe_allow_html=True,
        )

    render_banner("info", f"<strong>Agent BELLS says:</strong> {html.escape(explanation_text)}")

    btn_label = "See Final Result 🏆" if q_idx + 1 >= len(st.session_state.questions) else "Continue Next Question ➡️"
    if st.button(
        btn_label,
        key=f"dlg_continue_{q_idx}_{current_q['id']}",
        type="primary",
        use_container_width=True,
    ):
        advance_to_next_question(expected_index=q_idx)
        st.rerun()


# --- Post-Quiz Dialog 1: Visual Workflow of How This Game Was Built ---
@st.dialog("⚙️ How Singapore Quest Was Built", width="large")
def show_dev_workflow_dialog():
    wf_uri = get_image_src("dev_workflow.png")
    if wf_uri:
        st.markdown(
            f'<img src="{wf_uri}" style="width:100%; border-radius:10px; border:2px solid #D4A446;" />',
            unsafe_allow_html=True,
        )
    else:
        render_banner("info", "Place <code>dev_workflow.png</code> inside <code>assets/</code> to display the visual workflow graphic.")

    st.markdown(
        """
        <div style="color:#F6F1E3; font-size:0.96rem; line-height:1.5; margin:8px 0 12px 0;">
            <strong>Tech Stack:</strong> 100% offline <strong>Python + Streamlit</strong> prototype powered by a 30-question dual-language dictionary (<span style="color:#F6D365; font-weight:700;">English</span> &amp; <span style="color:#F6D365; font-weight:700;">Singlish</span>), a non-repeating <strong>8-question</strong> session shuffler (4 Easy → 2 Medium → 2 Hard), a 1-second live timer fragment, <strong>Agent BELLS</strong> lifelines &amp; fact-check pop-ups, and an 8-stage progressive Hawker Centre visual engine.
        </div>
        """,
        unsafe_allow_html=True,
    )
    if st.button("Close Workflow", type="primary", use_container_width=True):
        st.rerun()


# --- Post-Quiz Dialog 2: Get Your Souvenir (Downloadable Progress Report) ---
@st.dialog("🎁 Your Singapore Quest Souvenir", width="large")
def show_souvenir_dialog(score: int, stage: int, history: list, lifelines_used: int, band_title: str, band_msg: str):
    lang_label = "Singlish" if is_singlish() else "English"
    png_bytes = generate_souvenir_png(
        score=score,
        stage=stage,
        history=history,
        lifelines_used=lifelines_used,
        lang_label=lang_label,
        band_title=band_title,
        band_msg=band_msg,
    )

    c_prev, c_info = st.columns([1.25, 1.0], gap="medium")
    with c_prev:
        st.image(png_bytes, caption="Souvenir Progress Report Preview", use_container_width=True)

    with c_info:
        st.markdown(
            '<div style="font-size:1.35rem; font-weight:800; color:#F6D365; margin:0 0 8px 0;">🍜 Your Progress Souvenir</div>',
            unsafe_allow_html=True,
        )
        st.markdown(
            f"""
            Your personalized keepsake includes:
            * **Final Hawker Stall Visual** (State {stage} / {MAX_STAGE})
            * **Your Score ({score} / {TOTAL_QUESTIONS})** & 8-Question Journey
            * **Agent BELLS** mascot & scannable QR code
            * **About BELLS** (<span style="color:#F6D365; font-weight:700;">{BELLS_URL}</span>)
            """,
            unsafe_allow_html=True,
        )
        render_banner("info", f"<strong>About BELLS:</strong> {html.escape(BELLS_ABOUT)}<br/><br/>Visit us at <strong>{html.escape(BELLS_URL)}</strong>")

        st.download_button(
            label="⬇️ Download Souvenir (.png)",
            data=png_bytes,
            file_name=f"singapore_quest_souvenir_{score}of{TOTAL_QUESTIONS}.png",
            mime="image/png",
            type="primary",
            use_container_width=True,
        )
        if st.button("Back to Results", use_container_width=True):
            st.rerun()


# --- Live 15-Second Countdown Fragment (SVG Progress Ring + Subtle Final-5s Tick) ---
@st.fragment(run_every="1s")
def countdown_timer():
    if st.session_state.answer_locked:
        return

    elapsed = time.time() - st.session_state.q_start_time
    remaining = max(0, int(BASE_TIME_LIMIT - elapsed))

    st.markdown(build_svg_timer_html(remaining, paused=False), unsafe_allow_html=True)

    if 0 < remaining <= 5:
        tick_key = f"{st.session_state.q_index}_{remaining}"
        components.html(
            f"<script>try{{if(window.parent&&window.parent.__sqPlayTick)window.parent.__sqPlayTick({json.dumps(tick_key)});}}catch(e){{}}</script>",
            height=0,
        )

    if remaining <= 0:
        handle_answer_cb(None)
        st.rerun(scope="app")


# --- Main App ---
init_session()
warm_image_cache()
bootstrap_audio_engine_once()

if st.session_state.toast_msg:
    st.toast(st.session_state.toast_msg)
    st.session_state.toast_msg = None

# Single top-level container prevents Welcome/Quiz/Result DOM ghosting on screen transitions
screen_slot = st.empty()

with screen_slot.container():
    # ==========================================
    # PAGE 0: WELCOME / HOME SCREEN
    # ==========================================
    if st.session_state.screen == "welcome":
        st.markdown('<div class="sq-welcome-title">SINGAPORE QUEST</div>', unsafe_allow_html=True)
        st.markdown(build_progress_html(0), unsafe_allow_html=True)
        st.markdown("<div style='height:12px;'></div>", unsafe_allow_html=True)

        col_vis, col_info = st.columns([3, 2], gap="large")
        with col_vis:
            render_static_visual(0)

        with col_info:
            bells_uri = get_image_src("agent_bells.png")
            b1, b2 = st.columns([1, 2.6], gap="small")
            with b1:
                if bells_uri:
                    st.markdown(f'<img src="{bells_uri}" class="sq-bells-avatar" />', unsafe_allow_html=True)
            with b2:
                welcome_bubble = (
                    f"Eh hello! I am Agent BELLS lah. Answer {TOTAL_QUESTIONS} questions to bring this Singapore hawker stall to life—can or not?"
                    if is_singlish()
                    else f"Hi! I am Agent BELLS. Answer {TOTAL_QUESTIONS} questions to bring this Singapore hawker stall to life!"
                )
                st.markdown(f'<div class="sq-bells-bubble">{welcome_bubble}</div>', unsafe_allow_html=True)

            st.markdown(
                f"""
                ### How to Play
                * **{TOTAL_QUESTIONS} Questions**
                * **15 Seconds** per question
                * **Every Correct Answer** unlocks the next Hawker Centre stage
                * **3 Agent BELLS Lifelines:**
                  * ✂️ **50/50** — Removes 2 wrong answers
                  * 🎯 **Direct Answer** — Agent BELLS reveals the exact right answer
                  * 🔄 **Flip Question** — Swaps immediately for a fresh question
                """
            )

            # Button-style Language Selector aligned flush with START QUEST button
            lang_c1, lang_c2 = st.columns(2, gap="small")
            with lang_c1:
                st.button(
                    "🌐 English" if is_singlish() else "✅ English",
                    key="btn_lang_en",
                    type="secondary" if is_singlish() else "primary",
                    use_container_width=True,
                    on_click=set_language_cb,
                    args=("en",),
                )
            with lang_c2:
                st.button(
                    "✅ Singlish 🇸🇬" if is_singlish() else "🇸🇬 Singlish",
                    key="btn_lang_sg",
                    type="primary" if is_singlish() else "secondary",
                    use_container_width=True,
                    on_click=set_language_cb,
                    args=("sg",),
                )

            st.button(
                "🚀 START QUEST",
                type="primary",
                use_container_width=True,
                on_click=start_quest_cb,
            )

    # ==========================================
    # PAGE 1–8: ACTUAL GAMEPLAY (LOCKED PROPORTIONS + POLISHED CONSOLE)
    # ==========================================
    elif st.session_state.screen == "quiz":
        q_idx = st.session_state.q_index
        q_num = q_idx + 1
        current_q = st.session_state.questions[q_idx]
        q_id = current_q["id"]
        q_opts = get_q_options(current_q)

        # TOP VISUAL STAGE (alternating pulse class guarantees glow on EVERY correct answer)
        upgraded_now = st.session_state.get("stage_just_upgraded", False)
        pulse_cnt = st.session_state.get("upgrade_pulse_count", 0)
        render_gameplay_hero(st.session_state.visual_stage, upgraded=upgraded_now, pulse_count=pulse_cnt)
        st.session_state.stage_just_upgraded = False

        # Clear vertical gap pushing the entire quiz & lifelines strip comfortably below the visual
        st.markdown('<div class="sq-console-spacer"></div>', unsafe_allow_html=True)

        # BOTTOM FROSTED GLASSMORPHIC QUIZ & LIFELINES CONSOLE
        with st.container():
            st.markdown('<div class="sq-console-dock-marker" style="display:none;"></div>', unsafe_allow_html=True)
            col_timer, col_quiz, col_bells = st.columns([0.95, 3.25, 1.45], gap="medium")

            # Left: Q Counter + Live Draining SVG Timer + Score Pill
            with col_timer:
                st.markdown(f'<div class="sq-qnum">Q{q_num} / {TOTAL_QUESTIONS}</div>', unsafe_allow_html=True)
                if st.session_state.answer_locked:
                    st.markdown(build_svg_timer_html(0, paused=True), unsafe_allow_html=True)
                else:
                    countdown_timer()
                st.markdown(
                    f'<div class="sq-score-pill">Score: {st.session_state.score} / {TOTAL_QUESTIONS}</div>',
                    unsafe_allow_html=True,
                )

            # Center: High-Contrast Question Card + 2x2 Options Grid
            with col_quiz:
                q_text = html.escape(get_q_text(current_q))
                st.markdown(f'<div class="sq-question-card">{q_text}</div>', unsafe_allow_html=True)

                if st.session_state.direct_answer_shown:
                    c_key = current_q["correct"]
                    c_val = html.escape(q_opts[c_key])
                    direct_prefix = "🎯 Agent BELLS Lobang:" if is_singlish() else "🎯 Agent BELLS Direct Answer:"
                    st.markdown(
                        f'<div class="sq-direct-banner">{direct_prefix} Option {c_key} — {c_val}</div>',
                        unsafe_allow_html=True,
                    )

                opt_keys = ["A", "B", "C", "D"]
                r1c1, r1c2 = st.columns(2, gap="small")
                r2c1, r2c2 = st.columns(2, gap="small")
                slots = [r1c1, r1c2, r2c1, r2c2]

                for idx, opt_key in enumerate(opt_keys):
                    opt_val = q_opts[opt_key]
                    is_eliminated = opt_key in st.session_state.eliminated_options
                    is_direct_highlight = st.session_state.direct_answer_shown and (opt_key == current_q["correct"])
                    btn_disabled = st.session_state.answer_locked or is_eliminated

                    if is_eliminated:
                        label = f"~~{opt_key}. {opt_val}~~"
                    elif is_direct_highlight:
                        label = f"✅ {opt_key}. {opt_val}"
                    else:
                        label = f"{opt_key}. {opt_val}"

                    with slots[idx]:
                        st.button(
                            label,
                            key=f"q{q_num}_{q_id}_opt_{opt_key}",
                            type="primary" if is_direct_highlight else "secondary",
                            disabled=btn_disabled,
                            use_container_width=True,
                            on_click=handle_answer_cb,
                            args=(opt_key,),
                        )

                if st.session_state.answer_locked:
                    st.button(
                        "Continue Next Question ➡️",
                        key=f"fallback_next_{q_idx}_{q_id}",
                        type="primary",
                        use_container_width=True,
                        on_click=advance_to_next_question,
                        args=(q_idx,),
                    )

            # Right: BELLS Lifelines (dimmed completely when used) + Floating Agent BELLS Mascot
            with col_bells:
                st.markdown(
                    "<div style='text-align:center; color:#F6D365; font-weight:800; font-size:0.85rem; letter-spacing:1.2px; margin-top:2px; margin-bottom:4px;'>BELLS LIFELINES</div>",
                    unsafe_allow_html=True,
                )
                lf_col, bot_col = st.columns([1.35, 1.0], gap="small")

                with lf_col:
                    used_5050 = not st.session_state.lifelines["50_50"]
                    used_direct = not st.session_state.lifelines["direct_answer"]
                    used_flip = not st.session_state.lifelines["flip"]

                    st.button(
                        "~~✂️ 50/50~~" if used_5050 else "✂️ 50/50",
                        key=f"lf_5050_{q_num}_{q_id}",
                        disabled=used_5050 or st.session_state.answer_locked or st.session_state.direct_answer_shown,
                        use_container_width=True,
                        on_click=use_5050_cb,
                    )
                    st.button(
                        "~~🎯 Direct~~" if used_direct else "🎯 Direct",
                        key=f"lf_direct_{q_num}_{q_id}",
                        disabled=used_direct or st.session_state.answer_locked,
                        use_container_width=True,
                        on_click=use_direct_answer_cb,
                    )
                    st.button(
                        "~~🔄 Flip Q~~" if used_flip else "🔄 Flip Q",
                        key=f"lf_flip_{q_num}_{q_id}",
                        disabled=used_flip or st.session_state.answer_locked,
                        use_container_width=True,
                        on_click=use_flip_cb,
                    )

                with bot_col:
                    bells_uri = get_image_src("agent_bells.png")
                    if bells_uri:
                        st.markdown(f'<img src="{bells_uri}" class="sq-bells-avatar" style="margin-top:6px;" />', unsafe_allow_html=True)

        # Open Agent BELLS Modal ONLY on Wrong Answer or Timeout
        if st.session_state.answer_locked and st.session_state.last_outcome in ("wrong", "timeout"):
            show_bells_correction(
                current_q,
                q_idx,
                st.session_state.last_outcome,
                st.session_state.selected_option,
            )

    # ==========================================
    # FINAL RESULT SCREEN (Outer QR Preserved + Get Your Souvenir + Soft Winning Chime)
    # ==========================================
    elif st.session_state.screen == "result":
        score = st.session_state.score
        band_title, band_msg, band_style = get_result_band(score)
        lifelines_used = sum(1 for v in st.session_state.lifelines.values() if not v)

        st.markdown('<div class="sq-welcome-title">SINGAPORE QUEST COMPLETE!</div>', unsafe_allow_html=True)
        st.markdown(build_progress_html(st.session_state.visual_stage), unsafe_allow_html=True)
        st.markdown("<div style='height:12px;'></div>", unsafe_allow_html=True)

        col_vis, col_card = st.columns([2.7, 2.3], gap="large")
        with col_vis:
            render_static_visual(st.session_state.visual_stage)

            # 8-Step Visitor Progress Visual directly below the final Hawker Centre image
            st.markdown(
                f"<div style='color:#E8B84B; font-weight:700; font-size:0.9rem; margin-top:8px;'>📊 Your {TOTAL_QUESTIONS}-Question Journey (✓ Correct &nbsp;|&nbsp; ✕ Wrong &nbsp;|&nbsp; ⏱ Timeout)</div>",
                unsafe_allow_html=True,
            )
            st.markdown(build_journey_visual_html(st.session_state.question_history), unsafe_allow_html=True)

        with col_card:
            bells_uri = get_image_src("agent_bells.png")
            qr_uri = get_image_src("bells_qr.png")

            # Header + Metrics + Outer Scannable BELLS QR Code (kept as-is)
            top_left, top_qr = st.columns([2.2, 1.1], gap="small")
            with top_left:
                h1, h2 = st.columns([1, 2.4], gap="small")
                with h1:
                    if bells_uri:
                        st.markdown(f'<img src="{bells_uri}" class="sq-bells-avatar" />', unsafe_allow_html=True)
                with h2:
                    st.markdown("#### 🔔 Agent BELLS Result")
                    lang_tag = "Singlish 🇸🇬" if is_singlish() else "English"
                    st.caption(f"Mode: **{lang_tag}**  |  Lifelines Used: **{lifelines_used}/3**")

                m1, m2 = st.columns(2)
                m1.metric("Final Score", f"{score} / {TOTAL_QUESTIONS}")
                m2.metric("Hawker Stage", f"State {st.session_state.visual_stage} / {MAX_STAGE}")

            with top_qr:
                if qr_uri:
                    st.markdown(
                        f"""
                        <div style="text-align:center;">
                            <div class="sq-qr-box"><img src="{qr_uri}" alt="Scan for BELLS" /></div>
                            <div style="color:#E8B84B; font-size:0.75rem; font-weight:700; margin-top:4px;">Scan for bells.sg</div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )

            result_html = f"<strong>{html.escape(band_title)}</strong><br/><br/>{html.escape(band_msg)}"
            render_banner(band_style, result_html)

            # Two Post-Quiz Visitor Options: How This Game Was Built | Get Your Souvenir
            opt_c1, opt_c2 = st.columns(2, gap="small")
            with opt_c1:
                if st.button("⚙️ How This Game Was Built", use_container_width=True):
                    show_dev_workflow_dialog()
            with opt_c2:
                if st.button("🎁 Get Your Souvenir", use_container_width=True):
                    show_souvenir_dialog(
                        score=score,
                        stage=st.session_state.visual_stage,
                        history=st.session_state.question_history,
                        lifelines_used=lifelines_used,
                        band_title=band_title,
                        band_msg=band_msg,
                    )

            st.button(
                "🔄 RESET FOR NEXT VISITOR",
                type="primary",
                use_container_width=True,
                on_click=reset_booth_cb,
            )

# Sync persistent background audio & any queued sound effects only when mode/SFX changes
sync_audio_state(st.session_state.screen)
