# Singapore Quest — Prototype v4 (Offline Streamlit Edition)

## What's Updated in v4
1. **Page 0 (Home Page) Fixes:**
   - Hid Streamlit's default top header bar so the **SINGAPORE QUEST** title is never cut off.
   - Removed Easy/Medium/Hard breakdown from "How to Play" (now simply **10 Questions**).
   - Removed the final "Wrong answers..." bullet point from "How to Play".
   - Removed the redundant `State 0` caption below the visual.
2. **Zero-Scroll 3/4 + 1/4 Gameplay Layout:**
   - Top ~3/4 is the full-width Hawker Centre visual with **SINGAPORE QUEST** and the 10-segment progress bar overlaid at the top (matching your reference mockup).
   - Bottom ~1/4 is the compact 3-column quiz console (Timer | Question & 2x2 Options | Lifelines & Agent BELLS), sized to fit on screen without scrolling.
3. **Lag Eliminated & Instant Flip Question:**
   - Switched all buttons to single-rerun `on_click` callbacks (eliminating double-reruns) and cached all optimized JPEG visuals in memory (`@st.cache_data`).
   - Clicking **Flip Q** swaps the question immediately in a single pass and resets the 15s timer.
4. **Auto-Advance on Right Answer:**
   - Answering correctly immediately upgrades the Hawker Centre visual and moves straight to the next question without requiring a "Continue" click.
   - Answering wrong or timing out still opens the **Agent BELLS — Quick Fact Check** pop-up with the explanation and **Continue Next Question** button.

## How to Run on Localhost (Offline)
```bash
cd singapore_quest
streamlit run app.py --browser.gatherUsageStats false
```
Or double-click `run_offline.bat` on Windows.
