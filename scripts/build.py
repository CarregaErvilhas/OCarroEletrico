#!/usr/bin/env python3
"""Builds ocarroeletrico.com into _site/ (or --out DIR). pages.yml publishes it on GitHub Pages.

- content/<lang>/<skill>.md: the prose for people, written by the agent from Voltaria's skill
  (agent/SYSTEM.md). One page per published skill, Portuguese at /<skill>/, English at /en/<skill>/.
- {{factos ...}} lines become the facts from voltaria/knowledge/incentives.json, as of the build
  date. Amounts and dates never come from the agent.
- The "Fontes" of each page come from the skill's "## Fontes".
- site/base.html is the one template, site/strings.json the site's own text in pt and en.
- /grupo/ takes its order and text from brand/group.json; its own title, lead and bubble stay in
  strings.json.
- Also: the home page per language, 404.html, sitemap.xml, robots.txt, llms.txt, site/static/, and
  the mascots and fonts from brand/.

Usage: scripts/build.py [--out DIR] [--today YYYY-MM-DD]   (stdlib only; run from anywhere)
"""
import argparse
import base64
import hashlib
import html
import json
import re
import shutil
import sys
import urllib.parse
import datetime as dt
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oce  # noqa: E402

SITE = oce.ROOT / "site"
KEY_RE = re.compile(r"\{\{([\w.-]+)\}\}")
OG_LOCALE = {"pt": "pt_PT", "en": "en_GB"}
HTML_LANG = {"pt": "pt-PT", "en": "en"}
# Pages that exist in both languages without being a Voltaria skill.
EXTRA_PAGES = ("android", "privacidade", "condicoes", "licenciamento", "grupo", "sobre")
ANDROID_APK_URL = "https://download.ocarroeletrico.com/ocarroeletrico.apk"
ANDROID_REPO_URL = "https://github.com/CarregaErvilhas/Android"
# Extra pages whose English URL uses a translated slug (others keep the same slug).
EXTRA_SLUGS = {
    "condicoes": {"pt": "condicoes", "en": "terms"},
    "licenciamento": {"pt": "licenciamento", "en": "licensing"},
}
PRIVACY_DATE = "2026-11-08"
TERMS_DATE = "2026-12-16"
LICENSING_DATE = "2026-12-16"
GRUPO_DATE = "2026-11-26"
INLINE_RE = re.compile(r"<(script|style)>(.*?)</\1>", re.S)


def esc(s):
    return html.escape(s, quote=True)


def _page_title(title):
    full = f"{title} | O Carro Elétrico"
    return full if len(full) <= 60 else title


def lang_prefix(lang):
    return "" if lang == "pt" else "/en"


def slug_for(lang, slug):
    if slug is None:
        return None
    return EXTRA_SLUGS.get(slug, {}).get(lang, slug)


def url_for(lang, slug=None):
    s = slug_for(lang, slug)
    path = f"{lang_prefix(lang)}/" + (f"{s}/" if s else "")
    return oce.SITE_URL + path


