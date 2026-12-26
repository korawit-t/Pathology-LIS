import { useCallback, useRef } from "react";
import type { FormInstance } from "antd";
import dayjs from "dayjs";
import { CASE_STATUS } from "../../../constants/lab.constants";
import type { SurgicalCase, SurgicalSpecimen } from "../../../types/surgical";
import { prepareGrossInitialValues } from "../utils/formHelpers";

/** The case-level fields this page edits. */
const CASE_FIELDS = [
  "clinical_diagnosis",
  "gross_at",
  "gross_examiner_id",
  "gross_assistant_id",
  "pathologist_id",
] as const;

type CaseField = (typeof CASE_FIELDS)[number];
type GrossTexts = Record<string, string>;

const sameValue = (a: unknown, b: unknown): boolean => {
  if (dayjs.isDayjs(a) && dayjs.isDayjs(b)) return a.valueOf() === b.valueOf();
  return (a ?? "") === (b ?? "");
};

const grossTextsOf = (record: SurgicalCase): GrossTexts =>
  Object.fromEntries((record.specimens ?? []).map((s) => [String(s.id), s.gross_description || ""]));

/**
 * Which fields of the Gross form were edited here, by comparing them with what
 * the server last said.
 *
 * Several people work on one case at once. A page that sends every field it
 * shows puts back the text it was opened with over what a colleague has written
 * since, so only edited fields are sent, and the others follow the server.
 */
export function useGrossEdits(form: FormInstance, currentUserId: number) {
  const savedGross = useRef<GrossTexts>({});
  const savedCase = useRef<Partial<Record<CaseField, unknown>>>({});

  const savedCaseFieldsOf = useCallback(
    (record: SurgicalCase): Record<CaseField, unknown> => {
      const shown = prepareGrossInitialValues(record, currentUserId) as Record<CaseField, unknown>;
      return {
        ...shown,
        // The form fills these in when the case has none (now, and the person
        // on the page). They are not on record until the first save.
        gross_at: record.status !== CASE_STATUS.REGISTERED && record.gross_at ? shown.gross_at : null,
        gross_examiner_id: record.gross_examiner?.id || record.gross_examiner_id || null,
      };
    },
    [currentUserId],
  );

  const grossText = useCallback(
    (specimenId: string): string => form.getFieldValue(["gross_descriptions", Number(specimenId)]) || "",
    [form],
  );
  const setGrossText = useCallback(
    (specimenId: string, text: string) =>
      form.setFieldValue(["gross_descriptions", Number(specimenId)], text),
    [form],
  );

  /** Fill the whole form from the server. */
  const load = useCallback(
    (record: SurgicalCase) => {
      form.setFieldsValue(prepareGrossInitialValues(record, currentUserId));
      savedGross.current = grossTextsOf(record);
      savedCase.current = savedCaseFieldsOf(record);
    },
    [form, currentUserId, savedCaseFieldsOf],
  );

  /** Bring in what others have saved, leaving everything edited here alone. */
  const follow = useCallback(
    (record: SurgicalCase) => {
      Object.entries(grossTextsOf(record)).forEach(([id, text]) => {
        if (grossText(id) !== (savedGross.current[id] ?? "")) return;
        if (grossText(id) !== text) setGrossText(id, text);
        savedGross.current[id] = text;
      });
      const shown = prepareGrossInitialValues(record, currentUserId) as Record<CaseField, unknown>;
      const onRecord = savedCaseFieldsOf(record);
      CASE_FIELDS.forEach((field) => {
        if (!sameValue(form.getFieldValue(field), savedCase.current[field])) return;
        if (!sameValue(form.getFieldValue(field), shown[field])) form.setFieldValue(field, shown[field]);
        savedCase.current[field] = onRecord[field];
      });
    },
    [form, currentUserId, grossText, setGrossText, savedCaseFieldsOf],
  );

  /** Those of `specimens` whose gross text was edited here. Asked about the
   * case's own list, because the form keeps the text of a deleted specimen. */
  const editedSpecimens = useCallback(
    (specimens: SurgicalSpecimen[] | undefined) =>
      (specimens ?? []).filter((s) => {
        const id = String(s.id);
        return grossText(id) !== (savedGross.current[id] ?? "");
      }),
    [grossText],
  );

  /** The case-level fields edited here. A cleared one is null: undefined would
   * be left out of the request and the old value would stay. */
  const editedCaseFields = useCallback((): Partial<Record<CaseField, unknown>> => {
    const edited = CASE_FIELDS.filter(
      (field) => !sameValue(form.getFieldValue(field), savedCase.current[field]),
    );
    return Object.fromEntries(edited.map((field) => [field, form.getFieldValue(field) ?? null]));
  }, [form]);

  const savedGrossText = useCallback((id: string) => savedGross.current[id] ?? "", []);
  const grossTextSaved = useCallback((id: string, text: string) => {
    savedGross.current[id] = text;
  }, []);
  const caseFieldsSaved = useCallback((fields: Partial<Record<CaseField, unknown>>) => {
    savedCase.current = { ...savedCase.current, ...fields };
  }, []);

  return {
    load,
    follow,
    grossText,
    setGrossText,
    editedSpecimens,
    editedCaseFields,
    savedGrossText,
    grossTextSaved,
    caseFieldsSaved,
  };
}
