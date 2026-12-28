import { describe, it, expect } from "vitest";
import { escapeTypedLt, hasMarkup, htmlToPlainText, sanitizeHtml, stripHtmlToText } from "./sanitize";

describe("htmlToPlainText", () => {
  it("passes plain text through unchanged (trimmed)", () => {
    expect(htmlToPlainText("  Just some prose.  ")).toBe("Just some prose.");
  });

  it("returns empty string for null/undefined/empty input", () => {
    expect(htmlToPlainText(null)).toBe("");
    expect(htmlToPlainText(undefined)).toBe("");
    expect(htmlToPlainText("")).toBe("");
  });

  it("converts multiple legacy paragraphs into separate lines", () => {
    expect(htmlToPlainText("<p>Line one</p><p>Line two</p>")).toBe("Line one\nLine two");
  });

  it("decodes HTML entities instead of leaving them markup-encoded", () => {
    expect(htmlToPlainText("<p>A &amp; B</p>")).toBe("A & B");
  });

  it("degrades a legacy list to one item per line", () => {
    expect(htmlToPlainText("<ul><li>First</li><li>Second</li></ul>")).toBe("First\nSecond");
  });

  it("converts <br> to a line break", () => {
    expect(htmlToPlainText("<p>Line one<br>Line two</p>")).toBe("Line one\nLine two");
  });

  it("drops leading/trailing/duplicate blank lines from legacy artifacts", () => {
    expect(htmlToPlainText("<p></p><p>Content</p><p></p>")).toBe("Content");
  });
});

// The same examples as backend/tests/test_html_text.py: the screens and the
// PDF have to agree on what is a tag.
const TYPED = [
  "CEA<normal, CA19-9 >1000 U/mL",
  "Mass <Rt breast> 3 cm, r/o CA",
  "AST<ALT, firm nodule",
  "tumor <5 mm and margin >2 mm",
  "Hx <s/p TAH> 2024",
  "<b 3 cm and >5 cm",
];

const shown = (html: string) => {
  const el = document.createElement("div");
  el.innerHTML = html;
  return el.textContent;
};

describe("a typed <", () => {
  it.each(TYPED)("is text, not a tag: %s", (typed) => {
    expect(hasMarkup(typed)).toBe(false);
    expect(htmlToPlainText(typed)).toBe(typed);
    expect(shown(sanitizeHtml(typed))).toBe(typed);
    expect(shown(stripHtmlToText(typed))).toBe(typed);
    expect(shown(escapeTypedLt(typed))).toBe(typed);
  });

  it.each(TYPED)("is text inside the editors' HTML too: %s", (typed) => {
    const html = `<p><strong>Dx</strong></p><p>${typed}</p>`;
    expect(hasMarkup(html)).toBe(true);
    expect(htmlToPlainText(html)).toBe(`Dx\n${typed}`);
    expect(sanitizeHtml(html)).toContain("<strong>Dx</strong>");
    expect(shown(sanitizeHtml(html))).toBe(`Dx${typed}`);
  });

  it("leaves the editors' HTML as it is", () => {
    const html =
      '<p style="text-align: center">a <em>b</em> &lt;5</p><ul><li><p>c</p></li></ul><p>x<br>y</p>';
    expect(escapeTypedLt(html)).toBe(html);
    expect(sanitizeHtml(html)).toBe(html);
  });

  it("drops what a browser never shows", () => {
    expect(shown(sanitizeHtml("Mass<style>.a>b{}</style><!-- c --><script>x()</script>, left"))).toBe("Mass, left");
    expect(shown(sanitizeHtml("Mass<!-- a --!> 3 cm<!-- b -->, left"))).toBe("Mass 3 cm, left");
    // Never closed: a browser would hide everything after it.
    expect(shown(sanitizeHtml("Mass <style>.a{} left"))).toBe("Mass <style>.a{} left");
  });
});

describe("sanitizeHtml", () => {
  it("keeps how the text looks and not where it sits", () => {
    const styled = (style: string) => {
      const el = document.createElement("div");
      el.innerHTML = sanitizeHtml(`<span class="ant-modal" style="${style}">x</span>`);
      return el.firstElementChild as HTMLElement;
    };

    expect(styled("color: red; font-weight: bold; margin-top: 4px").getAttribute("style")).toBe(
      "color: red; font-weight: bold; margin-top: 4px",
    );
    for (const style of [
      "position: fixed; inset: 0; z-index: 9999",
      "margin-top: -400px",
      "transform: scale(50)",
      "background: url(http://example.test/x)",
      "opacity: 0",
    ]) {
      expect(styled(style).getAttribute("style") || "", style).toBe("");
    }
    expect(styled("color: red").getAttribute("class")).toBeNull();
  });
});
