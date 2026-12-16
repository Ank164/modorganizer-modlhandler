# Nexus Author Metadata

An MO2 2.5.3 / PyQt6 plugin for updating authors on installed mods.

Version 1.9 makes automatic lookups reuse this plugin's existing saved Dwemer
session, just as manual author lookup already did. It never imports cookies
from another browser, creates a new sign-in session automatically, or opens a
login window automatically. If the saved session has expired, use the existing
**Sign in to Dwemer…** action yourself and enable NSFW in your Dwemer settings.
Automatic and manual session requests are serialized so concurrent lookups do
not reject one another as "already fetching".

Discovery now tries bounded individual words after full-title searches fail.
A broad/paginated keyword query is ignored; it no longer vetoes a separate
narrow query whose file cards contain a unique exact archive match. No result
from an unexamined broad search is accepted as identity evidence. Creator
credits written as plain text inside the actual **Created by** section are
supported, in addition to known-author links. Uploader/description text is
still excluded. A missing public search result is not proof a mod is absent;
hidden pages may require a valid plugin session.

Version 1.8.3 adds a second discovery pass when full title/archive searches find
no matching file. It normalizes installed-name punctuation and removes generic
prefixes such as BDOR/DM/SE, then searches a distinctive archive-name keyword.
Every result still requires the full archive filename to match exactly. An
already verified page never triggers a search for other pages. Previously
examined pages are not counted again as duplicate file matches.

Version 1.8.2 preserves known authors across reinstalls. MO2 normally copies the
download sidecar's author into the installed mod unconditionally, including a
blank author. Successful lookups now synchronize the archive author too. The
same plugin observes MO2's installation lifecycle to seed a missing sidecar
author before installation and restore a blank installed author afterward if
necessary. It never replaces a nonblank author during automatic preservation.
Manual author updates synchronize the explicitly chosen author to the sidecar.
The observer reports no supported archives and does not handle installation or
interfere with the selected FOMOD/BAIN/manual installer. A canceled installation
does not trigger an author restoration.

Version 1.8 enables MO2's native **Visit on dwemermods.com** right-click entry
for verified Dwemer pages by saving both `url` and `hasCustomURL=true`.
An existing non-Dwemer website is retained in `dwemerOriginalURL` when replaced.
The verified page is also stored separately as `dwemerModURL`.

For Dwemer-only mods (no positive Nexus ID), the plugin neutralizes the Nexus
file-status flag and clears cached `newestVersion`/`ignoredVersion` values.
MO2 treats a missing/zero Nexus file status as an inactive file and displays an
update icon even when no newer version has been found. Clearing that false
indicator does **not** mean the mod is current. `dwemerUpdateStatus=not-checked`
records that no real Dwemer update check has occurred. MO2's native update
checking remains Nexus-only. A fallback version of 1.0 is not a verified
installed version and cannot establish that an update exists. New fallback
versions record `dwemerVersionSource=fallback`; published versions record
`published`. Mods with positive Nexus IDs retain their Nexus update metadata.

Version 1.7 adds automatic Dwemer download metadata inside this existing plugin.
Version 1.7.1 also recognizes older `/downloads/mod/ID/file` and
`/downloads/additional/ID/file` download links. Main-file links use their mod ID
to verify the file directly; additional-file IDs are never mistaken for mod IDs.
Installation paths retained from an old downloads directory can resolve to the
same archive's existing sidecar in the current downloads directory.
After restarting MO2, completing a Dwemer download or installing a Dwemer archive
starts an asynchronous public-page lookup. It writes the exact file's version and
creator into the archive's `.meta`, then fills missing installed-mod metadata.
An MO2-generated date version is replaced with the matched file version. Existing
authors, manually set versions, unrelated settings and Nexus metadata are preserved.
It does not register another protocol handler or open/control a browser.

Archive lookups now require a unique file-card match, including the extension and
all version/body/patch tokens. Mod-title matches only discover candidate pages.
Duplicate archive names, paginated searches, inaccessible pages and missing
credits never justify an automatic author assignment. Filename punctuation and
case are normalized for Dwemer's CDN filenames. Years in the middle of names
are retained. Only **Created by** supplies an author; uploader, description text
and `[Author]` filename guesses are not substituted. A version can be saved even
when Dwemer has no creator credit. As requested, unresolved Dwemer versions default to **1.0**, including failed
lookups and optional files without a published version. Empty versions and MO2
date placeholders (including localized slash dates) are replaced. Existing
non-date versions are preserved; no author is inferred from a failed lookup. Without a saved session, automatic lookups use public pages; hidden/NSFW
content may remain unresolved. Failures are logged in MO2, without signed URLs.

No old downloads or installed mods are scanned automatically. Installing an
existing Dwemer download triggers the same lookup. For manual author updates,
an available archive filename is also verified against the file cards before
accepting the page. Without an archive, title searches require a page choice.

Copy `nexus_author_metadata.py` and the `nexus_author_support` folder into your
MO2 `plugins` folder.

