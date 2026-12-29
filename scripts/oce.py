"""What build.py, check.py and rewrite.py share: where things live, the pages in content/, the small
Markdown renderer, the facts from Voltaria and the "## Fontes" of each skill.

Stdlib only. Voltaria is the folder voltaria/ and the group's brand kit is brand/: both git submodules,
never copies.
"""
import datetime as dt
import functools
import hashlib
import html
import json
import re
import subprocess
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VOLTARIA = ROOT / "voltaria"
BRAND = ROOT / "brand"
CONTENT = ROOT / "content"
SITE_URL = "https://ocarroeletrico.com"
VOLTARIA_URL = "https://github.com/CarregaErvilhas/voltaria"
SITE_REPO_URL = "https://github.com/CarregaErvilhas/OCarroEletrico"
LANGS = ("pt", "en")

# Skills that don't get a page. regime-2010 is the revoked regime: useful to an assistant answering
# about the old model, noise for someone who wants to charge today. metas-de-renovaveis, and the
# armazenamento (BESS) skills, are for energy professionals, not drivers: the site already covers
# a stationary battery at a charger in tecnologia-de-carregamento.
SKIP = {
    "regime-2010", "metas-de-renovaveis",
    "bateria-em-casa", "bateria-em-postos", "bateria-na-empresa", "bateria-na-rede",
    "licenciamento-de-baterias", "seguranca-de-baterias",
    # Renewables: renovaveis.net has these.
    "autoconsumo-coletivo", "bombagem-hidroeletrica", "centrais-solares", "eolica-em-casa", "geotermia",
    "instalar-paineis", "licenciamento-de-paineis", "licenciamento-de-renovaveis", "mini-hidrica",
    "paineis-solares", "parques-eolicos",
    # What a "100 % renewable" tariff proves: about electricity, and renovaveis.net has the page (MOVED).
    "garantias-de-origem",
    # The cars themselves, by model and version: tables for an assistant. A site of its own will have them.
    "catalogo-ev",
    # Heating and household tariffs: not about cars.
    "aquecer-a-casa", "bombas-de-calor", "piso-radiante", "tarifas-de-eletricidade", "tarifas-de-gas",
}

# What this site publishes, by home page group, in order. Voltaria covers more than a driver needs (solar,
# grid-scale storage...) and grows on its own, so a skill gets a page only when someone puts it here.
# check.py warns about the ones that are in neither list: decide, then add it to GROUPS or to SKIP.
GROUPS = [
    ("casa", ["carregar-em-casa", "instalacao-eletrica", "sub-cpe"]),
    ("rua", ["carregamento-publico"]),
    ("carro", ["baterias", "autonomia"]),
    ("dinheiro", ["incentivos", "empresas-e-frotas"]),
    ("pro", ["afir", "afir-nap", "tarifas-de-acesso", "tecnologia-de-carregamento"]),
]

# Pages that moved to another site, by the address they had here: the build leaves a page there that sends
# people and search engines on. GitHub Pages has no redirects of its own.
MOVED = {
    "garantias-de-origem": {"pt": "https://renovaveis.net/garantias-de-origem/", "en": "https://renovaveis.net/en/garantias-de-origem/"},
}

TOOLS = {
    "ohmigo": "https://ohmigo.ocarroeletrico.com/",
    "ceme": "https://ceme.ocarroeletrico.com/",
    "nap": "https://postos.ocarroeletrico.com/",
}
# The group's sites, in the order of /grupo/, from brand/group.json: the order, the links, the text and the
# mascots read the same on every site of the group. `site` is None where there is no page to open; `private`
# marks a repository that isn't public yet, linked anyway so the link works the day it opens.
BRAND_GROUP = json.loads((BRAND / "group.json").read_text(encoding="utf-8"))
GRUPO = [
    {"id": s["id"], "site": s["url"], "repo": s["repo"], "private": s["private"], "here": s["id"] == "carro",
     "width": s["mascot"]["width"], "height": s["mascot"]["height"]}
    for s in BRAND_GROUP["sites"]
]


def group_strings(lang):
    """brand/group.json's text in one language, under the keys the templates use (grupo.<id>.*)."""
    out = {f"grupo.{k}": v[lang] for k, v in BRAND_GROUP["labels"].items()}
    for s in BRAND_GROUP["sites"]:
        k = f"grupo.{s['id']}"
        out[f"{k}.host"] = s["host"]
        out[f"{k}.mascot"] = s["mascot"]["alt"][lang]
        out.update({f"{k}.{f}": s[f][lang] for f in ("name", "desc", "short", "note") if f in s})
    return out

