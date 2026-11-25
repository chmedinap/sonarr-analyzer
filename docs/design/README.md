# Handoff: Sonarr Analyzer — UI redesign (Direction C · "Dense console")

## Overview
Redesign of the Streamlit UI of `sonarr-analyzer` (v0.5). Goals: important info first, re-encode savings and disk runway as first-class metrics, no emoji, denser tables, clearer "run analysis" flow. Covers every page: Login, Dashboard, Analysis, History & forecast, Instances (Configuration), Scheduler, Users.

## About the design files
`Sonarr Analyzer UI.dc.html` is an **HTML design reference**, not production code. Open it in a browser (keep `support.js` next to it). A floating switcher at the bottom-left toggles directions A/B/C and light/dark — **implement C only**. Rebuild it in the existing app: **Python + Streamlit 1.65**, `app.py` and `sonarr_analyzer/ui/pages/*.py`, with native Streamlit components and a custom theme. Keep all business logic (`analysis.py`, `forecast.py`, `storage.py`, `scheduler.py`, `auth.py`) as is. The UI only presents data the backend already computes, except for the small additions listed under "Data additions".

## Fidelity
**High-fidelity for structure, hierarchy, copy and colors.** Spacing and sizes follow Streamlit's grid, so match them as closely as Streamlit allows and don't fight the framework. Where a detail can only be done with CSS (for example the joined metric strip), the cheap option is described below.

---

## Global

### Theme — `.streamlit/config.toml`
```toml
[theme]
base = "light"
primaryColor = "#2b63c6"
backgroundColor = "#ffffff"
secondaryBackgroundColor = "#f5f6f8"
textColor = "#1f2329"
borderColor = "#e2e5e9"
baseRadius = "0.5rem"
font = "'Source Sans 3', sans-serif"
codeFont = "'Source Code Pro', monospace"
showWidgetBorder = true

[theme.sidebar]
backgroundColor = "#f5f6f8"

# Dark variant (light/dark via Streamlit's theme picker or a second config):
# primaryColor="#78a8f3" backgroundColor="#0f1216" secondaryBackgroundColor="#161a20"
# textColor="#e6e8eb" borderColor="#2a3039"
```
Streamlit's default font is already Source Sans; you only need to set it explicitly if the theme keys above override it.

### Design tokens
| Token | Light | Dark | Use |
|---|---|---|---|
| bg | #ffffff | #0f1216 | page |
| bg2 | #f5f6f8 | #161a20 | sidebar, inputs |
| hd | #f7f8fa | #1a1f26 | table header |
| tx | #1f2329 | #e6e8eb | text |
| tx2 | #5f6772 | #9ba2ac | muted / labels |
| bd | #e2e5e9 | #2a3039 | borders |
| ac / acs | #2b63c6 / #e9f0fb | #78a8f3 / #1a2840 | primary / soft |
| pos / poss | #12784a / #e6f4ec | #58c792 / #13281f | savings, success |
| neg / negs | #c4352a / #fbeceb | #f07a6d / #2e1816 | growth, errors, outliers |
| warn / warns | #8f5b00 / #fbf1de | #e3a94e / #2d2312 | runway, locked, old codec |

**Color semantics:**
- Storage growth is red (`delta_color="inverse"`, as today).
- Freed space and savings are green.
- Disk runway and H.264 are amber.
- HEVC uses the primary color.

**Type:**
- Page title: 22px / 700.
- Section headings: 16px / 600.
- Body text: 14px.
- Tables: 13px.
- Metric labels: 13px, muted color.
- Metric values: 22px with tabular numerals.
- Captions: 12–13px.
- Codecs, instance names and file names use the monospace font.

**Spacing:**
- Main padding: 24px top, 28px sides.
- Gap between blocks: 16px.
- Table rows: 31–32px tall.
- Radius: 8px on containers, 6px on pills and small buttons.

**Icons:** Google Material Symbols Rounded via Streamlit's `:material/name:` syntax. **Remove all emoji** from titles, nav, tabs and buttons.

