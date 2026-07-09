import { describe, it, expect } from "vitest";
import { renderInlineMarkdown } from "../content.js";

describe("renderInlineMarkdown", () => {
  it("converts **bold** to <strong>", () => {
    expect(renderInlineMarkdown("**important**")).toContain("<strong>important</strong>");
  });

  it("converts *italic* to <em>", () => {
    expect(renderInlineMarkdown("*note*")).toContain("<em>note</em>");
  });

  it("converts `code` to <code>", () => {
    expect(renderInlineMarkdown("run `npm test`")).toContain("<code>npm test</code>");
  });

  it("does not let underscores inside code spans be reprocessed as italics", () => {
    const html = renderInlineMarkdown("`chat_history_list`");
    expect(html).toContain("<code>chat_history_list</code>");
    expect(html).not.toContain("<em>");
  });

  it("does not let asterisks inside code spans be reprocessed as bold", () => {
    const html = renderInlineMarkdown("`a**b**c`");
    expect(html).toContain("<code>a**b**c</code>");
    expect(html).not.toContain("<strong>");
  });

  it("escapes raw HTML so it cannot execute", () => {
    const html = renderInlineMarkdown("<script>alert(1)</script>");
    expect(html).not.toContain("<script>alert(1)</script>");
    expect(html).toContain("&lt;script&gt;");
  });

  it("wraps blank-line-separated text in paragraphs and keeps single newlines as <br>", () => {
    const html = renderInlineMarkdown("line one\nline two\n\nsecond paragraph");
    expect(html).toContain("line one<br>line two");
    expect(html).toMatch(/<p>.*<\/p>\s*<p>.*<\/p>/s);
  });
});
