#!/usr/bin/env python3
"""
Baut die Website in den Ordner dist/.

Was passiert:
1. Alle Dateien der Website werden nach dist/ kopiert
   (ohne Werkzeuge wie tools/, partials/ und dieses Skript).
2. In jeder HTML-Datei wird jeder Platzhalter  <!-- @include name -->
   durch den Inhalt von partials/name.html ersetzt.
3. Spam-Schutz (automatisch, für alle jetzigen und künftigen Seiten):
   - Eigene E-Mail-Adressen (siehe OWN_DOMAINS) werden für Bots unlesbar
     gemacht. Besucher sehen sie normal und können sie anklicken.
   - Jedes <form> bekommt ein unsichtbares Fangfeld (_gotcha), das
     Formspree nutzt, um Bot-Einsendungen zu verwerfen.
   Adressen einfach normal in HTML/JS schreiben – der Build erledigt den Rest.

Cloudflare Pages führt dieses Skript bei jedem Push automatisch aus
(Build command: python3 build.py, Build output directory: dist).
Schlägt es fehl, bleibt die bisherige Version live.

Lokal testen:
    python3 build.py
    python3 -m http.server 8000 --directory dist
    -> http://localhost:8000
"""
import base64
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "dist"
PARTIALS = ROOT / "partials"

# Wird nicht veröffentlicht (nur oberste Ebene des Repos)
EXCLUDE_TOP = {".git", ".github", "dist", "docs", "partials", "tools", "build.py",
               ".gitignore", "README.md"}
# Wird nirgends veröffentlicht
EXCLUDE_ANY = {".DS_Store"}

INCLUDE = re.compile(r"<!--\s*@include\s+([\w-]+)\s*-->")

# ---------- Spam-Schutz ----------
# Adressen dieser Domains werden auf der veröffentlichten Seite versteckt.
OWN_DOMAINS = ["permakultur-konzepte.de"]
EMAIL = re.compile(
    r"[A-Za-z0-9._%+-]+@(?:" + "|".join(re.escape(d) for d in OWN_DOMAINS) + r")\b",
    re.IGNORECASE)
MAILTO_HREF = re.compile(r'href=(["\'])mailto:(' + EMAIL.pattern + r')\1', re.IGNORECASE)
SCRIPT = re.compile(r"(<script\b[^>]*>)(.*?)(</script>)", re.IGNORECASE | re.DOTALL)
TAG = re.compile(r"<[^>]+>")
FORM_OPEN = re.compile(r"<form\b[^>]*>", re.IGNORECASE)
HONEYPOT = ('<input type="text" name="_gotcha" tabindex="-1" autocomplete="off" '
            'aria-hidden="true" style="display:none">')
DECODER = """<script>/* Spam-Schutz: E-Mail-Adressen anzeigen (vom Build eingefügt) */
(function(){function run(){document.querySelectorAll('[data-eml]').forEach(function(el){
var a=atob(el.getAttribute('data-eml'));if(el.tagName==='A'){el.href='mailto:'+a;return;}
var l=document.createElement('a');l.href='mailto:'+a;l.textContent=a;
l.style.color='inherit';l.style.textDecoration='none';el.replaceWith(l);});}
if(document.readyState==='loading'){document.addEventListener('DOMContentLoaded',run);}else{run();}})();
</script>"""


def b64(s):
    return base64.b64encode(s.encode()).decode()


def protect_js(text):
    """In JavaScript/JSON: @ als \\u0040 schreiben (zur Laufzeit wieder @)."""
    return EMAIL.sub(lambda m: m.group(0).replace("@", "\\u0040"), text)