# Which tools each page points to at the end. Everything else gets ohmigo.
PAGE_TOOLS = {
    "carregar-em-casa": ["ohmigo"],
    "carregamento-publico": ["ohmigo", "ceme", "nap"],
    "autonomia": ["ohmigo", "nap"],
    "incentivos": ["ohmigo"],
    "empresas-e-frotas": ["ceme"],
    "sub-cpe": ["ohmigo"],
    "afir-nap": ["nap", "ohmigo"],
    "tecnologia-de-carregamento": ["ohmigo"],
}

# Pages covering fleets or business taxation that show a contextual B2B licensing notice.
B2B_PAGES = {"empresas-e-frotas", "incentivos"}

FACT_KINDS = {"apoio", "fiscal", "municipal", "mercado"}
FACT_STATES = {"aberto", "anunciado", "fechado", "futuro", "todos"}
STALE_DAYS = 180


class PageError(Exception):
    pass


# ---------------------------------------------------------------- Voltaria

def frontmatter(text):
    """Parse YAML-subset frontmatter without executing code from voltaria/."""
    if not text.startswith("---\n"):
        raise PageError("frontmatter must start on line 1 with '---'")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise PageError("frontmatter has no closing '---'")
    fields, errors = {}, []
    for n, line in enumerate(text[4:end].split("\n"), start=2):
        if not line.strip():
            continue
        key, sep, value = line.partition(":")
        if not sep:
            errors.append(f"line {n}: not a 'key: value' line")
            continue
        value = value.strip()
        if value.startswith('"'):
            if not value.endswith('"') or len(value) < 2:
                errors.append(f"line {n}: unterminated quoted value")
                continue
            inner = value[1:-1]
            if re.search(r'(?<!\\)"', inner):
                errors.append(f'line {n}: unescaped " inside a quoted value')
            value = inner.replace('\\"', '"')
        elif ": " in value or value.startswith(("[", "{", "&", "*", "!", "|", ">")):
            errors.append(f"line {n}: '{key}' must be quoted (YAML would misread it)")
        fields[key.strip()] = value
    if errors:
        raise PageError("; ".join(errors))
    # Blank lines stand in for the frontmatter, so render() reports the file's own line numbers.
    return fields, "\n" * text.count("\n", 0, end + 5) + text[end + 5:]


def glossary_terms():
    terms = []
    with open(VOLTARIA / "glossario.md", encoding="utf-8") as fh:
        for line in fh:
            if not line.startswith("|") or line.startswith("|---") or line.startswith("| Termo"):
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) < 2:
                continue
            for t in cells[1].split(";"):
                t = t.strip()
                if t and t not in ("-", "—"):
                    terms.append((cells[0], t, re.compile(r"(?<![\w-])" + re.escape(t) + r"(?![\w-])", re.I)))
    return terms


@functools.cache
def skill_paths():
    """Every SKILL.md by skill name. The name is the identity: Voltaria keeps each skill in an area folder
    (skills/<area>/<name>/, or skills/<name>/ before its v2) and may move it to another."""
    out = {}
    for p in sorted((VOLTARIA / "skills").glob("**/SKILL.md")):
        if p.parent.name in out:
            raise PageError(f"two skills named {p.parent.name!r} in Voltaria")
        out[p.parent.name] = p
    return out


def skill_names():
    """Every skill in Voltaria, published or not."""
    return sorted(skill_paths())


def published():
    chosen = {s for _, slugs in GROUPS for s in slugs}
    return [s for s in skill_names() if s in chosen]


def undecided():
    """Skills in Voltaria that nobody has put in GROUPS or in SKIP yet."""
    return [s for s in skill_names() if s not in SKIP and s not in published()]


def skill_path(name):
    return skill_paths()[name]


def skill_url(name):
    """The skill on GitHub at the commit the page was built from: a link to main breaks when a skill moves."""
    path = urllib.parse.quote(skill_path(name).relative_to(VOLTARIA).as_posix())
    return f"{VOLTARIA_URL}/blob/{voltaria_commit()}/{path}"


def skill_text(name):
    return skill_path(name).read_text(encoding="utf-8")


def skill_sha(name):
    return hashlib.sha256(skill_path(name).read_bytes()).hexdigest()


@functools.cache
def voltaria_commit():
    return _git("rev-parse", "HEAD")


def voltaria_date():
    """Date of the Voltaria commit the site is built from (YYYY-MM-DD)."""
    return _git("log", "-1", "--format=%cs")


