"""EPUB package handling. Archive paths are resolved in memory, never extracted."""

import hashlib
import io
import posixpath
import re
import zipfile
from base64 import b64encode
from urllib.parse import unquote, urlsplit

from lxml import etree as ET
from lxml import html
from PIL import Image, ImageOps

from .normalize import NORMALIZERS

DC = "{http://purl.org/dc/elements/1.1/}"
FIELDS = ("title", "author", "isbn", "publisher", "language", "date", "description")
VERSION = "balanced-2"
X3_VERSION = "balanced-x3-1"
IMAGE_BOUNDS = {VERSION: (480, 800), X3_VERSION: (528, 792)}
LIMIT = 256 * 1024 * 1024


def digest(data):
    return hashlib.sha256(data).hexdigest()


def isbn(value):
    raw = re.sub(r"[\s-]", "", value.upper().split(":")[-1])
    if re.fullmatch(r"\d{9}[0-9X]", raw):
        if sum((10 - i) * (10 if x == "X" else int(x)) for i, x in enumerate(raw)) % 11:
            return ""
        raw = "978" + raw[:-1]
        return raw + str(
            -sum(int(x) * (1 + 2 * (i % 2)) for i, x in enumerate(raw)) % 10
        )
    if (
        re.fullmatch(r"97[89]\d{10}", raw)
        and sum(int(x) * (1 + 2 * (i % 2)) for i, x in enumerate(raw)) % 10 == 0
    ):
        return raw
    return ""


def safe(value):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value)[:55].strip(". ") or "Unknown"


def xml(data):
    return ET.fromstring(data, ET.XMLParser(resolve_entities=False, no_network=True))


def resolve(base, href):
    url = urlsplit(href)
    if url.scheme or url.netloc:
        return ""
    return posixpath.normpath(
        posixpath.join(posixpath.dirname(base), unquote(url.path))
    )


def image(data, size=None, gray=False, *, reader_format=None):
    with Image.open(io.BytesIO(data)) as src:
        if src.width * src.height > 40_000_000:
            raise ValueError("Image exceeds 40 megapixels")
        kind = src.format
        im = ImageOps.exif_transpose(src)
        alpha = "A" in im.getbands() or "transparency" in im.info
        im = im.convert("RGBA" if alpha else "RGB")
        if size:
            im.thumbnail(size, Image.Resampling.LANCZOS)
        if gray:
            im = im.convert("LA" if alpha else "L")
        out = io.BytesIO()
        if reader_format:
            # Keep the decoder selected by the file extension in sync with the bytes.
            # Use standard three-component baseline JPEG or non-interlaced RGB(A) PNG.
            if reader_format == "JPEG" and alpha:
                background = Image.new("RGB", im.size, "white")
                background.paste(im.convert("RGB"), mask=im.getchannel("A"))
                im = background
            else:
                im = im.convert("RGBA" if alpha else "RGB")
            im.info.clear()
            im.save(out, reader_format, quality=85, progressive=False)
        else:
            im.save(out, "PNG" if alpha or kind == "PNG" else "JPEG", quality=85)
        return out.getvalue()


def mime(data):
    return "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"


def text(node):
    return " ".join("".join(node.itertext()).split())


