"""Extractive discovery-only compression. Never rewrite requirements or infer facts."""

import re
from collections import Counter, defaultdict
from hashlib import blake2b

VERSION = 4
# Remove complete, recognisable passages only. A heading alone cannot classify
# the rest of a flattened description. Preserve unknown prose by default.
_SECTION = re.compile(
    r"^(?:about us|who we are|our mission|about the company|our benefits|benefits"
    r"|perks(?: and benefits)?|equal opportunity|privacy policy)[: ]*$",
    re.I,
)
_BOILER = re.compile(
    r"^(?:our mission is to |we are (?:a|the) (?:global )?leading |"
    r".{1,70} (?:is (?:a|the) (?:global )?leading |"
    r"is (?:proud to be )?an equal opportunity employer)"
    r"|we (?:are committed to (?:diversity|providing reasonable accommodations)|"
    r"celebrate diversity|do not discriminate (?:on|based)|"
    r"offer (?:competitive benefits|comprehensive health))"
    r"|to request an accommodation|learn more about (?:our|what)|follow us on "
    r"|(?:please )?(?:see|read|review) our privacy (?:policy|notice))",
    re.I,
)
_PERK = re.compile(
    r"\b(?:dental|vision insurance|health insurance|paid time off|retirement savings|"
    r"parental leave|wellness benefits|social events|employee discounts)\b",
    re.I,
)
_PROTECT = re.compile(
    r"[\d$€£%]|\b(?:must|need|requires?|required|requirements?|minimum|preferred|"
    r"qualifications?|experienc\w*|responsib\w*|skill\w*|you.ll|you will|duties|"
    r"develop\w*|engineer\w*|design\w*|build\w*|manage\w*|implement\w*|support\w*|"
    r"degree|licen[cs]\w*|certifi\w*|clearance|fluency|fluent|language|security|"
    r"salary|wage|pay|compensation|bonus|equity|stock|eligible|eligibility|"
    r"visa|sponsor\w*|authori[sz]\w*|permit|resid\w*|essential|citizen\w*|relocat\w*|"
    r"canada|canadian|location|located|based|onsite|on.site|remote|hybrid|office|"
    r"work|travel|shift|hours?|time.zone|contract|position|role|apply by|deadline|"
    r"ability|proficien\w*|mandatory|candidate must|expertise|qualif\w* as|"
    r"only|without|except|no|not|never|unless|cannot|or)\b",
    re.I,
)


# Recurrence by itself is unsafe (e.g. company-wide visa restrictions).
# Count only recognizable introduction, benefits and recruitment passages.
_TEMPLATE = re.compile(
    r"\b(?:mission|culture|our values|our employees|our customers|our platform|"
    r"who we are|opportunity to put|platform for|trusted globally|"
    r"accommodations?|disabilities|equal employment|equal opportunity|"
    r"discriminat\w*|regardless of|privacy|recruiting scams|perks|benefits|"
    r"parental leave|learn more|social media|accessibility|inclusive|diversity)\b",
    re.I,
)
_NOTICE = re.compile(
    r"\b(?:regardless of|without regard to|do not discriminate|prohibits discrimination|"
    r"equal employment opportunit\w*|equal opportunity employer)\b.{0,220}?"
    r"\b(?:race|religion|gender|sex|ethnicity)\b",
    re.I,
)
_BOUNDARY = re.compile(r"(?<=[.!?]) +(?=[A-Z0-9•])")


def digest(text):
    return blake2b(text.encode(), digest_size=16).digest()


def lines_for(original, blocks):
    if blocks and " ".join(blocks.split()) == original:
        return blocks.splitlines()
    return [original]


_ROLE_HEADING = re.compile(
    r"responsibilities|requirements|qualifications|about the role|what you.ll do"
    r"|the role|who you are|compensation|what we.re looking for",
    re.I,
)


def named_sections(lines):
    """Only consider aligned, structured text. Keep heading and body together."""
    start = None
    for i, line in enumerate(lines):
        heading = _SECTION.fullmatch(line)
        if heading or _ROLE_HEADING.fullmatch(line.rstrip(":")):
            if start is not None and i > start + 1:
                yield " ".join(lines[start:i])
            start = i if heading else None
    if start is not None and len(lines) > start + 1:
        yield " ".join(lines[start:])


def protected_section(section):
    return len(section) > 600 or bool(_PROTECT.search(section))