def _git(*args):
    return subprocess.run(["git", "-C", str(VOLTARIA), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def facts():
    data = json.loads((VOLTARIA / "knowledge" / "incentives.json").read_text(encoding="utf-8"))
    return data["entries"]


def fact_state(entry, today):
    """aberto (in force or open), anunciado, fechado (history) or futuro (published, not yet valid)."""
    if entry.get("status") == "anunciado":
        return "anunciado"
    if entry.get("validTo") and entry["validTo"] < today:
        return "fechado"
    if entry.get("validFrom") and entry["validFrom"] > today:
        return "futuro"
    return "aberto"


# ---------------------------------------------------------------- pages

def page_path(lang, slug):
    return CONTENT / lang / f"{slug}.md"


def load_page(lang, slug):
    """(fields, body) of content/<lang>/<slug>.md, or None if it doesn't exist."""
    path = page_path(lang, slug)
    if not path.exists():
        return None
    return frontmatter(path.read_text(encoding="utf-8"))


def pages(lang):
    """Published skills that have a page in this language, in group order."""
    out = []
    for _, slugs in GROUPS:
        out += [s for s in slugs if page_path(lang, s).exists()]
    return out


# ---------------------------------------------------------------- dates

MONTHS_PT = "jan. fev. mar. abr. maio jun. jul. ago. set. out. nov. dez.".split()
MONTHS_EN = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def fmt_date(iso, lang):
    d = dt.date.fromisoformat(iso)
    if lang == "pt":
        return f"{d.day} {MONTHS_PT[d.month - 1]} {d.year}"
    return f"{d.day} {MONTHS_EN[d.month - 1]} {d.year}"


# ---------------------------------------------------------------- Markdown

BOXES = {"essencial", "aviso"}
CODE_RE = re.compile(r"`([^`\n]+)`")
LINK_RE = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)\)")
BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
URL_RE = re.compile(r"https://[^\s<>\"]+[^\s<>\".,;:)]")
FACTS_RE = re.compile(r"^\{\{factos((?:\s+\w+=[\w-]+)*)\s*\}\}$")
UNIT_NBSP_RE = re.compile(r"(\d) (%|mm²|mA|kWh|kVA|kW|VA|V|A|km|dias|days|anos|years|meses|months|horas|hours)(?![\w-])")
INTERNAL_RE = re.compile(r"^/(?:([a-z0-9-]+)/)?(#[\w-]+)?$")


def slugify(text):
    text = html.unescape(re.sub(r"<[^>]+>", "", text)).lower()
    table = str.maketrans("áàâãäéèêëíìîïóòôõöúùûüçñ", "aaaaaeeeeiiiiooooouuuucn")
    text = text.translate(table)
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-") or "s"


