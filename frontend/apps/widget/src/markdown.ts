// Model output is untrusted: render Markdown, then keep only an allowlist of tags and safe
// links. Links open in a new tab without access to this window.
import DOMPurify from "dompurify";
import { Marked } from "marked";

const marked = new Marked({ gfm: true, breaks: true, async: false });

const ALLOWED_TAGS = [
  "p", "br", "strong", "em", "ul", "ol", "li", "a", "code", "pre", "blockquote",
  "h3", "h4", "table", "thead", "tbody", "tr", "th", "td", "hr", "span",
];
const CARET = ""; // private-use marker for the streaming caret, swapped after sanitising

const purifier = DOMPurify();
purifier.addHook("afterSanitizeAttributes", (node) => {
  if (node.tagName === "A") {
    const href = node.getAttribute("href") ?? "";
    if (!/^https:\/\//i.test(href)) {
      node.removeAttribute("href");
      return;
    }
    node.setAttribute("target", "_blank");
    node.setAttribute("rel", "noopener noreferrer nofollow");
  }
});
// Headings from the model step down to the widget's scale: h1/h2 would outrank the panel title.
marked.use({
  renderer: {
    heading({ tokens, depth }) {
      const level = depth <= 2 ? 3 : 4;
      return `<h${level}>${this.parser.parseInline(tokens)}</h${level}>`;
    },
    image({ text }) {
      return text; // no remote images in replies
    },
  },
});

export function renderMarkdown(markdown: string, withCaret = false): string {
  const source = withCaret ? markdown.replaceAll(CARET, "") + CARET : markdown.replaceAll(CARET, "");
  const html = marked.parse(source) as string;
  const clean = purifier.sanitize(html, {
    ALLOWED_TAGS,
    ALLOWED_ATTR: ["href", "target", "rel"],
    ALLOW_DATA_ATTR: false,
  });
  return withCaret ? clean.replace(CARET, '<span class="caret" aria-hidden="true"></span>') : clean;
}
