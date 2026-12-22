# EasyCrawl

EasyCrawl turns a credit list into scrolling end titles for Windows and Apple silicon Macs. Edit credits beside a live preview, compare revisions, arrange logos and export a movie, a PNG sequence or a PDF proof.

**[Download the latest release](https://github.com/RJ2320/easycrawl/releases/latest)** · **[Download the Excel template](https://github.com/RJ2320/easycrawl/raw/main/examples/EasyCrawl-template.xlsx)** · [What's new](CHANGELOG.md)

## Install or update

| Platform | Download from the release page | Install |
| --- | --- | --- |
| Windows x64 | `EasyCrawl-Setup-…-windows.exe` | Run Setup, then open EasyCrawl from the Start menu. Run a newer installer to upgrade in place. |
| Mac with Apple silicon | `EasyCrawl-…-mac.dmg` | Open the disk image and drag EasyCrawl into Applications. Replace the previous copy when updating. |

Installed apps check for stable releases at startup. Starting with **v0.3.26**, choose **Help → Update EasyCrawl…** to check for a newer release. Confirm the download and EasyCrawl verifies the installer, prompts you to save unsaved work, then closes for installation and restarts. On Mac, keep EasyCrawl.app in a writable Applications folder. **Upgrading from v0.3.25 or earlier?** The update button still opens a browser for this upgrade. Save your project, close the app and install the download as shown above. The source ZIP is for developers.

Python and FFmpeg come with the installers. Install your project fonts separately. Mac builds are not notarized. If macOS blocks the first launch, check **System Settings → Privacy & Security** for the option to open the app.

## Optional local assistant

Use the same EasyCrawl download for your platform whether you want AI or not. On Windows x64 and Apple silicon Macs, choose **Install assistant** on first launch for local chat and visual review, or **Skip for now** to use the full editor without AI. You can install later in **Edit → Preferences**.

The separate Gemma 4 12B download takes about 7.33 GB including the engine. Choose a storage folder and keep working while it downloads. To resume, choose the same folder. Existing Qwen users can continue using their installation or install Gemma from Preferences. Installing Gemma keeps your Qwen files.

Open **Assistant** to ask about the live sheet. Press Enter to send, Shift+Enter for a new line or Escape to stop a reply. Use the paperclip, drop a credit file or paste a screenshot with Ctrl+V. Add a prompt if you like, then press Send. For Word files, choose **Review one by one** to apply or skip each change. During review, ask a follow-up such as “Who would be removed?” or “Keep the sound editors.” Use **Exact changes** to check the proposed result. **Apply** holds the preview on the updated credit. **Verified** means the spreadsheet and the rebuilt crawl use the approved rows. Check the layout visually, then choose **Next**. The assistant prepares the next explanation in the background. **Skip** advances immediately. **Ask Gemma** can flag ambiguous edits and skipped notes. **Differences** shows the full text comparison. Use **Include frame** to send the current crawl frame explicitly. The assistant can also request a frame for a visual question. Check proposed edits before applying them. Click a cell reference to locate it.

Chat runs locally. Saved projects keep up to 25 conversations or 512 KB of text on this computer, keyed to the project path. Attachments are temporary. Use **History** to reopen or delete a chat. Preferences controls how long the model stays loaded and lets you free its memory immediately. CPU fallback can be slower.

## Try a sample spreadsheet

Open the [Excel template](examples/EasyCrawl-template.xlsx) with **File → Import credit file…**. It contains only fictional credits. The worksheet is named **Crawl**. Leave column A empty and start with the first actual credit or heading in row 1. The labels across this table are a guide and don't go in the sheet.

| Row | B · Role or character | C · Centered heading | D · Name |
| ---: | ---: | :---: | :--- |
| 1 | | **CAST** | |
| 2 | The Pilot | | Lina Vale |
| 3 | The Navigator | | Remy Quill |
| 4 | | | |
| 5 | | **CREW** | |
| 6 | Director | | Jules Fen |
| 7 | Editor | | Mira Hart |
| 8 | Camera Assistants | | Robin Lake |
| 9 | | | Ari Moss |

Put a heading by itself in C. Pair a role in B with a name in D. For a second person sharing the same role, leave B blank on the next row, as in row 9. A blank row separates groups. Keep production notes on a separate worksheet.

## Make your first crawl

1. **Import.** Choose **File → Import credit file…** for Excel, CSV, TSV, text, Numbers, Word (.docx) or a PDF with selectable text. For a linked spreadsheet, choose **File → Import Google Sheet…**. To resume a saved crawl, choose **File → Open Project…**.
2. **Check the columns.** Use **File → Import Options…** to select the worksheet, role, heading and name columns and first credit row. Review Word and PDF line breaks carefully. Scanned pages need OCR first.
3. **Save a project.** Choose **File → Save Project**. EasyCrawl keeps edits and layout in a `.crawl.json` file and leaves the source sheet intact.
4. **Format the credits.** Use the **Credits** and **Logos** tabs on the left. Choose **Look**, **Timing** or **Export settings** above the viewer. Click a credit to check its position in the crawl.
5. **Review and deliver.** Under **File → Export**, choose **Current frame (PNG or JPEG)…** for a style sample, **Review PDF…** for a whole crawl or one section, or **Review and export movie…** to check the output and warnings before rendering.

## Edit credits and typography

Select rows in **Credits** and open **Layout** to mark a section heading, music, legal text, a logo block or special thanks. Mark separate lists independently. In **Special thanks…**, choose the reading order and column layout. Equal columns line up across sections. Compact columns fit the longest names. Use the role/name option for two columns facing the center gap.

Use **Look** to change fonts and colors across the project or adjust a single style. When changing the family, check the selected weights and the small caps option. Use cell formatting for exceptions such as bold, alignment, color or no wrapping. Check the safe guides after disabling wrapping. Undo and redo follow the active editing area, so you can audition a font in Look without undoing a credit edit.

| Action | Windows shortcut |
| --- | --- |
| Edit a cell | Enter, F2 or double-click |
| Add a line inside a cell | Alt+Enter |
| Find text | Ctrl+F |
| Jump to a section | Ctrl+J |
| Play or pause in the preview | Space |
| Step one frame in the preview | Left or right arrow with no logo selected |

## Review a revision

For a new file, open the saved project and choose **File → Update from Revised Sheet…** (Ctrl+U). For a linked sheet, use the refresh button beside the source information or **File → Google Sheet → Refresh from Google Sheet** (Ctrl+Shift+U).

Check each proposed change against the surrounding credits and crawl preview. Apply or reject it to advance. Green marks applied changes and red marks rejected ones. A unique name moving within a column can appear as one move. Check ambiguous matches separately. EasyCrawl takes a snapshot before applying revisions. **File → Version Snapshots…** lets you revisit saved milestones.

Google Sheets import requires a link the app can read without signing in. For a restricted sheet, import an authorized Excel copy. Under **File → Google Sheet**, watching checks for changes. Automatic application is a separate choice. **Google Sheet is master for credit text** includes previously skipped differences and capitalization. With automatic application enabled, master mode can replace local text edits. Leave automatic application off to review changes first.

## Arrange and recolor logos

In **Credits**, click one logo in the preview to open a floating inspector. Drag its title bar to move it without shifting the preview. Click away or start playback to hide it. In **Logos**, the controls stay docked above the viewer.

1. Select the desired cells in Credits and choose **Layout → Logo block…**. Open **Logos**, choose the block and use **Add logo** or **Logo library**. Save reusable artwork in **My logos**. EPS conversion requires [Ghostscript](https://ghostscript.com/releases/gsdnld.html).
2. Switch between **See in crawl** and **Arrange logos**. Set the default height and balance on Logos. Under **Layout**, use **Custom rows** to vary the number of logos per row. For example, `3, 2` puts five logos in two rows.
3. Click once to select, then drag to move or use the corner handle to resize. Arrow keys nudge by one pixel and Shift increases the step to ten. Shift-click to select several logos. Use **Set gap** or **Center pair** for two, and **Distribute** for three or more. The positioning grid and guides stay out of exports.
4. Use **Crop** for unwanted edges. For a dark logo on white, try **Invert light/dark** first. **Auto** samples the background corners. Use **Clean background** to darken a gray box and **Brighten logo** to lift dim artwork. **Advanced levels** gives exact black and white points.
5. Choose **Original**, **Grayscale** or **Solid color**. Solid color defaults to white and uses the silhouette for transparent artwork. **Reset appearance** keeps the crop, size and position. To reset placement separately, use **Advanced levels → Reset size and position**.

## Timing, export and handoff

- In **Timing**, set the delivery frame rate. **Fit runtime** chooses a whole-pixel speed and adjusts flexible spacing. **Manual speed** lets you set pixels per frame and see the resulting duration.
- In **Export settings**, choose a destination, filename and codec. Use ProRes 4444 or a PNG sequence for alpha. Date and version options help keep successive exports separate. The text report is optional.
- Use **Export → Check a Rendered Movie…** to check motion and **Export → Export Credits as CSV…** for a text handoff.
- Under **File → Project files**, use **Collect Files into Project Folder** before moving a project. Keep its assets folder with the project. Use **Relink Missing Files…** to reconnect missing artwork or sources. Install the same fonts on the receiving computer.
- When upgrading an older project, check the compatibility notice. On the first save over an older file, EasyCrawl keeps the original under **Compatibility backups**.

## Run from source

The release workflow uses Python 3.12. From the repository root, create a virtual environment and install the desktop and test dependencies.

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[ui,dev]"
.\.venv\Scripts\python.exe -m crawl.ui
```

**macOS or Linux**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[ui,dev]"
.venv/bin/python -m crawl.ui
```

Install FFmpeg and ffprobe on your PATH for movie export and verification. The [development guide](HANDOFF.md) covers the codebase. The longer sample CSV intentionally includes issues for testing.

### Command line

```bash
.venv/bin/crawl lint   examples/sample_crawl.csv
.venv/bin/crawl fit    examples/sample_crawl.csv --runtime 3:30 --fps 23.976
.venv/bin/crawl render examples/sample_crawl.csv --runtime 3:30 --out render/ --look examples/sample.look.json
.venv/bin/crawl render examples/sample.crawl.json --codec prores4444 --alpha
.venv/bin/crawl render examples/sample.crawl.json --fusion
.venv/bin/crawl fonts  helvetica
```

`render` writes `<name>.mov` (or `.mp4` / a PNG folder) and can include a text report when enabled in the project. With `--fusion` it also writes:

| File | What |
|---|---|
| `<name>_p01.png …` | content-only panels, no black padding, each under the 16,384 px GPU texture limit, cut only between groups |
| `<name>.comp` | full composition for Fusion Studio |
| `<name>.setting` | the node tree alone — paste into a Resolve Fusion page |

## If the crawl seems to stutter

Check the rendered file with the following command.

```bash
.venv/bin/crawl verify render/crawl.mov
```

(or **Export → Check a Rendered Movie…**). It decodes the movie and reports the real displacement
between every pair of frames and the spacing of their timestamps. `CLEAN` means every frame moves
the same whole number of pixels; a repeated or dropped frame shows up as a 0 px or double step.

A clean file can still look juddery on playback, for reasons outside the file:

- **Display refresh.** 23.976 fps doesn't divide into 60 Hz, so each frame is held for 2 then 3
  refreshes alternately. Scrolling text is the most sensitive thing there is to this. Use a refresh rate that is an exact multiple of the delivery frame rate.
- **Player scaling.** A window that isn't at 100 % turns an 8 px step into a fractional number of
  screen pixels, which shimmers.
- **24 fps itself.** Sharp text moving several pixels per frame with no motion blur strobes a
  little even on a perfect display. Slower is smoother: fewer pixels per frame means a longer
  runtime or less content.

## How the Fusion comp works (optional)

One Loader per panel, merged over a black Background. Each Merge's Center is an expression
of `time`, not a keyframe:

```
Point(0.5, ((time - head) * speed - (panel_top + panel_height / 2)) / frame_height)
```

The top of the content starts just below the frame and moves `speed` whole pixels per frame;
panel tops and heights are kept even so the foreground always lands on whole pixels and never
resamples. No Text+ nodes, so Fusion stays fast.

For HDR/PQ deliveries render `luma16` and set the white level in the comp (e.g. ~203 nits)
rather than relying on 1.0.

## Code layout

```
crawl/
  model.py    blocks: Header, RolePair, ListBlock, Logo, Legal → Group → Crawl
  ingest.py   sheet → model
  lint.py     findings for a human
  look.py     house style (JSON)
  fonts.py    installed-font scan, "Family:Style" → file
  text.py     metrics, tracking, wrapping
  timing.py   runtime ↔ integer speed ↔ spacing scale
  layout.py   baselines, column balancing, panel breaks
  render.py   draw a slice of the layout to an image
  export.py   tall master strip → ffmpeg → ProRes / H.264 / PNG sequence
  logos.py    ink-box trimming and balanced sizing for logo rows
  changes.py  three-way merge of a revised sheet into a built crawl
  verify.py   measure per-frame motion in a rendered movie
  fusion.py   optional .comp / .setting emitter
  project.py  Project (sheet + look + timing + output) and the prepare/render pipeline
  cli.py
  tools.py    where ffmpeg/ffprobe are (bundled, PATH, or imageio-ffmpeg)
  ui/         PySide6 app (theme.py holds the palette and stylesheet)
packaging/    PyInstaller spec, icon and ffmpeg fetcher; .github/workflows/build.yml builds releases
```

`examples/sample_crawl.csv` is a fictional sheet with the template's structure and its known
data problems, used by the tests. `examples/sample.look.json` and
`examples/sample.crawl.json` demonstrate a generic look and saved project.

```bash
.venv/bin/python -m pytest
```

## Building distribution installers

After the PyInstaller build, compile `packaging/windows-installer.iss` with Inno Setup,
passing `/DAppVersion=<version>`. The installer is written under `dist/installer/`.
The release workflow builds the Windows setup executable and the Mac drag-to-Applications
disk image automatically on version tags. Mac builds currently target Apple silicon.

EasyCrawl source is licensed under [Apache 2.0](LICENSE). Bundled third-party components retain their own licenses.
