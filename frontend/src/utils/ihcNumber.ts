import { useRef } from "react";

interface NumberOption {
  option_value: string;
  has_numeric?: string | null;
  numeric_unit?: string | null;
}

/**
 * Whether a result's number belongs to the option chosen ("Positive" takes a
 * %, "Negative" doesn't). The number box shows only with an option that takes
 * one, so a number under any other is left over from an earlier choice. An
 * option an admin has since removed can't say: its number stays.
 * Same rule as takes_number in backend/app/crud/ihc.py.
 */
export function takesNumber(options: NumberOption[], selected?: string | null): boolean {
  if (!selected) return false;
  const option = options.find((o) => o.option_value === selected);
  return !option || !!(option.has_numeric || option.numeric_unit);
}

/** The number as it goes into the report, or null when the chosen option takes none. */
export function numberText(
  options: NumberOption[],
  result: { selected_option?: string | null; numeric_value?: string | number | null },
): string | null {
  if (result.numeric_value == null || !takesNumber(options, result.selected_option)) return null;
  const chosen = options.find((o) => o.option_value === result.selected_option);
  const unit = chosen?.numeric_unit ?? options.find((o) => o.numeric_unit)?.numeric_unit ?? "";
  return `${result.numeric_value}${unit}`;
}

/**
 * Numbers typed but not saved yet: typing is saved 600 ms after the last key.
 * Choosing another option or inserting the text within that time has to use
 * what is in the box, not the number of the last save.
 */
export function useTypedNumbers<V extends string | number>(
  saveNumber: (apTestId: number, value: V | null) => Promise<unknown>,
) {
  const typed = useRef(new Map<number, V | null>());
  const timers = useRef(new Map<number, ReturnType<typeof setTimeout>>());
  // As of when the save runs: an option chosen just before typing is saved by then.
  const latestSave = useRef(saveNumber);
  latestSave.current = saveNumber;

  const onType = (apTestId: number, value: V | null) => {
    clearTimeout(timers.current.get(apTestId));
    typed.current.set(apTestId, value);
    timers.current.set(
      apTestId,
      setTimeout(async () => {
        await latestSave.current(apTestId, value);
        // Unless another number was typed while this one was being saved.
        if (typed.current.get(apTestId) === value) typed.current.delete(apTestId);
      }, 600),
    );
  };

  /** What is in the box now; `saved` when nothing is waiting to be saved. */
  const current = (apTestId: number, saved?: V | null): V | null =>
    typed.current.has(apTestId) ? typed.current.get(apTestId)! : (saved ?? null);

  /** Take over the save: the number goes out with another change instead. */
  const cancel = (apTestId: number) => {
    clearTimeout(timers.current.get(apTestId));
    typed.current.delete(apTestId);
  };

  return { onType, current, cancel };
}
