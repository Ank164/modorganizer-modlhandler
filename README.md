[![Build status](https://ci.appveyor.com/api/projects/status/2lu4vq3vxne2me08?svg=true)](https://ci.appveyor.com/project/Modorganizer2/modorganizer-nxmhandler)

# MODL Handler with Dwemer metadata

This branch is based on [Eddoursul's standalone MODL handler](https://github.com/eddoursul/modorganizer-modlhandler/tree/standalone).
The native helper forwards downloads to MO2 as before. The bundled Python plugin
adds author, version and website metadata inside MO2, where the download and
reinstall records are available.

1. Keep using your existing standalone `modlhandler.exe` to send Dwemer downloads
   to Mod Organizer 2.
2. Copy [`mo2-plugin/nexus_author_metadata.py`](mo2-plugin/nexus_author_metadata.py)
   and the [`mo2-plugin/nexus_author_support`](mo2-plugin/nexus_author_support)
   folder into MO2's `plugins` folder. Replace the older copy of the same author
   plugin if you already installed it.
3. Restart MO2. The plugin can use its own optional Dwemer sign-in session for
   listings that are not visible to anonymous searches.

Verified archive matches add the published file version, creator credits and
the native **Visit on dwemermods.com** link. If a version cannot be determined,
the plugin defaults to `1.0`; it does not use that fallback to report a real
Dwemer update. Known authors are retained when reinstalling from an archive
whose metadata has no author.

See the [plugin README](mo2-plugin/README.md) for setup, matching rules and tests.
