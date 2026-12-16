"""Exact archive matching and automatic Dwemer metadata for the author plugin."""
from collections import deque
from html.parser import HTMLParser
from pathlib import Path
import logging
import os
import re
import shutil
import tempfile
from urllib.parse import unquote, urlencode, urlsplit

from PyQt6.QtCore import QObject, QSettings, QTimer


def archive_key(name):
    # Dwemer's CDN turns filename punctuation into hyphens. Keep extension and
    # every letter/digit: versions, UBE/3BA, patches and optional files matter.
    return "".join(c for c in unquote(name).casefold() if c.isalnum())


def is_date_version(value):
    return bool(re.fullmatch(r"d\d{4}\.\d{1,2}\.\d{1,2}(?:\.0)?", value)
                or re.fullmatch(r"(?:0?[1-9]|1[0-2])(?:\.0){0,3}/(?:0?[1-9]|[12]\d|3[01])/(?:19|20)\d{2}", value))


def download_name(url):
    try:
        parts = urlsplit(url)
        if (parts.scheme != "https" or parts.hostname not in
                ("dwemermods.com", "cdn.dwemermods.com", "www.dwemermods.com")
                or not (re.fullmatch(r"/d/[^/]+/[^/]+", parts.path)
                        or re.fullmatch(r"/downloads/(?:mod|additional)/\d+/[^/]+", parts.path))):
            return ""
        return unquote(parts.path.rsplit("/", 1)[-1])
    except ValueError:
        return ""


def download_page(url):
    if not download_name(url):
        return ""
    match = re.fullmatch(r"/downloads/mod/(\d+)/[^/]+", urlsplit(url).path)
    # In /additional/ the number identifies a FILE, not its parent mod.
    return f"https://dwemermods.com/mods/{match[1]}?lang=en" if match else ""


def mod_page(url):
    try:
        parts = urlsplit(str(url))
        if parts.scheme in ("http", "https") and parts.netloc in ("dwemermods.com", "www.dwemermods.com"):
            match = re.fullmatch(r"/mods/(\d+)/?", parts.path)
            if match:
                return f"https://dwemermods.com/mods/{match[1]}"
    except ValueError:
        pass
    return ""


def resolve_archive(installation_file, downloads_path):
    archive = Path(installation_file)
    if not archive.is_absolute():
        archive = Path(downloads_path) / archive
    if not Path(str(archive) + ".meta").is_file():
        # MO2 can retain an old absolute downloads path after moving an instance.
        local = Path(downloads_path) / archive.name
        if Path(str(local) + ".meta").is_file():
            archive = local
    return archive


def is_dwemer_archive(archive, installed_path=None):
    ini = QSettings(str(archive) + ".meta", QSettings.Format.IniFormat)
    urls = ini.value("url", "")
    urls = urls if isinstance(urls, list) else str(urls).split(";")
    if any(download_name(url) for url in urls) or mod_page(ini.value("dwemerModURL", "")):
        return True
    if installed_path:
        mod = QSettings(str(installed_path), QSettings.Format.IniFormat)
        return bool(mod_page(mod.value("url", "")) or str(mod.value("repository", "")).casefold() == "dwemer")
    return False


def sync_archive_author(archive, author, installed_path=None, overwrite=False):
    """Keep a known author in the metadata MO2 reads during reinstallation."""
    path = Path(str(archive) + ".meta")
    if not author.strip() or not path.is_file() or not is_dwemer_archive(archive, installed_path):
        return False
    return write_installed_metadata(path, {"author": author}, overwrite_author=overwrite)