### Shell — `app.py`
Replace the `st.radio` navigation with `st.navigation` (sidebar position), grouped into sections:
```python
pg = st.navigation({
  "Library":    [st.Page(dashboard.render, title="Dashboard", icon=":material/space_dashboard:", url_path="dashboard", default=True),
                 st.Page(analysis.render,  title="Analysis",  icon=":material/query_stats:", url_path="analysis"),
                 st.Page(history.render,   title="History & forecast", icon=":material/timeline:", url_path="history")],
  "Automation": [st.Page(scheduler.render, title="Scheduler", icon=":material/schedule:", url_path="scheduler")],
  "Settings":   [st.Page(config.render,    title="Instances", icon=":material/dns:", url_path="instances"),
                 st.Page(users.render,     title="Users",     icon=":material/group:", url_path="users"),
                 st.Page(profile.render,   title="My profile", icon=":material/person:", url_path="profile")],
})
```
Sidebar, top to bottom:
1. Brand: `st.logo` or a small header reading "Sonarr Analyzer", with `v0.5.0` below as a muted monospace caption.
2. **Instance selector:** an `st.selectbox("Instance", ...)` that moves here from the Configuration page. It switches the active instance globally, with the same session clearing as today.
3. The navigation.
4. **"Last analysis" block**, shown as label/value rows in captions:
   - Date
   - Storage
   - "Since previous" (+156 GB in red)
   - Next run (from the scheduler)

   This replaces the current `st.metric` stack and the emoji captions.
5. Footer: the username plus a `:material/logout:` button that calls `session.logout()`.

---

## Screens

### 1. Login (`login.py`)
- Centered column about 400px wide (`st.columns([1,1.2,1])`). Primary-colored square icon (`monitoring`), the title "Sonarr Analyzer", and the caption "Sign in to analyse your library".
- `st.form` with a border containing Username, Password and a full-width primary button labelled **Sign in**.
- Under the form, a caption: "Accounts lock for 5 minutes after 5 failed attempts. Another user can reset your password to unlock it." Then `v0.5.0` in monospace.
- First-run setup uses the same layout with the title "Create the first account".

### 2. Dashboard (`dashboard.py`)
1. **Header row:**
   - Left: title "Dashboard" and the caption "Instance `home` · Last analysis 18 Oct 2026, 03:00 · full mode · scheduled daily".
   - Right: a secondary **History** button (`:material/history:`) and a primary **Run analysis** button (`:material/play_arrow:`) that both switch page via `st.switch_page`.
2. **Metric strip:** 7 metrics in one bordered row, as `st.columns(7)` inside a bordered `st.container`. Show `st.metric` without its own border and with a small delta:
   - Series 496 (+3)
   - Episodes 17,746 (+212)
   - Storage 8.79 TB (+156 GB, red)
   - Free disk 2.1 TB ("of 13.0 TB")
   - **Runway ~12 mo** ("Oct 2027", amber)
   - **Recoverable 1.24 TB** ("87 series", green)
   - Outliers 24 (+2, red)

   Optional: CSS dividers between the columns.
3. **Three tables side by side** (`st.columns(3)`). Each has a 16px/600 heading, and the first two have a right-aligned link button ("All 87 →" / "All 24 →") that jumps to the Analysis page with the savings tab selected.
   - **Top re-encode candidates:** Series, Codec, Size, Saving (green). Top 8.
   - **Outliers by MB/min:** Series, Codec, MB/min, Z (red). Top 8.
   - **Changes {prev} → {latest}:** Series, Status (pill), Δ Size. Pill colors:
     - New: primary
     - Grown: amber
     - Removed: green, because it frees space

   Use `st.dataframe(hide_index=True)` with `column_config`, at a height of about 8 rows.
4. **Bottom row, two columns:**
   - **Storage forecast:** a bordered container with the heading and "Disk full ≈ **Oct 2027** · +175 GB/mo". The Plotly chart is about 130px tall:
     - history: solid line in the primary color
     - forecast: dashed line
     - likely range: a band in the primary color at 12% opacity
     - capacity: a red dashed horizontal line
     - no axis titles
   - **Schedules:** a compact table with one row per instance (name in monospace, frequency, "Next …", status pill: Healthy green / Failed red / Paused grey). "Manage →" links to Scheduler.
- **Empty state** (no analyses yet): an `st.info` with a primary button "Run first analysis".