Optional Dwemer sign-in: right-click a mod and choose **Sign in to Dwemer…**.
A separate browser window opens on Dwemer's actual login page. Sign in there,
enable NSFW in your Dwemer profile settings if needed, and close the window.
Author updates will then use that browser session, including across MO2 restarts.
To sign out, reopen that window and use Dwemer's own logout control.

The optional browser needs the Windows Python launcher with Python 3.12 and
PyQt6-WebEngine bindings matching MO2's PyQt6/Qt versions. For this installation
(PyQt6 6.11.0 / Qt 6.11.1), the bindings are PyQt6-WebEngine 6.11.0. The browser
runs separately so MO2's application startup and Qt libraries are not modified.
It stores its browser profile under `plugins/data/nexus_author_metadata/dwemer-browser`.
Passwords and login cookies are not sent to the author plugin or written to its
settings/reports. Keep this browser profile private; it contains your login session.
No sign-in is required to continue using public Dwemer pages.

Restart MO2, select multiple installed mods in the left pane using Ctrl or Shift,
then right-click and choose **Update authors from Nexus / Dwemer**.

If any selected mods already have an author, an **Overwrite / Cancel** box appears
before lookups begin. Expand its details to see the mods and current authors.
**Overwrite** allows those authors to be replaced as part of this batch; **Cancel**
(also the default, Escape, or closing the box) stops the entire selection without
changes. If no selected mods have authors, this confirmation is not shown.

Uses MO2's existing Nexus login. Retrieves author fields from Nexus's
author value; the uploader is a separate field and is not substituted. Unresolved
mods are then checked on Dwemer Mods before manual entry is offered.

Dwemer lookups use a saved `url`, `website`, or `customURL` pointing to a Dwemer
mod page when available. Otherwise, the plugin searches using the installed mod
name and the archive filename from `installationFile`, if present. Automatic
name searches support Skyrim SE/VR; saved Dwemer links work independently of the
game. When an archive is available, its full filename must uniquely match a file card
on a candidate page before accepting creator metadata. Without an archive,
search results open a picker with **Enter author manually** as the default choice;
Cancel cancels the batch. Automatic archive lookups skip incomplete/paginated
searches and inspect at most 12 candidate pages. Manual title searches list up
to 20 candidates.

Dwemer author values come from **Created by**, never **Uploaded by** or the
page's structured metadata. Without the optional sign-in, searches use public
pages, so content hidden from anonymous visitors cannot be found. With sign-in,
searches load in the helper's actual browser session and honor your Dwemer
account's content settings. An expired login or disabled NSFW setting can still
hide results; reopen **Sign in to Dwemer…** to check your account.
Requests run asynchronously with timeouts, a short delay and a cache for the
current batch. Access/rate-limit or connection errors stop further Dwemer
requests in that batch and leave unresolved mods for manual entry. Search sends
the selected mod names and archive-derived search terms to Dwemer Mods.

If neither source supplies an author, a box shows the mod name and lookup
problem so you can enter the author manually. **OK** applies it to the current mod and
asks for the next one. **All** applies that author to the current mod and all
remaining unresolved mods without more prompts. Authors entered with earlier OK
clicks are kept. Leave the author blank and press **OK** to skip that mod and
continue without discarding successful lookups or earlier entries. This leaves
the mod's metadata unchanged, including any existing author. **All** requires a
nonblank author. **Cancel** (or closing the box) cancels the entire batch without
saving, including earlier entries and fetched results. Existing authors are replaced only after the initial
overwrite confirmation. No mod contents are edited.

Nexus requests run sequentially, one per distinct game/mod ID. A login/access/rate-limit
error or timeout stops further Nexus lookups, then Dwemer lookups begin.
Cancelling the fetching progress window discards the entire batch
without opening manual-entry boxes. Completion is silent; reports record outcomes.

Before writing, the plugin waits for any already-running MO2 refresh. Each metadata
file is edited with Qt's own INI codec, verified and replaced atomically. If a mod
folder has no `meta.ini`, the plugin creates it when saving the author. It will
not replace a file created by another process during that save.
MO2 refreshes once afterward if any authors changed. Unrelated INI values are preserved, though Qt can
normalize formatting. Each author is checked against its initial value immediately
before writing; a value changed during the batch is preserved and reported instead
of being overwritten. Unchanged author values do not trigger a write.

Reports are under `plugins\data\nexus_author_metadata\<run>`.
No metadata backups are created.

Offline verification: set `MO2_DIR` to your MO2 installation directory and run
`test_plugin.py` with Python 3.12. It uses MO2's bundled
Qt and a stub host interface. Live MO2 menu integration and authenticated Nexus
requests were verified in MO2 2.5.3 beta 12. Automated tests cover the menu's
multiple selection, Nexus response handling, Dwemer parsing and matching,
candidate selection, batch cancellation, and metadata preservation. Live public
Dwemer search and creator extraction were also checked using the bundled Qt network stack.
