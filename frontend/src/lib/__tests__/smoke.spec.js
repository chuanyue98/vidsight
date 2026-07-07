import { describe, it, expect } from "vitest";

describe("vitest toolchain", () => {
  it("runs a basic assertion", () => {
    expect(1 + 1).toBe(2);
  });

  it("has a DOM (jsdom environment)", () => {
    const div = document.createElement("div");
    div.textContent = "hello";
    document.body.appendChild(div);
    expect(document.body.textContent).toBe("hello");
  });
});
