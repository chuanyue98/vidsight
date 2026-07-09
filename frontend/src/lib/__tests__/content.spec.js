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

  it("resolves nested formatting instead of leaving raw asterisks", () => {
    const html = renderInlineMarkdown("**bold *italic* bold**");
    expect(html).toContain("<strong>bold <em>italic</em> bold</strong>");
  });

  it("does not italicize underscores inside a snake_case identifier outside code spans", () => {
    const html = renderInlineMarkdown("check some_snake_case_variable here");
    expect(html).not.toContain("<em>");
    expect(html).toContain("some_snake_case_variable");
  });

  it("still applies underscore-italic when not touching alphanumeric characters", () => {
    expect(renderInlineMarkdown("_hello_ world")).toContain("<em>hello</em>");
  });

  it("does not render empty paragraphs for multiple consecutive blank lines", () => {
    const html = renderInlineMarkdown("first\n\n\n\nsecond");
    expect(html).not.toContain("<p></p>");
  });

  it("strips pre-existing NUL characters before placeholder substitution", () => {
    const html = renderInlineMarkdown("weird\u0000input `code`");
    expect(html).toContain("<code>code</code>");
    expect(html).not.toContain("\u0000");
  });
});
