# Desktop UI styling

- Use the shared typography and control size variables in `ui/app.css` for new or updated UI. Change the shared values when changing the overall scale.
- Use 16 px for labels, buttons, units such as seconds and times, and editable values. Use 14 px or larger for secondary text, 16 px for action names, 24 px for section headings, and 28 px for the main heading.
- Keep Duration and Wait labels, values, and units readable. Use dark text for editable settings and reserve enough width for the full number. Use tabular digits for timing values.
- Use a 44 px target for standalone icon buttons. Use at least 36 px for inputs embedded in timeline rows. Allow related controls to wrap together when needed instead of shrinking the type.
- Keep the mint palette and visible focus indicators. When changing layout or typography, check Compact, Standard, and Wide for clipped text, overlapping controls, and unwanted horizontal scrolling.
- Use familiar icons for space-constrained toolbar actions such as grouping, renaming, duplicating, and deleting. Give icon buttons a tooltip and an accessible name. Keep text on primary actions and where an icon alone would be ambiguous.
- Use Segoe UI throughout and the shared surface, text, mint, and danger color tokens. Keep distinct recording and playback indicator colors for state recognition.


# ClickReplay project conventions

- Use ClickReplay as the product name in the app, source labels, build outputs, and release materials. Use `click_replay.py` and `test_click_replay.py` for Python filenames. Remove obsolete MacroRecorder or MarcoRecorder filenames when they are no longer used.
- Keep one project root and one Git repository. Do not create separate public and private project copies.
- Keep a single version number in the UI, README, executable version metadata, and versioned release directory.
- Save user macros and settings in the `user_data` folder beside the app. Keep that folder in `.gitignore` so private recordings never enter commits or release archives.
- Place the Windows release files in `dist/{VERSIONNUMBER}/`, with `ClickReplay.exe` and `_internal` directly inside that version folder. Do not create a separate release ZIP. Keep `build/` ignored. Track the versioned `dist/{VERSIONNUMBER}/` release contents when preparing a release.
- Write README instructions for people downloading and using the app. Do not prioritize developer build instructions over the end-user guide. Include the maintainer-provided screenshot when available.
- Include the user's requested as-is disclaimer in the README.