class Renderer:
    """A small Markdown renderer for the subset the agent is allowed to write. Anything outside it
    raises PageError, so a page can't sneak in raw HTML, images or formats the design doesn't style.

    Blocks: ## and ### headings, paragraphs, "- " and "1. " lists (one level, continuation lines
    indented), pipe tables, :::essencial / :::aviso boxes, and a {{factos ...}} line.
    Inline: **bold**, `code`, [text](link). Internal links are /<slug>/ or /<slug>/#anchor.
    """

    def __init__(self, lang, slugs, facts_fn=None, autolink=False, box_titles=None, existing=None,
                 table_label="Tabela de dados"):
        self.lang = lang
        self.existing = None if existing is None else set(existing)
        self.box_titles = box_titles or {}
        self.table_label = table_label
        self.slugs = set(slugs)
        self.facts_fn = facts_fn
        self.autolink = autolink
        self.headings = []
        self.links = []
        self._ids = set()
        self.ids = self._ids
        self._lide = False
        self._next_is_myths = False

    # inline -----------------------------------------------------------
    def href(self, url):
        if url.startswith("https://"):
            return url
        m = INTERNAL_RE.match(url)
        if not m:
            raise PageError(f"link not allowed: {url!r} (https:// or /<slug>/)")
        slug = m.group(1)
        if slug and slug not in self.slugs:
            raise PageError(f"link to a page that doesn't exist: {url!r}")
        self.links.append(url)
        if slug and self.existing is not None and slug not in self.existing:
            return None  # a published skill whose page isn't written yet: plain text for now
        prefix = "" if self.lang == "pt" else "/en"
        return prefix + url

    def inline(self, text):
        if "![" in text:
            raise PageError("images are not allowed")
        parts = []
        pos = 0
        for m in CODE_RE.finditer(text):
            parts.append(self._inline_text(text[pos:m.start()]))
            parts.append(f"<code>{html.escape(m.group(1))}</code>")
            pos = m.end()
        parts.append(self._inline_text(text[pos:]))
        return "".join(parts)

    def _inline_text(self, text):
        tokens = []

        def keep(s):
            tokens.append(s)
            return f"\x00{len(tokens) - 1}\x00"

        def link(m):
            href = self.href(m.group(2))
            if href is None:
                return keep(self._bold(html.escape(m.group(1))))
            ext = ' rel="noopener"' if href.startswith("https://") else ""
            return keep(f'<a href="{html.escape(href)}"{ext}>{self._bold(html.escape(m.group(1)))}</a>')

        text = LINK_RE.sub(link, text)
        if self.autolink:
            text = URL_RE.sub(lambda m: keep(f'<a href="{html.escape(m.group(0))}" rel="noopener">'
                                             f'{html.escape(m.group(0))}</a>'), text)
        text = self._bold(html.escape(text, quote=False))
        # A number never wraps away from its unit ("16 A", "30 dias").
        text = UNIT_NBSP_RE.sub("\\1\u00a0\\2", text)
        return re.sub("\x00(\\d+)\x00", lambda m: tokens[int(m.group(1))], text)

    @staticmethod
    def _bold(text):
        return BOLD_RE.sub(r"<strong>\1</strong>", text)

    # blocks -----------------------------------------------------------
    def render(self, md, toc=True):
        lines = md.replace("\r\n", "\n").split("\n")
        out = []
        i = 0
        while i < len(lines):
            s = lines[i].strip()
            n = i + 1
            if not s:
                i += 1
                continue
            if s.startswith(("```", ">", "<")) or re.match(r"#(?!#)|#{4,}", s):
                raise PageError(f"line {n}: not in the allowed Markdown: {s[:40]!r}")
            m = re.match(r"(#{2,3}) (.+)$", s)
            if m:
                out.append(self._heading(len(m.group(1)), m.group(2), toc))
                i += 1
                continue
            if s.startswith(":::"):
                self._next_is_myths = False
                name = s[3:].strip()
                if name not in BOXES:
                    raise PageError(f"line {n}: unknown box {name!r} (use {sorted(BOXES)})")
                j = i + 1
                while j < len(lines) and lines[j].strip() != ":::":
                    j += 1
                if j == len(lines):
                    raise PageError(f"line {n}: box :::{name} is not closed")
                inner = Renderer(self.lang, self.slugs, self.facts_fn, box_titles=self.box_titles,
                                 existing=self.existing, table_label=self.table_label)
                inner._lide = True
                # Same as in frontmatter(): blank lines keep the line numbers right inside the box.
                body = inner.render("\n" * (i + 1) + "\n".join(lines[i + 1:j]), toc=False)
                self.links += inner.links
                icon = '<svg aria-hidden="true"><use href="#i-bolt"/></svg>' if name == "essencial" else '<svg aria-hidden="true"><use href="#i-warn"/></svg>'
                out.append(f'<aside class="box box-{name}"><p class="box-title">{icon}<span>{html.escape(self.box_titles.get(name, ""))}</span></p>{body}</aside>')
                i = j + 1
                continue
            m = FACTS_RE.match(s)
            if m:
                self._next_is_myths = False
                if not self.facts_fn:
                    raise PageError(f"line {n}: {{{{factos}}}} is not allowed here")
                attrs = dict(a.split("=", 1) for a in m.group(1).split())
                out.append(self.facts_fn(attrs))
                i += 1
                continue
            if s.startswith("{{"):
                raise PageError(f"line {n}: bad marker {s!r} (use {{{{factos kind=... estado=...}}}})")
            if s.startswith("|"):
                self._next_is_myths = False
                j = i
                while j < len(lines) and lines[j].strip().startswith("|"):
                    j += 1
                out.append(self._table(lines[i:j], n))
                i = j
                continue
            if re.match(r"(- |\d+\. )", s):
                i = self._list(lines, i, out)
                continue
            self._next_is_myths = False
            j = i
            para = []
            while j < len(lines) and lines[j].strip() and not re.match(r"(#{2,3} |:::|\||- |\d+\. |\{\{)", lines[j].strip()):
                para.append(lines[j].strip())
                j += 1
            cls = ""
            if not self._lide:
                cls, self._lide = ' class="lide"', True
            out.append(f"<p{cls}>{self.inline(' '.join(para))}</p>")
            i = j
        return "\n".join(out)

    def _heading(self, level, text, toc):
        m = re.match(r"^(.*?)\s*\{#([a-z0-9-]+)\}$", text)
        if m:
            text, base = m.group(1), m.group(2)
            if base in self._ids:
                raise PageError(f"heading id {base!r} is used twice")
        else:
            base = slugify(text)
        hid, k = base, 2
        while hid in self._ids:
            hid, k = f"{base}-{k}", k + 1
        self._ids.add(hid)
        inner = self.inline(text)
        if toc and level in (2, 3):
            self.headings.append((level, hid, inner))
        if level == 2:
            self._next_is_myths = (hid == "mitos-e-enganos")
        else:
            self._next_is_myths = False
        return f'<h{level} id="{hid}">{inner}</h{level}>'

    def _list(self, lines, i, out):
        ordered = bool(re.match(r"\d+\. ", lines[i].strip()))
        marker = r"\d+\. " if ordered else r"- "
        items = []
        while i < len(lines):
            raw = lines[i]
            s = raw.strip()
            if not s:
                break
            if re.match(marker, s) and not raw.startswith(" "):
                items.append([re.sub("^" + marker, "", s)])
            elif raw.startswith(" ") and items:
                if re.match(r"(- |\d+\. )", s):
                    raise PageError(f"line {i + 1}: nested lists are not allowed")
                items[-1].append(s)
            elif not items:
                raise PageError(f"line {i + 1}: a list starts at the beginning of the line")
            else:
                break
            i += 1
        tag = "ol" if ordered else "ul"
        cls = ' class="myths"' if (not ordered and self._next_is_myths) else ""
        self._next_is_myths = False
        lis = "".join(f"<li>{self.inline(' '.join(it))}</li>" for it in items)
        out.append(f"<{tag}{cls}>{lis}</{tag}>")
        return i

    def _table(self, rows, n):
        cells = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
        if len(cells) < 3 or not all(re.match(r"^:?-{3,}:?$", c) for c in cells[1]):
            raise PageError(f"line {n}: a table needs a header, a |---| line and at least one row")
        width = len(cells[0])
        if any(len(r) != width for r in cells):
            raise PageError(f"line {n}: every table row needs {width} cells")
        head = "".join(f'<th scope="col">{self.inline(c)}</th>' if c.strip() else "<td></td>" for c in cells[0])
        body = "".join("<tr>" + "".join(f"<td>{self.inline(c)}</td>" for c in r) + "</tr>" for r in cells[2:])
        label = html.escape(self.table_label, quote=True)
        return f'<div class="table" tabindex="0" role="region" aria-label="{label}"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


