"""The shareable report: one HTML file, inline CSS and JavaScript, no network requests.

Every string that comes from the checked document, the sources or the web is
escaped; links are only emitted for http and https.
"""

from __future__ import annotations

import re
from datetime import datetime
from html import escape

from .. import __version__
from ..models import Block, ClaimResult, LinkStatus, Report, Sentence, Verdict
from ..textutil import trim_url
from . import VERDICT_ORDER, judge_text, score_text

# css key, icon, name
_LOOK = {
    Verdict.VERIFIED: ("ok", "✓", "Verified"),
    Verdict.BROKEN_LINK: ("link", "!", "Broken link"),
    Verdict.CONTRADICTED: ("bad", "✕", "Contradicted"),
    Verdict.UNSUPPORTED: ("none", "?", "Unsupported / hallucinated"),
    Verdict.UNVERIFIABLE: ("skip", "–", "Unverifiable"),
}
# A sentence with several claims takes the colour of the worst one.
_SEVERITY = (
    Verdict.CONTRADICTED,
    Verdict.UNSUPPORTED,
    Verdict.BROKEN_LINK,
    Verdict.UNVERIFIABLE,
    Verdict.VERIFIED,
)
_METHODS = {
    "exact": "text match",
    "quote": "quote check",
    "llm": "model judge",
    "link": "link check",
    "none": "not checked",
}
_LINK_LOOK = {
    LinkStatus.OK: ("ok", "✓", "Reachable"),
    LinkStatus.BROKEN: ("bad", "✕", "Broken"),
    LinkStatus.BLOCKED: ("link", "!", "Blocked"),
    LinkStatus.ERROR: ("link", "!", "Error"),
    LinkStatus.SKIPPED: ("skip", "–", "Not checked"),
}
_INLINE = re.compile(
    r"(?P<image>!\[[^\]]*\]\([^)]*\))"
    r"|\[(?P<text>(?:[^\[\]]|\[[^\[\]]*\])*)\]\(\s*<?(?P<url>(?:[^()\s<>]|\([^()\s]*\))+)>?"
    r"(?:\s+\"[^\"]*\")?\s*\)"
    r"|`(?P<code>[^`\n]+)`"
    r"|<?(?P<bare>https?://[^\s<>\[\]\"'`]+)>?"
)