class SectionHistory:
    """Per-scan measurement only. Never pass historical text into a prompt."""

    def __init__(self):
        self.titles = defaultdict(set)
        self.counts = Counter()
        self.protected = set()
        self.sampled = 0
        self.limited = False

    def observe(self, posting, blocks):
        if not blocks:
            return
        company = employer(posting["company"])
        title = digest(" ".join(posting["title"].casefold().split()))
        if not company or title in self.titles.get(company, ()):
            return
        lines = lines_for(posting["description"], blocks)
        if len(lines) < 2:
            return
        if self.sampled >= 40000 or len(self.titles.get(company, ())) >= 64:
            self.limited = True
            return
        keys = {}
        for section in named_sections(lines):
            keys[company, digest(section)] = protected_section(section)
            if len(keys) > 32:
                self.limited = True
                return
        if len(self.counts) + sum(key not in self.counts for key in keys) > 40000:
            self.limited = True
            return
        self.titles[company].add(title)
        self.sampled += 1
        self.counts.update(keys.keys())
        self.protected.update(k for k, v in keys.items() if v)

    def matches(self, company, key, *, exclude_self=False):
        # The live sample is also the evaluation set. The offline probe uses
        # an independent holdout and needs no subtraction.
        others = len(self.titles.get(company, ())) - int(exclude_self)
        hits = self.counts[company, key] - int(exclude_self)
        return hits >= max(5, others * 0.4)

    def report(self):
        repeated = protected = 0
        for key, count in self.counts.items():
            if self.matches(*key, exclude_self=True):
                repeated += count
                if key in self.protected:
                    protected += count
        return dict(
            structured_titles=self.sampled,
            repeated_sections=repeated,
            protected_sections=protected,
            limited=self.limited,
        )


class Templates:
    """Ephemeral employer-specific public text fingerprints for one owner's scan."""

    def __init__(self):
        self.titles = defaultdict(set)
        self.frequency = Counter()
        self.sections = SectionHistory()

    def observe(self, posting, blocks=None):
        self.sections.observe(posting, blocks)
        company = employer(posting["company"])
        title = posting["title"].casefold()
        titles = self.titles[company]
        if len(titles) >= 64 or title in titles or len(self.frequency) >= 40000:
            return
        titles.add(title)
        sentences = [
            s for line in lines_for(posting["description"], blocks) for s in _BOUNDARY.split(line)
        ]
        keys = {
            (company, digest(s))
            for s in sentences[:6] + sentences[-12:]
            if 45 <= len(s) <= 600 and _TEMPLATE.search(s)
        }
        self.frequency.update(keys)

    def recognized(self, company, s):
        company = employer(company)
        return self.frequency[company, digest(s)] >= max(5, len(self.titles[company]) * 0.4)


def compress(original: str, blocks: str | None = None, *, templates=None, company="") -> str:
    lines = lines_for(original, blocks)
    structured = len(lines) > 1
    keep, seen = [], set()
    boiler_section = False
    offset = 0
    for line in lines:
        if structured and _SECTION.fullmatch(line):
            offset += len(line) + 1
            boiler_section = bool(re.search(r"benefits|perks", line, re.I))
            continue
        if structured and (line.endswith(":") or _ROLE_HEADING.fullmatch(line)):
            boiler_section = False
        for sentence in _BOUNDARY.split(line):
            if not sentence:
                continue
            edge = offset < len(original) * 0.25 or offset >= len(original) * 0.60
            offset += len(sentence) + 1
            # In an EEO protected-class list "or" does not introduce tool
            # alternatives. Retain mixed clauses with any other protected facts.
            check = sentence
            if _NOTICE.search(sentence):
                check = re.sub(
                    r"\b(?:or|without regard to|do not discriminate)\b", " ", sentence, flags=re.I
                )
            protected = _PROTECT.search(check) or len(sentence) > 600
            if not protected and (
                sentence in seen
                or _BOILER.match(sentence)
                or _NOTICE.search(sentence)
                or (templates and edge and templates.recognized(company, sentence))
                or (boiler_section and _PERK.search(sentence))
            ):
                continue
            if len(sentence) >= 50:
                seen.add(sentence)
            keep.append(sentence)
    result = " ".join(keep)
    # A collapsed or empty document is a parsing failure, not a cheap prompt.
    if len(result) < min(100, len(original)) or len(result) < len(original) * 0.2:
        return original
    return result


def employer(name):
    return " ".join(name.casefold().split())


def shared_passages(items):
    """Factor exact same-employer sentences without changing any description."""
    batch = [(employer(company), text) for company, text in items]
    if not all(company for company, _ in batch) or len({company for company, _ in batch}) == len(
        batch
    ):
        return None
    parts = [_BOUNDARY.split(text) for _, text in batch]
    hits = Counter(
        (company, s)
        for (company, _), sentences in zip(batch, parts, strict=True)
        for s in set(sentences)
        if len(s) >= 80
    )
    table = {}
    encoded = []
    for (company, _), sentences in zip(batch, parts, strict=True):
        pieces = []
        for s in sentences:
            key = (company, s)
            if hits[key] >= 2:
                pieces.append(table.setdefault(key, len(table)))
            elif pieces and isinstance(pieces[-1], str):
                pieces[-1] += " " + s
            else:
                pieces.append(s)
        encoded.append(pieces)
    if not table:
        return None
    common = list(table)
    for (company, text), pieces in zip(batch, encoded, strict=True):
        rebuilt = []
        for piece in pieces:
            if isinstance(piece, int):
                owner, piece = common[piece]
                if owner != company:
                    return None
            rebuilt.append(piece)
        if " ".join(rebuilt) != text:
            return None
    return [s for _, s in common], encoded