# ---------------------------------------------------------------- the skill's "## Fontes"

def fontes_md(name):
    """The "## Fontes" section of a skill, kept as a list of sources: the ### headings, the items,
    and the short lead-ins that end in ":" ("Da DGEG …, verificado a …:"). Other paragraphs are notes
    to the assistant ("Cita a UVE quando…") and are dropped."""
    text = skill_text(name)
    start = text.find("\n## Fontes\n")
    if start < 0:
        return ""
    rest = text[start + len("\n## Fontes\n"):]
    nxt = re.search(r"^## ", rest, re.M)
    if nxt:
        rest = rest[:nxt.start()]
    keep = []
    for block in re.split(r"\n\s*\n", rest.strip()):
        b = block.strip()
        if b.startswith("### "):
            first, _, after = b.partition("\n")
            keep.append(first)
            b = after.strip()
            if not b:
                continue
        if b.startswith("- "):
            keep.append("\n".join(_fonte_item(it) for it in re.split(r"\n(?=- )", b)))
        elif b.endswith(":"):
            keep.append(b)
    return "\n\n".join(keep)


def _fonte_item(item):
    """"- Label: https://url" becomes a link with the label as its text. The "[DGEG, guia técnico]"
    markers point the assistant to inline citations the pages don't have, so they go; an item that is
    only a marker and a URL keeps the marker as its text."""
    text = " ".join(l.strip() for l in item[2:].split("\n"))
    marker = None
    m = re.match(r"^\[([^\]]+)\]\s*(.*)$", text)
    if m:
        marker, text = m.group(1), m.group(2)
    m = re.match(r"^(.*?):?\s*(https://\S+)$", text)
    if m and "https://" not in m.group(1):
        label = m.group(1).strip() or marker or m.group(2)
        # No backticks: inline() cuts the text at code spans first, which would split the link.
        label = label.replace("[", "(").replace("]", ")").replace("`", "")
        return f"- [{label}]({m.group(2)})"
    return "- " + text
