import DOMPurify from "dompurify";

// Report text is HTML from the editors or plain text from a form, with nothing
// on record to say which. A browser reads the "<normal, CA19-9 >" in
// "CEA<normal, CA19-9 >1000 U/mL" as a tag and drops the words in it, so a "<"
// counts as a tag only when it starts one the editors write (or an imported
// report may hold). Any other is a character someone typed.
// backend/app/utils/html_text.py draws the same line for the PDF.
const TAG_NAMES =
  "blockquote|colgroup|caption|center|strike|strong|table|tbody|tfoot|thead|small|" +
  "code|font|span|big|col|del|div|img|pre|sub|sup|br|em|h[1-6]|hr|li|ol|td|th|tr|tt|ul|o:p|a|b|i|p|s|u";
const ATTRIBUTE =
  `\\s+(?:[a-z_:][-\\w:.]*\\s*=\\s*(?:"[^"]*"|'[^']*'|[^\\s"'=<>\`]+)` +
  `|(?:nowrap|noshade|compact|reversed)(?=[\\s/>]))`;
const TAG = `<\\/?(?:${TAG_NAMES})(?:${ATTRIBUTE})*\\s*\\/?>`;
const HAS_TAG = new RegExp(TAG, "i");
const TYPED_LT = new RegExp(`(?!${TAG})<`, "gi");
// Never shown by a browser, so not text either.
const HIDDEN = new RegExp(
  `<!--[\\s\\S]*?--!?>|<(style|script)(?:${ATTRIBUTE})*\\s*>[\\s\\S]*?<\\/\\1\\s*>`,
  "gi",
);

/** Whether the text holds a tag, rather than a "<" someone typed. */
export function hasMarkup(text: string | null | undefined): boolean {
  return !!text && text.includes("<") && (HAS_TAG.test(text) || text.search(HIDDEN) >= 0);
}

/** The text as HTML a browser reads the way it was typed. */
export function escapeTypedLt(text: string): string {
  return text.includes("<") ? text.replace(HIDDEN, "").replace(TYPED_LT, "&lt;") : text;
}

// Parser-based tag stripping for plain-text contexts (CSV export cells,
// etc.) — unlike a `.replace(/<[^>]+>/g, "")` regex, DOMPurify parses the
// markup properly so malformed/nested tags can't leave residual `<script`
// fragments behind (CodeQL: incomplete multi-character sanitization).
export function stripHtmlToText(html: string | null | undefined): string {
  return DOMPurify.sanitize(escapeTypedLt(html || ""), { ALLOWED_TAGS: [], ALLOWED_ATTR: [] });
}

// How text looks, never where it sits: with "position: fixed" a value typed at
// the front desk could draw over the page of whoever opens the case.
const TEXT_STYLE =
  /^(?:(?:background-)?color|font-(?:size|style|weight)|line-height|text-(?:align|decoration)|vertical-align|white-space|border-collapse|display|(?:margin|padding|border)(?:-(?:top|right|bottom|left))?)$/;

DOMPurify.addHook("uponSanitizeAttribute", (_node, attribute) => {
  if (attribute.attrName !== "style") return;
  attribute.attrValue = attribute.attrValue
    .split(";")
    .filter((declaration) => {
      const [property, value = ""] = declaration.split(":");
      return TEXT_STYLE.test(property.trim().toLowerCase()) && !/(?:^|\s)-/.test(value.trim());
    })
    .join(";");
});

export function sanitizeHtml(html: string | null | undefined): string {
  return DOMPurify.sanitize(escapeTypedLt(html || ""), {
    ALLOWED_TAGS: [
      "p", "br", "b", "strong", "i", "em", "u", "s", "del",
      "ul", "ol", "li", "span", "div", "h1", "h2", "h3", "h4", "h5", "h6",
      "table", "thead", "tbody", "tr", "th", "td", "blockquote", "pre", "code",
    ],
    ALLOWED_ATTR: ["style"],
    FORBID_TAGS: ["script", "iframe", "object", "embed", "form", "input"],
    FORBID_ATTR: ["onerror", "onload", "onclick", "onmouseover", "href", "src"],
  });
}

// Converts either legacy Tiptap/ProseMirror HTML or already-plain text (the
// current save format for SurgicalSpecimen.gross_description — no DB
// migration means both shapes exist forever) into readable, decoded plain
// text with paragraph/line breaks preserved as real '\n' characters, for
// display via `white-space: pre-wrap` instead of dangerouslySetInnerHTML.
// stripHtmlToText() alone isn't enough here for two reasons:
//  1. DOMPurify unwraps disallowed tags without inserting anything in their
//     place, so "<p>A</p><p>B</p>" collapses to "AB", not "A\nB" — multi-
//     paragraph/list legacy content runs onto one line with no separator.
//  2. stripHtmlToText()'s return value is still markup-serialized (entities
//     like "&amp;" are NOT decoded back to "&"), because DOMPurify.sanitize()
//     always returns a string safe for innerHTML re-injection — correct for
//     its existing callers, but wrong here since this value is rendered as
//     literal JSX text, not via dangerouslySetInnerHTML.
export function htmlToPlainText(html: string | null | undefined): string {
  if (!html) return "";
  if (!hasMarkup(html)) return html.trim(); // already-plain text: nothing to do

  const withBreaks = html
    .replace(/<\/(p|div|li|h[1-6])>/gi, "\n")
    .replace(/<br\s*\/?>/gi, "\n");
  const stripped = stripHtmlToText(withBreaks);
  const decoded = decodeHtmlEntities(stripped);

  return decoded
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .join("\n");
}

// Safely decodes HTML entities (e.g. "&amp;" -> "&") without any script/
// handler execution risk. <textarea>'s content model is RCDATA per the HTML
// spec: setting .innerHTML on it decodes character references but never
// parses embedded markup into real elements (unlike a <div>), so this can't
// be used to smuggle in an XSS payload even for untrusted input.
function decodeHtmlEntities(text: string): string {
  const el = document.createElement("textarea");
  el.innerHTML = text;
  return el.value;
}
