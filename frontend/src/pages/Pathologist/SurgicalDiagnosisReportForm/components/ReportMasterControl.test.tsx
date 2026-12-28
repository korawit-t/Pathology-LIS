import React, { useState } from "react";
import { render, screen, fireEvent, act } from "@testing-library/react";
import { Form, type FormInstance } from "antd";
import ReportMasterControl from "./ReportMasterControl";
import type { SurgicalSpecimen } from "../../../../types/surgical";

const specimens = [{ id: 1, specimen_label: "A", specimen_name: "Skin" }] as SurgicalSpecimen[];
const onEdit = vi.fn();
let form: FormInstance;

function Page({ hasOriginalSigned = true }: { hasOriginalSigned?: boolean }) {
  const [open, setOpen] = useState(false);
  [form] = Form.useForm();
  return (
    <Form form={form} onValuesChange={onEdit}>
      <ReportMasterControl
        reports={[]}
        diagnosisMode="individual"
        setDiagnosisMode={vi.fn()}
        isLocked={false}
        hasOriginalSigned={hasOriginalSigned}
        specimens={specimens}
        showSpecimenName
        panelOpen={open}
        onPanelOpenChange={setOpen}
      />
    </Form>
  );
}

const panelButton = () => screen.getByLabelText("setting").closest("button") as HTMLElement;

beforeEach(() => onEdit.mockClear());

describe("ReportMasterControl", () => {
  it("says which type the draft has without opening the panel", () => {
    render(<Page />);
    expect(panelButton()).toHaveTextContent("Per Specimen · Addendum");

    act(() => form.setFieldsValue({ global_entry_type: "Corrected" }));

    expect(panelButton()).toHaveTextContent("Per Specimen · Corrected");
  });

  it("does not offer a type for the first report", () => {
    render(<Page hasOriginalSigned={false} />);
    fireEvent.click(panelButton());

    expect(panelButton()).toHaveTextContent(/^Per Specimen$/);
    expect(screen.queryByText("UPDATE TYPE")).not.toBeInTheDocument();
  });

  it("counts a chosen type as an edit, and asks for its reason", async () => {
    render(<Page />);
    fireEvent.click(panelButton());
    expect(screen.getByPlaceholderText("Optional notes...")).toBeInTheDocument();

    fireEvent.mouseDown(document.querySelector(".ant-select") as HTMLElement);
    fireEvent.click(screen.getByText("Revised", { selector: ".ant-select-item *" }));

    // Without this the page neither saves it nor warns on leaving.
    expect(onEdit).toHaveBeenCalledWith({ global_entry_type: "Revised" }, expect.anything());
    expect(panelButton()).toHaveTextContent("Per Specimen · Revised");
    const reason = screen.getByPlaceholderText("Required reason for update...");
    await act(async () => {
      await form.validateFields().catch(() => undefined);
    });
    expect(screen.getByText(/Give the reason\. It is printed on the Revised report\./)).toBeInTheDocument();

    fireEvent.change(reason, { target: { value: "Slides were re-read" } });
    let values: unknown;
    await act(async () => {
      values = await form.validateFields();
    });
    expect(values).toMatchObject({
      global_entry_type: "Revised",
      global_revision_reason: "Slides were re-read",
    });
  });
});
