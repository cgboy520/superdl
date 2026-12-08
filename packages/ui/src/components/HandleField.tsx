/** Account box for an email address or a phone number. A national number takes the dial code of
 *  the country picker, or `defaultDial` when the picker is hidden; typing "+…" always works.
 *  Emits the email as typed, a phone as E.164, undefined while empty. An antd Form.Item child. */

import { Input, Select, Space } from "antd";
import { useMemo, useState } from "react";

import { classifyHandleInput, DIAL_CODES, handleInputValue, splitE164 } from "../dialCodes";

export interface HandleFieldProps {
  value?: string | null;
  onChange?: (value: string | undefined) => void;
  /** Handles the box takes: both (sign-in) or one kind (sign-up, binding). */
  accept?: "any" | "email" | "phone";
  /** Dial codes the deployment allows; empty = all. */
  dialCodes?: readonly string[];
  /** Dial code a national number gets until another is picked. */
  defaultDial: string;
  /** Show the country picker beside a national number. */
  picker: boolean;
  /** BCP 47 locale of the country names. */
  locale: string;
  /** Accessible name of the country picker. */
  dialCodeLabel: string;
  placeholder?: string;
  id?: string;
  disabled?: boolean;
  autoFocus?: boolean;
  "aria-label"?: string;
}

function countryNames(locale: string): (iso: string) => string {
  try {
    const names = new Intl.DisplayNames([locale], { type: "region" });
    return (iso) => names.of(iso) ?? iso;
  } catch {
    return (iso) => iso;
  }
}

export function HandleField({
  value,
  onChange,
  accept = "any",
  dialCodes = [],
  defaultDial,
  picker,
  locale,
  dialCodeLabel,
  placeholder,
  id,
  disabled,
  autoFocus,
  ...rest
}: HandleFieldProps) {
  const options = useMemo(() => {
    const nameOf = countryNames(locale);
    return (dialCodes.length > 0 ? DIAL_CODES.filter((d) => dialCodes.includes(d.dial)) : DIAL_CODES)
      .map((d) => ({ value: d.dial, label: `${nameOf(d.iso)} +${d.dial}` }))
      .sort((a, b) => a.label.localeCompare(b.label, locale));
  }, [dialCodes, locale]);

  const [text, setText] = useState("");
  const [pickedDial, setPickedDial] = useState<string | null>(null);
  const [seen, setSeen] = useState<string | undefined>(undefined);
  const dial = pickedDial ?? defaultDial;
  const current = value ?? undefined;
  if (current !== seen) {
    setSeen(current);
    const parts = current && accept !== "email" ? splitE164(current) : null;
    if (parts && (picker || parts.dial === defaultDial)) {
      if (parts.dial !== defaultDial) setPickedDial(parts.dial);
      setText(parts.national);
    } else {
      setText(current ?? "");
    }
  }

  const emit = (nextText: string, nextDial: string) => {
    const next = accept === "email" ? nextText.trim() || undefined : handleInputValue(nextText, nextDial);
    setSeen(next);
    onChange?.(next);
  };

  const showPicker = picker && accept !== "email" && (accept === "phone" || classifyHandleInput(text) === "national");
  // The input keeps its key and slot whether or not the picker shows, so typing never loses focus.
  return (
    <Space.Compact block>
      {showPicker && (
        <Select
          key="dial"
          showSearch={{ optionFilterProp: "label" }}
          disabled={disabled || options.length <= 1}
          aria-label={dialCodeLabel}
          value={dial}
          options={options}
          labelRender={(o) => `+${String(o.value)}`}
          popupMatchSelectWidth={260}
          style={{ width: 96, flexShrink: 0 }}
          onChange={(next: string) => {
            setPickedDial(next);
            emit(text, next);
          }}
        />
      )}
      <Input
        key="input"
        id={id}
        inputMode={accept === "phone" ? "tel" : accept === "email" ? "email" : undefined}
        autoComplete={accept === "phone" ? "tel-national" : accept === "email" ? "email" : "username"}
        autoFocus={autoFocus}
        disabled={disabled}
        placeholder={placeholder}
        aria-label={rest["aria-label"] ?? placeholder}
        value={text}
        maxLength={254}
        onChange={(e) => {
          setText(e.target.value);
          emit(e.target.value, dial);
        }}
      />
    </Space.Compact>
  );
}