class FileCards(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.cards = []
        self.card = None
        self.capture = None
        self.depth = 0
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get("class", "").split()
        if tag == "article" and "file-card" in classes:
            self.card = {"file_id": attrs.get("data-file-id", ""), "filename": "", "version": ""}
        if self.card is None:
            return
        if self.capture:
            self.depth += 1
        elif "file-name" in classes or "file-version-chip" in classes:
            self.capture = "filename" if "file-name" in classes else "version"
            self.depth = 1

    def handle_data(self, data):
        if self.capture and self.card is not None:
            self.card[self.capture] += data

    def handle_endtag(self, tag):
        if self.capture:
            self.depth -= 1
            if self.depth == 0:
                self.capture = None
        if tag == "article" and self.card is not None:
            self.cards.append({k: v.strip() for k, v in self.card.items()})
            self.card = None
            self.capture = None


class ArchiveLookup:
    """Use title search only to find pages; require one exact FILE match."""
    def __init__(self, client, page_parser):
        self.client = client
        self.page_parser = page_parser

    def lookup(self, filename, callback, page_url="", title=""):
        self.filename = filename
        self.callback = callback
        self.pages = {}
        self.matches = []
        self.seen_pages = set()
        self.incomplete = False
        stem = re.sub(r"\.(7z|zip|rar)$", "", filename, flags=re.I)
        stem = re.sub(r"^\[[^\]]+\]\s*", "", stem)
        # Strip only a trailing version, not a year/ID in the middle of a title.
        stem = re.sub(r"[-_ ]v?\d+(?:[._-]\d+)*$", "", stem, flags=re.I)
        stem = re.sub(r"[-_]+", " ", stem).strip()
        # Prefixes and credit suffixes often exist in the archive name but not
        # the mod title. These are SEARCH terms only; full file matching below
        # still retains every body/version/author token and the extension.
        short = re.sub(r"^(?:(?:dm|se|le|ube|3ba|bhunp|cbbe)\s+)+", "", stem, flags=re.I)
        short = re.split(r"\s+by\s+", short, maxsplit=1, flags=re.I)[0]
        self.queries = deque(dict.fromkeys(q for q in (title, stem, " ".join(stem.split()[1:]), short) if len(q) >= 4))
        clean_title = re.sub(r"[\W_]+", " ", title).strip()
        clean_title = re.sub(r"^(?:(?:dm|se|le|ube|3ba|bhunp|cbbe|bdor)\s+)+", "", clean_title, flags=re.I)
        keyword = re.sub(r"^(?:bdor\s+)+", "", short, flags=re.I).split()
        keyword = keyword[0] if keyword else ""
        if keyword.casefold() in {"armor", "armour", "outfit", "collection", "body", "pack", "patch"}:
            keyword = ""
        primary = {q.casefold() for q in self.queries}
        self.fallback_queries = deque(dict.fromkeys(q for q in (clean_title, keyword)
            if len(q) >= 4 and q.casefold() not in primary))
        stopwords = {"with", "from", "that", "this", "the", "and", "armor", "armour", "outfit",
                     "body", "bodyslide", "cbbe", "bhunp", "converted", "fixed", "updated", "version",
                     "collection", "patch", "optional", "main", "file", "team", "bdor"}
        words = re.findall(r"[^\W\d_]{4,}", clean_title, flags=re.UNICODE)
        words += re.findall(r"[^\W\d_]{4,}", short, flags=re.UNICODE)
        existing_queries = primary | {q.casefold() for q in self.fallback_queries}
        word_queries = []
        for word in reversed(words):
            if word.casefold() not in stopwords | existing_queries:
                word_queries.append(word)
                existing_queries.add(word.casefold())
        self.fallback_queries.extend(word_queries[:4])
        if page_url:
            self.pages[page_url] = {"url": page_url, "title": title}
            self.queries.clear()
            self.fallback_queries.clear()
        self.search()

    def search(self):
        if not self.queries:
            if len(self.pages) > 12:
                self.callback({"error": "Dwemer search is incomplete or too broad"})
                return
            self.queue = deque(v for k, v in self.pages.items() if k not in self.seen_pages)
            self.next_page()
            return
        query = self.queries.popleft()
        url = "https://dwemermods.com/mods?" + urlencode({"search": query, "search_in": "title", "lang": "en"})
        self.client.get(url, self.searched)

    def searched(self, html, error):
        if error:
            self.callback({"error": error})
            return
        page = self.page_parser(html)
        # A broad keyword is discovery only. Ignore that query rather than
        # letting it veto a separate narrow query with an exact file match.
        if page.more or len(set(self.pages) | set(page.candidates)) > 12:
            self.incomplete = True
        else:
            self.pages.update(page.candidates)
        QTimer.singleShot(350, self.search)

    def next_page(self):
        if not self.queue:
            if not self.matches and self.fallback_queries:
                self.queries = self.fallback_queries
                self.fallback_queries = deque()
                self.search()
                return
            if len(self.matches) == 1:
                self.callback(self.matches[0])
            else:
                self.callback({"error": "No unique exact Dwemer archive match"})
            return
        self.page = self.queue.popleft()
        self.seen_pages.add(self.page["url"])
        parts = urlsplit(self.page["url"])
        self.files_url = "https://dwemermods.com" + parts.path.rstrip("/") + "/tab/files?lang=en"
        self.client.get(self.files_url, self.files_loaded)

    def files_loaded(self, html, error):
        if error:
            self.callback({"error": error})
            return
        cards = [c for c in FileCards(html).cards if archive_key(c["filename"]) == archive_key(self.filename)]
        if not cards:
            QTimer.singleShot(350, self.next_page)
            return
        self.cards = cards
        self.client.get(self.page["url"], self.detail_loaded)

    def detail_loaded(self, html, error):
        if error:
            self.callback({"error": error})
            return
        # Use the site's creator field, never uploader, filename or description guesses.
        author = self.page_parser(html).author
        for card in self.cards:
            self.matches.append(dict(card, author=author, url=self.page["url"], modName=self.page.get("title", "")))
        QTimer.singleShot(350, self.next_page)


class AutomaticDwemerMetadata(QObject):
    def __init__(self, owner, client_type, page_parser):
        super().__init__()
        self.owner = owner
        self.organizer = owner.organizer
        self.client_type = client_type
        self.page_parser = page_parser
        self.queue = deque()
        self.active = None
        self.active_title = ""
        self.active_filename = ""
        self.active_page = ""
        self.pending = set()
        self.waiting_mods = {}
        self.results = {}
        self.log = logging.getLogger("Nexus Author Metadata")
        self.organizer.downloadManager().onDownloadComplete(self.downloaded)
        self.organizer.modList().onModInstalled(self.installed)

    def downloaded(self, download_id):
        path = self.organizer.downloadManager().downloadPath(download_id)
        if path:
            self.results.pop(str(Path(path)), None)
            self.enqueue(Path(path))

    def installed(self, mod):
        archive = resolve_archive(mod.installationFile(), self.organizer.downloadsPath())
        # Do not retain the host's mod pointer beyond its callback.
        self.waiting_mods.setdefault(str(archive), set()).add(str(mod.name()))
        # MO2 marks the archive installed (rewriting .meta) after this signal.
        QTimer.singleShot(0, lambda: self.enqueue(archive))

    def enqueue(self, archive):
        key = str(archive)
        settings = QSettings(key + ".meta", QSettings.Format.IniFormat)
        game = str(settings.value("gameName", "")).casefold()
        if game not in ("", "skyrimse", "skyrimvr", "skyrimspecialedition"):
            self.waiting_mods.pop(key, None)
            return
        urls = settings.value("url", "")
        if isinstance(urls, list):
            urls = ";".join(urls)
        names = [download_name(u) for u in str(urls).split(";")]
        names = [n for n in names if n]
        if len(set(names)) != 1:
            self.waiting_mods.pop(key, None)
            return
        if key in self.results and self.results[key].get("_download_urls") == str(urls):
            self.apply(archive, self.results[key])
            return
        if key in self.pending:
            return
        self.pending.add(key)
        pages = {download_page(u) for u in str(urls).split(";") if download_page(u)}
        saved_page = mod_page(settings.value("dwemerModURL", ""))
        if saved_page:
            pages.add(saved_page)
        page = next(iter(pages)) if len(pages) == 1 else ""
        self.queue.append((archive, names[0], page))
        self.next()

    def next(self):
        if self.active is not None or not self.queue:
            return
        archive, filename, page = self.queue.popleft()
        self.active = archive
        self.active_filename = filename
        self.active_page = page
        self.active_title = next(iter(sorted(self.waiting_mods.get(str(archive), set()))), "")
        self.active_urls = str(QSettings(str(archive) + ".meta", QSettings.Format.IniFormat).value("url", ""))
        factory = getattr(self.owner, "automatic_dwemer_client", None)
        self.client = factory() if factory else self.client_type()
        self.lookup = ArchiveLookup(self.client, self.page_parser)
        self.lookup.lookup(filename, self.finished, page_url=page, title=self.active_title)

    def finished(self, result):
        archive = self.active
        retry = False
        try:
            current_urls = str(QSettings(str(archive) + ".meta", QSettings.Format.IniFormat).value("url", ""))
            if current_urls != self.active_urls:
                self.log.warning(f"Dwemer download changed during lookup: {archive.name}; skipped")
                return
            if result.get("error"):
                if self.active_filename and not self.active_title and self.waiting_mods.get(str(archive)):
                    # Installation may have supplied a useful name while the
                    # original download-only lookup was already in flight.
                    self.queue.appendleft((archive, self.active_filename, self.active_page))
                    retry = True
                    return
                self.log.warning(f"Dwemer metadata for {archive.name}: {result['error']}")
                # User preference: unresolved Dwemer versions default to 1.0.
                # This does not infer an author or a mod page from a failed match.
                self.apply(archive, {"version": "1.0", "_version_source": "fallback"})
            else:
                result["_version_source"] = "published" if result.get("version", "").strip() else "fallback"
                result["version"] = result.get("version", "").strip() or "1.0"
                result["_download_urls"] = current_urls
                self.results[str(archive)] = result
                self.apply(archive, result)
        except Exception:
            self.log.exception(f"Could not save Dwemer metadata for {archive.name}")
        finally:
            if not retry:
                self.pending.discard(str(archive))
            self.client.close()
            self.client.deleteLater()
            self.active = None
            QTimer.singleShot(350, self.next)

    def apply(self, archive, result):
        result = dict(result, _dwemer=True)
        settings = QSettings(str(archive) + ".meta", QSettings.Format.IniFormat)
        # Never overwrite existing metadata. MO2 reads these fields at install time.
        for key in ("author", "version", "modName"):
            current = str(settings.value(key, ""))
            placeholder = key == "version" and is_date_version(current)
            if result.get(key) and (not current.strip() or placeholder):
                settings.setValue(key, result[key])
        if result.get("url"):
            settings.setValue("dwemerModURL", result["url"])
        if str(result.get("file_id", "")).isdigit():
            settings.setValue("dwemerFileID", str(result["file_id"]))
        # MO2 interprets category 0 as an inactive Nexus file, which falsely
        # raises an update flag even with no newestVersion. No Nexus ID is used.
        if int(settings.value("modID", 0) or 0) <= 0:
            settings.setValue("fileCategory", 1)
            settings.setValue("repository", "Dwemer")
            settings.setValue("newestVersion", "")
        settings.sync()
        if settings.status() != QSettings.Status.NoError:
            raise OSError("Could not save download metadata")
        names = self.waiting_mods.pop(str(archive), set())
        if names:
            self.organizer.onNextRefresh(lambda: self.safe_apply_installed(archive, result, names), True)

    def safe_apply_installed(self, archive, result, names):
        try:
            self.apply_installed(archive, result, names)
        except Exception:
            self.log.exception(f"Could not save installed Dwemer metadata for {archive.name}")

    def apply_installed(self, archive, result, names):
        changed = False
        for name in names:
            mod = self.organizer.modList().getMod(name)
            if mod is None:
                continue
            source = resolve_archive(mod.installationFile(), self.organizer.downloadsPath())
            if source != archive:
                continue
            path = Path(mod.absolutePath()) / "meta.ini"
            changed = write_installed_metadata(path, result) or changed
            author = str(QSettings(str(path), QSettings.Format.IniFormat).value("author", ""))
            try:
                sync_archive_author(archive, author, path)
            except Exception as error:
                self.log.warning(f"Installed metadata saved; could not sync author for {archive.name}: {error}")
        if changed:
            self.organizer.refresh()


def write_installed_metadata(path, result, overwrite_author=False):
    """Atomically fill blank credits and replace only MO2's date placeholder."""
    path = Path(path)
    original = path.read_bytes()
    handle, temporary = tempfile.mkstemp(prefix=".dwemer-", suffix=".ini", dir=path.parent)
    os.close(handle)
    try:
        shutil.copyfile(path, temporary)
        ini = QSettings(temporary, QSettings.Format.IniFormat)
        updates = {}
        for key in ("author", "version", "url"):
            current = str(ini.value(key, ""))
            placeholder = key == "version" and is_date_version(current)
            if result.get(key) and (not current.strip() or placeholder or (key == "author" and overwrite_author)) and current != result[key]:
                updates[key] = result[key]
                ini.setValue(key, result[key])
        page = mod_page(result.get("url", ""))
        dwemer_only = (result.get("_dwemer") or page) and int(ini.value("modid", 0) or 0) <= 0
        if dwemer_only:
            corrections = {"repository": "Dwemer", "nexusFileStatus": "1",
                           "newestVersion": "", "ignoredVersion": "",
                           "dwemerUpdateStatus": "not-checked"}
            if str(result.get("file_id", "")).isdigit():
                corrections["dwemerFileID"] = str(result["file_id"])
            if page:
                old_url = str(ini.value("url", ""))
                if old_url and not mod_page(old_url) and not ini.value("dwemerOriginalURL", ""):
                    corrections["dwemerOriginalURL"] = old_url
                corrections.update(url=page, hasCustomURL="true", dwemerModURL=page)
            elif mod_page(ini.value("url", "")):
                corrections["hasCustomURL"] = "true"
            if "version" in updates and result.get("_version_source"):
                corrections["dwemerVersionSource"] = result["_version_source"]
            for key, value in corrections.items():
                if str(ini.value(key, "")) != value:
                    updates[key] = value
                    ini.setValue(key, value)
        if not updates:
            return False
        ini.sync()
        if ini.status() != QSettings.Status.NoError:
            raise OSError("Could not save installed metadata")
        del ini
        check = QSettings(temporary, QSettings.Format.IniFormat)
        if any(check.value(k) != v for k, v in updates.items()):
            raise OSError("Installed metadata read-back failed")
        del check
        if path.read_bytes() != original:
            raise OSError("Installed metadata changed during lookup; skipped")
        os.replace(temporary, path)
        return True
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