### 3. Analysis (`analysis.py`)
1. Title "Analysis", plus the caption "Scan `home` · {url} · API key ••••{last4}". This replaces the "Current Configuration" expander.
2. **Run panel** (bordered container), one row, left to right:
   - Mode: `st.segmented_control(["Full","Fast"])`.
   - A mode description that changes with the selection:
     - Full: "Every episode file: codec, runtime, MB/min, re-encode estimates and per-episode detail. ~13 s for 500 series."
     - Fast: "Series totals only, one request (~1 s). Tracks growth; no codec, outliers use MB/episode."
   - `st.toggle("Save to history", True)`.
   - `st.popover("Options", icon=":material/tune:")` containing the existing advanced options: metric, z threshold, absolute threshold, workers, timeout.
   - Primary **Run analysis** button.

   Below the row, a monospace caption that summarises the options: "outlier metric: auto (MB/min) · z ≥ 2.0 · 8 parallel requests · timeout 30 s".
   - **While running:** `st.status("Analysing library…")` with an `st.progress` bar and the label "312/496 · Firefly", driven by the existing `progress_cb`.
   - **When done:** one green success line: "Complete · 496 series, 17,746 files in 13 s · saved to history". Put failed-series warnings and URL warnings directly below it. Replace the current three separate `st.success` calls with this one line.
