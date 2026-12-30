"""DualSense launcher for the upstream OpenSmash account, lobbies and GameBanana."""
import errno
import json
import os
import time
import _opensmash_io as native

X, BACK, LEFT, RIGHT = 0x4000, 0x2000, 0x80, 0x20
REGIONS = (("NA East", "na"), ("Europe", "eu"), ("South America", "sa"))
ACCOUNT = None
PUBLIC_KEY = None


def menu(title, rows, hint="Select / Back", index=0, timeout=0):
    # The PS5 renderer supplies the active buttons for the menu footer.
    return native.choose(title, rows, hint, index, timeout)


def status(title, text):
    menu(title, [], text)


def notice(title, text):
    native.choose(title, ["Back"], " ".join(str(text).split()), 0)


def public_json(url):
    code, body = native.http(url)
    if code != 200:
        raise OSError("Service returned HTTP %d" % code)
    return json.loads(body)


def write_private(name, value):
    os.makedirs(ACCOUNT, mode=0o700, exist_ok=True)
    dest = os.path.join(ACCOUNT, name)
    tmp = dest + ".new"
    fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(value)
    os.replace(tmp, dest)


def read_private(name):
    try:
        with open(os.path.join(ACCOUNT, name), encoding="utf-8") as stream:
            return stream.read(16384).strip()
    except FileNotFoundError:
        return ""


class SessionExpired(ValueError):
    pass


def account_post(path, body, bearer=""):
    code, response = native.account_post(path, PUBLIC_KEY, bearer, json.dumps(body))
    if path.startswith("/auth/") and code in (400, 401, 403):
        raise SessionExpired("Sign in again to renew your OpenSmash account.")
    if code < 200 or code >= 300:
        raise ValueError("Account service returned HTTP %d. Sign in again if your session has expired." % code)
    return json.loads(response) if response else None


def get_ticket(refresh):
    session = account_post("/auth/v1/token?grant_type=refresh_token", {"refresh_token": refresh})
    write_private("session", session["refresh_token"])
    ticket = account_post("/rest/v1/rpc/lobby_ticket", {}, session["access_token"])
    if not isinstance(ticket, str) or "\n" in ticket or len(ticket) > 4096:
        raise ValueError("Invalid lobby ticket")
    fields = ticket.rsplit(".", 1)[0].split("|")
    if len(fields) < 3 or fields[0] != session["user"]["id"] or not fields[1] or int(fields[2]) <= time.time():
        raise ValueError("The lobby ticket has expired or does not match this profile")
    write_private("lobby_ticket.txt", ticket + "\n")
    return fields[1], int(fields[2])


def signin():
    from urllib.parse import parse_qs
    status("Account sign-in", "Finish in the account page. Hold Options for one second to cancel.")
    expected = native.signin_start()
    try:
        until = time.monotonic() + 600
        while time.monotonic() < until:
            query = native.signin_poll()
            if query is False:
                return ""
            if query:
                args = parse_qs(query, max_num_fields=12)
                if args.get("state") != [expected] or len(args.get("refresh_token", [])) != 1:
                    raise ValueError("Sign-in was canceled or the account page returned no session")
                return args["refresh_token"][0]
        raise ValueError("Sign-in expired. Open the account page again.")
    finally:
        native.signin_cancel()


def renew(expiry):
    while os.environ.get("OPENSMASH_SESSION_MODE") == "online":
        time.sleep(max(15, (expiry - time.time()) / 2))
        if os.environ.get("OPENSMASH_SESSION_MODE") != "online":
            return
        try:
            _, expiry = get_ticket(read_private("session"))
        except (ValueError, OSError, KeyError):
            native.log("Online session renewal unavailable")
            expiry = time.time() + 60


def activate(refresh):
    import _thread
    player, expires = get_ticket(refresh)
    os.environ["OPENSMASH_SESSION_MODE"] = "online"
    _thread.start_new_thread(renew, (expires,))
    native.log("OpenSmash account connected")
    return True


def online():
    mode = os.environ.get("OPENSMASH_SESSION_MODE")
    if mode == "online":
        return True
    if not ACCOUNT:
        raise ValueError("Choose a local PS5 user to sign in.")
    if mode != "ready":
        import service_mods
        notice("Local play", service_mods.online_error())
        return False
    saved = read_private("session")
    if saved:
        status("Online", "Checking your OpenSmash account")
        try:
            return activate(saved)
        except SessionExpired:
            pass
    refresh = signin()
    if not refresh:
        return False
    status("Online", "Connecting to the OpenSmash lobby")
    return activate(refresh)


def account():
    if os.environ.get("OPENSMASH_SESSION_MODE") != "online":
        return online()
    press, i = menu("OpenSmash account", ["Regional lobbies", "Sign out on next launch", "Back"])
    if press == X and i == 0:
        lobby_status()
    elif press == X and i == 1:
        if menu("Sign out on next launch?", ["Stay signed in", "Forget account on this PS5"]) == (X, 1):
            os.environ["OPENSMASH_SESSION_MODE"] = "ending"
            for name in ("session", "lobby_ticket.txt"):
                try:
                    os.remove(os.path.join(ACCOUNT, name))
                except FileNotFoundError:
                    pass
            notice("Account removed", "Close the game from PS5 Home to end this online session.")
    return True


def lobby_status():
    rows = []
    status("Regional lobbies", "Checking the official servers")
    rtts = native.region_times()
    for (title, region), rtt in zip(REGIONS, rtts):
        try:
            info = public_json("http://%s.lobby.opensmashultimate.com:39421/status.json" % region)
            latency = "%d ms" % rtt if rtt >= 0 else "No UDP reply"
            rows.append("%s    %d online    %d open rooms    %s" % (title, info["online"], info["open_rooms"], latency))
        except (OSError, ValueError, KeyError):
            rows.append(title + "    Unavailable")
    native.log("Lobby check completed")
    menu("Regional lobbies", rows, "Press Cross or Circle to return")


# The native browser keeps input and drawing on the game's frame loop.
# Catalog and file requests run on the service worker. A single replaceable
# preview queue avoids a pile-up of requests when paging quickly.
CATALOG, LIBRARY, FILES, KEYBOARD, WAIT, CONFIRM, MANAGE, NOTICE, ABOUT, TYPES, TOOLS = range(1, 12)
PREV, NEXT, SEARCH, INSTALLED, DONE = 0x400, 0x800, 0x1000, 0x8000, 8
FILTER = 4  # R3
PER_PAGE = 8
API = "https://gamebanana.com/apiv12/Mod/"
# Display label, GameBanana SSBU root name and category ID. A root includes
# the per-fighter and per-stage subcategories. All also includes new roots.
MOD_TYPES = (
    ("All", "", 0),
    ("Characters & Skins", "Skins", 3330),
    ("Movesets & Gameplay", "Gameplay", 26521),
    ("Stages", "Stages", 6089),
    ("Music Packs", "Music Packs", 15929),
    ("UI & CSS", "UI", 1760),
    ("Effects", "Effects", 1177),
    ("Animations", "Animation", 3321),
    ("Modpacks", "Modpacks", 3320),
    ("Plugins", "Skyline", 3322),
    ("Classic Mode", "Classic Mode", 3328),
    ("Spirit Battles", "Spirit Battle", 3329),
    ("Final Smash", "Final Smash", 15713),
    ("amiibo", "amiibo", 41646),
    ("Other / Misc", "Other/Misc", 3319),
)
_ROOTS = {name.casefold(): name for _, name, _ in MOD_TYPES if name}
_preview_jobs = []
_preview_busy = False
_legacy_notices = {}


def browser(kind, query="", page=1, pages=1, cursor=0, cards=None, rows=None, message="", warnings=()):
    # The native UI scrolls locally. Match each preview to its row and return
    # to the same file, page and button after reading a long notice.
    if not any(warnings):
        return native.mod_view(kind, query, page, pages, cursor, cards or [], rows or [], message)
    import mod_warnings
    summaries = [mod_warnings.preview(notes) for notes in warnings]
    if kind in (LIBRARY, CATALOG):
        return native.mod_view(kind, query, page, pages, cursor, cards or [], rows or [], message, summaries)
    while True:
        result = native.mod_view(kind, query, page, pages, cursor, cards or [], rows or [], message, summaries)
        press, cursor, _ = result
        if press != SEARCH or not 0 <= cursor < len(warnings) or not warnings[cursor]:
            return result
        _about(cards[0], warnings[cursor], warnings=True)