def protect_html(text):
    """Eigene Adressen in einer HTML-Seite verstecken, Fangfeld in Formulare."""
    # 1. Skripte (inkl. JSON-LD) separat behandeln
    scripts = []

    def stash(m):
        scripts.append(m.group(1) + protect_js(m.group(2)) + m.group(3))
        return f"\x00SCRIPT{len(scripts) - 1}\x00"

    text = SCRIPT.sub(stash, text)
    # 2. mailto-Links -> Adresse kommt per JavaScript
    text = MAILTO_HREF.sub(lambda m: f'href="#" data-eml="{b64(m.group(2))}"', text)

    # 3. Adressen in anderen Attributen -> als HTML-Zeichen kodiert
    def in_tag(m):
        return EMAIL.sub(lambda e: e.group(0).replace("@", "&#64;").replace(".", "&#46;"),
                         m.group(0))

    parts = []
    last = 0
    for m in TAG.finditer(text):
        # 4. Adressen im sichtbaren Text -> Platzhalter, JavaScript setzt Link ein
        parts.append(EMAIL.sub(
            lambda e: (f'<span data-eml="{b64(e.group(0))}">'
                       f'{e.group(0).replace("@", " [at] ")}</span>'),
            text[last:m.start()]))
        parts.append(in_tag(m))
        last = m.end()
    parts.append(EMAIL.sub(
        lambda e: f'<span data-eml="{b64(e.group(0))}">{e.group(0).replace("@", " [at] ")}</span>',
        text[last:]))
    text = "".join(parts)

    # 5. Fangfeld in jedes Formular
    text = FORM_OPEN.sub(
        lambda m: m.group(0) if "_gotcha" in text else m.group(0) + "\n" + HONEYPOT, text)

    text = re.sub(r"\x00SCRIPT(\d+)\x00", lambda m: scripts[int(m.group(1))], text)

    # 6. Decoder einfügen, wenn nötig
    if "data-eml=" in text and DECODER not in text:
        text = re.sub(r"</body>", DECODER + "\n</body>", text, count=1, flags=re.IGNORECASE) \
            if re.search(r"</body>", text, re.IGNORECASE) else text + DECODER
    return text


def ignore(directory, names):
    skip = {n for n in names if n in EXCLUDE_ANY}
    if Path(directory).resolve() == ROOT:
        skip |= {n for n in names if n in EXCLUDE_TOP}
    return skip


def main():
    partials = {p.stem: p.read_text(encoding="utf-8")
                for p in sorted(PARTIALS.glob("*.html"))}

    if OUT.exists():
        shutil.rmtree(OUT)
    shutil.copytree(ROOT, OUT, ignore=ignore)

    errors = []
    pages = 0
    for page in sorted(OUT.rglob("*.html")):
        text = page.read_text(encoding="utf-8")

        def insert(match):
            name = match.group(1)
            if name not in partials:
                errors.append(f"{page.relative_to(OUT)}: Partial '{name}' fehlt")
                return match.group(0)
            return partials[name]

        new = protect_html(INCLUDE.sub(insert, text))
        if new != text:
            page.write_text(new, encoding="utf-8")
        pages += 1

    for js in sorted(OUT.rglob("*.js")):
        text = js.read_text(encoding="utf-8")
        new = protect_js(text)
        if new != text:
            js.write_text(new, encoding="utf-8")

    # Kontrolle: keine eigene Adresse darf mehr lesbar im Ergebnis stehen
    for f in sorted(OUT.rglob("*")):
        if f.is_file() and f.suffix.lower() in {".html", ".js", ".json", ".xml", ".txt", ".css"}:
            found = EMAIL.findall(f.read_text(encoding="utf-8", errors="ignore"))
            if found:
                if f.suffix.lower() in {".html", ".js"}:
                    errors.append(f"{f.relative_to(OUT)}: E-Mail-Adresse noch lesbar: {found[0]}")
                else:
                    print(f"HINWEIS: {f.relative_to(OUT)} enthält lesbare E-Mail-Adresse {found[0]}")

    if errors:
        print("BUILD FEHLGESCHLAGEN:")
        for e in errors:
            print("  -", e)
        sys.exit(1)

    print(f"OK: {pages} HTML-Seiten gebaut, {len(partials)} Partials -> dist/")


if __name__ == "__main__":
    main()
