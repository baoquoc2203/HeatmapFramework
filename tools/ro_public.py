#!/usr/bin/env python3
"""Make ro-signals.html safe to publish — text only.

The upstream page (from Claude Chat) is written for the owner and mentions their own book: real-order
labels, dollar order sizes, capital in a position, the portfolio's daily move and cash share. The full
page is kept in the private desk repository; this public copy gets those phrases reworded.

    python3 tools/ro_signals_skin.py && python3 tools/ro_public.py

  * rewrites only the phrases matched by RULES below; prices, levels, triggers and every signal field
    stay exactly as published,
  * then scans the page with LEAKS and exits non-zero (writing nothing) if any remain, printing each
    hit so a new phrasing can be handled by hand or added to RULES.

Idempotent: running it on an already-public page changes nothing.
"""
import pathlib, re, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
P = ROOT / 'ro-signals.html'

AMT = r'\$\d+(?:\.\d+)?(?![\d.,]*[kKM]\b)'          # a dollar order size, not a $50k-style threshold

RULES = [
    # "Lệnh thật: …" / "LỆNH THẬT 04/12: …" — the label goes, the date stays
    (r'(?i)lệnh thật (\d\d/\d\d): ', r'\1: '),
    (r'(?i)lệnh thật: ', ''),
    (r'Không có lệnh thật\b', 'Không có lệnh mới'),   # 'no real order today' -> neutral
    # order sizes: "T3 $25", "mua T2 $25", "Mua 1 lần $10", "Đã mua $100"
    (r'(?i)\b((?:mua )?T[1-4]|mua(?: \d+ lần)?|đã mua) ' + AMT, r'\1'),
    # capital put into a position: "Giá vốn 0.0037705 (vốn $75)"
    (r' \(vốn ' + AMT + r'\)', ''),
    # the portfolio's own daily move, in the lead
    (r'; danh mục [−+-][\d.]+%', ''),
    # … and as the first sentence of a note ("Danh mục −3.83% ngày 08/12 khi BTC …: …. Hệ số …")
    (r'Danh mục [−+-][\d.]+% ngày [^"]*?\.\s(?=[A-ZĐ])', ''),
    # cash share
    (r'\s*(?:vì|,)\s*\d+% là tiền mặt', ''),
    # the portfolio's beta to BTC (measured on the owner's own NAV history): the BTC panel's tile,
    # the value itself (so data.json carries null) and its notes in the BTC reasons
    (r'\s*<div><span class="bz-beta">×\$\{B\.beta\}</span><b>Danh mục giảm so với BTC</b><small>[^<]*</small></div>', ''),
    (r'\.bz-k\{display:grid;grid-template-columns:repeat\(3,', '.bz-k{display:grid;grid-template-columns:repeat(2,'),   # two tiles left
    (r'"beta": "[^"]*"', '"beta": null'),
    (r'"Hệ số [^"]*", ', ''),
    (r', "Hệ số [^"]*"', ''),
]

LEAKS = [
    (r'(?i)lệnh thật', 'real-order label'),
    (r'(?i)\b(?:mua(?: T\d)?(?: \d+ lần)?|đã mua|T[1-4]) ' + AMT, 'real order size'),
    (r'\(vốn \$\d', 'capital put into a position'),
    (r'(?i)danh mục [−+-]\d', 'portfolio move'),
    (r'\d+% là tiền mặt', 'cash share'),
    (r'"beta": "\d|bz-beta">×\$|Danh mục giảm so với BTC</b>|"Hệ số (?:danh mục|chỉ tính)', 'portfolio beta to BTC'),
    (r'(?:Portfolio value|Giá trị danh mục)[^"]{0,120}?\$\d', 'portfolio value'),
    (r'href="[^"]*(?:robinhood|ro-desk)[^"]*\.html', 'link to the private desk'),
]


def leaks(s):
    out = []
    for pat, what in LEAKS:
        for m in re.finditer(pat, s):
            out.append((what, s[max(0, m.start() - 60):m.end() + 60].replace('\n', ' ')))
    return out


def main():
    s = P.read_text(encoding='utf-8')
    n = 0
    for pat, rep in RULES:
        s, k = re.subn(pat, rep, s)
        n += k
    left = leaks(s)
    if left:
        for what, ctx in left:
            print('LEAK  %-28s …%s…' % (what, ctx))
        sys.exit('ro_public: %d phrase(s) left that look personal — nothing written; reword them or extend RULES' % len(left))
    P.write_text(s, encoding='utf-8')
    print('ro-signals.html public copy · %d phrase(s) reworded' % n)


if __name__ == '__main__':
    main()