3. **Metric strip:** the same 7 metrics as the dashboard.
4. **Tabs, in this order:** `Savings & outliers` | `Series` | `Charts` | `Episodes`.
   - **Savings & outliers** (the default tab):
     - Three summary blocks:
       - Green tinted "Recoverable by re-encoding — 1.24 TB — 87 series · H.264 or older → HEVC".
       - "From outliers only — 109 GB — 18 of 24 outliers are in older codecs".
       - "Extends disk runway by ~7 months — Oct 2027 → May 2028". Compute this as savings ÷ forecast slope.
     - **Re-encode candidates:** heading plus a secondary "Download CSV" button (`:material/download:`) on the right. Dataframe columns: Series, Codec, Quality, Size, MB/min, Target MB/min, **Potential saving** as a `ProgressColumn` (green, max = largest saving, format "%.1f GB"). Below it, the existing "conservative estimate" caption.
     - **Outliers:** heading "Outliers · 24 series above z 2.0 in MB/min". One dataframe replaces the per-series expanders. Columns:
       - Series
       - MB/min
       - × avg
       - Z (red)
       - Kind: a pill, either **Old codec** (amber) or **High bitrate** (grey, for HEVC/AV1)
       - Why: either "Re-encode to HEVC frees ~X GB" or "Already HEVC — shrinking costs quality"
   - **Series:**
     - Filter row: search input with a search icon, Quality and Codec multiselects, and an `st.toggle("Outliers only")`.
     - Caption "Showing N of 496 series · sorted by z-score".
     - Dataframe columns: Series, Quality, Codec, Episodes, Size (GB), Avg MB, MB/min, Z, and Outlier as a red `error` icon (or a `CheckboxColumn`).
   - **Charts:**
     - Left: horizontal bars of the top series by MB/min. Outliers are `neg` (#c4352a), the rest `ac` (#2b63c6), with a legend.
     - Right: "Storage by codec" as one horizontal 100% stacked bar (H.264 amber, HEVC primary, AV1 green, Other grey) with a small table below (codec, series count, TB, %). This replaces the pies.
   - **Episodes:** series selectbox, three inline values (Episodes, Avg size, Total), then a file table (File in monospace, Season, Quality, Codec, Min, Size MB, MB/min). The existing bar chart is optional.

### 4. History & forecast (`history.py`)
- Title "History", plus the caption "14 saved analyses for `home` · {first} – {last}". Remove the "Found N historical analyses" success box.
- **Tabs, in this order:** `Forecast` | `All analyses` | `Compare` | `Series trends` | `Codec & quality`.
  - **Forecast** (the default tab):
    - Metric strip:
      - Disk full ≈ Oct 2027, in red ("likely Aug 2027 – Jan 2028")
      - Growth +175 GB/mo ("linear trend · R² 0.98")
      - Free now 2.1 TB ("of 13.0 TB library disks")
      - **With re-encoding ≈ May 2028**, in green
    - Bordered chart about 240px tall with a legend (Library size / Trend / Likely range / Capacity), a vertical "today" line and y labels in TB.
    - "Custom capacity (TB)" `st.number_input` at the top right of the chart card.
  - **All analyses:** one dataframe with Date, Mode (Full/Fast), Series, Episodes, Storage, Δ Storage (red when positive), Outliers ("—" for fast runs) and Source ("Scheduled" or "Manual · {user}"). Drop the separate evolution charts, since the Forecast tab covers them.
  - **Compare:** From → To selectboxes in one row, a 4-metric strip (New series, Removed, Net storage in red, Episodes), then the changes dataframe with status pills. Keep the CSV download.
  - **Series trends:** series selectbox, then three small line charts side by side (Total size, Episodes, Avg MB/episode), each with its current value at the top right.
  - **Codec & quality:** one 100% stacked bar per analysis date (codec shares) with the total TB on the right. Caption: "Codec data comes from full analyses only (v0.5+). Fast runs are skipped." Add a segmented control Codec/Quality to switch the grouping.

### 5. Instances (`config.py`)
- Title "Instances", caption "Sonarr servers you analyse. History and schedules are kept per instance."
- **Instances table** (row height about 40px). Columns:
  - Name (bold, with an "Active" pill)
  - URL (monospace)
  - API key ("••••" + last 4)
  - Status pill: Connected (green) / Unreachable (red), from the last connection test
  - Last analysis
  - Actions: "Set active" (hidden for the active instance), "Test", edit icon, delete icon (red)

  In Streamlit this is one `st.container` row per instance built from `st.columns`, or a dataframe with single-row selection plus an action bar.
- **Add instance** (bordered `st.form`, about 760px max width):
  - Name (placeholder "e.g. anime").
  - Sonarr URL (placeholder "http://192.168.1.10:8989").
  - API key: a password field with the placeholder "Settings → General → Security".
  - Buttons: primary **Save instance**, secondary **Test connection**.
  - Caption with a lock icon: "Encrypted at rest (Fernet)".
- Deleting asks for confirmation through `st.dialog` and states that history is kept.

### 6. Scheduler (`scheduler.py`)
One bordered card per instance (padding 12px 16px, gap 10px).
- **Header row:** instance name (monospace), status pill (Healthy / Failed / Paused), a spacer, then the buttons **Run now** (`play_arrow`) and **Pause** (`pause`) or **Resume** (`play_circle`).
- **Detail row:**
  - "Every" as `st.segmented_control(["1 h","6 h","12 h","1 d","2 d","3 d","7 d"])`, saved when changed.
  - Mode.
  - Next run.
  - Last run, as "Today 03:00 · success · 13 s".
- **Failed:** a red `st.error` line with the error and "It will try again at the next run instead of retrying now."
- Page caption: "Analyses run in the background, even with the app closed. Results are saved to history."

### 7. Users (`users.py`)
- Header: title "Users", caption "Everyone manages their own instances, history and schedules.", and a primary **Add user** button on the right that opens an `st.dialog` form (username ≥3, password ≥8).
- Table (row height about 40px). Columns:
  - User: initial avatar, username, and a muted "(you)" on your own row
  - Status pill: Active (green) / Locked · N min (amber) / Disabled (grey)
  - Created
  - Last login
  - Actions: **Reset password**, **Disable** / **Enable**, and a delete icon. Your own row has no actions.
- Footer caption about lockout and about deleting a user, with the "Keep their analysis history" option inside the delete dialog.

---

## Interactions & state
- Use `st.session_state` keys as today. In addition:
  - Reading the active instance from the sidebar selectbox.
  - `analysis_tab` and `history_tab`, so links such as "All 87 →" can open a specific tab. Use the `key` on `st.tabs` if it is available, otherwise a `st.segmented_control` styled as tabs.
- Links from the dashboard use `st.switch_page` and set the target tab first.
- During a run, show live progress through `st.status` and `st.progress`. Disable the Run button while it runs.
- Keep every existing behaviour: session clearing on logout or instance switch, lockouts, forecast logic, CSV exports.

## Data additions (small)
- **Runway in months and full date:** taken from `forecast.py`, which already estimates when free space runs out.
- **Runway "with re-encoding":** compute the same date with capacity + total savings.
- **Recoverable total and candidate count:** the sum of `potential_savings_gb >= 1` from `estimate_savings`. Store it in the summary so the dashboard does not need the live analysis.
- **Next run:** taken from the scheduler table for the sidebar and the dashboard.
- **Instance status:** the result of the last connection test, stored with the instance.

## Assets
No images. Icons are Material Symbols Rounded (built into Streamlit via `:material/…:`). Fonts are Source Sans 3 and Source Code Pro (Google Fonts, both Streamlit defaults).

## Files
- `Sonarr Analyzer UI.dc.html`: the interactive prototype (direction C is the default; light/dark via the bottom-left switcher). Open it with `support.js` in the same folder.
- `support.js`: the runtime for the prototype.
