import React, { useEffect, useImperativeHandle, useRef, forwardRef } from "react";
import { useEditor, EditorContent, Extension } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import Placeholder from "@tiptap/extension-placeholder";
import { Button, Space, Divider, Tooltip } from "antd";
import {
  BoldOutlined,
  ItalicOutlined,
  UnorderedListOutlined,
  OrderedListOutlined,
  StrikethroughOutlined,
  UndoOutlined,
  RedoOutlined,
} from "@ant-design/icons";
import type { Editor } from "@tiptap/core";
import { Fragment, Slice } from "prosemirror-model";
import type { Node as ProseMirrorNode } from "prosemirror-model";
import { Plugin } from "prosemirror-state";
import type { EditorView } from "prosemirror-view";
import { useTheme } from "../../contexts/ThemeContext";
import { escapeTypedLt } from "../../utils/sanitize";

/* =======================
   Props
======================= */
interface SimpleTiptapEditorProps {
  value?: string;
  onChange?: (value: string) => void;
  placeholder?: string;
  disabled?: boolean; // 🚩 เพิ่ม
  style?: React.CSSProperties; // 🚩 เพิ่ม
}

// 🚩 เพิ่ม Interface สำหรับ Ref
export interface TiptapEditorRef {
  insertText: (content: string) => void;
}

/* =======================
   Styles (typed)
======================= */
const styles: Record<string, React.CSSProperties> = {
  wrapper: {
    border: "1px solid #d9d9d9",
    borderRadius: "8px",
    overflow: "hidden",
    backgroundColor: "#fff",
    display: "flex",
    flexDirection: "column",
  },
  toolbar: {
    padding: "8px 12px",
    borderBottom: "1px solid #f0f0f0",
    backgroundColor: "#fafafa",
    display: "flex",
    gap: "8px",
    flexWrap: "wrap",
  },
  content: {
    padding: "8px 12px",
    minHeight: "auto",
    cursor: "text",
  },
};

/* =======================
   Empty-paragraph trimming
======================= */
const EMPTY_P_SOURCE = "<p>(?:\\s|&nbsp;|<br\\s*/?>)*</p>";
const LEADING_EMPTY_P = new RegExp(`^(?:${EMPTY_P_SOURCE})+`, "i");
const TRAILING_EMPTY_P = new RegExp(`(?:${EMPTY_P_SOURCE})+$`, "i");

// Strips runs of empty <p></p> left behind by repeated Enter presses at the
// start/end of the content. Only edges are trimmed — blank paragraphs in the
// middle of the text are intentional formatting and are left alone.
function trimEdgeEmptyParagraphs(html: string): string {
  return html.replace(LEADING_EMPTY_P, "").replace(TRAILING_EMPTY_P, "");
}

// Whitespace a "blank" paragraph may be padded with: regular spaces/newlines,
// plus the non-breaking and zero-width characters HTML sources use as filler
// (\s already covers \u00a0/\ufeff; \u200b it does not).
const BLANK_TEXT = /^[\s\u200b]*$/;

// Same idea as trimEdgeEmptyParagraphs above, but applied to a pasted Slice
// instead of an HTML string. Copying a selection out of another editor in
// this app (e.g. gross description) commonly grazes the blank spacer
// paragraphs surrounding the selected line, and ProseMirror serializes the
// whole selection verbatim — so pasting reconstructs those as real blank
// lines here. Stripping them via a string/DOM pass on the pasted HTML
// (transformPastedHTML) is unsafe: it desyncs the content from the
// `data-pm-slice` openStart/openEnd metadata ProseMirror wrote for that HTML,
// which then makes it mis-join the remaining content (e.g. jamming pasted
// text directly against existing text with no space). Trimming the parsed
// Slice's own edge nodes instead keeps openStart/openEnd honest: an edge we
// remove is no longer "open" (nothing left there to join), so it's reset to
// 0, while an untouched edge (no blank paragraph, e.g. copying just a run of
// inline text) keeps whatever openStart/openEnd ProseMirror computed, so
// verbatim inline pastes still merge into the destination text correctly.
function isEmptyParagraph(node: ProseMirrorNode): boolean {
  if (node.type.name !== "paragraph") return false;
  if (node.content.size === 0) return true;
  // A blank line copied out of any non-ProseMirror HTML source (Word, a web
  // page, a rendered report) arrives as <p>&nbsp;</p> rather than an empty
  // <p></p>, so a size check alone lets those through and the paste lands
  // with the source's leading/trailing blank lines intact. Treat a paragraph
  // holding nothing but blank text and/or line breaks as empty too. Anything
  // else (an image, an inline node) counts as real content and stops the trim.
  let blank = true;
  node.forEach((child) => {
    if (child.isText) {
      if (!BLANK_TEXT.test(child.text ?? "")) blank = false;
    } else if (child.type.name !== "hardBreak") {
      blank = false;
    }
  });
  return blank;
}

