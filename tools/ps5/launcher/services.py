"""DualSense launcher for the upstream OpenSmash account, lobbies and GameBanana."""
import json
import os
import time
import _opensmash_io as native

X, BACK, LEFT, RIGHT = 0x4000, 0x2000, 0x80, 0x20
REGIONS = (("NA East", "na"), ("Europe", "eu"), ("South America", "sa"))
ACCOUNT = None
PUBLIC_KEY = None


def menu(title, rows, hint="X Select    Circle Back", index=0, timeout=0):
    # The game maps A to Circle and B to Cross on a default DualSense.
    hint = hint.replace("X ", "{accept} ").replace("Circle", "X").replace("{accept}", "Circle")
    return native.choose(title, rows, hint, index, timeout)


def status(title, text):
    menu(title, [], text)


def notice(title, text):
    words = str(text).split()
    lines = [""]
    for word in words:
        if len(lines[-1]) + len(word) > 65:
            lines.append("")
        lines[-1] += (" " if lines[-1] else "") + word
    menu(title, lines[:6], "X or Circle to return")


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
        book = service_mods.state()
        limited = [e.get("title", "Mod") for k, e in book["installed"].items()
                   if k in book["enabled"] and (e.get("skyline") or e.get("profile"))]
        if limited:
            notice("Local play", f"{limited[0][:48]} requires local play. Disable local mods and reopen SSU.")
        else:
            notice("Local play", "SSU could not verify the current mod selection. Reopen SSU and check launch.log.")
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
    native.log("Official lobby status: " + " / ".join(rows))
    menu("Regional lobbies", rows, "X or Circle to return")


# The native browser keeps input and drawing on the game's frame loop.
# Catalog and file requests run on the service worker. A single replaceable
# preview queue avoids a pile-up of requests when paging quickly.
CATALOG, LIBRARY, FILES, KEYBOARD, WAIT, CONFIRM, MANAGE, NOTICE, ABOUT = range(1, 10)
PREV, NEXT, SEARCH, INSTALLED, DONE = 0x400, 0x800, 0x1000, 0x8000, 8
PER_PAGE = 8
API = "https://gamebanana.com/apiv12/Mod/"
_preview_jobs = []
_preview_busy = False


def browser(kind, query="", page=1, pages=1, cursor=0, cards=None, rows=None, message=""):
    return native.mod_view(kind, query, page, pages, cursor, cards or [], rows or [], message)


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
    from service_mods import display_title
    entry = book["installed"][key]
    number = key.split("-", 1)[0]
    row = int(number) if number.isdecimal() and len(number) <= 9 else 0
    return (row, display_title(entry), entry.get("author", ""), entry.get("category", ""),
            2 if key in book["enabled"] else 1)


