import { Button, Modal, Space, Typography } from "antd";
import { htmlToPlainText } from "../../../utils/sanitize";

export type NewerGrossChoice = "load" | "overwrite" | "keep";

/** Someone saved this specimen's gross text after the page loaded it, and the
 * server refused to put this page's text over theirs. */
export const askAboutNewerGross = ({
  specimenLabel,
  savedText,
  savedBy,
}: {
  specimenLabel: string;
  savedText: string;
  savedBy?: string | null;
}): Promise<NewerGrossChoice> =>
  new Promise((resolve) => {
    const choose = (choice: NewerGrossChoice) => {
      modal.destroy();
      resolve(choice);
    };
    const modal = Modal.confirm({
      title: `Someone has saved newer gross text for specimen ${specimenLabel}`,
      content: (
        <>
          <p>
            {savedBy ? `${savedBy} saved it` : "It was saved"} after you opened this case. Your text for
            this specimen has not been saved. This is the text on record now:
          </p>
          <Typography.Paragraph
            style={{
              whiteSpace: "pre-wrap",
              maxHeight: 260,
              overflowY: "auto",
              padding: "8px 12px",
              border: "1px solid #d9d9d9",
              borderRadius: 6,
            }}
          >
            {htmlToPlainText(savedText) || "(empty)"}
          </Typography.Paragraph>
          <p style={{ marginBottom: 0 }}>
            To combine the two, choose Keep Editing and copy what you need into your text, then save and
            replace it. Auto-save is off until then.
          </p>
        </>
      ),
      width: 620,
      onCancel: () => resolve("keep"),
      footer: (
        <Space wrap style={{ display: "flex", justifyContent: "flex-end", marginTop: 16 }}>
          <Button danger type="link" onClick={() => choose("overwrite")}>
            Replace it with mine
          </Button>
          <Button onClick={() => choose("keep")}>Keep Editing</Button>
          <Button type="primary" onClick={() => choose("load")}>
            Use the saved text
          </Button>
        </Space>
      ),
    });
  });