function trimEdgeEmptySliceParagraphs(slice: Slice): Slice {
  const nodes = slice.content.content.slice();
  let openStart = slice.openStart;
  let openEnd = slice.openEnd;
  let changed = false;

  while (nodes.length > 1 && isEmptyParagraph(nodes[0])) {
    nodes.shift();
    openStart = 0;
    changed = true;
  }
  while (nodes.length > 1 && isEmptyParagraph(nodes[nodes.length - 1])) {
    nodes.pop();
    openEnd = 0;
    changed = true;
  }

  return changed ? new Slice(Fragment.fromArray(nodes), openStart, openEnd) : slice;
}

// Blur-time cleanup of the live document. This used to be
// setContent(trimEdgeEmptyParagraphs(html)), but setContent replaces the whole
// document, which throws the caret to the end. Clicking a toolbar button blurs
// the editor first, so with a blank line at either edge, "click line 1 → Bullet
// List" bulleted the *last* line: the blur moved the caret, and the button's
// focus() put it back at the end. Deleting only the edge paragraphs keeps
// everything else in place, so the selection maps through untouched.
function trimEdgeEmptyDocParagraphs(editor: Editor): void {
  const { doc } = editor.state;
  let first = 0;
  let last = doc.childCount - 1;
  // Always leave one node: the schema needs a block, and an all-blank
  // document collapses to a single empty paragraph.
  while (first < last && isEmptyParagraph(doc.child(first))) first++;
  while (last > first && isEmptyParagraph(doc.child(last))) last--;
  if (first === 0 && last === doc.childCount - 1) return;

  let leadingEnd = 0;
  for (let i = 0; i < first; i++) leadingEnd += doc.child(i).nodeSize;
  let trailingStart = doc.content.size;
  for (let i = doc.childCount - 1; i > last; i--) trailingStart -= doc.child(i).nodeSize;

  const tr = editor.state.tr;
  // Trailing first, so the leading range's positions are still valid.
  if (trailingStart < doc.content.size) tr.delete(trailingStart, doc.content.size);
  if (leadingEnd > 0) tr.delete(0, leadingEnd);
  // Housekeeping, not an edit: keep it out of undo, and onBlur emits onChange
  // itself.
  tr.setMeta("addToHistory", false).setMeta("preventUpdate", true);
  editor.view.dispatch(tr);
}

/* =======================
   Tab Keymap Extension
======================= */
const TabKeymap = Extension.create({
  name: "tabKeymap",

  addKeyboardShortcuts() {
    return {
      Tab: () => {
        if (this.editor.isActive("orderedList")) {
          return this.editor
            .chain()
            .sinkListItem("listItem")
            .toggleBulletList()
            .run();
        }
        return this.editor.commands.sinkListItem("listItem");
      },
      "Shift-Tab": () => {
        return this.editor.commands.liftListItem("listItem");
      },
    };
  },
});

/* =======================
   Read-only guard
======================= */
// A "disabled" editor used to be set to editable: false, which sets the DOM's
// contenteditable attribute to "false". That makes the element unfocusable by
// click in every browser tested (focus stays on <body>), which breaks Ctrl/Cmd+A:
// with nothing actually focused inside the field, the browser's native
// "select all" falls back to selecting the entire page instead of just this
// field's text — copying that anywhere then dumps unrelated page content
// (headings, other fields, buttons) in as extra lines. Keeping contenteditable
// true and blocking modifications at the transaction level instead preserves
// normal click-to-focus / drag-select / Ctrl+A / copy behavior while still
// preventing edits.
function createReadOnlyGuard(disabledRef: React.RefObject<boolean>) {
  return Extension.create({
    name: "readOnlyGuard",
    addProseMirrorPlugins() {
      return [
        new Plugin({
          filterTransaction: (tr) => !disabledRef.current || !tr.docChanged,
        }),
      ];
    },
  });
}