def _size(file):
    size = int(file.get("_nFilesize") or 0)
    return ("%.1f MB" % (size/(1 << 20))) if size >= 1 << 20 else ("%d KB" % ((size+1023)//1024))


def _file_label(file):
    # An author may publish both a skin and an Echo fighter in the same post.
    # Keep their per-download description visible before the filename truncates.
    description = " ".join(str(file.get("_sDescription") or "").split())
    label = (description[:48] + "  /  ") if description else ""
    return _size(file) + "   " + label + file["_sFile"]


def _progress(stage, done=0, total=0):
    # MOD_WAIT returns immediately. Keep per-file calls bounded for large packs.
    unit = "folders" if stage == "Writing changed folders" else "files"
    browser(WAIT, unit if total else "", page=done, pages=total, message=stage)


def _description(mod):
    """Read the author's profile text without loading links or embedded media."""
    from html.parser import HTMLParser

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
            return text
    return ""


def _about(card, text):
    # Each native row has 192 bytes. Keep words together when possible, never
    # split a UTF-8 character, and bound the number of pages for huge posts.
    raw = text.encode("utf-8", "replace")[:32768]
    chunks = []
    while raw:
        end = min(len(raw), 138)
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
        press, _, _ = browser(ABOUT, page=page, pages=pages, cards=[card], rows=chunks[4*page-4:4*page])
        if press not in (PREV, NEXT):
            return
        page = min(pages, max(1, page+(1 if press == NEXT else -1)))


def mod_files(item, card):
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
                             message=label + ". Local play only. Downloads support files and builds on next launch.")
            if result[:2] != (X, 0):
                return False
            browser(WAIT, cards=[card], message="Checking original plugin")
            return True
        if profile != "ice_ball_c01":
            raise ValueError("This mod version needs a newer player.")
        result = browser(CONFIRM, "compatible", cards=[card],
                         rows=["Install with Freeze Ball", "Cancel"],
                         message="Luigi, costume 2 (c01). SSU handles the freeze effect locally. The Switch plugin stays out.")
        if result[:2] != (X, 0):
            return False
        browser(WAIT, cards=[card], message="Installing mod resources")
        return True
    browser(WAIT, cards=[card], message="Checking available files")
    mod = public_json(API + "%d/ProfilePage" % card[0])
    if int(mod["_aGame"]["_idRow"]) != 6498 or int(mod.get("_idRow", card[0])) != card[0]:
        raise ValueError("This submission does not match the selected mod.")
    description = _description(mod)
    files = [f for f in (mod.get("_aFiles") or []) if str(f.get("_sFile", "")).lower().endswith((".zip", ".7z", ".rar"))]
    if not files:
        types = sorted({os.path.splitext(str(f.get("_sFile", "")))[1].lower()[:10]
                        for f in mod.get("_aFiles") or []} - {""})
        reason = "Unsupported file type " + ", ".join(types[:3]) if types else "No files hosted on GameBanana."
        browser(NOTICE, rows=["Back"], message=reason + " Choose ZIP, 7z or RAR.")
        return
    page, cursor = 1, 0
    pages = (len(files)+4)//5
    while True:
        part = files[(page-1)*5:page*5]
        names = [_file_label(f) for f in part]
        press, cursor, _ = browser(FILES, page=page, pages=pages, cursor=cursor, cards=[card], rows=names,
                                   message=description[:260])
        if press == BACK:
            return
        if press == INSTALLED and description:
            _about(card, description)
            continue
        if press in (PREV, NEXT):
            page = min(pages, max(1, page+(1 if press == NEXT else -1)))
            cursor = 0
            continue
        chosen = part[cursor]
        press, answer, _ = browser(CONFIRM, cards=[card], rows=["Install  " + _size(chosen), "Cancel"],
                                   message=_file_label(chosen) if chosen.get("_sDescription") else chosen["_sFile"])
        if press != X or answer != 0:
            continue
        browser(WAIT, "download", message="Downloading mod")
        ref = "GameBanana submission %d, file %d" % (card[0], chosen["_idRow"])
        native.log("Checking " + ref)
        try:
            key = service_mods.install(item, chosen, confirm_costume=confirm_costume, confirm_profile=confirm_profile,
                                       progress=_progress)
        except InterruptedError:
            native.log("Cancelled " + ref)
            continue
        except TimeoutError as exc:
            native.log("Timed out " + ref)
            browser(NOTICE, rows=["Back"], message=str(exc))
            continue
        except ValueError as exc:
            native.log("Rejected " + ref + " (%s)" % type(exc).__name__)
            browser(NOTICE, rows=["Back"], message=str(exc))
            continue
        if key is None:
            continue
        entry = service_mods.state()["installed"][key]
        limited = entry.get("costume_only")
        native.log("Installed " + ref + (" as costume only" if limited else " " + entry.get("profile", "")))
        browser(NOTICE, rows=["Back"], message="Local plugin installed. Enable it in Installed and restart SSU." if entry.get("skyline") else
                "Costume only. Enable it in Installed." if limited else
                "Installed. Enable it in Installed. Online players must run matching mods.")
        return


def _catalog_page(page, term):
    from urllib.parse import quote
    url = (API + "Index?_nPage=%d&_nPerpage=%d&_aFilters%%5BGeneric_Game%%5D=6498"
           "&_csvProperties=_idRow,_sName,_aPreviewMedia,_aSubmitter,_aCategory") % (page, PER_PAGE)
    if term:
        url += "&_aFilters%5BGeneric_Name%5D=contains," + quote(term, safe="")
    result = public_json(url)
    return result["_aRecords"][:PER_PAGE], int(result["_aMetadata"]["_nRecordCount"])


def catalog(local=False):
    import service_mods
    # Keep the last few result pages during a visit. Back from files is instant
    # and switching to Installed always reads the authoritative mod library.
    cached, terms, at = {}, ["", ""], [[1, 0], [1, 0]]
    try:
        while True:
            page, cursor = at[local]
            term = terms[local]
            book = service_mods.state()
            jobs, note = [], ""
            if local:
                keys = [k for k, entry in book["installed"].items() if term.casefold() in entry["title"].casefold()]
                count = len(keys)
                chunk = keys[(page-1)*PER_PAGE:page*PER_PAGE]
                cards = [_local_card(k, book) for k in chunk]
                jobs = [(c[0], None) for c in cards]
            else:
                key = (term, page)
                if key not in cached:
                    browser(WAIT, message="Loading GameBanana")
                    try:
                        if len(cached) >= 5:
                            del cached[next(iter(cached))]
                        cached[key] = _catalog_page(page, term)
                    except (OSError, ValueError, KeyError, RuntimeError):
                        note = "GameBanana is unavailable. Press Circle to retry."
                items, count = cached.get(key, ([], 0))
                existing = {k.split("-", 1)[0] for k in book["installed"]}
                cards = [_card(item, int(str(item["_idRow"]) in existing)) for item in items]
                jobs = [(c[0], item) for c, item in zip(cards, items)]
            pages = max(1, (count+PER_PAGE-1)//PER_PAGE)
            cursor = min(cursor, max(0, len(cards)-1))
            _previews(jobs[cursor:] + jobs[:cursor])
            press, cursor, _ = browser(LIBRARY if local else CATALOG, term, page, pages, cursor, cards, message=note)
            at[local] = [page, cursor]
            if press == BACK:
                if term:
                    terms[local], at[local] = "", [1, 0]
                    continue
                return
            if press in (PREV, NEXT):
                at[local] = [min(pages, max(1, page+(1 if press == NEXT else -1))), 0]
            elif press == INSTALLED:
                local = not local
            elif press == SEARCH:
                action, _, query = browser(KEYBOARD, term, cursor=10)
                if action == DONE:
                    terms[local], at[local] = query.strip(), [1, 0]
            elif press == X and cards:
                if local:
                    toggle(chunk[cursor], cards[cursor])
                else:
                    _previews([jobs[cursor]])
                    mod_files(items[cursor], cards[cursor])
    finally:
        _previews([])


def toggle(key, card=None):
    import service_mods
    book = service_mods.state()
    entry = book["installed"][key]
    active = key in book["enabled"]
    action = "Disable" if active else ("Enable for local play" if entry.get("profile") or entry.get("skyline") else "Enable")
    details = entry["file"]
    if entry.get("skyline"):
        details = "Original plugin. Local play test. Restart SSU after changing this mod."
    elif entry.get("costume_only"):
        details = "Costume only. No moveset or extra fighter. " + ", ".join(entry["slots"][:3])
    elif entry.get("profile") == "ice_ball_c01":
        from mod_compat import plugin_build
        details = ("Older copy. Disable, restart SSU and download again for the original plugin."
                   if plugin_build() else "Local Freeze Ball rule and ice tint for costume 2 only.")
    if card is not None:
        if browser(MANAGE, cards=[card], rows=[action, "Back"], message=details)[:2] != (X, 0):
            return
    else:
        if menu(service_mods.display_title(entry), [details, action, "Back"], index=1) != (X, 1):
            return
    _progress("Disabling mod" if active else "Enabling mod")
    live = service_mods.enable(key, not active, progress=_progress)
    native.log("Updated mod selection for next start")
    text = "Close and reopen SmashStation Ultimate from PS5 Home to apply this change."
    if live:
        text = "Local selection updated. Textures change when drawn again."
    if card is not None:
        browser(NOTICE, rows=["Back"], message=text)
    else:
        notice("Mods saved", text)


def in_game(page, index=0):
    import service_mods
    try:
        if page == "patch":
            service_mods.change_patches(index)
        elif page == "toggle":
            toggle(list(service_mods.state()["installed"])[index])
        elif page == "online":
            return online()
        elif page == "account":
            return account()
        else:
            if page not in ("mods", "library", "browse"):
                return False
            catalog(local=page == "library")
        return True
    except (OSError, ValueError, IndexError, KeyError, ImportError, RuntimeError, SystemExit) as error:
        native.log("Service %s failed (%s)" % (page, type(error).__name__))
        notice("SmashStation Ultimate", str(error) if isinstance(error, (ValueError, OSError)) else "Unable to complete this action.")
        return False


def home(user=-1):
    """Select the current mount once, without a launcher prompt or countdown."""
    global ACCOUNT, PUBLIC_KEY
    import service_mods
    from account_service_config import KEY
    PUBLIC_KEY = KEY
    ACCOUNT = "/data/opensmash/account/%08x" % user if user >= 0 else None
    os.environ["OPENSMASH_SESSION_MODE"] = "local"
    book = service_mods.state()
    if not ACCOUNT or not service_mods.prepare_online(book, native):
        return "local"
    # Configure the relay before it reads settings once. No join until a fresh
    # ticket has been issued for this launch, even if an old ticket still exists.
    os.environ["SSBU_ONLINE_TICKET_FILE"] = os.path.join(ACCOUNT, "lobby_ticket.txt")
    os.environ["SSBU_NET_RELAY"] = "auto"
    os.environ["SSBU_NET_LOG"] = "1"
    os.environ["OPENSMASH_SESSION_MODE"] = "ready"
    try:
        saved = read_private("session")
        if saved and activate(saved):
            return "online"
    except (ValueError, OSError, KeyError, RuntimeError):
        native.log("Account refresh unavailable. Select Online to retry.")
    return "ready"
