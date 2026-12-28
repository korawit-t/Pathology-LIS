import React, { useRef } from "react";
import { describe, it, expect, vi } from "vitest";
import { render, act } from "@testing-library/react";
import SimpleTiptapEditor, { type TiptapEditorRef } from "./SimpleTiptapEditor";
import { ThemeProvider } from "../../contexts/ThemeContext";

// The front desk and the gross room save plain text into fields the
// pathologist opens in this editor. It dropped everything from a "<" to the
// next ">", and the next save wrote the shortened text back.
const TYPED = "CEA<normal, CA19-9 >1000 U/mL, mass <Rt breast> 3 cm";

const text = (container: HTMLElement) => container.querySelector(".ProseMirror")?.textContent;

describe("SimpleTiptapEditor with text that is not HTML", () => {
  it("shows all of it, when it opens and when the value arrives later", () => {
    const editor = (value: string) => (
      <ThemeProvider>
        <SimpleTiptapEditor value={value} />
      </ThemeProvider>
    );
    const opened = render(editor(TYPED));
    expect(text(opened.container)).toBe(TYPED);

    const filledLater = render(editor(""));
    filledLater.rerender(editor(TYPED));
    expect(text(filledLater.container)).toBe(TYPED);
  });

  it("saves all of it back after an edit", () => {
    const onChange = vi.fn();
    function Harness() {
      const ref = useRef<TiptapEditorRef>(null);
      return (
        <ThemeProvider>
          <SimpleTiptapEditor ref={ref} value={TYPED} onChange={onChange} />
          <button onClick={() => ref.current?.insertText("Hx: ")}>insert</button>
        </ThemeProvider>
      );
    }
    const { container, getByText } = render(<Harness />);
    act(() => getByText("insert").click());

    expect(text(container)).toBe(`Hx: ${TYPED}`);
    expect(onChange).toHaveBeenLastCalledWith(
      "<p>Hx: CEA&lt;normal, CA19-9 &gt;1000 U/mL, mass &lt;Rt breast&gt; 3 cm</p>",
    );
  });
});