/* =======================
   Component
======================= */
const SimpleTiptapEditor = forwardRef<TiptapEditorRef, SimpleTiptapEditorProps>(
  (props, ref) => {
    const {
      value,
      onChange,
      placeholder = "Enter text...",
      disabled = false,
      style,
    } = props;

    const { isDarkMode } = useTheme();

    // Tracks the HTML this editor itself last emitted via onChange, so the
    // value-sync effect below can tell "form echoed my own edit back" apart
    // from "value changed externally" — without that distinction, every
    // keystroke round-trips through Form.Item and forces a full
    // editor.getHTML() + destructive setContent() on each character typed,
    // which is what made typing feel laggy (especially with several
    // instances mounted at once, one per specimen).
    const lastEmittedHtml = useRef<string | null>(value ?? null);

    // Kept in sync with the `disabled` prop below; read by the read-only
    // guard plugin's filterTransaction closure (see createReadOnlyGuard).
    const disabledRef = useRef(disabled);
    disabledRef.current = disabled;
    const readOnlyGuardRef = useRef<ReturnType<typeof createReadOnlyGuard> | null>(null);
    if (!readOnlyGuardRef.current) {
      readOnlyGuardRef.current = createReadOnlyGuard(disabledRef);
    }

    // 🚩 3. กำหนดสีตามโหมด
    const themeColors = {
      border: isDarkMode ? "#434343" : "#d9d9d9",
      toolbarBg: isDarkMode ? "#1d1d1d" : "#fafafa",
      contentBg: isDarkMode
        ? disabled
          ? "#141414"
          : "#1f1f1f"
        : disabled
          ? "#f5f5f5"
          : "#fff",
      activeBtnBg: isDarkMode ? "#111b26" : "#e6f7ff",
      activeBtnColor: isDarkMode ? "#1677ff" : "#1890ff",
      textColor: isDarkMode ? "rgba(255, 255, 255, 0.85)" : "inherit",
      placeholder: isDarkMode ? "rgba(255, 255, 255, 0.3)" : "#bfbfbf",
    };

    const editor = useEditor({
      extensions: [
        StarterKit,
        TabKeymap,
        readOnlyGuardRef.current,
        Placeholder.configure({
          placeholder,
          emptyEditorClass: "is-editor-empty",
        }),
      ],
      content: escapeTypedLt(value ?? ""),
      // Always contenteditable — see createReadOnlyGuard for why "disabled"
      // is enforced by blocking transactions instead of toggling this off.
      editable: true,
      editorProps: {
        attributes: {
          class: "prose prose-sm focus:outline-none",
          style: `min-height: ${props.style?.minHeight || "60px"}; outline: none; color: ${themeColors.textColor}; font-size: var(--editor-font-size, inherit);`,
        },
        handleKeyDown: (_view, event: KeyboardEvent) => {
          if (event.key === "Tab") {
            event.preventDefault();
          }
        },
        transformPasted: (slice: Slice, _view: EditorView, _plain: boolean) =>
          trimEdgeEmptySliceParagraphs(slice),
      },
      onUpdate: ({ editor }: { editor: Editor }) => {
        const html = editor.getHTML();
        lastEmittedHtml.current = html;
        onChange?.(html);
      },
      onBlur: ({ editor }: { editor: Editor }) => {
        const html = editor.getHTML();
        trimEdgeEmptyDocParagraphs(editor);
        // Still run the string trim on what we emit: a fully blank editor
        // keeps one empty paragraph ("<p></p>"), but the form has always
        // received "" for it.
        const trimmed = trimEdgeEmptyParagraphs(editor.getHTML());
        if (trimmed !== html) {
          lastEmittedHtml.current = trimmed;
          onChange?.(trimmed);
        }
      },
    });

    // 🚩 แก้ไขจุดนี้: ใช้ ref ที่ได้รับมาจาก forwardRef
    useImperativeHandle(ref, () => ({
      insertText: (content: string) => {
        if (editor) {
          // คำสั่งของ Tiptap เพื่อแทรกข้อความตรงจุดที่เคอร์เซอร์อยู่
          editor.chain().focus().insertContent(content).run();
        }
      },
    }));

    useEffect(() => {
      if (!editor || value === undefined) return;
      // Skip if this is just the form echoing back what we ourselves typed —
      // avoids calling the (expensive) editor.getHTML() and resetting the
      // document / cursor position on every keystroke.
      if (value === lastEmittedHtml.current) return;
      const isSameContent = editor.getHTML() === value;
      if (!isSameContent) {
        // 🚩 สำคัญ: ต้องลบเงื่อนไข editor.getText() === '' ออกด้วย
        editor.commands.setContent(escapeTypedLt(value), { emitUpdate: false });
      }
      lastEmittedHtml.current = value;
    }, [value, editor]);

    if (!editor) return null;

    return (
      <div
        style={{
          border: `1px solid ${themeColors.border}`,
          borderRadius: "8px",
          overflow: "hidden",
          backgroundColor: themeColors.contentBg,
          display: "flex",
          flexDirection: "column",
          cursor: disabled ? "not-allowed" : "text",
          transition: "all 0.3s ease",
          ...style,
        }}
      >
        {!disabled && (
          <div
            // Keep focus (and the caret) in the editor when a toolbar button
            // is pressed. Without this the button takes focus on mousedown,
            // blurring the editor mid-edit and running the blur-time trim:
            // press Enter at the end, then Bold, and the new line is gone.
            onMouseDown={(e) => e.preventDefault()}
            style={{
              padding: "8px 12px",
              borderBottom: `1px solid ${themeColors.border}`,
              backgroundColor: themeColors.toolbarBg,
              display: "flex",
              gap: "8px",
              flexWrap: "wrap",
            }}
          >
            <Space wrap>
              {/* ปุ่มต่างๆ - ปรับสี Active ตามโหมด */}
              {[
                {
                  title: "Bullet List",
                  icon: <UnorderedListOutlined />,
                  active: "bulletList",
                  action: () => editor.chain().focus().toggleBulletList().run(),
                },
                {
                  title: "Ordered List",
                  icon: <OrderedListOutlined />,
                  active: "orderedList",
                  action: () =>
                    editor.chain().focus().toggleOrderedList().run(),
                },
              ].map((item) => (
                <Tooltip title={item.title} key={item.title}>
                  <Button
                    type="text"
                    size="small"
                    icon={item.icon}
                    style={{
                      background: editor.isActive(item.active)
                        ? themeColors.activeBtnBg
                        : undefined,
                      color: editor.isActive(item.active)
                        ? themeColors.activeBtnColor
                        : isDarkMode
                          ? "rgba(255,255,255,0.65)"
                          : undefined,
                    }}
                    onClick={item.action}
                  />
                </Tooltip>
              ))}

              <Divider
                type="vertical"
                style={{ borderColor: themeColors.border }}
              />

              {[
                {
                  title: "Bold",
                  icon: <BoldOutlined />,
                  active: "bold",
                  action: () => editor.chain().focus().toggleBold().run(),
                },
                {
                  title: "Italic",
                  icon: <ItalicOutlined />,
                  active: "italic",
                  action: () => editor.chain().focus().toggleItalic().run(),
                },
                {
                  title: "Strike",
                  icon: <StrikethroughOutlined />,
                  active: "strike",
                  action: () => editor.chain().focus().toggleStrike().run(),
                },
              ].map((item) => (
                <Tooltip title={item.title} key={item.title}>
                  <Button
                    type="text"
                    size="small"
                    icon={item.icon}
                    style={{
                      background: editor.isActive(item.active)
                        ? themeColors.activeBtnBg
                        : undefined,
                      color: editor.isActive(item.active)
                        ? themeColors.activeBtnColor
                        : isDarkMode
                          ? "rgba(255,255,255,0.65)"
                          : undefined,
                    }}
                    onClick={item.action}
                  />
                </Tooltip>
              ))}

              <Divider
                type="vertical"
                style={{ borderColor: themeColors.border }}
              />

              <Tooltip title="Undo">
                <Button
                  type="text"
                  size="small"
                  icon={<UndoOutlined />}
                  disabled={!editor.can().undo()}
                  onClick={() => editor.chain().focus().undo().run()}
                  style={{
                    color:
                      isDarkMode && editor.can().undo()
                        ? "rgba(255,255,255,0.65)"
                        : undefined,
                  }}
                />
              </Tooltip>

              <Tooltip title="Redo">
                <Button
                  type="text"
                  size="small"
                  icon={<RedoOutlined />}
                  disabled={!editor.can().redo()}
                  onClick={() => editor.chain().focus().redo().run()}
                  style={{
                    color:
                      isDarkMode && editor.can().redo()
                        ? "rgba(255,255,255,0.65)"
                        : undefined,
                  }}
                />
              </Tooltip>
            </Space>
          </div>
        )}

        <div
          style={{
            padding: "8px 12px",
            flex: 1, // 🚩 สั่งให้พื้นที่พิมพ์ยืดจนเต็ม
            display: "flex",
            flexDirection: "column",
          }}
          onClick={() => editor.chain().focus().run()}
        >
          <EditorContent
            editor={editor}
            style={{ flex: 1, display: "flex", flexDirection: "column" }} // 🚩 บังคับ EditorContent ให้ยืดด้วย
          />
        </div>

        <style>{`
          /* 🚩 บังคับให้พื้นที่พิมพ์ด้านในสุดยืดเต็มความสูงเป้าหมาย */
          .tiptap.ProseMirror {
            flex: 1;
            outline: none;
          }
          .ProseMirror p.is-editor-empty:first-child::before {
            content: attr(data-placeholder);
            color: ${themeColors.placeholder};
            pointer-events: none;
            height: 0;
            float: left;
          }
          .ProseMirror ul { list-style-type: disc; padding-left: 1.5em; color: ${themeColors.textColor}; }
          .ProseMirror ol { list-style-type: decimal; padding-left: 1.5em; color: ${themeColors.textColor}; }
          .ProseMirror p { margin-bottom: 0.5em; color: ${themeColors.textColor}; }
        `}</style>
      </div>
    );
  },
);

export default SimpleTiptapEditor;
