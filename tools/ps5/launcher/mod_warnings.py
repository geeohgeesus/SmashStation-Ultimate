"""Display-only GameBanana notices. Nothing in an author's text is executable."""
import re
from html.parser import HTMLParser


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hidden = None
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if self.hidden:
            return
        if tag in ("script", "style", "iframe", "template", "object", "svg"):
            self.hidden = tag
            return
        if tag in ("br", "p", "li", "div", "hr", "tr", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6"):
            self.parts.append("\n")
        if tag == "li":
            self.parts.append("- ")
        if any(k in ("class", "role") and re.search(r"\b(?:warning|danger|alert|caution|spoiler-warning)\b", v or "", re.I)
               for k, v in attrs):
            self.parts.append("\nWarning: ")

    def handle_endtag(self, tag):
        if self.hidden == tag:
            self.hidden = None
        if not self.hidden and tag in ("p", "li", "div", "td", "tr", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6"):
            self.parts.append("\n")

    def handle_data(self, text):
        if not self.hidden:
            self.parts.append(text)


def _plain(value):
    if not isinstance(value, str) or not value:
        return ""
    parser = _Text()
    try:
        parser.feed(value[:131072])
        parser.close()
    except (AssertionError, ValueError, RecursionError):
        pass
    text = "".join(parser.parts).replace("\0", " ").encode("utf-8", "replace").decode()
    return "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())


_ALERT = re.compile(
    r"(?:⚠|❗|\b(?:warnings?|caution|incompatible|incompatibility|not compatible|unsupported|"
    r"do(?:es)? not (?:work|support|use|install|play|select|mix|combine|enable)|don['’]t (?:use|install|play|select|mix|combine|enable)|"
    r"not (?:wi-?fi|online|network)[ -]safe|(?:wi-?fi|online)[ -]unsafe|offline only|not safe for online|"
    r"stops? working|will not work|won['’]t work|breaks? (?:the game|online|saves?)|conflicts? with|"
    r"known (?:bugs?|issues?|problems?)|use at your own risk|data loss|save corruption|"
    r"soft[ -]?locks?|hard[ -]?locks?|black screen|desyncs?|"
    r"(?:may|can|will|might|causes?|causing|game|to|a) (?:a )?(?:crash|freeze|hang|corrupt)|"
    r"crashes|freezes|freezing|crashing|corrupts?|seizures?|flashing lights|photosensitivity|"
    r"outdated|obsolete|deprecated|nsfw|disclaimer|advertencia|aviso|warnung|avertissement)\b|"
    r"^(?:important|attention|please read|read (?:the included instructions|before (?:use|installing))|known limitations)\b|警告|注意事項)", re.I)
_HEADER = re.compile(r"warnings?|important|caution|attention|please read|known (?:issues|bugs|limitations)|"
                     r"disclaimer|aviso|advertencia|warnung|avertissement|警告|注意事項", re.I)
_RESOLVED = re.compile(r"\b(?:fixed|resolved|no longer|no more|no known|fix(?:es|ed)? (?:for |a |the )?|prevent(?:s|ed)? )"
                       r".{0,42}\b(?:crash\w*|freez\w*|softlock\w*|desync\w*)\b", re.I)


def _heading(text):
    label = text.strip("⚠\ufe0f❗\u200b -:[]()!*#")
    return not label or _HEADER.fullmatch(label)


def _author_notes(value):
    # Preserve a warning heading and its explanation even across HTML blocks.
    lines = _plain(value).splitlines()
    consumed = -1
    for i, line in enumerate(lines):
        if i <= consumed:
            continue
        if not _ALERT.search(line):
            continue
        if _heading(line) and i + 1 < len(lines):
            consumed = i+1
            yield line.rstrip(": ") + " — " + lines[consumed].lstrip("- ")
            while consumed+1 < len(lines) and lines[consumed+1].startswith(("- ", "* ", "• ")):
                consumed += 1
                yield lines[consumed].lstrip("-*• ")
            continue
        if re.match(r"^(?:⚠|❗|warnings?\b|caution\b|important\b|known (?:bugs|issues)\b)", line, re.I):
            # Keep the rest of the paragraph, which can include the remedy.
            yield line
            continue
        sentences = re.split(r"(?<=[.!?])\s+", line)
        for n, sentence in enumerate(sentences):
            if not _ALERT.search(sentence):
                continue
            if _RESOLVED.search(sentence) and not _ALERT.search(_RESOLVED.sub("", sentence)):
                continue
            if _heading(sentence) and n + 1 < len(sentences):
                sentence += " " + sentences[n+1]
            elif n and re.search(r"\b(?:this happens|these being|when missing)\b", sentence, re.I):
                sentence = sentences[n-1] + " " + sentence
            yield sentence


def _values(value, depth=0):
    if depth > 3:
        return
    if isinstance(value, str):
        yield _plain(value)
    elif isinstance(value, (tuple, list)):
        for item in value[:64]:
            yield from _values(item, depth + 1)
    elif isinstance(value, dict):
        fields = ("_sName", "_sTitle", "_sWarning", "_sText", "_sMessage", "_sDescription", "_sReason")
        text = " — ".join(dict.fromkeys(_plain(value[k]) for k in fields if isinstance(value.get(k), str)))
        if text:
            yield text
        else:
            for key, item in list(value.items())[:64]:
                if str(key).isdecimal() or (not str(key).startswith("_") and isinstance(item, str)):
                    yield from _values(item, depth + 1)
                elif item is True:
                    yield _plain(str(key))


def _collect(row):
    if row.get("_bIsWithheld"):
        yield "GameBanana has withheld this submission."
    if row.get("_bIsTrashed"):
        yield "GameBanana has removed this submission."
    if row.get("_bIsObsolete"):
        note = _plain(row.get("_sObsolescenceNotice"))
        yield "The author marked this mod obsolete." + (" " + note if note else "")
    if row.get("_bIsNsfw") or row.get("_bIsNSFW"):
        yield "GameBanana marks this submission as adult content."
    for key in ("_sWarning", "_sWarnings", "_aWarnings", "_aWarning", "_aContentWarnings", "_sContentWarning",
                "_aContentRatings", "_aContentFlags", "_sNotice", "_aNotices", "_sAlert", "_sWithholdReason"):
        yield from _values(row.get(key))
    if row.get("_bHasContentRatings") and not row.get("_aContentRatings"):
        yield "GameBanana flags content on this page. Check the original listing for details."
    for key in ("_sName", "_sDescription", "_sText", "_sBlurb", "_sInstallationInstructions", "_sInstallInstructions"):
        yield from _author_notes(row.get(key))


def combine(*groups):
    # Keep page changes inexpensive and bound storage in the local mod list.
    result, seen, left = [], set(), 16384
    for group in groups:
        for text in group:
            if not isinstance(text, str):
                continue
            text = " ".join(text.split())
            key = text.casefold().strip(" .!⚠")
            if not key or key in seen:
                continue
            raw = text.encode("utf-8", "replace")
            if len(raw) > left or len(result) >= 64:
                if left > 96:
                    result.append(raw[:left-80].decode("utf-8", "ignore") + "...")
                result.append("See the original GameBanana listing for additional notices.")
                return tuple(result)
            result.append(text)
            seen.add(key)
            left -= len(raw)
    return tuple(result)


def setup_notes(mid):
    if str(mid) == "626194":
        return ("Cut Stages Restored is a patch. Install the original stages you want, rename their files and "
                "copy the matching configs as described by the author. Stage Config alone is insufficient.",)
    return ()


def profile(mod):
    notes = combine(setup_notes(mod.get("_idRow")), _collect(mod))
    return tuple(sorted(notes, key=lambda x: not re.search(r"freeze|crash|soft.?lock|corrupt|seizure|unsafe", x, re.I)))


def preview(notes):
    """Keep the first risk in view. The full text stays available on Triangle."""
    if not notes:
        return ""
    line = notes[0]
    lower = line.casefold()
    if "random" in lower and "unslotted character" in lower and "freeze" in lower:
        line = "Random can freeze the game if it picks a missing fighter."
    if len(notes) > 1:
        line = "%d warnings   /   %s" % (len(notes), line)
    if len(line.encode("utf-8")) > 180:
        line = line.encode("utf-8")[:176].decode("utf-8", "ignore").rsplit(" ", 1)[0] + "..."
    return line


def download(file, common=()):
    status = []
    if re.search(r"(?:^|[._ -])source(?:[._ -]*code)?\.(?:zip|rar|7z)$", str(file.get("_sFile")), re.I):
        status.append("This looks like source code. Choose the playable archive with game files or a compiled plugin.")
    if file.get("_ssuRank") == "Unavailable" or file.get("_sAvResult") not in ("clean", "", None):
        status.append("GameBanana has not cleared this file for download.")
    if file.get("_ssuRank") == "Older":
        status.append("The author marked this file as an older version.")
    if file.get("_sAnalysisResult") in ("extraction_error", "nested_extraction_error", "mime_mismatch"):
        status.append("GameBanana could not verify the contents of this archive.")
    return combine(status, _collect(file), common)