class Site:
    def __init__(self, out, today):
        self.out = out
        self.today = today
        self.strings = json.loads((SITE / "strings.json").read_text(encoding="utf-8"))
        for lang in oce.LANGS:
            group = oce.group_strings(lang)
            twice = sorted(group.keys() & self.strings[lang].keys())
            if twice:
                raise SystemExit(f"strings.json ({lang}): these come from brand/group.json, remove them: {', '.join(twice)}")
            self.strings[lang].update(group)
        self.template = (SITE / "base.html").read_text(encoding="utf-8")
        self.facts = oce.facts()
        self.vdate = oce.voltaria_date()
        self.pages = {lang: oce.pages(lang) for lang in oce.LANGS}
        self.meta = {lang: {s: oce.load_page(lang, s)[0] for s in self.pages[lang]} for lang in oce.LANGS}
        # The share image's URL carries a hash of the file. X (and Facebook, LinkedIn) cache the image they
        # fetched per URL for days, a failed fetch included: a new URL makes them fetch it again whenever
        # the image changes, and a page URL they re-crawl never keeps pointing at a stale or missing image.
        og = (SITE / "static" / "og.png").read_bytes()
        self.og_image = f"{oce.SITE_URL}/og.png?v={hashlib.sha256(og).hexdigest()[:10]}"
        self.sitemap = {}
        self.anchors = {}
        self.search_entries = {lang: [] for lang in oce.LANGS}
        self.guide_headings = {lang: {} for lang in oce.LANGS}

    def s(self, lang, key, **kw):
        text = self.strings[lang][key]
        for k, v in kw.items():
            text = text.replace("{" + k + "}", v)
        return text

    # ------------------------------------------------------------ the frame
    def has_page(self, lang, slug):
        return slug is None or slug in self.pages[lang] or slug in EXTRA_PAGES

    def render(self, lang, main, *, title, desc, slug=None, jsonld, og_type="website", robots=""):
        canonical = url_for(lang, slug) if slug != "404" else oce.SITE_URL + "/404.html"
        canonical_tag = "" if slug == "404" else f'<link rel="canonical" href="{canonical}">'
        both = slug == "404" or all(self.has_page(l, slug) for l in oce.LANGS)
        if slug == "404":
            alternates = ""
        else:
            alternates = "\n".join(
                f'<link rel="alternate" hreflang="{HTML_LANG[l]}" href="{url_for(l, slug)}">'
                for l in oce.LANGS if self.has_page(l, slug))
            if both:
                alternates += f'\n<link rel="alternate" hreflang="x-default" href="{url_for("pt", slug)}">'
        other_slug = None if slug in (None, "404") else slug
        P = {
            "page.lang": HTML_LANG[lang],
            "page.title": esc(title),
            "page.desc": esc(desc),
            "page.robots": robots,
            "page.canonical": canonical,
            "page.canonical_tag": canonical_tag,
            "page.alternates": alternates,
            "page.image": self.og_image,
            "page.og.type": og_type,
            "page.og.locale": OG_LOCALE[lang],
            "page.jsonld": json.dumps(jsonld, ensure_ascii=False).replace("<", "\\u003c"),
            "page.home": f"{lang_prefix(lang)}/",
            "page.href.pt": "/" + (f"{slug_for('pt', other_slug)}/" if other_slug and self.has_page("pt", other_slug) else ""),
            "page.href.en": "/en/" + (f"{slug_for('en', other_slug)}/" if other_slug and self.has_page("en", other_slug) else ""),
            "page.href.terms": f"{lang_prefix(lang)}/{slug_for(lang, 'condicoes')}/",
            "page.href.licensing": f"{lang_prefix(lang)}/{slug_for(lang, 'licenciamento')}/",
            "page.current.pt": 'aria-current="page"' if lang == "pt" else "",
            "page.current.en": 'aria-current="page"' if lang == "en" else "",
            "page.credit": self.s(lang, "foot.credit", date=oce.fmt_date(self.vdate, lang)),
            "page.search_index": f"{lang_prefix(lang)}/search.json",
            "page.nav.android": 'aria-current="page"' if slug == "android" else "",
            "page.nav.grupo": 'aria-current="page"' if slug == "grupo" else "",
            "page.nav.sobre": 'aria-current="page"' if slug == "sobre" else "",
            "page.main": main,
        }

        def fill(m):
            key = m.group(1)
            if key.startswith("s."):
                if key[2:] not in self.strings[lang]:
                    raise SystemExit(f"base.html: no string {key[2:]!r} in {lang}")
                return self.strings[lang][key[2:]]
            if key not in P:
                raise SystemExit(f"base.html: unknown key {key!r}")
            return P[key]

        return self.with_csp(KEY_RE.sub(fill, self.template))

    @staticmethod
    def with_csp(page):
        """A Content-Security-Policy <meta> that lets the page run only its own inline script and style
        (by hash) and nothing from other origins. GitHub Pages can't send headers, so this is the one
        way to get a CSP. frame-ancestors, report-uri and sandbox are ignored in a <meta>."""
        def digest(kind):
            return " ".join(
                "'sha256-" + base64.b64encode(hashlib.sha256(body.encode("utf-8")).digest()).decode() + "'"
                for k, body in INLINE_RE.findall(page) if k == kind)
        csp = ("default-src 'self'; script-src 'self' " + digest("script") + "; style-src 'self' " + digest("style")
               + "; img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'none'")
        return page.replace("<!--CSP-->", f'<meta http-equiv="Content-Security-Policy" content="{csp}">', 1)

    def write(self, rel, text):
        path = self.out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    # ------------------------------------------------------------ facts
    def facts_html(self, lang, attrs):
        if "id" in attrs:
            if set(attrs) != {"id"}:
                raise oce.PageError("{{factos id=...}} takes no other attributes")
            match = [e for e in self.facts if e["id"] == attrs["id"]]
            if not match:
                raise oce.PageError(f"{{{{factos}}}}: no fact with id {attrs['id']!r}")
            return f'<div class="facts">{self.fact_card(lang, match[0])}</div>'
        kind = attrs.get("kind")
        if kind not in oce.FACT_KINDS:
            raise oce.PageError(f"{{{{factos}}}}: kind must be one of {sorted(oce.FACT_KINDS)}, not {kind!r}")
        estado = attrs.get("estado", "aberto")
        if estado not in oce.FACT_STATES:
            raise oce.PageError(f"{{{{factos}}}}: estado must be one of {sorted(oce.FACT_STATES)}, not {estado!r}")
        extra = set(attrs) - {"kind", "estado", "series"}
        if extra:
            raise oce.PageError(f"{{{{factos}}}}: unknown attributes {sorted(extra)}")
        today = self.today
        series = attrs.get("series")
        if series and not any(e.get("series") == series for e in self.facts):
            raise oce.PageError(f"{{{{factos}}}}: no fact has series {series!r}")
        rows = [e for e in self.facts if e["kind"] == kind
                and (not series or e.get("series") == series)
                and (estado == "todos" or oce.fact_state(e, today) == estado)]
        if estado == "fechado":
            rows.sort(key=lambda e: e.get("validTo") or "", reverse=True)
        D = lambda iso: oce.fmt_date(iso, lang)  # noqa: E731
        asof = f'<p class="facts-asof">{esc(self.s(lang, "facts.asof", date=D(today)))}</p>'
        if not rows:
            return f'<p class="facts-none">{esc(self.s(lang, "facts.none." + estado, date=D(today)))}</p>'
        if kind == "municipal":
            head = "".join(f'<th scope="col">{esc(self.s(lang, "facts.mun." + k))}</th>' for k in ("municipio", "beneficio", "detalhe", "oficial"))
            body = ""
            for e in sorted(rows, key=lambda e: e["municipality"]):
                off = e.get("official") or {}
                link = f'<a href="{esc(off["url"])}" rel="noopener">{esc(off.get("name", "") or off["url"])}</a>' if off.get("url") else ""
                body += (f'<tr><th scope="row"><strong>{esc(e["municipality"])}</strong></th>'
                         f"<td>{esc(self.s(lang, 'facts.benefit.' + e['benefit']))}</td>"
                         f"<td>{esc(e['text'][lang])}</td><td>{link}</td></tr>")
            src = rows[0]["source"]
            checked = max(e["checkedAt"] for e in rows)
            note = self.s(lang, "facts.mun.source", name=f'<a href="{esc(src["url"])}" rel="noopener">{esc(src["name"].split(",")[0])}</a>', date=D(checked))
            mun_label = esc(self.s(lang, "art.table.mun"))
            return (f'{asof}<div class="table" tabindex="0" role="region" aria-label="{mun_label}"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'
                    f'<p class="fact-meta">{note}</p>')
        items = [self.fact_card(lang, e) for e in rows]
        return f'{asof}<div class="facts">{"".join(items)}</div>'

    def fact_card(self, lang, e):
        today = self.today
        D = lambda iso: oce.fmt_date(iso, lang)  # noqa: E731
        state = oce.fact_state(e, today)
        tag = ""
        if state == "fechado":
            tag = self.s(lang, "facts.closed", date=D(e["validTo"]))
        elif state == "anunciado" and not e["text"][lang].lower().startswith(("anunciado", "announced")):
            tag = self.s(lang, "facts.announced")
        elif state == "futuro":
            tag = self.s(lang, "facts.future", date=D(e["validFrom"]))
        stale = state == "aberto" and (dt.date.fromisoformat(today) - dt.date.fromisoformat(e["checkedAt"])).days > oce.STALE_DAYS
        if stale:
            tag = self.s(lang, "facts.stale")
        tag_html = f'<span class="fact-tag">{esc(tag)}</span>' if tag else ""
        cls = " closed" if state == "fechado" else ""
        src = e["source"]
        return (f'<article class="fact{cls}">{tag_html}<p>{esc(e["text"][lang])}</p>'
                f'<p class="fact-meta">{esc(self.s(lang, "facts.source"))}: <a href="{esc(src["url"])}" rel="noopener">{esc(src["name"])}</a>'
                f' · {esc(self.s(lang, "facts.checked", date=D(e["checkedAt"])))}</p></article>')

    # ------------------------------------------------------------ pages
    def group_of(self, slug):
        return next(g for g, slugs in oce.GROUPS if slug in slugs)

    @staticmethod
    def _group_fontes(fontes_html):
        """Groups ### sections in rendered Fontes HTML into native <details> blocks."""
        parts = re.split(r"(<h3[^>]*>.*?</h3>)", fontes_html, flags=re.S)
        if len(parts) < 3:
            return fontes_html
        out = [parts[0]] if parts[0].strip() else []
        idx = 0
        for i in range(1, len(parts), 2):
            h3_html = parts[i]
            body = parts[i + 1].strip() if i + 1 < len(parts) else ""
            id_match = re.search(r'\bid="([^"]+)"', h3_html)
            id_attr = f' id="{esc(id_match.group(1))}"' if id_match else ""
            title_inner = re.sub(r"^<h3[^>]*>|</h3>$", "", h3_html, flags=re.S).strip()
            count = len(re.findall(r"<li>", body))
            open_attr = " open" if idx == 0 else ""
            count_html = f'<span class="fontes-count">{count}</span>' if count else ""
            out.append(
                f'<details class="fontes-group"{id_attr}{open_attr}>'
                f'<summary class="fontes-summary"><span>{title_inner}</span>{count_html}</summary>'
                f'<div class="fontes-body">{body}</div></details>'
            )
            idx += 1
        return "\n".join(out)

    def article(self, lang, slug):
        fields, body = oce.load_page(lang, slug)
        r = oce.Renderer(lang, oce.published(), facts_fn=lambda a: self.facts_html(lang, a),
                         box_titles={b: self.s(lang, "box." + b) for b in oce.BOXES},
                         existing=self.pages[lang], table_label=self.s(lang, "art.table.label"))
        try:
            prose = r.render(body)
        except oce.PageError as e:
            raise SystemExit(f"content/{lang}/{slug}.md: {e}")
        self.anchors[(lang, slug)] = (set(r.ids), list(r.links))
        fr = oce.Renderer(lang, oce.published(), autolink=True, existing=self.pages[lang])
        fr._lide = True
        fontes = self._group_fontes(fr.render(oce.fontes_md(slug), toc=False))
        # One list for the page contents, the card's section count and the search index: h2 and h3.
        plain_headings = [{"id": hid, "text": html.unescape(re.sub(r"<[^>]+>", "", text))} for _, hid, text in r.headings]
        toc_tree = []  # (id, text, [h3 below it])
        last_h2 = None
        for (level, _, _), h in zip(r.headings, plain_headings):
            # An h3 nests under the last h2; before the first h2 it stays at the top.
            parent = last_h2[2] if level == 3 and last_h2 else toc_tree
            parent.append((h["id"], h["text"], []))
            if level == 2:
                last_h2 = toc_tree[-1]
        toc_tree.append(("fontes", self.s(lang, "art.fontes"), []))

        def toc_list(items):
            return "".join(f'<li><a href="#{hid}">{esc(text)}</a>{f"<ol>{toc_list(subs)}</ol>" if subs else ""}</li>'
                           for hid, text, subs in items)

        toc = toc_list(toc_tree)
        group = self.group_of(slug)
        self.guide_headings[lang][slug] = plain_headings
        self.search_entries[lang].append({
            "title": fields["title"],
            "desc": fields["description"],
            "url": f"{lang_prefix(lang)}/{slug}/",
            "group": self.s(lang, "group." + group),
            "headings": plain_headings,
        })
        tools = "".join(
            f'<li><a href="{oce.TOOLS[t]}" target="_blank" rel="noopener"><b>{self.s(lang, f"tool.{t}.name")}</b><span>{self.s(lang, f"tool.{t}.desc")}</span></a></li>'
            for t in oce.PAGE_TOOLS.get(slug, ["ohmigo"]))
        b2b_html = ""
        if slug in oce.B2B_PAGES:
            lic_href = f"{lang_prefix(lang)}/{slug_for(lang, 'licenciamento')}/"
            b2b_html = (
                f'    <aside class="box box-aviso art-b2b" aria-label="{esc(self.s(lang, "art.b2b.title"))}">'
                f'<p class="box-title"><svg aria-hidden="true"><use href="#i-warn"/></svg>'
                f'<span>{esc(self.s(lang, "art.b2b.title"))}</span></p>'
                f'<p>{self.s(lang, "art.b2b.text", href=lic_href)}</p>'
                f'</aside>\n'
            )
        updated = fields.get("updated") or self.today
        pages_list = self.pages[lang]
        idx = pages_list.index(slug)
        next_html = ""
        if idx + 1 < len(pages_list):
            nxt = pages_list[idx + 1]
            nm = self.meta[lang][nxt]
            next_html = (f'<nav class="art-next" aria-label="{esc(self.s(lang, "art.next"))}">'
                         f'<a href="{lang_prefix(lang)}/{nxt}/"><span>{esc(self.s(lang, "art.next"))}</span>'
                         f'<b>{esc(nm["title"])} →</b></a></nav>')
        toc_mobile = (f'<details class="toc-mobile"><summary><span>{esc(self.s(lang, "art.toc"))}</span>'
                      f'<span class="toc-count">{len(plain_headings) + 1}</span></summary><ol>{toc}</ol></details>')
        main = f"""<article>
<div class="wrap art-layout">
  <header class="art-head">
    <nav class="crumb" aria-label="{esc(self.s(lang, "nav.breadcrumb"))}"><a href="{lang_prefix(lang)}/#temas">{esc(self.s(lang, "art.home"))}</a><span aria-hidden="true">/</span><a href="{lang_prefix(lang)}/#{group}">{self.s(lang, "group." + group)}</a></nav>
    <h1>{esc(fields["title"])}</h1>
    <p class="meta">{esc(self.s(lang, "art.updated", date=oce.fmt_date(updated, lang)))} · <a href="{oce.skill_url(slug)}" target="_blank" rel="noopener">{self.s(lang, "art.based")}</a></p>
  </header>
  <nav class="toc" aria-label="{esc(self.s(lang, "art.toc"))}"><b>{self.s(lang, "art.toc")}</b><ol>{toc}</ol></nav>
  <div class="art-body">
{toc_mobile}
    <div class="prose">
{prose}
    </div>
    <aside class="art-tools">
      <h2>{self.s(lang, "art.tools")}</h2>
      <p>{self.s(lang, "art.tools.lead")}</p>
      <ul>{tools}</ul>
    </aside>
{b2b_html}{next_html}
    <a class="back" href="{lang_prefix(lang)}/#temas">← {self.s(lang, "art.home")}</a>
  </div>
</div>
<section class="fontes" id="fontes">
  <div class="wrap art-layout-fontes"><div class="fontes-inner">
    <h2>{self.s(lang, "art.fontes")}</h2>
    <p>{self.s(lang, "art.fontes.note")}</p>
{fontes}
  </div></div>
</section>
</article>"""
        page_url = url_for(lang, slug)
        jsonld = {
            "@context": "https://schema.org",
            "@graph": [
                {
                    "@type": "WebPage",
                    "@id": page_url,
                    "url": page_url,
                    "name": fields["title"],
                    "inLanguage": HTML_LANG[lang],
                    "breadcrumb": {"@id": f"{page_url}#breadcrumb"},
                },
                {
                    "@type": "BreadcrumbList",
                    "@id": f"{page_url}#breadcrumb",
                    "itemListElement": [
                        {"@type": "ListItem", "position": 1, "name": self.s(lang, "art.home"), "item": url_for(lang)},
                        {"@type": "ListItem", "position": 2, "name": fields["title"], "item": page_url},
                    ],
                },
                {
                    "@type": "Article",
                    "headline": fields["title"],
                    "description": fields["description"],
                    "inLanguage": HTML_LANG[lang],
                    "dateModified": updated,
                    "url": page_url,
                    "mainEntityOfPage": {"@id": page_url},
                    "isBasedOn": oce.skill_url(slug),
                    "license": "https://creativecommons.org/licenses/by/4.0/",
                    "author": {"@type": "Organization", "name": "O Carro Elétrico", "url": oce.SITE_URL},
                    "publisher": {"@type": "Organization", "name": "O Carro Elétrico", "url": oce.SITE_URL},
                },
            ],
        }
        page = self.render(lang, main, title=_page_title(fields["title"]), desc=fields["description"],
                           slug=slug, jsonld=jsonld, og_type="article")
        self.write(f"{lang_prefix(lang).lstrip('/')}/{slug}/index.html".lstrip("/"), page)
        self.sitemap[slug] = max(updated, self.sitemap.get(slug, ""))

    def home(self, lang):
        S = lambda k: self.s(lang, k)  # noqa: E731
        groups = ""
        total_guides = 0
        pills = []
        for g, slugs in oce.GROUPS:
            cards = ""
            count = 0
            for slug in slugs:
                m = self.meta[lang].get(slug)
                if m:
                    count += 1
                    total_guides += 1
                    hs = self.guide_headings[lang].get(slug, [])
                    search_blob = " ".join([m["title"], m["description"], *(h["text"] for h in hs)]).lower()
                    sec_label = esc(self.s(lang, "temas.meta.sections", n=str(len(hs))))
                    cards += (f'<li class="topic" data-group="{g}" data-search="{esc(search_blob)}">'
                              f'<a href="{lang_prefix(lang)}/{slug}/"><h4>{esc(m["title"])}</h4>'
                              f'<span>{esc(m["description"])}</span>'
                              f'<span class="topic-meta"><span>{sec_label}</span><span class="topic-go">{esc(S("temas.read"))} →</span></span>'
                              f'</a></li>')
            if not cards:
                continue
            pills.append(f'<a class="pill" href="#{g}" data-group="{g}">{S("group." + g)} ({count})</a>')
            pro_cls = " group-pro" if g == "pro" else ""
            pro_badge = f'<span class="group-badge">{esc(S("temas.pro.badge"))}</span>' if g == "pro" else ""
            groups += f'<div class="group{pro_cls}" id="{g}" data-group="{g}"><div class="group-head"><h3>{S("group." + g)}</h3>{pro_badge}</div><ul class="topics">{cards}</ul></div>'
        all_pill = f'<a class="pill" href="#temas" data-group="all" aria-current="true">{esc(S("temas.filter.all"))} ({total_guides})</a>'
        tools_bar = f"""<div class="temas-tools">
      <div class="temas-search" hidden>
        <label for="temas-filter" class="sr-only">{esc(S("temas.filter.label"))}</label>
        <svg class="temas-search-icon" aria-hidden="true"><use href="#i-search"/></svg>
        <input id="temas-filter" type="search" placeholder="{esc(S("temas.filter.placeholder"))}" autocomplete="off">
        <button type="button" id="temas-clear" hidden>{esc(S("temas.filter.clear"))}</button>
      </div>
      <div class="group-pills" role="region" aria-label="{esc(S("temas.filter.label"))}">{all_pill}{"".join(pills)}</div>
      <p id="temas-status" class="temas-status" aria-live="polite" hidden data-count="{esc(S("temas.filter.count"))}" data-none="{esc(S("temas.filter.none"))}" data-total="{total_guides}"></p>
    </div>"""
        main = f"""<section class="hero">
  <div class="wrap hero-grid">
    <div class="hero-text">
      <span class="eyebrow">{S("hero.eyebrow")}</span>
      <h1>{S("hero.title")}</h1>
      <p class="lead">{S("hero.lead")}</p>
      <div class="ctas">
        <a class="btn btn-main" href="#temas">{S("hero.cta1")}</a>
        <a class="btn btn-go" href="{oce.TOOLS["ohmigo"]}" target="_blank" rel="noopener">{S("hero.cta2")}</a>
      </div>
    </div>
    <div class="stage">
      <div class="blob"></div>
      <svg class="mascot" viewBox="0 0 270 300" role="img" aria-label="{esc(S("mascot.alt"))}"><use href="#reporter"/></svg>
      <p class="bubble">{S("hero.bubble")}</p>
    </div>
  </div>
</section>
<section class="alt" id="temas">
  <div class="wrap">
    <div class="head"><span class="eyebrow">{S("temas.eyebrow")}</span><h2>{S("temas.title")}</h2><p class="lead">{S("temas.lead")}</p></div>
    {tools_bar}
    {groups}
  </div>
</section>
{self.group_mini(lang)}
<section class="alt" id="sobre">
  <div class="wrap sobre">
    <span class="eyebrow">{S("sobre.eyebrow")}</span>
    <h2>{S("sobre.title")}</h2>
    <p class="lead">{S("sobre.text")}</p>
    <div class="ctas">
      <a class="btn btn-main" href="{lang_prefix(lang)}/sobre/">{S("sobre.more")} →</a>
      <a class="btn btn-line" href="https://m.me/OCarroEletricoDotCom" target="_blank" rel="noopener">{S("sobre.messenger")}</a>
      <a class="btn btn-line" href="mailto:info@ocarroeletrico.com">{S("sobre.email")}</a>
    </div>
  </div>
</section>"""
        jsonld = {
            "@context": "https://schema.org",
            "@type": "WebSite",
            "name": "O Carro Elétrico",
            "url": url_for(lang),
            "inLanguage": HTML_LANG[lang],
            "description": S("meta.home.desc"),
            "publisher": {"@type": "Organization", "name": "O Carro Elétrico", "url": oce.SITE_URL,
                          "email": "info@ocarroeletrico.com"},
        }
        page = self.render(lang, main, title=S("meta.home.title"), desc=S("meta.home.desc"), jsonld=jsonld)
        self.write(f"{lang_prefix(lang).lstrip('/')}/index.html".lstrip("/"), page)

    def android_page(self, lang):
        """/android/ and /en/android/: direct APK install, verification, privacy and Cabo Solto callout."""
        S = lambda k: self.s(lang, k)  # noqa: E731
        cabosolto_url = "https://cabosolto.ocarroeletrico.com/android/" if lang == "pt" else "https://cabosolto.ocarroeletrico.com/en/android/"
        main = f"""<section class="hero">
  <div class="wrap hero-grid">
    <div class="hero-text">
      <span class="eyebrow">{S("android.eyebrow")}</span>
      <h1>{S("android.title")}</h1>
      <p class="lead">{S("android.lead")}</p>
      <div class="ctas">
        <a class="btn btn-main" href="{ANDROID_APK_URL}" rel="noopener">{S("android.cta.apk")}</a>
        <a class="btn btn-line" href="{ANDROID_REPO_URL}/releases" target="_blank" rel="noopener">{S("android.cta.releases")}</a>
      </div>
      <p class="app-needs">{S("android.needs")}</p>
    </div>
    <div class="stage">
      <div class="blob"></div>
      <svg class="mascot" viewBox="0 0 270 300" role="img" aria-label="{esc(S("mascot.alt"))}"><use href="#reporter"/></svg>
      <p class="bubble">{S("android.bubble")}</p>
    </div>
  </div>
</section>
<section class="alt">
  <div class="wrap legal">
    <div class="prose">
      <aside class="box box-aviso" aria-label="{esc(S("android.pending.title"))}">
        <p class="box-title"><svg aria-hidden="true"><use href="#i-warn"/></svg><span>{S("android.pending.title")}</span></p>
        <p>{S("android.pending.text")}</p>
      </aside>
      <h2 id="modos">{S("android.modes.h")}</h2>
      <p>{S("android.modes.lead")}</p>
      <div class="app-modes">
        <div class="app-card">
          <h3>{S("android.simple.h")}</h3>
          {S("android.simple.body")}
        </div>
        <div class="app-card">
          <h3>{S("android.complete.h")}</h3>
          {S("android.complete.body")}
        </div>
      </div>
      <p>{S("android.extras")}</p>
      <h2 id="instalar">{S("android.install.h")}</h2>
      {S("android.install.body")}
      <h2 id="verificar">{S("android.verify.h")}</h2>
      {S("android.verify.body")}
      <h2 id="privacidade">{S("android.privacy.h")}</h2>
      {S("android.privacy.body")}
      <aside class="box box-essencial m-cabosolto" id="cabo-solto" aria-label="{esc(S("android.cabosolto.h"))}">
        <div class="app-callout">
          <span class="app-callout-pic"><img src="/grupo/cabosolto.svg" alt="" width="72" height="72" loading="lazy"></span>
          <div class="app-callout-body">
            <p class="box-title"><svg aria-hidden="true"><use href="#i-bolt"/></svg><span>{S("android.cabosolto.eyebrow")}</span></p>
            <h3>{S("android.cabosolto.h")}</h3>
            <p>{S("android.cabosolto.body")}</p>
            <p><a class="btn btn-sm btn-line" href="{cabosolto_url}" target="_blank" rel="noopener">{S("android.cabosolto.cta")}<svg aria-hidden="true"><use href="#i-ext"/></svg><span class="sr-only"> ({esc(S("art.ext"))})</span></a></p>
          </div>
        </div>
      </aside>
      <h2 id="navegador">{S("android.other.h")}</h2>
      <p>{S("android.other.body")}</p>
    </div>
    <a class="back" href="{lang_prefix(lang)}/">← {S("art.home")}</a>
  </div>
</section>"""
        jsonld = {
            "@context": "https://schema.org",
            "@type": "SoftwareApplication",
            "name": "O Carro Elétrico",
            "operatingSystem": "Android 10+",
            "applicationCategory": "UtilitiesApplication",
            "isAccessibleForFree": True,
            "offers": {"@type": "Offer", "price": "0", "priceCurrency": "EUR"},
            "downloadUrl": ANDROID_APK_URL,
            "url": url_for(lang, "android"),
            "inLanguage": HTML_LANG[lang],
            "description": S("meta.android.desc"),
            "publisher": {"@type": "Organization", "name": "O Carro Elétrico", "url": oce.SITE_URL},
        }
        page = self.render(lang, main, title=S("meta.android.title"), desc=S("meta.android.desc"),
                           slug="android", jsonld=jsonld)
        self.write(f"{lang_prefix(lang).lstrip('/')}/android/index.html".lstrip("/"), page)
        self.sitemap["android"] = self.vdate

    def privacy_page(self, lang):
        S = lambda k: self.s(lang, k)  # noqa: E731
        main = f"""<div class="wrap legal">
  <header class="art-head">
    <h1>{S("privacy.title")}</h1>
    <p class="lead">{S("privacy.lead")}</p>
    <p class="meta">{S("privacy.date")}</p>
  </header>
  <div class="prose">{S("privacy.body")}</div>
  <a class="back" href="{lang_prefix(lang)}/">← {S("art.home")}</a>
</div>"""
        jsonld = {"@context": "https://schema.org", "@type": "WebPage", "name": S("privacy.title"),
                  "url": url_for(lang, "privacidade"), "inLanguage": HTML_LANG[lang]}
        page = self.render(lang, main, title=f'{S("privacy.title")} | O Carro Elétrico', desc=S("privacy.meta"),
                           slug="privacidade", jsonld=jsonld)
        self.write(f"{lang_prefix(lang).lstrip('/')}/privacidade/index.html".lstrip("/"), page)
        self.sitemap["privacidade"] = PRIVACY_DATE

    def terms_page(self, lang):
        S = lambda k: self.s(lang, k)  # noqa: E731
        out_slug = slug_for(lang, "condicoes")
        main = f"""<div class="wrap legal">
  <header class="art-head">
    <h1>{S("terms.title")}</h1>
    <p class="lead">{S("terms.lead")}</p>
    <p class="meta">{S("terms.date")}</p>
  </header>
  <div class="prose">{S("terms.body")}</div>
  <a class="back" href="{lang_prefix(lang)}/">← {S("art.home")}</a>
</div>"""
        jsonld = {"@context": "https://schema.org", "@type": "WebPage", "name": S("terms.title"),
                  "url": url_for(lang, "condicoes"), "inLanguage": HTML_LANG[lang]}
        page = self.render(lang, main, title=f'{S("terms.title")} | O Carro Elétrico', desc=S("terms.meta"),
                           slug="condicoes", jsonld=jsonld)
        self.write(f"{lang_prefix(lang).lstrip('/')}/{out_slug}/index.html".lstrip("/"), page)
        self.sitemap["condicoes"] = TERMS_DATE

    def licensing_page(self, lang):
        S = lambda k: self.s(lang, k)  # noqa: E731
        out_slug = slug_for(lang, "licenciamento")
        subject = urllib.parse.quote(S("licensing.mail.subject"))
        main = f"""<div class="wrap legal">
  <header class="art-head">
    <h1>{S("licensing.title")}</h1>
    <p class="lead">{S("licensing.lead")}</p>
    <p class="meta">{S("licensing.date")}</p>
  </header>
  <div class="prose">{S("licensing.body")}</div>
  <div class="ctas">
    <a class="btn btn-main" href="mailto:info@ocarroeletrico.com?subject={esc(subject)}">{S("licensing.cta")}</a>
  </div>
  <a class="back" href="{lang_prefix(lang)}/">← {S("art.home")}</a>
</div>"""
        jsonld = {"@context": "https://schema.org", "@type": "WebPage", "name": S("licensing.title"),
                  "url": url_for(lang, "licenciamento"), "inLanguage": HTML_LANG[lang]}
        page = self.render(lang, main, title=f'{S("licensing.title")} | O Carro Elétrico', desc=S("licensing.meta"),
                           slug="licenciamento", jsonld=jsonld)
        self.write(f"{lang_prefix(lang).lstrip('/')}/{out_slug}/index.html".lstrip("/"), page)
        self.sitemap["licenciamento"] = LICENSING_DATE

    def about_page(self, lang):
        """/sobre/: who we are, what we want, how each site helps. Written by hand in
        content/<lang>/paginas/sobre.md, not from a skill, so check.py's honesty rules don't cover it."""
        S = lambda k: self.s(lang, k)  # noqa: E731
        path = oce.CONTENT / lang / "paginas" / "sobre.md"
        fields, body = oce.frontmatter(path.read_text(encoding="utf-8"))
        for key in ("title", "description", "updated"):
            if not fields.get(key):
                raise SystemExit(f"{path.relative_to(oce.ROOT)}: frontmatter has no {key!r}")
        existing = set(self.pages[lang]) | set(EXTRA_PAGES)
        r = oce.Renderer(lang, set(oce.published()) | set(EXTRA_PAGES), existing=existing,
                         table_label=self.s(lang, "art.table.label"))
        try:
            prose = r.render(body, toc=False)
        except oce.PageError as e:
            raise SystemExit(f"{path.relative_to(oce.ROOT)}: {e}")
        self.anchors[(lang, "sobre")] = (set(r.ids), list(r.links))
        main = f"""<div class="wrap legal">
  <header class="art-head">
    <span class="eyebrow">{S("nav.sobre")}</span>
    <h1>{esc(fields["title"])}</h1>
    <p class="meta">{esc(self.s(lang, "art.updated", date=oce.fmt_date(fields["updated"], lang)))}</p>
  </header>
  <div class="prose">
{prose}
  </div>
  <div class="ctas">
    <a class="btn btn-main" href="https://m.me/OCarroEletricoDotCom" target="_blank" rel="noopener">{S("sobre.messenger")}</a>
    <a class="btn btn-line" href="mailto:info@ocarroeletrico.com">{S("sobre.email")}</a>
  </div>
  <a class="back" href="{lang_prefix(lang)}/">← {S("art.home")}</a>
</div>"""
        jsonld = {"@context": "https://schema.org", "@type": "AboutPage", "name": fields["title"],
                  "description": fields["description"], "url": url_for(lang, "sobre"),
                  "inLanguage": HTML_LANG[lang], "dateModified": fields["updated"],
                  "about": {"@type": "Organization", "name": "O Carro Elétrico", "url": oce.SITE_URL,
                            "email": "info@ocarroeletrico.com", "nonprofitStatus": "Nonprofit"}}
        page = self.render(lang, main, title=_page_title(fields["title"]), desc=fields["description"],
                           slug="sobre", jsonld=jsonld)
        self.write(f"{lang_prefix(lang).lstrip('/')}/sobre/index.html".lstrip("/"), page)
        self.sitemap["sobre"] = max(fields["updated"], self.sitemap.get("sobre", ""))
        self.__dict__.setdefault("about_meta", {})[lang] = (fields["title"], fields["description"])

    def group_mini(self, lang):
        """The home page's small version of /grupo/: the other sites, a mascot and one line each. Prices live
        there, not here, so this is also where the home page sends people to do the maths."""
        S = lambda k: self.s(lang, k)  # noqa: E731
        cards = ""
        for g in oce.GRUPO:
            if g.get("here"):
                continue
            k = f"grupo.{g['id']}"
            gid = esc(g["id"])
            href = esc(g["site"] or f"{lang_prefix(lang)}/grupo/#mate-{gid}")
            tab = ' target="_blank" rel="noopener"' if g["site"] else ""
            ext_icon = f'<svg class="mini-ext" aria-hidden="true"><use href="#i-ext"/></svg><span class="sr-only"> ({esc(S("art.ext"))})</span>' if g["site"] else ""
            cards += (f'<li class="mini m-{gid}"><a href="{href}"{tab}>'
                      f'<span class="mini-pic"><img src="/grupo/{gid}.svg" alt="" width="64" height="64" loading="lazy"></span>'
                      f'<h3>{esc(S(k + ".name"))}{ext_icon}</h3><span>{esc(S(k + ".short"))}</span></a></li>')
        return f"""<section id="grupo">
  <div class="wrap">
    <div class="head"><span class="eyebrow">{S("nav.grupo")}</span><h2>{S("grupo.mini.title")}</h2><p class="lead">{S("grupo.mini.lead")}</p></div>
    <ul class="minis">{cards}</ul>
    <p class="more"><a href="{lang_prefix(lang)}/grupo/">{S("grupo.mini.all")} →</a></p>
  </div>
</section>"""

    def group_page(self, lang):
        """/grupo/: the group's sites, one mascot and one speech bubble each (oce.GRUPO). The other sites of
        the group have the same page in their own style, from the same brand/group.json."""
        S = lambda k: self.s(lang, k)  # noqa: E731
        items = ""
        jumps = ""
        for g in oce.GRUPO:
            k = f"grupo.{g['id']}"
            gid = esc(g["id"])
            jumps += f'<a class="m-{gid}" href="#mate-{gid}">{esc(S(k + ".name"))}</a>'
            if g.get("here"):
                go = f'<span class="here">{S("grupo.here")}</span>'
            elif g["site"]:
                go = (f'<a class="btn btn-sm btn-main" href="{esc(g["site"])}" target="_blank" rel="noopener">'
                      f'{S("grupo.open")}<svg aria-hidden="true"><use href="#i-ext"/></svg>'
                      f'<span class="sr-only"> ({esc(S("art.ext"))})</span></a>')
            else:
                go = ""
            code = S("grupo.private") if g.get("private") else S("grupo.code")
            lock = '<svg aria-hidden="true"><use href="#i-lock"/></svg>' if g.get("private") else '<svg aria-hidden="true"><use href="#i-code"/></svg>'
            note = f'<p class="mate-note">{esc(S(k + ".note"))}</p>' if g.get("private") else ""
            items += f"""
    <li class="mate m-{gid}" id="mate-{gid}">
      <div class="mate-pic"><img src="/grupo/{gid}.svg" alt="{esc(S(k + ".mascot"))}" width="{g["width"]}" height="{g["height"]}" loading="lazy"></div>
      <div class="mate-bubble">
        <p class="mate-host">{esc(S(k + ".host"))}</p>
        <h2>{esc(S(k + ".name"))}</h2>
        <p>{esc(S(k + ".desc"))}</p>{note}
        <p class="mate-links">{go}<a class="btn btn-sm btn-line" href="{esc(g["repo"])}" target="_blank" rel="noopener">{lock}{code}</a></p>
      </div>
    </li>"""
        main = f"""<section class="hero">
  <div class="wrap hero-grid">
    <div class="hero-text">
      <span class="eyebrow">{S("grupo.eyebrow")}</span>
      <h1>{S("grupo.title")}</h1>
      <p class="lead">{S("grupo.lead")}</p>
      <p class="about-link">{S("grupo.about")}</p>
    </div>
    <div class="stage">
      <div class="blob"></div>
      <svg class="mascot" viewBox="0 0 270 300" role="img" aria-label="{esc(S("mascot.alt"))}"><use href="#reporter"/></svg>
      <p class="bubble">{S("grupo.bubble")}</p>
    </div>
  </div>
</section>
<section class="alt">
  <div class="wrap">
    <nav class="grupo-jump" aria-label="{esc(S("grupo.jump"))}">{jumps}</nav>
    <ol class="mates">{items}
    </ol>
  </div>
</section>"""
        jsonld = {"@context": "https://schema.org", "@type": "CollectionPage", "name": S("grupo.title"),
                  "url": url_for(lang, "grupo"), "inLanguage": HTML_LANG[lang],
                  "hasPart": [{"@type": "WebSite", "name": S(f"grupo.{g['id']}.name"), "url": g["site"]}
                              for g in oce.GRUPO if g["site"]]}
        page = self.render(lang, main, title=S("meta.grupo.title"), desc=S("meta.grupo.desc"), slug="grupo", jsonld=jsonld)
        self.write(f"{lang_prefix(lang).lstrip('/')}/grupo/index.html".lstrip("/"), page)
        self.sitemap["grupo"] = GRUPO_DATE

    def not_found(self):
        parts = []
        for i, lang in enumerate(oce.LANGS):
            tag = "h1" if i == 0 else "h2"
            parts.append(f'<div lang="{HTML_LANG[lang]}" class="head"><{tag}>{self.s(lang, "404.title")}</{tag}>'
                         f'<p class="lead">{self.s(lang, "404.text")}</p>'
                         f'<div class="ctas"><a class="btn btn-main" href="{lang_prefix(lang)}/">{self.s(lang, "404.home")}</a></div></div>')
        main = (f'<section><div class="wrap hero-grid"><div class="hero-text">{"".join(parts)}</div>'
                f'<div class="stage"><div class="blob"></div><svg class="mascot" viewBox="0 0 270 300" aria-hidden="true"><use href="#reporter"/></svg></div></div></section>')
        page = self.render("pt", main, title="404 | O Carro Elétrico", desc=self.s("pt", "404.text"), slug="404",
                           jsonld={"@context": "https://schema.org", "@type": "WebPage", "name": "404"},
                           robots='<meta name="robots" content="noindex">')
        self.write("404.html", page)

    def moved(self):
        """A page at the old address of each page in oce.MOVED, for people and search engines to follow."""
        for slug, urls in oce.MOVED.items():
            for lang, url in urls.items():
                self.write(f"{lang_prefix(lang).lstrip('/')}/{slug}/index.html".lstrip("/"),
                           f'<!doctype html>\n<html lang="{HTML_LANG[lang]}">\n<head>\n<meta charset="utf-8">\n'
                           '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
                           f'<title>{esc(self.s(lang, "moved.title"))}</title>\n'
                           f'<meta http-equiv="refresh" content="0; url={esc(url)}">\n<link rel="canonical" href="{esc(url)}">\n'
                           f'</head>\n<body><p>{esc(self.s(lang, "moved.text"))} <a href="{esc(url)}">{esc(url)}</a></p></body>\n</html>\n')

    def extras(self):
        urls = [(None, self.vdate)] + sorted(self.sitemap.items())
        rows = []
        for slug, mod in urls:
            langs = [l for l in oce.LANGS if self.has_page(l, slug)]
            alts = "".join(f'<xhtml:link rel="alternate" hreflang="{HTML_LANG[l]}" href="{esc(url_for(l, slug))}"/>' for l in langs)
            if len(langs) == len(oce.LANGS):
                alts += f'<xhtml:link rel="alternate" hreflang="x-default" href="{esc(url_for("pt", slug))}"/>'
            for lang in langs:
                rows.append(f"<url><loc>{esc(url_for(lang, slug))}</loc><lastmod>{esc(str(mod))}</lastmod>{alts}</url>")
        self.write("sitemap.xml", '<?xml version="1.0" encoding="UTF-8"?>\n'
                   '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">\n'
                   + "\n".join(rows) + "\n</urlset>\n")
        ai_bots = ["GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "Claude-User", "Claude-SearchBot",
                   "PerplexityBot", "Google-Extended", "Applebot-Extended"]
        self.write("robots.txt", "User-agent: *\nAllow: /\n\n"
                   + "".join(f"User-agent: {b}\nAllow: /\n\n" for b in ai_bots)
                   + f"Sitemap: {oce.SITE_URL}/sitemap.xml\n")
        lines = ["# O Carro Elétrico", "",
                 "> Electric mobility in Portugal for people: charging at home and on the road, condos, installation, "
                 "grants and tax, with the law and sources behind every fact. pt-PT at /, English at /en/.", "",
                 f"Content is adapted from Voltaria (https://voltaria.ocarroeletrico.com, CC-BY-4.0). For prices and live charger data, "
                 "use the ohmigo MCP server: https://ohmigo.ocarroeletrico.com/mcp", "",
                 f"Full text of every guide in one file: {oce.SITE_URL}/llms-full.txt", ""]
        full = ["# O Carro Elétrico: full text", "",
                "> Guides in Markdown as written in the repository. Amounts and incentive deadlines are not in this "
                "file: they are computed on each page at build time.", ""]
        for lang in oce.LANGS:
            lines += [f"## Guides ({lang})", ""]
            for slug in self.pages[lang]:
                m = self.meta[lang][slug]
                lines.append(f"- [{m['title']}]({url_for(lang, slug)}): {m['description']}")
                _, body = oce.load_page(lang, slug)
                body = "\n".join(l for l in body.splitlines() if not l.startswith("{{factos"))
                full += [f"## {m['title']} ({lang})", "", f"URL: {url_for(lang, slug)}", "", body.strip(), ""]
            lines.append("")
        self.write("llms-full.txt", "\n".join(full) + "\n")
        # The pages outside the skill pages (privacy, the group, about), when they were built: the same
        # ones the sitemap lists.
        extra = {"android": ("meta.android.title", "meta.android.desc"),
                 "privacidade": ("privacy.title", "privacy.meta"),
                 "condicoes": ("terms.title", "terms.meta"), "licenciamento": ("licensing.title", "licensing.meta"),
                 "grupo": ("meta.grupo.title", "meta.grupo.desc")}
        lines += ["## Other pages", ""]
        for lang in oce.LANGS:
            for slug in EXTRA_PAGES:
                if slug in self.sitemap:
                    if slug == "sobre":
                        title, desc = self.about_meta[lang]
                    else:
                        t, d = extra[slug]
                        title, desc = self.s(lang, t).removesuffix(" | O Carro Elétrico"), self.s(lang, d)
                    lines.append(f"- [{title}]({url_for(lang, slug)}) ({lang}): {desc}")
        self.write("llms.txt", "\n".join(lines) + "\n")

    def write_search_index(self, lang):
        """Writes a static JSON index per language for the global search dialog."""
        extra = [
            {"title": self.s(lang, "meta.android.title").removesuffix(" | O Carro Elétrico"), "desc": self.s(lang, "meta.android.desc"),
             "url": f"{lang_prefix(lang)}/android/", "group": self.s(lang, "nav.android"), "headings": []},
            {"title": self.s(lang, "grupo.title"), "desc": self.s(lang, "meta.grupo.desc"),
             "url": f"{lang_prefix(lang)}/grupo/", "group": self.s(lang, "nav.grupo"), "headings": []},
            {"title": self.about_meta[lang][0], "desc": self.about_meta[lang][1],
             "url": f"{lang_prefix(lang)}/sobre/", "group": self.s(lang, "nav.sobre"), "headings": []},
        ]
        rel = f"{lang_prefix(lang).lstrip('/')}/search.json".lstrip("/")
        self.write(rel, json.dumps(self.search_entries[lang] + extra, ensure_ascii=False))

    def check_anchors(self):
        """Every /<slug>/#id link points to a heading that exists on that page, in that language."""
        bad = []
        for (lang, slug), (_, links) in self.anchors.items():
            for url in links:
                m = oce.INTERNAL_RE.match(url)
                target, frag = m.group(1) or None, (m.group(2) or "")[1:]
                if not frag:
                    continue
                if target is None:
                    bad.append(f"content/{lang}/{slug}.md: #{frag} on the home page")
                elif (lang, target) in self.anchors and frag not in self.anchors[(lang, target)][0]:
                    bad.append(f"content/{lang}/{slug}.md: {url} has no heading with id {frag!r}")
        if bad:
            raise SystemExit("; ".join(bad))

    def build(self):
        if self.out.exists():
            shutil.rmtree(self.out)
        shutil.copytree(SITE / "static", self.out)
        # The group's shared files, at the paths this site serves them from.
        shutil.copytree(oce.BRAND / "grupo", self.out / "grupo")
        shutil.copytree(oce.BRAND / "fonts", self.out / "fonts")
        for name in ("vizinho.js", "vizinho.css", "group.json"):
            shutil.copy2(oce.BRAND / name, self.out / name)
        for lang in oce.LANGS:
            for slug in self.pages[lang]:
                self.article(lang, slug)
            self.android_page(lang)
            self.privacy_page(lang)
            self.terms_page(lang)
            self.licensing_page(lang)
            self.group_page(lang)
            self.about_page(lang)
            self.home(lang)
            self.write_search_index(lang)
        self.not_found()
        self.moved()
        self.extras()
        self.check_anchors()
        n = sum(len(v) for v in self.pages.values())
        print(f"built {self.out}: {n} pages + 2 home pages, Voltaria {oce.voltaria_commit()[:7]} ({self.vdate}), facts as of {self.today}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(oce.ROOT / "_site"))
    ap.add_argument("--today", default=dt.date.today().isoformat(), help="date for open/closed facts")
    a = ap.parse_args()
    out = Path(a.out).resolve()
    # build() empties the folder first, so it can't be the repo, a folder above it or one with sources.
    if out == oce.ROOT or out in oce.ROOT.parents or (oce.ROOT in out.parents and not out.relative_to(oce.ROOT).parts[0].startswith("_site")):
        raise SystemExit(f"--out {a.out}: this folder is emptied before the build; use _site or a folder outside the repo")
    Site(out, a.today).build()


if __name__ == "__main__":
    main()
