import { Button, Modal, Space } from "antd";

export type NewerVersionChoice = "load" | "overwrite" | "keep";

/** Above the sign-off page (1050) and the page's own modals (up to 3000). */
const Z_INDEX = 3100;

/**
 * Someone saved the report after this page loaded it, and the server refused
 * to put this page's text over theirs.
 *
 * `canOverwrite` is off at sign-out: the newer text has to be read before it
 * can be replaced by a signed report.
 */
export const askAboutNewerVersion = ({
  canOverwrite,
}: {
  canOverwrite: boolean;
}): Promise<NewerVersionChoice> =>
  new Promise((resolve) => {
    const choose = (choice: NewerVersionChoice) => {
      modal.destroy();
      resolve(choice);
    };
    const modal = Modal.confirm({
      title: "Someone has saved a newer version of this report",
      content: (
        <>
          <p>
            It was saved after you opened this page.{" "}
            {canOverwrite ? "Your text has not been saved." : "The report has not been signed off."}
          </p>
          <p style={{ marginBottom: 0 }}>
            To keep your text, choose Keep Editing and copy what you need before loading the newer
            version. Auto-save is off until then.
          </p>
        </>
      ),
      width: 560,
      zIndex: Z_INDEX,
      onCancel: () => resolve("keep"),
      footer: (
        <Space wrap style={{ display: "flex", justifyContent: "flex-end", marginTop: 16 }}>
          {canOverwrite && (
            <Button danger type="link" onClick={() => choose("overwrite")}>
              Replace it with mine
            </Button>
          )}
          <Button onClick={() => choose("keep")}>Keep Editing</Button>
          <Button type="primary" onClick={() => choose("load")}>
            Load the newer version
          </Button>
        </Space>
      ),
    });
  });