class Book:
    def __init__(self, data):
        if len(data) > LIMIT:
            raise ValueError("EPUB exceeds 256 MiB")
        self.zip = z = zipfile.ZipFile(io.BytesIO(data))
        if (
            sum(e.file_size for e in z.infolist()) > 512 * 1024**2
            or len(z.namelist()) > 30000
        ):
            raise ValueError("Expanded EPUB too large")
        if z.read("mimetype").strip() != b"application/epub+zip":
            raise ValueError("Incorrect EPUB mimetype")
        root = xml(z.read("META-INF/container.xml"))
        self.path = root.find(".//{*}rootfile").get("full-path")
        self.opf = xml(z.read(self.path))
        self.meta = self.opf.find("{*}metadata")
        self.manifest = self.opf.find("{*}manifest")
        items = {i.get("id"): i for i in self.manifest.findall("{*}item")}
        self.files = {k: resolve(self.path, v.get("href")) for k, v in items.items()}
        self.spine = [
            self.files[i.get("idref")] for i in self.opf.findall("{*}spine/{*}itemref")
        ]
        if not self.spine or any(p not in z.NameToInfo for p in self.spine):
            raise ValueError("Missing reading order or chapter")
        self.fields = {}
        self.nodes = {}
        for key in FIELDS:
            tag = {"isbn": "identifier", "author": "creator"}.get(key, key)
            nodes = self.meta.findall(DC + tag)
            if key == "isbn":
                nodes = [
                    n
                    for n in nodes
                    if isbn(text(n)) or "isbn" in (text(n) + str(n.attrib)).lower()
                ]
            self.nodes[key] = nodes
            value = ", ".join(
                map(text, nodes if key in ("author", "language") else nodes[:1])
            )
            if key in NORMALIZERS:
                value = NORMALIZERS[key](value)
            self.fields[key] = (isbn(value) or value) if key == "isbn" else value
        legacy = self.meta.find("{*}meta[@name='cover']")
        cid = legacy.get("content") if legacy is not None else "cover"
        self.cover_id = next(
            (
                k
                for k, v in items.items()
                if "cover-image" in v.get("properties", "").split()
            ),
            cid,
        )
        self.cover_path = self.files.get(self.cover_id)
        if self.cover_path and not items[self.cover_id].get(
            "media-type", ""
        ).startswith("image/"):
            self.cover_path = None

    def cover(self):
        if self.cover_path in self.zip.NameToInfo:
            return self.zip.read(self.cover_path)

    def chapter(self, idx):
        if not 0 <= idx < len(self.spine):
            raise ValueError("Chapter out of range")
        path = self.spine[idx]
        data = self.zip.read(path)
        try:
            doc = xml(data)
        except ET.XMLSyntaxError:
            doc = html.fromstring(data)
        # Rebuild a small, inert HTML subset. Never pass through publisher markup or CSS.
        allowed = set(
            [
                "p",
                "div",
                "span",
                "section",
                "article",
                "h1",
                "h2",
                "h3",
                "h4",
                "h5",
                "h6",
                "em",
                "strong",
                "i",
                "b",
                "blockquote",
                "br",
                "hr",
                "ul",
                "ol",
                "li",
                "pre",
                "code",
                "sup",
                "sub",
                "table",
                "tr",
                "td",
                "th",
                "figure",
                "figcaption",
            ]
        )

        def copy(src, parent):
            if not isinstance(src.tag, str):
                return
            tag = ET.QName(src).localname.lower()
            if tag in ("script", "style", "iframe", "object", "head", "form"):
                return
            if tag in ("img", "image"):
                href = src.get("src") or src.get(
                    "{http://www.w3.org/1999/xlink}href", ""
                )
                ref = resolve(path, href)
                if ref in self.zip.NameToInfo:
                    try:
                        pic = image(self.zip.read(ref), (1400, 1800))
                        ET.SubElement(
                            parent,
                            "img",
                            src=f"data:{mime(pic)};base64," + b64encode(pic).decode(),
                        )
                    except (ValueError, OSError):
                        pass
                return
            dest = ET.SubElement(parent, tag if tag in allowed else "div")
            dest.text = src.text
            for child in src:
                copy(child, dest)
                if child.tail:
                    ET.SubElement(dest, "span").text = child.tail

        body = ET.Element("main")
        copy(doc, body)
        return ET.tostring(body, method="html", encoding="unicode")

    def pages(self):
        # EPUB 3 navigation and EPUB 2 NCX can reference print pagination.
        for item in self.manifest.findall("{*}item"):
            nav = "nav" in item.get("properties", "").split()
            if not nav and item.get("media-type") != "application/x-dtbncx+xml":
                continue
            try:
                root = xml(self.zip.read(self.files[item.get("id")]))
            except (KeyError, ET.XMLSyntaxError):
                continue
            if nav:
                count = len(
                    root.xpath(
                        "//x:nav[contains(concat(' ',normalize-space(@epub:type),' '),' page-list ')]//x:a[@href]",
                        namespaces={
                            "x": "http://www.w3.org/1999/xhtml",
                            "epub": "http://www.idpf.org/2007/ops",
                        },
                    )
                )
            else:
                count = len(root.findall(".//{*}pageList/{*}pageTarget"))
            if count:
                return dict(pages=count, estimated=False)
        words = breaks = 0
        for path in self.spine:
            try:
                doc = html.fromstring(self.zip.read(path))
            except ET.ParserError:
                continue
            for element in doc.xpath("//script|//style|//head"):
                element.drop_tree()
            # Only elements have attributes. Comments and processing instructions
            # can return None from get() even when a default is provided.
            for node in doc.iter("*"):
                if (
                    "pagebreak" in node.get("epub:type", "").split()
                    or "doc-pagebreak" in node.get("role", "").split()
                ):
                    breaks += 1
            words += sum(len(part.split()) for part in doc.itertext())
        return dict(pages=breaks or max(1, (words + 249) // 250), estimated=not breaks)

    def rewrite(self, changes=None, cover=None, optimize=False, *, version=VERSION):
        replacements = {}
        if changes or cover:
            ns = ET.QName(self.opf).namespace
            updates = dict(changes or {})
            for key, normalize in NORMALIZERS.items():
                if key in updates or self.nodes[key]:
                    updates[key] = normalize(updates.get(key, self.fields[key]))
            for key, value in updates.items():
                if key == "language":
                    tags = value.split(", ") if value else []
                    nodes = self.nodes[key]
                    for node, tag in zip(nodes, tags):
                        node.text = tag
                    for node in nodes[len(tags) :]:
                        self.meta.remove(node)
                    for tag in tags[len(nodes) :]:
                        ET.SubElement(self.meta, DC + key).text = tag
                    continue
                if key == "date" and self.nodes[key]:
                    self.nodes[key][0].text = value
                    continue
                if value == self.fields[key]:
                    continue
                nodes = self.nodes[key]
                if nodes:
                    node = nodes[0]
                    for extra in nodes[1:]:
                        if key == "author":
                            self.meta.remove(extra)
                else:
                    node = ET.SubElement(
                        self.meta,
                        DC + {"author": "creator", "isbn": "identifier"}.get(key, key),
                    )
                if key == "isbn" and not value:
                    if node.get("id") == self.opf.get("unique-identifier") and node.get(
                        "id"
                    ):
                        import uuid

                        node.text = "urn:uuid:" + str(uuid.uuid4())
                        node.attrib.pop(f"{{{ns}}}scheme", None)
                    else:
                        self.meta.remove(node)
                else:
                    node.text = "urn:isbn:" + value if key == "isbn" else value
            if cover:
                pic = image(cover)
                media = mime(pic)
                if (
                    self.cover_path
                    and mime(self.cover() or b"") == media
                    and self.cover_path.lower().endswith((".jpg", ".jpeg", ".png"))
                ):
                    path = self.cover_path
                else:
                    key = "bs" + digest(pic)[:16]
                    name = key + (".png" if media == "image/png" else ".jpg")
                    path = resolve(self.path, name)
                    for item in self.manifest:
                        if "cover-image" in item.get("properties", ""):
                            item.set(
                                "properties",
                                item.get("properties")
                                .replace("cover-image", "")
                                .strip(),
                            )
                    item = ET.SubElement(
                        self.manifest,
                        f"{{{ns}}}item",
                        id=key,
                        href=name,
                        attrib={"media-type": media},
                    )
                    if self.opf.get("version", "").startswith("3"):
                        item.set("properties", "cover-image")
                    for old in self.meta.findall("{*}meta[@name='cover']"):
                        self.meta.remove(old)
                    ET.SubElement(self.meta, f"{{{ns}}}meta", name="cover", content=key)
                replacements[path] = pic
            replacements[self.path] = ET.tostring(
                self.opf, encoding="utf-8", xml_declaration=True
            )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as out:
            out.writestr(
                "mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED
            )
            for path in dict.fromkeys([*self.zip.namelist(), *replacements]):
                if path == "mimetype":
                    continue
                data = (
                    replacements[path] if path in replacements else self.zip.read(path)
                )
                if optimize and path.lower().endswith((".jpg", ".jpeg", ".png")):
                    if version == VERSION:
                        fmt = "PNG" if path.lower().endswith(".png") else "JPEG"
                        data = image(
                            data, IMAGE_BOUNDS[version], True, reader_format=fmt
                        )
                        # A compressed raster needs no second ZIP decompression step.
                        out.writestr(path, data, compress_type=zipfile.ZIP_STORED)
                        continue
                    data = image(data, IMAGE_BOUNDS[version], True)
                out.writestr(path, data)
        result = buf.getvalue()
        check = Book(result)
        if check.zip.testzip():
            raise ValueError("Failed EPUB verification")
        return result
