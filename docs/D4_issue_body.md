### Describe the bug

On one page I draw the same string four times: 0°, +90° (counter-clockwise), 180°, and −90° (clockwise).
`page.extract_text()` returns:

- the 0° line correctly,
- the **+90° line reversed** (`09WCC` instead of `CCW90`),
- the −90° line correctly (`CW90`).

`page.chars` is in content-stream order (`ZeroCCW90Flip180CW90`), so parsing is fine — the reversal
happens during line/word assembly. `extract_words()` and `layout=True` show the same reversal.

Setting `char_dir_rotated="btt"` fixes the +90° line but reverses the −90° one. So on a page that
mixes both directions, no single value works: the default (`line_dir_rotated = char_dir`,
`char_dir_rotated = line_dir`, i.e. "rotated text advances top→bottom") is only correct for
clockwise-rotated text.

Why it matters to me: I extract parameters from device manuals and match the answer against the
page text verbatim, so a reversed string never matches anything.

### Have you tried repairing the PDF?

Not a damaged file — the script below writes it from scratch, and `page.chars` already comes out in
content-stream order, so parsing is working; only line assembly goes wrong. I did try `repair=True`
and it needs Ghostscript, which this machine doesn't have:

```text
Exception: Cannot find Ghostscript, which is required for repairs.
```

Happy to run that path if you want it checked.

### Environment

- pdfplumber version: 0.11.11
- Python version: 3.11.4
- OS: Windows 11 (10.0.26200)

### Code to reproduce the problem

Self-contained: the script writes its own PDF, nothing to download.

```python
import io, pdfplumber

def make_pdf(path="repro.pdf"):
    lines = [b"1 0 0 1 60 700", b"0 1 -1 0 200 500", b"-1 0 0 -1 400 500", b"0 -1 1 0 500 200"]
    texts = [b"Zero", b"CCW90", b"Flip180", b"CW90"]
    content = b"".join(b"BT /F1 20 Tf " + m + b" Tm (" + t + b") Tj ET\n"
                       for m, t in zip(lines, texts))
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] "
           b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        4: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        5: b"<< /Length %d >>\nstream\n" % len(content) + content + b"endstream",
    }
    out, off = io.BytesIO(), {}
    out.write(b"%PDF-1.4\n")
    for n in sorted(objs):
        off[n] = out.tell()
        out.write(b"%d 0 obj\n" % n + objs[n] + b"\nendobj\n")
    x = out.tell()
    out.write(b"xref\n0 6\n0000000000 65535 f \n")
    out.write(b"".join(b"%010d 00000 n \n" % off[n] for n in sorted(objs)))
    out.write(b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % x)
    open(path, "wb").write(out.getvalue())

make_pdf("repro.pdf")
with pdfplumber.open("repro.pdf") as pdf:
    page = pdf.pages[0]
    print("default :", repr(page.extract_text()))
    print("btt     :", repr(page.extract_text(char_dir_rotated="btt")))
```

Output on my machine:

```text
default : 'Zero\n09WCC\n081pilF\nCW90'
btt     : 'Zero\nCCW90\n081pilF\n09WC'
```

(180° has no single "correct" order, so I don't count it either way.)

### PDF file

There isn't one to attach: the script above writes `repro.pdf` itself (one page, four Helvetica
lines, no external assets). Say the word if you'd rather have the file uploaded.

### Expected behavior

`CCW90` — the characters **inside** the +90° line in writing order (bottom→top along that line).
I'm not arguing about which of the four lines should come first on the page; the defect is that the
characters within one line come out backwards. Fixing it means deciding the direction per line,
since one page can legitimately contain both +90° and −90° text.

### Actual behavior

`CCW90` comes out as `09WCC` — reversed. Passing `char_dir_rotated="btt"` gives `CCW90` but turns
`CW90` into `09WC`. No single value is right for both lines.

### Related issues

I searched before filing; the closest ones are:

- #848 — same symptom (reversed 90° text) but no code and no PDF, labeled `awaiting-code-or-pdf`.
- #1102 — reversed bottom-to-top text; the maintainer pointed to `vertical_ttb=False`, which is the
  deprecated predecessor of `char_dir_rotated`. That hint fixes one direction; this report is about
  why one global flag cannot fix both.
- #1109 — `autodetect_direction`; if that lands, this case is covered.

If you consider this a duplicate of #848, I'm happy to move the repro there instead.
