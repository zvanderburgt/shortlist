"""Short-lived parser process. Only extracted text leaves this process."""

import io
import re
import sys
import zipfile

from defusedxml import ElementTree

MAX_TEXT = 200_000
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def docx(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive.namelist()
        if len(names) > 1000 or "word/document.xml" not in names:
            raise ValueError()
        parts = sorted(name for name in names if re.fullmatch(r"word/header\d+\.xml", name))
        parts.append("word/document.xml")
        parts.extend(sorted(name for name in names if re.fullmatch(r"word/footer\d+\.xml", name)))
        if sum(archive.getinfo(name).file_size for name in parts) > 8 * 1024**2:
            raise ValueError()
        for name in parts:
            # Traverse paragraphs once, including those nested in table cells and drawings.
            root = ElementTree.fromstring(archive.read(name), forbid_dtd=True)
            yield from word_text(root)
            yield "\n"


def word_text(node):
    if node.tag.endswith("}AlternateContent"):
        if len(node):
            yield from word_text(node[0])
        return
    if node.tag == WORD + "t":
        yield node.text or ""
    elif node.tag == WORD + "tab":
        yield " "
    elif node.tag in (WORD + "br", WORD + "cr"):
        yield "\n"
    for child in node:
        yield from word_text(child)
    if node.tag == WORD + "p":
        yield "\n"


def pdf(data):
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LAParams, LTTextContainer

    for index, page in enumerate(
        extract_pages(
            io.BytesIO(data), maxpages=31, laparams=LAParams(boxes_flow=-0.5, all_texts=True)
        )
    ):
        if index >= 30:
            raise ValueError()
        for block in page:
            if isinstance(block, LTTextContainer):
                yield block.get_text()
                yield "\n"


def parse(data):
    if data.startswith(b"%PDF-"):
        parts = pdf(data)
    elif data.startswith(b"PK\x03\x04"):
        parts = docx(data)
    else:
        raise ValueError()
    result = io.StringIO()
    for text in parts:
        result.write(text)
        if result.tell() > MAX_TEXT:
            raise ValueError()
    return "\n".join(
        line.strip() for line in result.getvalue().replace("\x00", "").splitlines() if line.strip()
    )


if __name__ == "__main__":
    if sys.platform.startswith("linux"):
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (128 * 1024**2,) * 2)
        resource.setrlimit(resource.RLIMIT_CPU, (6, 6))
    try:
        result = parse(sys.stdin.buffer.read())
        sys.stdout.buffer.write(result.encode())
    except Exception:
        sys.exit(1)