def _preview_urls(item):
    import re
    images = (item.get("_aPreviewMedia") or {}).get("_aImages") or []
    for pic in images[:4]:
        if not isinstance(pic, dict):
            continue
        root = str(pic.get("_sBaseUrl", "")).rstrip("/")
        if not re.fullmatch(r"https://images\.gamebanana\.com/img/ss/mods", root):
            continue
        for field in ("_sFile530", "_sFile220", "_sFile"):
            name = str(pic.get(field, ""))
            if re.fullmatch(r"[\w-]{1,120}\.(?:jpg|jpeg|png)", name, re.I | re.ASCII):
                yield root + "/" + name


def _fetch_previews():
    global _preview_busy
    # The GIL protects the pending list. The HTTP call and image decoder both
    # release it. The render thread matches results by submission, never slot.
    try:
        while _preview_jobs:
            row, item = _preview_jobs.pop(0)
            if not row or native.mod_image(row):
                continue
            try:
                if item is None:
                    item = public_json(API + "%d?_csvProperties=_aPreviewMedia" % row)
                for url in list(dict.fromkeys(_preview_urls(item)))[:3]:
                    try:
                        code, body = native.http(url)
                        if code == 200 and 8 <= len(body) <= (2 << 20) and native.mod_image(row, body):
                            break
                    except (OSError, ValueError, RuntimeError):
                        pass
                else:
                    native.mod_image(row, b"")

            except (OSError, ValueError, TypeError, KeyError, RuntimeError, AttributeError):
                native.mod_image(row, b"")
    finally:
        _preview_busy = False


def _previews(jobs):
    import _thread
    global _preview_busy
    _preview_jobs[:] = list(dict(jobs).items())[:PER_PAGE]
    if _preview_jobs and not _preview_busy:
        _preview_busy = True
        try:
            _thread.start_new_thread(_fetch_previews, ())
        except RuntimeError:
            _preview_busy = False
            for row, _ in _preview_jobs:
                native.mod_image(row, b"")


def _card(item, installed=0):
    author = (item.get("_aSubmitter") or {}).get("_sName") or ""
    category = (item.get("_aRootCategory") or item.get("_aCategory") or {}).get("_sName") or ""
    return (int(item["_idRow"]), str(item["_sName"]), str(author), str(category), installed)


def _local_card(key, book):
    from service_mods import display_title, result
    entry = book["installed"][key]
    number = key.split("-", 1)[0]
    row = int(number) if number.isdecimal() and len(number) <= 9 else 0
    return (row, display_title(entry), entry.get("author", ""), entry.get("category", ""),
            result(key, book)[0])