_CSS = """
:root{color-scheme:light;--page:#f6f6f7;--surface:#fff;--ink:#191919;--ink2:#5f6066;
--line:rgba(11,11,11,.11);--accent:#1b64be;--ok:#0aac23;--link:#fbb315;--bad:#dc3c3d;
--none:#f18a59;--skip:#8b8f97}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--page:#0b0b0b;--surface:#191919;
--ink:#efefef;--ink2:#a3a3a8;--line:rgba(255,255,255,.12);--accent:#6aabf1;--skip:#767a82}}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);
font:15px/1.65 system-ui,-apple-system,"Segoe UI",sans-serif}
a{color:var(--accent)}
main{max-width:1200px;margin:0 auto;padding:28px 20px 40px}
.v-ok{--c:var(--ok)}.v-link{--c:var(--link);--on:#0b0b0b}.v-bad{--c:var(--bad)}
.v-none{--c:var(--none);--on:#0b0b0b}.v-skip{--c:var(--skip)}
.panel{background:var(--surface);border:1px solid var(--line);border-radius:12px}
.brand{margin:0;font-size:13px;color:var(--ink2);letter-spacing:.02em}
h1{margin:2px 0 6px;font-size:26px;line-height:1.25;overflow-wrap:anywhere}
.facts{display:flex;flex-wrap:wrap;gap:2px 20px;margin:0;padding:0;list-style:none;
font-size:13px;color:var(--ink2)}
.summary{display:grid;grid-template-columns:minmax(170px,auto) 1fr;gap:16px 36px;
align-items:center;padding:20px 24px;margin:20px 0}
.hero{font-size:56px;font-weight:700;line-height:1.05}
.hero-note{font-size:13px;color:var(--ink2);line-height:1.45}
.bar{display:flex;gap:2px;height:8px;margin-bottom:14px}
.bar span{background:var(--c);min-width:6px;border-radius:2px}
.bar span:first-child{border-top-left-radius:4px;border-bottom-left-radius:4px}
.bar span:last-child{border-top-right-radius:4px;border-bottom-right-radius:4px}
.chips{display:flex;flex-wrap:wrap;gap:8px}
.chip{display:inline-flex;align-items:center;gap:7px;padding:4px 12px 4px 7px;cursor:pointer;
font:inherit;font-size:13px;color:var(--ink);background:none;border:1px solid var(--line);
border-radius:999px}
.chip[data-verdict=""]{padding-left:12px}
.chip[aria-pressed=true]{border-color:var(--ink);box-shadow:inset 0 0 0 1px var(--ink)}
.chip:disabled{opacity:.45;cursor:default}
.dot{display:inline-grid;place-items:center;flex:none;width:18px;height:18px;border-radius:50%;
background:var(--c);color:var(--on,#fff);font-size:11px;font-weight:700;line-height:1}
.notice{padding:10px 16px;margin:0 0 16px;border-left:4px solid var(--link);font-size:14px}
.layout{display:grid;grid-template-columns:minmax(0,1fr) 400px;gap:20px;align-items:start}
.doc{padding:18px 28px;overflow-wrap:anywhere}
.doc h2,.doc h3,.doc h4,.doc h5,.doc h6{line-height:1.3;margin:1.1em 0 .4em}
.doc pre{overflow:auto;padding:12px;border:1px solid var(--line);border-radius:8px;font-size:13px}
.doc code{font-size:.92em}
.doc blockquote{margin:1em 0;padding:2px 0 2px 16px;border-left:3px solid var(--line)}
.doc table,.links{width:100%;border-collapse:collapse;font-size:14px}
.doc th,.doc td,.links th,.links td{padding:7px 10px;text-align:left;vertical-align:top;
border-bottom:1px solid var(--line)}
.doc-list{list-style:none;padding:0}
.doc-list li{position:relative;padding-left:1.6em;margin:.25em 0}
.doc-list li::before{content:attr(data-marker);position:absolute;left:.2em;color:var(--ink2)}
.ref{font-size:13px;color:var(--ink2);margin:.2em 0}
a.dead{color:var(--bad);text-decoration:line-through}
.s{background:color-mix(in srgb,var(--c) 15%,transparent);border-bottom:2px solid var(--c);
border-radius:3px 3px 0 0;padding:1px 2px 0;cursor:pointer;
-webkit-box-decoration-break:clone;box-decoration-break:clone}
.s:hover,.s.selected,tr.s.selected td{background:color-mix(in srgb,var(--c) 32%,transparent)}
.s.dim{background:none;border-bottom-color:transparent}
tr.s{border:0}tr.s td:first-child{box-shadow:inset 3px 0 0 var(--c)}
.mark{display:inline-flex;align-items:center;gap:2px;margin-left:3px;padding:0 5px;
border-radius:999px;background:var(--c);color:var(--on,#fff);font-size:10.5px;font-weight:700;
line-height:16px;text-decoration:none;vertical-align:text-top}
aside{position:sticky;top:16px;max-height:calc(100vh - 32px);overflow:auto}
.hint{margin:0 0 8px;font-size:12.5px;color:var(--ink2)}
.claim-card{padding:14px 16px;margin:0 0 12px;border-left:4px solid var(--c);
overflow-wrap:anywhere;scroll-margin-top:16px}
.claim-card:target{box-shadow:0 0 0 2px var(--c)}
.card-head{display:flex;align-items:center;flex-wrap:wrap;gap:8px}
.meta{margin-left:auto;font-size:12px;color:var(--ink2)}
.claim-text{margin:8px 0 4px;font-weight:600}
.reason{margin:0 0 6px}
figure{margin:8px 0 0}
figure blockquote{margin:0;padding:8px 12px;border-radius:8px;font-size:13.5px;
background:color-mix(in srgb,var(--ink) 5%,transparent)}
figcaption{margin-top:3px;font-size:12px;color:var(--ink2)}
.warnings,.cites{margin:8px 0 0;padding-left:18px;font-size:13px}
.cites{list-style:none;padding:0;color:var(--ink2)}
h2.section{margin:32px 0 12px;font-size:18px}
.cards{columns:2;column-gap:14px}
.cards .claim-card{break-inside:avoid}
.links-wrap{overflow:auto;padding:4px 8px}
.links td:nth-child(2){overflow-wrap:anywhere}
.links .dot{margin-right:6px}
footer{margin-top:32px;font-size:12.5px;color:var(--ink2)}
[hidden]{display:none!important}
@media (max-width:920px){.layout{grid-template-columns:1fr}aside{display:none}
.summary{grid-template-columns:1fr}.cards{columns:1}}
@media print{body{background:#fff}.chips,aside,.hint{display:none}.layout{display:block}
.cards{columns:1}.panel{border-color:#ccc}
.s,.dot,.mark,.bar span{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""

_JS = """
(function () {
  var cards = {};
  document.querySelectorAll('.cards .claim-card').forEach(function (card) {
    cards[card.id.slice(1)] = card;
  });
  var panel = document.getElementById('inspector');
  var side = document.querySelector('aside');
  var sentences = document.querySelectorAll('[data-claims]');

  function inspect(sentence, scroll) {
    var ids = sentence.dataset.claims.split(' ');
    sentences.forEach(function (s) { s.classList.toggle('selected', s === sentence); });
    panel.replaceChildren.apply(panel, ids.map(function (id) {
      var copy = cards[id].cloneNode(true);
      copy.removeAttribute('id');
      copy.hidden = false;
      return copy;
    }));
    if (scroll && getComputedStyle(side).display === 'none') {
      cards[ids[0]].scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
    side.scrollTop = 0;
  }

  sentences.forEach(function (sentence) {
    sentence.addEventListener('click', function (event) {
      if (!event.target.closest('a')) inspect(sentence, true);
    });
    sentence.addEventListener('keydown', function (event) {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        inspect(sentence, true);
      }
    });
  });

  var chips = document.querySelectorAll('.chip');
  chips.forEach(function (chip) {
    chip.addEventListener('click', function () {
      var wanted = chip.getAttribute('aria-pressed') === 'true' ? '' : chip.dataset.verdict;
      chips.forEach(function (c) {
        c.setAttribute('aria-pressed', String(c.dataset.verdict === wanted));
      });
      Object.keys(cards).forEach(function (id) {
        cards[id].hidden = wanted !== '' && cards[id].dataset.verdict !== wanted;
      });
      var first = null;
      sentences.forEach(function (s) {
        var match = wanted === '' || s.dataset.verdicts.split(' ').indexOf(wanted) !== -1;
        s.classList.toggle('dim', !match);
        if (match && !first) first = s;
      });
      if (wanted && first) inspect(first, false);
    });
  });

  var order = ['bad', 'none', 'link', 'skip', 'ok'];
  for (var i = 0; i < order.length; i++) {
    var start = document.querySelector('[data-claims].v-' + order[i]);
    if (start) { inspect(start, false); break; }
  }
})();
"""


def _web_url(url: str) -> bool:
    return url.lower().startswith(("http://", "https://"))


def _styled(text: str) -> str:
    """Escape, then apply bold and italics."""
    out = escape(text)
    out = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"<strong>\1</strong>", out)
    return re.sub(r"(?<![\w*])\*(?=\S)([^*]+?)(?<=\S)\*(?![\w*])", r"<em>\1</em>", out)


class _Page:
    def __init__(self, report: Report):
        self.report = report
        self.links = {link.url: link for link in report.links}
        self.by_sentence: dict[int, list[ClaimResult]] = {}
        for result in report.results:
            self.by_sentence.setdefault(result.claim.sentence_id, []).append(result)

    # --- inline text ---------------------------------------------------------

    def anchor(self, url: str, label: str) -> str:
        """``label`` is already HTML."""
        if not _web_url(url):
            return label
        attributes = f'href="{escape(url)}" target="_blank" rel="noopener noreferrer"'
        link = self.links.get(url)
        if link and link.status is LinkStatus.BROKEN:
            attributes += f' class="dead" title="{escape("Broken: " + link.detail)}"'
        return f"<a {attributes}>{label}</a>"

    def inline(self, text: str) -> str:
        out: list[str] = []
        position = 0
        for match in _INLINE.finditer(text):
            out.append(_styled(text[position : match.start()]))
            position = match.end()
            if match["url"] is not None:
                out.append(self.anchor(match["url"], _styled(match["text"])))
            elif match["code"] is not None:
                out.append(f"<code>{escape(match['code'])}</code>")
            elif match["bare"] is not None:
                url = trim_url(match["bare"])
                out.append(self.anchor(url, escape(url)) + escape(match["bare"][len(url) :]))
        out.append(_styled(text[position:]))
        return "".join(out)

    # --- the checked document ------------------------------------------------

    def highlight(self, sentence: Sentence, tag: str, content: str) -> tuple[str, str]:
        """Wrap ``content`` for its verdicts. Returns the element and its markers."""
        results = self.by_sentence.get(sentence.id)
        if not results:
            return f"<{tag}>{content}</{tag}>", ""
        worst = min((r.verdict for r in results), key=_SEVERITY.index)
        ids = " ".join(str(r.claim.id) for r in results)
        keys = " ".join(dict.fromkeys(_LOOK[r.verdict][0] for r in results))
        marks = "".join(
            f'<a class="mark v-{_LOOK[r.verdict][0]}" href="#c{r.claim.id}" '
            f'title="Claim {r.claim.id}: {_LOOK[r.verdict][2]}">'
            f"{_LOOK[r.verdict][1]}<span>{r.claim.id}</span></a>"
            for r in results
        )
        element = (
            f'<{tag} class="s v-{_LOOK[worst][0]}" tabindex="0" role="button" '
            f'data-claims="{ids}" data-verdicts="{keys}">{content}</{tag}>'
        )
        return element, marks

    def prose(self, block: Block) -> str:
        return " ".join(
            "".join(self.highlight(s, "span", self.inline(s.text))) for s in block.sentences
        )

    def table(self, block: Block) -> str:
        head = "".join(f"<th>{self.inline(cell)}</th>" for cell in block.header)
        rows = []
        for (_, cells), sentence in zip(block.rows, block.sentences, strict=True):
            columns = [self.inline(cell) for cell in cells] or [""]
            _, marks = self.highlight(sentence, "tr", "")
            columns[-1] += marks
            content = "".join(f"<td>{column}</td>" for column in columns)
            rows.append(self.highlight(sentence, "tr", content)[0])
        return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table>"

    def document(self) -> str:
        out: list[str] = []
        in_list = False
        for block in self.report.blocks:
            if in_list and block.kind != "item":
                out.append("</ul>")
                in_list = False
            if block.kind == "heading":
                content = self.inline(block.text)
                if block.level <= 6:
                    level = min(block.level + 1, 6)
                    out.append(f"<h{level}>{content}</h{level}>")
                else:
                    out.append(f"<p><strong>{content}</strong></p>")
            elif block.kind == "paragraph":
                out.append(f"<p>{self.prose(block)}</p>")
            elif block.kind == "item":
                if not in_list:
                    out.append('<ul class="doc-list">')
                    in_list = True
                marker = block.marker if block.marker[:1].isdigit() else "•"
                out.append(
                    f'<li style="margin-left:{block.level * 1.25}em" '
                    f'data-marker="{escape(marker)}">{self.prose(block)}</li>'
                )
            elif block.kind == "quote":
                out.append(f"<blockquote>{self.prose(block)}</blockquote>")
            elif block.kind == "code":
                out.append(f"<pre><code>{escape(block.text)}</code></pre>")
            elif block.kind == "table":
                out.append(self.table(block))
            elif block.kind == "reference":
                out += [f'<p class="ref">{self.inline(line)}</p>' for _, line in block.lines]
            elif block.kind == "rule":
                out.append("<hr>")
        if in_list:
            out.append("</ul>")
        return "\n".join(out)

    # --- panels ---------------------------------------------------------------

    def card(self, result: ClaimResult) -> str:
        key, icon, name = _LOOK[result.verdict]
        claim = result.claim
        method = _METHODS.get(result.method, result.method)
        parts = [
            f'<article class="panel claim-card v-{key}" id="c{claim.id}" data-verdict="{key}">',
            f'<div class="card-head"><span class="dot">{icon}</span><strong>{name}</strong>'
            f'<span class="meta">Claim {claim.id} · line {claim.line} · {method}</span></div>',
            f'<p class="claim-text">{escape(claim.text)}</p>',
            f'<p class="reason">{escape(result.reason)}</p>',
        ]
        for evidence in result.evidence:
            source = escape(evidence.source)
            if evidence.url and _web_url(evidence.url):
                source = self.anchor(evidence.url, source)
            page = f" · page {evidence.page}" if evidence.page else ""
            parts.append(
                f"<figure><blockquote>{escape(evidence.snippet)}</blockquote>"
                f"<figcaption>{source}{page}</figcaption></figure>"
            )
        if result.warnings:
            items = "".join(f"<li>{escape(w)}</li>" for w in result.warnings)
            parts.append(f'<ul class="warnings">{items}</ul>')
        if claim.urls:
            cites = []
            for url in claim.urls:
                link = self.links.get(url)
                status = f" — {_LINK_LOOK[link.status][2].lower()}" if link else ""
                cites.append(f"<li>Cites {self.anchor(url, escape(url))}{status}</li>")
            parts.append(f'<ul class="cites">{"".join(cites)}</ul>')
        parts.append("</article>")
        return "".join(parts)

    def summary(self) -> str:
        report = self.report
        counts = report.counts()
        segments = "".join(
            f'<span class="v-{_LOOK[v][0]}" style="flex:{counts[v]} 0 0" '
            f'title="{counts[v]} {_LOOK[v][2].lower()}"></span>'
            for v in VERDICT_ORDER
            if counts[v]
        )
        chips = [
            '<button type="button" class="chip" data-verdict="" aria-pressed="true">'
            f"All claims <b>{len(report.results)}</b></button>"
        ]
        for verdict in VERDICT_ORDER:
            key, icon, name = _LOOK[verdict]
            disabled = "" if counts[verdict] else " disabled"
            chips.append(
                f'<button type="button" class="chip" data-verdict="{key}" aria-pressed="false"'
                f'{disabled}><span class="dot v-{key}">{icon}</span>{name} '
                f"<b>{counts[verdict]}</b></button>"
            )
        if report.score is None:
            note = "No claim could be checked"
        else:
            note = f"verified: {counts[Verdict.VERIFIED]} of {report.checked} checked claims"
        if broken := len(report.broken_links):
            note += f"<br>{broken} broken link{'s' if broken > 1 else ''}"
        return (
            f'<section class="panel summary"><div><div class="hero">{score_text(report)}</div>'
            f'<div class="hero-note">{note}</div></div>'
            f'<div><div class="bar" role="img" aria-label="Share of claims by verdict">{segments}'
            f'</div><div class="chips">{"".join(chips)}</div></div></section>'
        )

    def link_table(self) -> str:
        if not self.report.links:
            return ""
        rows = []
        for link in self.report.links:
            key, icon, name = _LINK_LOOK[link.status]
            detail = link.detail or (f"HTTP {link.http_status}" if link.http_status else "")
            lines = ", ".join(map(str, self.report.link_lines.get(link.url, [])))
            rows.append(
                f'<tr><td><span class="dot v-{key}">{icon}</span>{name}</td>'
                f"<td>{self.anchor(link.url, escape(link.url))}</td>"
                f"<td>{escape(detail)}</td><td>{lines}</td></tr>"
            )
        return (
            '<h2 class="section">Links</h2><div class="panel links-wrap"><table class="links">'
            "<thead><tr><th>Status</th><th>URL</th><th>Detail</th><th>Line</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div>"
        )

    def facts(self) -> str:
        report = self.report
        try:
            when = datetime.fromisoformat(report.generated_at).strftime("%d %b %Y, %H:%M")
        except ValueError:
            when = report.generated_at
        facts = [f"Checked {when}", f"Judge: {judge_text(report)}"]
        for source in report.sources:
            if source.error:
                facts.append(f"Source not read: {source.name} ({source.error})")
            else:
                pages = f" ({source.pages} pages)" if source.pages > 1 else ""
                facts.append(f"Source: {source.name}{pages}")
        return "".join(f"<li>{escape(fact)}</li>" for fact in facts)

    def render(self) -> str:
        report = self.report
        notices = "".join(
            f'<div class="panel notice">{escape(warning)}</div>' for warning in report.warnings
        )
        cards = "".join(map(self.card, report.results))
        inspector = (
            '<aside><p class="hint">Select a highlighted sentence to see its evidence.</p>'
            '<div id="inspector"></div></aside>'
        )
        claims = f'<h2 class="section">All claims</h2><div class="cards">{cards}</div>'
        policy = (
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
            "base-uri 'none'; form-action 'none'"
        )
        return "\n".join(
            [
                "<!DOCTYPE html>",
                '<html lang="en"><head><meta charset="utf-8">',
                f'<meta http-equiv="Content-Security-Policy" content="{policy}">',
                '<meta name="viewport" content="width=device-width, initial-scale=1">',
                f"<title>groundlint report: {escape(report.input_name)}</title>",
                f"<style>{_CSS}</style></head><body><main>",
                f'<header><p class="brand">groundlint {__version__} · verification report</p>'
                f"<h1>{escape(report.input_name)}</h1>"
                f'<ul class="facts">{self.facts()}</ul></header>',
                self.summary(),
                notices,
                f'<div class="layout"><section class="panel doc">{self.document()}</section>'
                f"{inspector}</div>",
                claims if report.results else "",
                self.link_table(),
                "<footer>Automated check against the sources listed above. It can be wrong: "
                "read the evidence before relying on a verdict.</footer>",
                f"</main><script>{_JS}</script></body></html>",
                "",
            ]
        )


def render(report: Report) -> str:
    return _Page(report).render()