def _size(file):
    size = int(file.get("_nFilesize") or 0)
    return ("%.1f MB" % (size/(1 << 20))) if size >= 1 << 20 else ("%d KB" % ((size+1023)//1024))


def _installed_key(mid, file, book):
    key = "%s-%s-%s" % (mid, file.get("_idRow"), str(file.get("_sMd5Checksum") or "").lower())
    if key not in book["installed"] or key in book.get("pending_delete", ()):
        return None
    return key


def _installed_file(mid, file, book):
    """The selected archive must match, even on a page with several variants."""
    key = _installed_key(mid, file, book)
    if not key:
        return ""
    return "Enabled" if key in book["enabled"] else "Installed"


def _file_label(file):
    # An author may publish both a skin and an Echo fighter in the same post.
    # Keep their per-download description visible before the filename truncates.
    description = " ".join(str(file.get("_sDescription") or "").split())
    label = (description[:48] + "  /  ") if description else ""
    badge = (file["_ssuRank"] + "  /  ") if file.get("_ssuRank") else ""
    return badge + _size(file) + "   " + label + file["_sFile"]


def _progress(stage, done=0, total=0):
    # MOD_WAIT returns immediately. Keep per-file calls bounded for large packs.
    unit = "folders" if stage == "Writing changed folders" else "files"
    if stage == "Unpacking mod":
        unit = "unpack_kib"
    query = "download" if stage.startswith("Downloading support file ") else "selection" if stage == "Applying mod selection" else ""
    browser(WAIT, unit if total else query, page=done, pages=total, message=stage)


def _description(mod):
    """Read the author's profile text without loading links or embedded media."""
    from html.parser import HTMLParser
    if mod.get("_bIsObsolete"):
        prefix = "The author marked this mod obsolete."
        notice = _description({"_sText": mod.get("_sObsolescenceNotice")})
        details = _description(dict(mod, _bIsObsolete=False))
        return " ".join(x for x in (prefix, notice, details) if x)

    class PlainText(HTMLParser):
        hidden = None

        def handle_starttag(self, tag, attrs):
            if self.hidden:
                return
            if tag in ("script", "style", "iframe", "template"):
                self.hidden = tag
            elif tag == "li":
                parts.append(" - ")
            elif tag in ("br", "p", "div", "hr", "tr", "h1", "h2", "h3", "h4"):
                parts.append(" ")

        def handle_endtag(self, tag):
            if self.hidden == tag:
                self.hidden = None
            if tag in ("p", "div", "li", "td", "h1", "h2", "h3", "h4"):
                parts.append(" ")

        def handle_data(self, text):
            if not self.hidden:
                parts.append(text)

    hint = {
        "642813": "Layout only. CSS 91+ is an alternative. Install fighters separately. Missing fighters leave blank slots and can freeze Random.",
        "573626": "Layout only. Expands the grid for installed fighters. Incompatible with Squad Strike.",
    }.get(str(mod.get("_idRow")), "")
    for field in ("_sText", "_sDescription", "_sBlurb"):
        value = mod.get(field)
        if not isinstance(value, str) or not value:
            continue
        parts = []
        try:
            parser = PlainText()
            parser.feed(value[:65536])
            parser.close()
        except (AssertionError, ValueError):
            continue
        text = " ".join("".join(parts).replace("\0", " ").split())
        if text:
            return (hint + " " + text).strip()
    return hint


def _about(card, text, *, warnings=False, section="", heading=""):
    # Each native row has 192 bytes. Keep words together when possible, never
    # split a UTF-8 character, and bound the number of pages for huge posts.
    chunks = []
    for i, line in enumerate(text if warnings or section else [text]):
        line = " ".join(line.replace("\0", " ").split())
        if warnings and len(text) > 1:
            line = "%d. %s" % (i+1, line)
        raw = line.encode("utf-8", "replace")[:32768]
        while raw:
            end = min(len(raw), 116 if warnings else 138)
            if end < len(raw):
                space = raw.rfind(b" ", end//2, end+1)
                if space >= 0:
                    end = space
                while raw[end] & 0xc0 == 0x80:
                    end -= 1
            chunks.append(raw[:end].decode("utf-8", "ignore"))
            raw = raw[end:].lstrip()
    page, pages = 1, (len(chunks)+3)//4
    while chunks:
        press, _, _ = browser(ABOUT, "warnings" if warnings else section, page=page, pages=pages,
                              cards=[card], rows=chunks[4*page-4:4*page], message=heading)
        if section in ("conflict", "sort") and press == X:
            if page == pages:
                return True
            page += 1
            continue
        if press not in (PREV, NEXT):
            return False
        page = min(pages, max(1, page+(1 if press == NEXT else -1)))


def _guide(card, item, file, *, key=None, needs=None, description=""):
    import mod_feedback, mod_library, service_mods
    book = service_mods.state()
    mid = card[0]
    entry = book["installed"].get(key, {})
    guide = dict(entry.get("guide") or {})
    update = False
    if item:
        guide = mod_feedback.saved_guide(item, file or {})
    elif mid and (not guide or any(not target for _, _, target in guide.get("requirements", ()))):
        # Old saves omit the original links for external requirements. Resolve
        # them from a fresh profile only on explicit request. Retain offline notes.
        try:
            browser(WAIT, message="Checking setup instructions")
            profile = _gamebanana_page(mid)
            _, fid, digest = mod_library.source(key)
            archive = next((f for f in _archives(profile) if str(f.get("_idRow")) == str(fid)
                            and str(f.get("_sMd5Checksum", "")).lower() == digest), {})
            guide = mod_feedback.saved_guide(profile, archive)
            update = bool(mod_library.update_files(profile, key, entry))
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError):
            guide = guide or {"description": "GameBanana is unavailable. Try again when connected."}
    if needs is not None:
        guide["requirements"] = needs
    if description and not guide.get("description"):
        guide["description"] = description
    lines = mod_feedback.guide_rows(mid, guide, book, service_mods.ROOT, key=key,
        file=(file or {}).get("_sFile") or entry.get("file"), update=update,
        result=service_mods.result(key, book) if key else None)
    if key in _apply_errors:
        lines.insert(0, _apply_errors[key])
    _about(card, lines, section="guide", heading="Setup and compatibility")


def _review_conflicts(proposed, changed):
    import mod_feedback, service_mods
    if not changed or len(proposed["enabled"]) < 2 and all(
            len(proposed["installed"][k]["folders"]) < 2 for k in changed):
        return True
    _progress("Checking for conflicting mods")
    lines = mod_feedback.overlaps(proposed, changed, service_mods.ROOT)
    if not lines:
        return True
    key = next(k for k in proposed["enabled"] if k in changed)
    return _about(_local_card(key, proposed), [*lines, mod_feedback.ORDER_HELP], section="conflict",
                  heading="Possible conflict. Cancel to keep the current selection.")


def _install_file(item, chosen, card, *, ftp_name=None):
    import service_mods

    def confirm_costume(slots):
        label = slots[0] if len(slots) == 1 else "%d costume slots" % len(slots)
        result = browser(CONFIRM, "costume", cursor=1, cards=[card],
                         rows=["Install costume only  /  " + label, "Cancel"],
                         message="The Switch plugin is unsupported. Only the model and matching portraits will be installed.")
        if result[:2] != (X, 0):
            return False
        browser(WAIT, cards=[card], message="Installing costume files")
        return True

    def confirm_profile(profile):
        if profile in ("thevisitorluigiiceball", "ultimate_shadow"):
            label = "Original Freeze Ball" if profile == "thevisitorluigiiceball" else "Shadow Echo Fighter"
            result = browser(CONFIRM, "compatible", cards=[card], cursor=1,
                             rows=["Install original plugin", "Cancel"],
                             message=label + ". Downloads support files and builds on next launch.")
            if result[:2] != (X, 0):
                return False
            browser(WAIT, cards=[card], message="Checking original plugin")
            return True
        if profile != "ice_ball_c01":
            raise ValueError("This mod version needs a newer player.")
        result = browser(CONFIRM, "compatible", cards=[card],
                         rows=["Install with Freeze Ball", "Cancel"],
                         message="Luigi, costume 2 (c01). This older pack lacks the original plugin. Match the same mod files online.")
        if result[:2] != (X, 0):
            return False
        browser(WAIT, cards=[card], message="Installing mod resources")
        return True

    def confirm_plugins(count, slots):
        rows = ["Install full mod"]
        if slots:
            rows.append("Install costume only")
        rows.append("Cancel")
        press, index, _ = browser(CONFIRM, "compatible", cards=[card], cursor=len(rows)-1, rows=rows,
                                  message=f"Includes {count} third-party plugin(s). Enable only code you trust. "
                                          "Compatibility is untested.")
        if press != X or index == len(rows)-1:
            return None
        browser(WAIT, cards=[card], message="Checking mod files")
        return "full" if index == 0 else "costume"

    def retry_support(message):
        result = browser(CONFIRM, "compatible", cards=[card], rows=["Retry support files", "Cancel"],
                         message=message + " Your mod is already on disk.")
        return result[:2] == (X, 0)

    return service_mods.install(item, chosen, confirm_costume=confirm_costume, confirm_profile=confirm_profile,
                                progress=_progress, confirm_plugins=confirm_plugins, retry_support=retry_support,
                                **({"ftp_name": ftp_name} if ftp_name is not None else {}))


def _gamebanana_page(mid):
    mod = public_json(API + "%d/ProfilePage" % mid)
    if (not isinstance(mod, dict) or not isinstance(mod.get("_aGame"), dict)
            or str(mod["_aGame"].get("_idRow")) != "6498" or str(mod.get("_idRow", mid)) != str(mid)):
        raise ValueError("This submission does not match the selected mod.")
    mod["_idRow"] = mid
    return mod


def _download_choice(item, chosen, card):
    import service_mods
    if chosen.get("_ssuRank") == "Unavailable":
        browser(NOTICE, rows=["Back"], message="GameBanana has not cleared this file for download. Your installed files are unchanged.")
        return False
    press, answer, _ = browser(CONFIRM, cards=[card], rows=["Install  " + _size(chosen), "Cancel"],
                               warnings=[chosen.get("_ssuWarnings", ())] * 2,
                               message=_file_label(chosen) if chosen.get("_sDescription") or chosen.get("_ssuRank") else chosen["_sFile"])
    if press != X or answer != 0:
        return False
    browser(WAIT, "download", cards=[card], message="Downloading mod")
    ref = "GameBanana submission %d, file %d" % (card[0], chosen["_idRow"])
    native.log("Checking " + ref)
    try:
        key = _install_file(item, chosen, card)
    except InterruptedError:
        native.log("Cancelled " + ref)
        return False
    except TimeoutError as exc:
        native.log("Timed out " + ref)
        browser(NOTICE, rows=["Back"], message=str(exc))
        return False
    except ValueError as exc:
        if isinstance(exc.__cause__, OSError):
            native.log("Download failed for " + ref + " (%s)" % type(exc.__cause__).__name__)
        else:
            native.log("Rejected " + ref + " (%s)" % type(exc).__name__)
        browser(NOTICE, rows=["Back"], message=str(exc))
        return False
    if key is None:
        return False
    entry = service_mods.state()["installed"][key]
    limited = entry.get("costume_only")
    native.log("Installed " + ref + (" as costume only" if limited else ""))
    message = ("Plugin installed. Enable it in Installed and restart SSU to build." if entry.get("skyline") else
               "Costume only. Enable it in Installed." if limited else
               "Installed. Enable it in Installed. Online players must run matching mods.")
    if entry.get("desktop_libraries"):
        message = "Desktop libraries skipped. Features that require them may differ on PS5. " + message
    browser(NOTICE, rows=["Back"], message=message)
    return True


def _archives(mod):
    from mod_library import archives
    return archives(mod)


def _detail_lines(rows):
    # One style byte and one line per native row. Break long filenames and
    # multibyte text at character boundaries, never truncate a warning.
    for style, value in rows:
        for paragraph in value.splitlines():
            line = " ".join(paragraph.split())
            while line:
                width = 0
                end = 0
                for ch in line:
                    width += 2 if ord(ch) >= 0x2e80 or ch in "WM@" else 1
                    if width > 51:
                        break
                    end += 1
                if end < len(line):
                    space = line.rfind(" ", 0, end+1)
                    if space > 0:
                        end = space
                yield style + line[:end]
                line = line[end:].lstrip()


def _download_page(item, card, description, files, rows, warnings, page, pages, cursor, *,
                   book, needs=None, ready=None):
    import mod_feedback, mod_warnings, service_mods
    # The currently visible block for every choice is supplied together.
    # Up and Down switch files locally. Left and Right only scroll the text.
    count = len(rows)
    height = 9 + 2 * (5-count)  # PS5_DETAIL_LINES
    details = []
    summaries = [mod_warnings.preview(notes) if notes else "" for notes in warnings]
    common = dict(item or {}, _idRow=card[0])
    for i, file in enumerate(files):
        file = file or {}
        guide = mod_feedback.saved_guide(common, file)
        if needs is not None:
            guide["requirements"] = needs
        # Only an actual author description belongs here. The short preview
        # can contain SSU's own compatibility warning even on an empty profile.
        if not item and not guide.get("description"):
            guide["description"] = description
        key = _installed_key(card[0], file, book)
        info = mod_feedback.download_lines(card[0], guide, file, warnings[i], book, service_mods.ROOT,
            key=key, ready=ready, result=service_mods.result(key, book) if key else None)
        details.append(list(_detail_lines(info)))
    if needs is not None:
        # Retain the main mod's instructions while selecting any dependency.
        for name, role, action in rows[1:]:
            status = "Already built in SSU" if action == "Built in" else action
            note = role + " - " + name + " (" + status + ")"
            details.append(list(_detail_lines([("+", note)])) + details[0])
    offsets = [0]*count
    totals = [(len(lines)+height-1)//height for lines in details]
    while True:
        blocks = [["%d / %d" % (offsets[i]+1, totals[i])] +
                  lines[offsets[i]*height:(offsets[i]+1)*height] for i, lines in enumerate(details)]
        result = native.mod_view(FILES, "requirements" if needs is not None else "", page, pages, cursor,
                                 [card], rows, description[:260], summaries, blocks)
        press, cursor, _ = result
        if press == SEARCH:
            offsets[cursor] = 0
        elif press in (LEFT, RIGHT, INSTALLED):
            offsets[cursor] = (offsets[cursor] + (-1 if press == LEFT else 1)) % totals[cursor]
        else:
            return result


def _pick_archive(files, card, description, item=None):
    import service_mods
    if not files:
        browser(NOTICE, rows=["Back"], message="No ZIP, 7z, RAR or NRO download is available here.")
        return None
    if len(files) == 1:
        return files[0]
    page, pages, cursor = 1, (len(files)+4)//5, 0
    while True:
        part = files[(page-1)*5:page*5]
        press, cursor, _ = _download_page(item, card, description, part, [_file_label(f) for f in part],
                                         [f.get("_ssuWarnings", ()) for f in part], page, pages, cursor,
                                         book=service_mods.state())
        if press == X:
            return part[cursor]
        if press in (PREV, NEXT):
            page = min(pages, max(1, page+(1 if press == NEXT else -1)))
            cursor = 0
        else:
            return None


def _plugin_choice(card, book, target):
    import mod_requirements as req
    import service_mods
    selected = req.OPTIONAL[target]
    key = req.provider(book, target)
    if key == selected.key or (key and book["installed"][key].get("standalone")):
        toggle(key, _local_card(key, book), linked=True)
        return
    if key is not None:
        browser(NOTICE, rows=["Back"], message=selected.title + " is included in " +
                service_mods.display_title(book["installed"][key])[:78] + ". Only one copy is needed.")
        return
    if selected.key in book.get("pending_delete", ()):
        browser(NOTICE, rows=["Back"], message="Restart SSU to finish removing " + selected.name + ".")
        return
    result = browser(CONFIRM, "plugin" if not card[0] else "compatible", cards=[card], cursor=1,
                     rows=["Download " + selected.title, "Cancel"],
                     message="Plugin by " + selected.repo.split("/")[0] + ". " + selected.purpose +
                             " Untested on PS5. Only install trusted code. Enable with the mod and restart SSU.")
    if result[:2] != (X, 0):
        return
    browser(WAIT, "download", cards=[card], message="Checking " + selected.title)
    try:
        key = service_mods.install(None, None, optional=target, progress=_progress,
                                   confirm_plugins=lambda count, slots: "full" if count == 1 else None)
        if key != selected.key:
            raise ValueError("Unexpected plugin package.")
    except ValueError as exc:
        browser(NOTICE, rows=["Back"], message=str(exc))
        return
    native.log("Installed " + selected.title)


def _support_choice(card, name, target, ready):
    import mod_requirements as req
    if target is None or target in req.BUILTIN:
        text = ("Already built in SSU. " + req.BUILTIN[target] if target in req.BUILTIN else
                "SSU has no automatic installer for " + name[:90] + ". Check the author's instructions.")
        browser(NOTICE, rows=["Back"], message=text)
        return
    if target in ready:
        browser(NOTICE, rows=["Back"], message="Verified support file installed. SSU loads it with compatible plugins.")
        return
    import service_mods, skyline_deps
    result = browser(CONFIRM, "support", cards=[card], rows=["Download support file", "Cancel"],
                     message=req.SUPPORT_TITLES.get(target, name) + "  /  Verified support file shared by compatible plugins.")
    if result[:2] != (X, 0):
        return
    browser(WAIT, "download", cards=[card], message="Downloading support file")
    skyline_deps.ensure(service_mods.ROOT, _progress, only=target)


def _requirements_page(item, card, files, description, needs):
    import mod_requirements as req
    import mod_warnings
    import service_mods
    common = mod_warnings.profile(item)
    main = files[0].get("_ssuWarnings", common) if len(files) == 1 else common
    if len(files) > 1 and any(f.get("_ssuWarnings") != common for f in files):
        main = mod_warnings.combine(common, ("Check the warnings for individual files before installing.",))
    primary = req.SUPPORT.get(card[0])
    page, cursor = 1, 0
    while True:
        book = service_mods.state()
        support = {t for _, _, t in needs if t in req.SUPPORT_TITLES}
        if primary:
            support.add(primary)
        ready = set()
        if support:
            import skyline_deps
            ready = skyline_deps.available(service_mods.ROOT, support)
        # Keep the primary download visible on every page. Do not let a long
        # list of archive variants push the requirements off the first page.
        pages = max(1, (len(needs)+3)//4)
        part = needs[(page-1)*4:page*4]
        label, action = "No supported file", "Details"
        if primary:
            label = req.SUPPORT_TITLES[primary]
            action = req.action(primary, book, ready)
        elif len(files) == 1:
            label, action = _file_label(files[0]), _installed_file(card[0], files[0], book) or "Download"
            if files[0]["_ssuRank"] == "Unavailable":
                action = "Unavailable"
        elif files:
            label, action = "%d files available" % len(files), "Choose file"
        kind = ("Updated version" if card[0] == 394173 else "Support file") if primary else "Main mod"
        rows = [(label, kind, action)]
        for rank, name, target in part:
            role = "Alternative" if card[0] == 642813 and target == 573626 else req.LABELS[rank]
            state = req.action(target, book, ready)
            if state == "Installed" and req.switchable(target):
                role += " / Off"
                state = "Enable"
            if target in req.OPTIONAL and req.NAMES.get(name.casefold()) == target:
                name = req.OPTIONAL[target].title
            rows.append((name, role, state))
        press, cursor, _ = _download_page(item, card, description, [files[0] if len(files)==1 else None],
                                         rows, [main] + [()] * len(part), page, pages, cursor,
                                         book=book, needs=needs, ready=ready)
        if press == BACK:
            return
        if press in (PREV, NEXT):
            page = min(pages, max(1, page+(1 if press == NEXT else -1)))
            cursor = 0
            continue
        if press != X:
            continue
        try:
            if cursor == 0:
                if primary:
                    _support_choice(card, label, primary, ready)
                    continue
                chosen = _pick_archive(files, card, description, item)
                if chosen:
                    _download_choice(item, chosen, card)
                continue
            rank, name, target = part[cursor-1]
            if target in req.OPTIONAL:
                _plugin_choice(card, book, target)
                continue
            if not isinstance(target, int):
                _support_choice(card, name, target, ready)
                continue
            matching = [k for k in book["installed"] if k.startswith(str(target) + "-")
                        and k not in book.get("pending_delete", ())]
            if matching:
                choice = 0 if len(matching) == 1 else _pick_row("Installed variants",
                    [book["installed"][k]["file"] for k in matching])
                if choice is not None:
                    key = matching[choice]
                    toggle(key, _local_card(key, book), linked=True)
                continue
            browser(WAIT, cards=[card], message="Checking required files")
            child = _gamebanana_page(target)
            child_card = _card(child)
            _previews([(target, child)])
            # Flatten further requirements onto the original page. No
            # recursive requests, even if two submissions list each other.
            needs = req.requirements(child, card[0], needs, inherited=rank)
            pos = next(i for i, row in enumerate(needs) if row[2] == target)
            page, cursor = pos//4+1, pos%4+1
            child_files = _archives(child)
            if not child_files:
                _unavailable(child, child_card)
                continue
            chosen = _pick_archive(child_files, child_card, _description(child), child)
            if chosen:
                _download_choice(child, chosen, child_card)
        except InterruptedError:
            continue
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError):
            browser(NOTICE, rows=["Back"], message="Could not verify this download. Select it again to retry.")


def _unavailable(mod, card):
    import mod_warnings
    from mod_library import unavailable_reason
    notes = mod_warnings.profile(mod)
    if notes:
        _about(card, (unavailable_reason(mod), *notes), warnings=True)
    else:
        browser(NOTICE, rows=["Back"], message=unavailable_reason(mod))


def mod_files(item, card):
    import mod_requirements
    import service_mods
    browser(WAIT, cards=[card], message="Checking available files")
    mod = _gamebanana_page(card[0])
    # A sparse profile may omit the display name, author or rating. Keep the
    # index description in that case, but never source downloads from it.
    for field in ("_sName", "_aSubmitter", "_aCategory", "_aRootCategory", "_sDescription",
                  "_bIsNsfw", "_bIsObsolete", "_bHasContentRatings", "_aContentRatings"):
        if field in item:
            mod.setdefault(field, item[field])
    description = _description(mod)
    files = _archives(mod)
    item["_ssuWarningBadge"] = any(f["_ssuWarnings"] for f in files)
    needs = mod_requirements.requirements(mod, card[0])
    if needs or card[0] in mod_requirements.SUPPORT:
        _requirements_page(mod, card, files, description, needs)
        return
    if not files:
        _unavailable(mod, card)
        return
    page, cursor = 1, 0
    pages = (len(files)+4)//5
    book = service_mods.state()
    while True:
        part = files[(page-1)*5:page*5]
        names = ["  /  ".join(filter(None, (_installed_file(card[0], f, book), _file_label(f)))) for f in part]
        press, cursor, _ = _download_page(mod, card, description, part, names,
                                         [f.get("_ssuWarnings", ()) for f in part], page, pages, cursor, book=book)
        if press == BACK:
            return
        if press in (PREV, NEXT):
            page = min(pages, max(1, page+(1 if press == NEXT else -1)))
            cursor = 0
            continue
        if press == X and _download_choice(mod, part[cursor], card):
            return


def _installed_type(key, entry):
    """Classify older and FTP installs locally, without opening every asset."""
    import re
    import service_mods
    root = _ROOTS.get(str(entry.get("category", "")).casefold())
    if root:
        return root
    if entry.get("costume_only"):
        return "Skins"
    if entry.get("hdr"):
        return "Modpacks"
    names = set()
    if re.fullmatch(r"[0-9]+-[0-9]+-[0-9a-f]{32}", key):
        for sub in entry.get("folders", ()):
            if not re.fullmatch(r"[0-9]{3,}", sub):
                continue
            folder = os.path.join(service_mods.ROOT, "files", key, sub)
            try:
                names.update(n.casefold() for n in os.listdir(folder))
                if "stream;" in names and os.path.isdir(os.path.join(folder,"stream;","sound","bgm")):
                    names.add("bgm")
            except OSError:
                continue
    if "stage" in names or "config_stage.toml" in names:
        return "Stages"
    if "config_param.toml" in names or ("fighter" in names and entry.get("skyline")):
        return "Gameplay"
    if "fighter" in names:
        return "Skins"
    if "bgm" in names:
        return "Music Packs"
    if "effect" in names:
        return "Effects"
    if entry.get("skyline"):
        return "Skyline"
    if "ui" in names:
        return "UI"
    return "Other/Misc"


def _catalog_page(page, term, category=0):
    from urllib.parse import quote
    url = (API + "Index?_nPage=%d&_nPerpage=%d&_aFilters%%5BGeneric_Game%%5D=6498"
           "&_csvProperties=_idRow,_sName,_aPreviewMedia,_aSubmitter,_aCategory,_aRootCategory,_bIsObsolete,_bIsNsfw,_bHasContentRatings") % (page, PER_PAGE)
    if category:
        url += "&_aFilters%5BGeneric_Category%5D=" + str(category)
    if term:
        url += "&_aFilters%5BGeneric_Name%5D=contains," + quote(term, safe="")
    result = public_json(url)
    return result["_aRecords"][:PER_PAGE], int(result["_aMetadata"]["_nRecordCount"])


# The GameBanana Skyline feed omits dependencies distributed by the authors
# outside GameBanana. Put the existing installers before the live results.
_PLUGIN_USES = {
    "stage_config": "Custom stage rules and hazards",
    "param_hook": "Shared fighter and gameplay parameters",
    "spicy_spirits": "Custom Spirit Battles",
    "imgui_smash": "In-game tools and menus",
    "the_csk_collection": "Extra fighter slots and roster support",
    "one_slot_eff": "Costume-specific visual effects",
    "smashline": "Custom movesets and fighter scripts",
    "nro_hook": "Support for loading game modules",
}


def _plugin_targets(term):
    import mod_requirements as req
    import re
    def normalized(text):
        return re.sub(r"[\s_.-]", "", text.casefold())
    query = normalized(term)
    labels = {key: p.title + " " + p.repo + " " + p.filename for key, p in req.OPTIONAL.items()}
    labels.update(req.SUPPORT_TITLES)
    return [key for key, title in labels.items() if not query or
            query in normalized(key + " " + title + " " + _PLUGIN_USES.get(key, ""))]


def _plugin_cards(targets, book):
    import mod_requirements as req
    import service_mods, skyline_deps
    shared = set(targets).intersection(req.SUPPORT_TITLES)
    ready = skyline_deps.available(service_mods.ROOT, shared) if shared else set()
    cards, statuses, uses = [], [], []
    for key in targets:
        plugin = req.OPTIONAL.get(key)
        status = req.action(key, book, ready)
        if plugin:
            name, author = plugin.name, plugin.repo.split("/")[0]
            group = "Plugin  /  v" + plugin.tag.lstrip("v")
            if plugin.key in book.get("pending_delete", ()) and status == "Download":
                status = "Restart to remove"
        else:
            name, version = req.SUPPORT_INFO[key]
            author = ""
            group = "Support  /  " + (version.replace("for ", "SSBU ") if version.startswith("for ") else
                                     "v" + version.split()[0])
        # No GameBanana ID or artwork. Never pass an installer to mod_files.
        cards.append((0, name, author, group, 0))
        statuses.append(status)
        uses.append(_PLUGIN_USES.get(key, "Support for compatible mods"))
    return cards, ["Plugins", "Installers", "plugin_installers", *statuses, *uses], ready


def _choose_plugin(target, card, book, ready):
    import mod_requirements as req
    try:
        if target in req.OPTIONAL:
            _plugin_choice(card, book, target)
        else:
            _support_choice(card, req.SUPPORT_TITLES[target], target, ready)
    except InterruptedError:
        return
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError):
        browser(NOTICE, rows=["Back"], message="Could not verify this download. Select it again to retry.")


def catalog(local=False):
    import service_mods
    # Keep the last few result pages during a visit. Back from files is instant
    # and switching to Installed always reads the authoritative mod library.
    cached, terms, at = {}, ["", ""], [[1, 0], [1, 0]]
    selected, installed_types = [0, 0], {}
    try:
        while True:
            page, cursor = at[local]
            term = terms[local]
            label, root, category = MOD_TYPES[selected[local]]
            book = service_mods.state()
            jobs, note = [], ""
            plugins = _plugin_targets(term) if not local and root == "Skyline" else []
            extra = (len(plugins) + PER_PAGE - 1) // PER_PAGE
            if page <= extra:
                targets = plugins[(page-1)*PER_PAGE:page*PER_PAGE]
                cards, rows, ready = _plugin_cards(targets, book)
                # The first live page is fetched only if the player requests it.
                pages, flags = extra + 1, []
            elif local:
                keys = []
                for k, entry in book["installed"].items():
                    if term.casefold() not in entry["title"].casefold():
                        continue
                    if category and not (root == "Skyline" and entry.get("skyline")):
                        if k not in installed_types:
                            installed_types[k] = _installed_type(k, entry)
                        if installed_types[k] != root:
                            continue
                    keys.append(k)
                count = len(keys)
                page = min(page, max(1, (count + PER_PAGE - 1) // PER_PAGE))
                chunk = keys[(page-1)*PER_PAGE:page*PER_PAGE]
                cards = [_local_card(k, book) for k in chunk]
                jobs = [(c[0], None) for c in cards]
                flags = [book["installed"][k].get("warnings") or _legacy_notices.get(k) for k in chunk]
            else:
                remote_page = page - extra
                key = (category, term, remote_page)
                if key not in cached:
                    browser(WAIT, message="Loading GameBanana")
                    try:
                        if len(cached) >= 5:
                            del cached[next(iter(cached))]
                        cached[key] = _catalog_page(remote_page, term, category)
                    except (OSError, ValueError, KeyError, RuntimeError):
                        note = "GameBanana is unavailable. Choose Retry."
                items, count = cached.get(key, ([], 0))
                existing = {k.split("-", 1)[0] for k in book["installed"]}
                cards = [_card(item, int(str(item["_idRow"]) in existing)) for item in items]
                jobs = [(c[0], item) for c, item in zip(cards, items)]
                flags = [any(item.get(field) for field in ("_ssuWarningBadge", "_bIsObsolete", "_bIsNsfw",
                                                          "_bHasContentRatings", "_aContentRatings")) for item in items]
            if page > extra:
                pages = extra + max(1, (count+PER_PAGE-1)//PER_PAGE)
                rows = [label, f"{count:,} mod" if count == 1 else f"{count:,} mods"]
            cursor = min(cursor, max(0, len(cards)-1))
            _previews(jobs[cursor:] + jobs[:cursor])
            press, cursor, _ = browser(LIBRARY if local else CATALOG, term, page, pages, cursor, cards,
                                       rows=rows, message=note,
                                       warnings=[("!",) if flag else () for flag in flags])
            at[local] = [page, cursor]
            if press == BACK:
                if term:
                    terms[local], at[local] = "", [1, 0]
                    continue
                return
            if press in (PREV, NEXT):
                at[local] = [min(pages, max(1, page+(1 if press == NEXT else -1))), 0]
            elif press == FILTER:
                action, choice, _ = browser(TYPES, label, cursor=selected[local],
                                             rows=[row[0] for row in MOD_TYPES],
                                             message="Installed" if local else "GameBanana")
                if action == X and 0 <= choice < len(MOD_TYPES) and choice != selected[local]:
                    selected[local], at[local] = choice, [1, 0]
            elif press == INSTALLED:
                local = not local
            elif press == DONE and local:
                if book.get("play_mode", "regular") == "regular":
                    _load_order()
                else:
                    notice("Load order", "Choose Regular in Manage mod library to edit the order.")
            elif press == SEARCH:
                action, _, query = browser(KEYBOARD, term, cursor=10)
                if action == DONE:
                    terms[local], at[local] = query.strip(), [1, 0]
            elif press == X and cards:
                if page <= extra:
                    _choose_plugin(targets[cursor], cards[cursor], book, ready)
                elif local:
                    toggle(chunk[cursor], cards[cursor])
                else:
                    _previews([jobs[cursor]])
                    mod_files(items[cursor], cards[cursor])
    finally:
        _previews([])


def _choose_folders(entry):
    from mod_compat import active_folders
    folders = entry["folders"]
    selected = set(active_folders(entry))
    page = cursor = 0
    while True:
        chunk = folders[page:page+5]
        rows = ["Enable selected (%d)" % len(selected) if selected else "Select at least one folder"]
        for sub in chunk:
            name = entry.get("leaves", {}).get(sub, sub)
            rows.append(("On    " if sub in selected else "Off   ") + name)
        if page + len(chunk) < len(folders):
            rows.append("Next page")
        if page:
            rows.append("Previous page")
        press, cursor = menu("Mod folders", rows, "Select or toggle / Cancel", cursor)
        if press != X:
            return None
        if cursor == 0:
            if selected:
                return [sub for sub in folders if sub in selected]
        elif cursor <= len(chunk):
            selected.symmetric_difference_update([chunk[cursor-1]])
        else:
            page += 5 if rows[cursor] == "Next page" else -5
            cursor = 0


def _mod_details(entry):
    details = entry["file"]
    if entry.get("skyline"):
        details = "Skyline plugin. Restart SSU after changes. Online players need matching mods."
    elif entry.get("costume_only"):
        details = "Costume only. No moveset or extra fighter. " + ", ".join(entry["slots"][:3])
    elif entry.get("profile") == "ice_ball_c01":
        details = "Older Freeze Ball pack for costume 2. Reinstall with the original plugin to match players using the full pack."
    if entry.get("desktop_libraries"):
        details = "Desktop libraries skipped on PS5. " + details
    return details


# The service worker serializes settings actions. Keep unfinished edits out of
# the persisted library and the running session until one complete apply.
_mod_edits = {}
_apply_errors = {}


def settings_snapshot(details=False):
    import service_mods
    return service_mods.snapshot(_mod_edits, details=details)


def _commit_mods(book, changes):
    import service_mods
    if not changes:
        return False
    _progress("Applying mod selection")
    started = time.monotonic()
    try:
        live = service_mods.apply_changes(book, changes, progress=_progress)
    except (ValueError, RuntimeError) as error:
        reason = str(error) if isinstance(error, ValueError) and str(error) else "Check SSU Log/launch.log."
        _apply_errors.update(dict.fromkeys(changes, "Apply failed. Previous selection kept. " + reason))
        raise
    except OSError as error:
        reason = "Storage error. Check SSU Log/launch.log."
        if isinstance(error.errno, int):
            native.log("Mod apply OS error: %d" % error.errno)
        if error.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)):
            reason = "Console storage is full. Free space and retry Apply Mods."
        _apply_errors.update(dict.fromkeys(changes, "Apply failed. Previous selection kept. " + reason))
        raise ValueError(reason + " Your saved selection is unchanged.") from error
    for key in changes:
        _apply_errors.pop(key, None)
    native.log("Applied %d mod changes together in %.2f s" % (len(changes), time.monotonic() - started))
    return live


def _save_edits():
    import service_mods
    if not _mod_edits:
        return
    book = service_mods.state()
    if book.get("play_mode", "regular") != "regular" or any(k not in book["installed"] for k in _mod_edits):
        _mod_edits.clear()
        raise ValueError("The mod library changed. Check the switches in Settings.")
    _commit_mods(book, _mod_edits.copy())
    _mod_edits.clear()


def _installed_warnings(key, entry):
    """Older installs predate saved notices. Resolve only the opened archive."""
    import mod_warnings
    if "warnings" in entry:
        extra = mod_warnings.setup_notes(key.split("-", 1)[0])
        return mod_warnings.combine(extra, entry["warnings"]) if extra else entry["warnings"]
    if key in _legacy_notices:
        return _legacy_notices[key]
    import mod_library
    try:
        mid, fid, checksum = mod_library.source(key)
        if not mid:
            return ()
        browser(WAIT, message="Checking mod notices")
        page = _gamebanana_page(mid)
        notes = mod_warnings.profile(page)
        for file in _archives(page):
            if (str(file.get("_idRow")) == str(fid) and
                    str(file.get("_sMd5Checksum") or "").lower() == checksum):
                notes = file["_ssuWarnings"]
                break
        if len(_legacy_notices) >= 64:
            _legacy_notices.clear()
        _legacy_notices[key] = notes
        return notes
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError):
        return ()


def toggle(key, card=None, *, linked=False):
    import service_mods
    from mod_compat import active_folders
    book = service_mods.state()
    entry = book["installed"][key]
    if book.get("play_mode", "regular") != "regular" or entry.get("hdr"):
        return notice("Play mode", "Use Manage mod library to change play mode. Choose Regular to edit individual mods.")
    if card is None and key in _mod_edits:
        # Turning a pending disable back on can introduce a new conflict.
        if _mod_edits[key] is None:
            restored = dict(_mod_edits)
            del restored[key]
            candidate, keys = service_mods.preview_changes(book, restored)
            if not _review_conflicts(dict(candidate, enabled=keys), {key}):
                return
        del _mod_edits[key]
        _apply_errors.pop(key, None)
        return
    enabled = key in book["enabled"]
    if card is not None:
        import mod_feedback
        action = "Disable" if enabled else "Enable"
        code, reason = service_mods.result(key, book)
        details = mod_feedback.LABELS[code] + " - " + (reason if code in (
            mod_feedback.FAILED, mod_feedback.SKIPPED, mod_feedback.PARTIAL, mod_feedback.CHANGED)
            else _mod_details(entry))
        warnings = _installed_warnings(key, entry)
        if key in _apply_errors:
            warnings = (_apply_errors[key], *warnings)
        while True:
            selection = browser(MANAGE, "linked" if linked else "", cards=[card], rows=[action, "Delete", "Back"],
                                warnings=[warnings]*3, message=details)[:2]
            if selection[0] == DONE and card[0] and not linked:
                try:
                    mod_files({"_idRow": card[0], "_sName": entry["title"]}, card)
                except (OSError, ValueError, RuntimeError, KeyError, TypeError):
                    browser(NOTICE, rows=["Back"], message="Cannot load GameBanana. Saved setup notes are available with Square.")
                return
            if selection[0] != INSTALLED:
                break
            _guide(card, None, None, key=key)
        if selection == (X, 1):
            if browser(CONFIRM, "delete", cards=[card], rows=["Delete installed copy", "Cancel"], cursor=1,
                       message="Remove this mod from Installed and disable it? FTP originals are kept.")[:2] == (X, 0):
                _progress("Removing mod")
                removed = service_mods.delete_mod(key, _progress)
                _apply_errors.pop(key, None)
                native.log("Mod removal: " + ("complete" if removed else "pending restart"))
                browser(NOTICE, rows=["Back"], message="Mod deleted." if removed else
                        "Removed from Installed. Restart SSU to finish deleting files.")
            return
        if selection != (X, 0):
            return
    folders = None
    if not enabled:
        folders = _choose_folders(entry) if len(entry["folders"]) > 1 else active_folders(entry)
        if folders is None:
            return
        changes = _mod_edits.copy() if card is None else {}
        changes[key] = folders
        candidate, keys = service_mods.preview_changes(book, changes)
        if not _review_conflicts(dict(candidate, enabled=keys), {key}):
            return
    if card is None:
        _mod_edits[key] = folders
        return
    # The Installed card already identifies the mod and the requested action.
    # Return straight to the same grid after publishing the updated selection.
    _commit_mods(book, {key: folders})


def _pick_row(title, rows, start=0):
    if not rows:
        return None
    page, cursor = divmod(start, 6)
    while True:
        offset = page * 6
        part = rows[offset:offset+6]
        options = list(part)
        if offset + len(part) < len(rows):
            options.append("Next page")
        if page:
            options.append("Previous page")
        press, choice = menu(title, options, "Select / Back", cursor)
        if press != X:
            return None
        if choice < len(part):
            return offset + choice
        page += 1 if options[choice] == "Next page" else -1
        cursor = 0


def _tool_pick(title, rows, hint, start=0):
    if not rows:
        return None
    page, cursor = divmod(start, 6)
    pages = (len(rows) + 5) // 6
    while True:
        part = rows[page*6:page*6+6]
        press, choice, _ = browser(TOOLS, title, page+1, pages, min(cursor, len(part)-1),
                                    rows=part, message=hint)
        if press in (PREV, NEXT):
            page = max(0, min(pages-1, page + (1 if press == NEXT else -1)))
            cursor = 0
        elif press == X and 0 <= choice < len(part):
            return 6 * page + choice
        else:
            return None


def _tool_report(title, lines, hint, section="report"):
    return _about((0, title, "", "", 0), lines, section=section, heading=hint)


def _check_profiles(book, *, updates):
    """Share one fresh lookup per GameBanana page between both checks.
    Never put a network response into the saved library during a check."""
    import mod_library, mod_requirements
    profiles = {}
    def lookup(mid):
        page = _gamebanana_page(mid)
        if isinstance(page.get("_aRequirements"), list):
            profiles[mid] = mod_requirements.requirements(page, mid)
        return page
    if updates:
        newer, unavailable = mod_library.updates(book, lookup, _progress)
        return profiles, newer, unavailable
    # Older installs have no saved guides. Failure to fetch a guide
    # still permits checking local conflicts and sorting known rules.
    tried = set()
    for key in book["enabled"]:
        mid = mod_library.source(key)[0]
        entry = book["installed"][key]
        if mid and mid not in tried and "requirements" not in (entry.get("guide") or {}):
            tried.add(mid)
            _progress("Checking requirements for " + entry["title"])
            try:
                lookup(mid)
            except (OSError, KeyError, ValueError, RuntimeError, TypeError, AttributeError):
                pass
    return profiles, [], []


def _order_results(book, profiles, *, auto=False):
    import mod_library, mod_feedback, service_mods
    order, moves, issues, notes = mod_library.order_plan(book, profiles)
    saved = False
    if auto and moves:
        if not _tool_report("Review load order", moves,
                            "Required mods load first. All switches and variants stay as selected.", "sort"):
            return None
        _progress("Applying load order")
        mod_library.save_order(book, order, _progress)
        book = service_mods.state()
        _, moves, issues, notes = mod_library.order_plan(book, profiles)
        saved = True
    _progress("Comparing active folders")
    identical = []
    issues += mod_feedback.overlaps(book, set(book["enabled"]), service_mods.ROOT, identical=identical, full=True)
    checks = ["Load " + change + "." for change in moves] + issues
    summary = ["%d enabled mods. %d identical files shared." % (len(book["enabled"]), len(identical))]
    if saved:
        summary.insert(0, "Order saved. Reopen SSU to apply the new order.")
    elif auto:
        summary.insert(0, "No safe order changes found. Your selection is unchanged.")
    if not checks:
        summary.append("No conflicts found in the files and requirements checked.")
    if notes:
        summary.append("%d requirements or listings need a manual check." % len(notes))
    return checks, notes, summary, saved


def _show_order_results(result):
    checks, notes, summary, saved = result
    _tool_report("Order saved" if saved else "Load order",
                 summary + checks + notes,
                 "%d unresolved. The last replacement wins." % len(checks) if checks else "Active folders checked",
                 "issues" if checks else "report")


def _load_order():
    import service_mods
    book = service_mods.state()
    if not book["installed"]:
        return browser(NOTICE, rows=["Back"], message="No mods installed.")
    if book.get("play_mode", "regular") != "regular":
        return notice("Mod tools", "Choose Regular to edit individual mods.")
    choice = _tool_pick("Installed mods", ["Check for updates and conflicts", "Auto-sort enabled mods",
                        "Manual load order", "Check conflicts offline"],
                        "Checks leave your mods unchanged. Review the proposed order before saving.")
    if choice is None:
        return
    if choice == 2:
        return _manual_order()
    if choice == 3:
        return _show_order_results(_order_results(book, {}))
    profiles, newer, unavailable = _check_profiles(book, updates=choice == 0)
    result = _order_results(book, profiles, auto=choice == 1)
    if choice == 1:
        if result:
            _show_order_results(result)
        return
    checks, notes, summary, _ = result
    cursor = 0
    while True:
        cursor = _tool_pick("Check results", ["Conflicts and load order   /   %d" % len(checks),
                           "GameBanana updates   /   %d" % len(newer), "Auto-sort enabled mods",
                           "Needs manual review   /   %d" % (len(unavailable) + len(notes))],
                           summary[0] + " Updates are optional.", cursor)
        if cursor is None:
            return
        if cursor == 0:
            _show_order_results(result)
        elif cursor == 1:
            return _review_updates(book, newer, unavailable)
        elif cursor == 2:
            after = _order_results(book, profiles, auto=True)
            if after:
                _show_order_results(after)
                return
        else:
            lines = ["Could not check updates for " + title + "." for title in unavailable] + notes
            _tool_report("Manual review", lines or ["No unavailable listings or unresolved requirements."],
                         "GameBanana checks cover linked downloads. FTP files are checked locally.")


def _manual_order():
    import service_mods, mod_library
    book = service_mods.state()
    rows = mod_library.folder_rows(book)
    order = list(rows)
    if not order:
        return notice("Load order", "No mods installed.")
    def choices():
        return ["%d  %s%s" % (i+1, "" if rows[k]["enabled"] else "[Off]  ", rows[k]["name"])
                for i, k in enumerate(order)]
    cursor = 0
    while True:
        i = _tool_pick("Manual load order", ["Save order"] + choices(), "Select a folder to move. Last replacement wins.", cursor + 1)
        if i is None:
            return
        if i == 0:
            if list(rows) != order:
                _progress("Applying load order")
                mod_library.save_selection(book, order, {}, _progress)
                notice("Order saved", "Reopen SSU to apply the new order.")
            return
        i -= 1
        target = _tool_pick("Move to position", choices(), "Choose the new location for this folder.", i)
        if target is not None:
            order.insert(target, order.pop(i))
            cursor = target


def _fetch_list_item(mid, fid, checksum):
    _progress("Checking GameBanana file")
    page = _gamebanana_page(mid)
    file = next((f for f in _archives(page) if (not fid or int(f["_idRow"]) == fid)
                 and (not checksum or str(f.get("_sMd5Checksum") or "").lower() == checksum)), None)
    if file and not fid and not checksum and file["_ssuRank"] in ("Older", "Obsolete", "Unavailable"):
        raise ValueError("No current verified file is available. No substitute was selected.")
    if not file:
        raise ValueError("The listed file is unavailable or has changed. No substitute was selected.")
    return _install_file(page, file, _card(page))


def _import_ftp():
    import service_mods
    installed = service_mods.state()["installed"]
    names = [n for n in service_mods.ftp_sources() if service_mods.ftp_key(n) not in installed]
    if not names:
        return notice("No new FTP mods", "Copy one folder per mod or ZIP, 7z, RAR or NRO files into "
                      "/data/opensmash/ultimate/mods/ and select Import FTP mods again.")
    labels = [name.encode("utf-8", "replace").decode().replace("\n", " ").replace("\r", " ") for name in names]
    choice = _pick_row("Import FTP mods", ["Import all new mods (%d)" % len(names)] + labels)
    if choice is None:
        return
    done, failed = 0, []
    for i in (range(len(names)) if not choice else [choice - 1]):
        title = labels[i]
        try:
            _progress("Importing " + title)
            key = _install_file({"_sName": title}, {"_sFile": title}, (0, title, "", "FTP import", 0),
                                ftp_name=names[i])
            if key:
                done += 1
                native.log("FTP import installed")
        except InterruptedError:
            break
        except (OSError, ValueError, RuntimeError) as error:
            failed.append(title + " - " + str(error))
            native.log("FTP import failed (%s)" % type(error).__name__)
    notice("FTP import", "%d installed, %d failed. Enable imported mods in Installed." % (done, len(failed)))
    if failed:
        _pick_row("Could not import", failed)


def _review_updates(book, newer, missing):
    import mod_library
    if not newer:
        return notice("Updates", "No current file available for %d mod(s)." % len(missing) if missing else "No newer downloads found.")
    title = "Updates" + ("   /   %d unavailable" % len(missing) if missing else "")
    i = _tool_pick(title, [page["_sName"] + "   /   " + _file_label(file) for _, page, file in newer],
                   "Select a file to review the update. Nothing installs automatically.")
    if i is None:
        return
    key, page, file = newer[i]
    if browser(CONFIRM, "update", cards=[_card(page)], rows=["Install new file", "Cancel"], cursor=1,
               message="Installed   " + book["installed"][key]["file"] + "   /   New   " + _file_label(file),
               warnings=[file.get("_ssuWarnings", ())]*2)[:2] != (X, 0):
        return
    _progress("Downloading update")
    new = _install_file(page, file, _card(page))
    if new:
        mod_library.replace_version(key, new, _progress, review=_review_conflicts)
        notice("Update saved", "The previous download is still in Installed. Reopen SSU to apply changes.")


def _library_tools():
    import service_mods, mod_library, hdr_console
    book = service_mods.state()
    current = book.get("play_mode", "regular")
    actions = ["Mod tools and load order", "File conflicts", "Check for updates", "Export OpenSmash list",
               "Import OpenSmash list", "Disable all mods", "Import FTP mods", "Play mode   /   " + current.upper()]
    if current != "regular":
        actions = actions[-1:]
    if current == "hdr":
        actions.insert(0, "HDR Quickplay   /   " + ("On" if book.get("hdr_quickplay", True) else "Off"))
    press, choice = menu("Manage mod library", actions)
    if press != X:
        return
    if current == "hdr" and choice == 0:
        book["hdr_quickplay"] = not book.get("hdr_quickplay", True)
        service_mods.save(book)
        return notice("HDR Quickplay", "Reopen SSU to apply your lobby preference.")
    if choice == len(actions) - 1:
        modes = ("regular", "vanilla", "hdr", "combined")
        have = hdr_console.installed(book)
        press, i = menu("Play mode", ["Regular   /   My mods", "Vanilla   /   Remember mods",
                       ("HDR   /   " if have else "Download HDR   /   ") + hdr_console.PIN["version"],
                       "Combined   /   HDR with my mods"],
                       "Selection applies on restart", modes.index(current))
        if press != X or modes[i] == current:
            return
        if i in (2, 3) and not have:
            if menu("HewDraw Remix", ["Download and install HDR (1.40 GB)", "Cancel"],
                    "Includes third-party plugins. Verify free space first.", 1) != (X, 0):
                return
        _progress("Preparing play mode")
        hdr_console.switch(modes[i], _progress)
        return notice("Play mode saved", "Reopen SSU to start " + modes[i].upper() + ".")
    if choice == 0:
        return _load_order()
    if choice == 1:
        return _show_order_results(_order_results(book, {}))
    elif choice == 2:
        return _review_updates(book, *mod_library.updates(book, _gamebanana_page, _progress))
    elif choice == 3:
        notice("OpenSmash list saved", "Share this JSON file   " + mod_library.export_list())
    elif choice == 4:
        files = mod_library.lists()
        if not files:
            return notice("No OpenSmash lists", "Put an exported JSON list in " + mod_library.list_dir())
        i = _pick_row("Import OpenSmash list", files)
        if i is None:
            return
        rows = mod_library.read_list(files[i])
        if menu("Import %d folders" % len(rows), ["Download missing mods and apply list", "Cancel"],
                "Keeps other mods. Plugins ask before installation.", 1) != (X, 0):
            return
        _progress("Matching installed folders")
        got, matched, absent = mod_library.import_list(rows, _fetch_list_item, _progress, review=_review_conflicts)
        notice("Mod list", "%d downloads, %d matched folders, %d missing. Reopen SSU to apply changes."
               % (got, matched, len(absent)))
        if absent:
            _pick_row("Missing folders", absent)
    elif choice == 5 and book["enabled"]:
        if menu("Disable all mods?", ["Disable and keep downloads", "Cancel"], index=1) == (X, 0):
            service_mods.apply_enabled(book, [], _progress)
            notice("Mods disabled", "Reopen SSU for a clean session.")
    elif choice == 6:
        _import_ftp()


def in_game(page, index=0):
    import service_mods
    try:
        if page == "discard_mods":
            for key in _mod_edits:
                _apply_errors.pop(key, None)
            _mod_edits.clear()
            return True
        if page in ("apply_mods", "library", "tools", "browse", "mods", "patch"):
            _save_edits()
            if page == "apply_mods":
                return True
        if page == "patch":
            service_mods.change_patches(index)
        elif page == "toggle":
            toggle(list(service_mods.state()["installed"])[index])
        elif page == "online":
            return online()
        elif page == "account":
            return account()
        elif page == "tools":
            _library_tools()
        else:
            if page not in ("mods", "library", "browse"):
                return False
            catalog(local=page == "library")
        return True
    except InterruptedError:
        return False
    except (OSError, ValueError, IndexError, KeyError, ImportError, RuntimeError, SystemExit) as error:
        native.log("Service %s failed (%s)" % (page, type(error).__name__))
        notice("SmashStation Ultimate", str(error) if isinstance(error, (ValueError, OSError)) else "Unable to complete this action.")
        return False


def _log_skipped_resources(book, root):
    """Record incomplete packs without logging paths or changing the selected mods."""
    import re
    generation = book.get("generation")
    if not (book.get("enabled") and isinstance(generation, str)
            and re.fullmatch(r"set-[0-9]+", generation)):
        return
    try:
        with open(os.path.join(root, generation, "applied.json"), "rb") as f:
            # A diagnostic must not turn a large library into a boot failure.
            raw = f.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            native.log("Mod resource summary too large for launch log")
            return
        report = json.loads(raw.decode("utf-8"))
        skipped = report.get("skipped", {}) if isinstance(report, dict) else None
        if not isinstance(skipped, dict):
            return
        checks = report.get("stage_checks")
        if type(checks) is int and 0 < checks <= 1000000:
            native.log("Stage resources verified: %d" % checks)
        extra = report.get("roster_additions")
        if type(extra) is int and 0 < extra <= 1000000:
            native.log("Additional visible roster entries: %d" % extra)
        counts = {}
        for folder, paths in skipped.items():
            if not isinstance(paths, list):
                continue
            key = folder.partition("/")[0]
            totals = counts.setdefault(key, [0, 0])
            for path in paths:
                if isinstance(path, str):
                    totals[0] += 1
                    totals[1] += path.lower().startswith(("stream:/sound/", "sound/"))
        for pos, key in enumerate(book["enabled"], 1):
            total, audio = counts.get(key, (0, 0))
            if total:
                native.log("Mod #%d skipped resources=%d audio=%d" % (pos, total, audio))
    except (OSError, ValueError, RecursionError, MemoryError) as exc:
        native.log("Mod resource summary unavailable (%s)" % type(exc).__name__)


def home(user=-1):
    """Select the current mount once, without a launcher prompt or countdown."""
    global ACCOUNT, PUBLIC_KEY
    import service_mods
    from account_service_config import KEY
    PUBLIC_KEY = KEY
    ACCOUNT = "/data/opensmash/account/%08x" % user if user >= 0 else None
    os.environ["OPENSMASH_SESSION_MODE"] = "local"
    book = service_mods.state()
    try:
        service_mods.collect_deletes(book)
        service_mods.ftp_folder()
    except (OSError, ValueError) as error:
        native.log("Mod library maintenance deferred (%s)" % type(error).__name__)
    mode = book.get("play_mode", "regular")
    native.log("Mods: mode %s, %d installed, %d enabled, %d pending removal, plugin recovery %s" %
               (mode, len(book["installed"]), len(book["enabled"]), len(book.get("pending_delete", ())),
                "on" if os.environ.get("SSU_PLUGIN_RECOVERY") == "1" else "off"))
    for position, key in enumerate(book["enabled"], 1):
        item = book["installed"].get(key, {})
        # Identify the active selection without logging personal FTP file names.
        source = ("FTP" if key.startswith("0-1-") else "Optional plugin" if key.startswith("0-2-")
                  else "GameBanana" if not item.get("hdr") else "HDR")
        ids = key.split("-", 2)[:2]
        public = " " + "-".join(ids) if source == "GameBanana" and len(ids) == 2 and all(x.isdecimal() for x in ids) else ""
        native.log("Enabled #%d: %s%s, %d folders, %d plugins" %
                   (position, source, public, len(item.get("selected_folders", item.get("folders", [])) or []),
                    len(item.get("plugin_files", []) or [])))
    if os.environ.get("SSU_PLUGIN_RECOVERY") != "1":
        _log_skipped_resources(book, service_mods.ROOT)
    if book.get("play_mode") == "hdr" and os.environ.get("SSU_PLUGIN_RECOVERY") != "1":
        os.environ["SSU_HDR_MODE"] = "1"
    else:
        os.environ.pop("SSU_HDR_MODE", None)
    if book.get("hdr_quickplay", True):
        os.environ.pop("SSU_HDR_NO_QUEUE", None)
    else:
        os.environ["SSU_HDR_NO_QUEUE"] = "1"
    if not ACCOUNT or not service_mods.prepare_online(book, native):
        return "local"
    # app.c passes --online. Let the shared client read the saved lobby and
    # room code. A forced relay here would override every in-game selection.
    os.environ["SSBU_ONLINE_TICKET_FILE"] = os.path.join(ACCOUNT, "lobby_ticket.txt")
    os.environ["SSBU_NET_LOG"] = "1"
    os.environ["OPENSMASH_SESSION_MODE"] = "ready"
    try:
        saved = read_private("session")
        if saved and activate(saved):
            return "online"
    except (ValueError, OSError, KeyError, RuntimeError):
        native.log("Account refresh unavailable. Select Online to retry.")
    return "ready"
