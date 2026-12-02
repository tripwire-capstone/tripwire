import { useEffect, useRef, useState } from "react";
import { Anchor, Autocomplete, Group, Loader, Text } from "@mantine/core";
import { checkModel } from "../api";

// The signal form's Model field: the curated models with their prices, or any OpenAI model typed in.
// A typed-in model is checked when the field loses focus (the API: priced, capable, and usable with
// the project's key; no generation call), and `onReadyChange(false)` holds Save until it passes.
// Not checked: a curated model, the deployment's default, and the signal's saved model (an edit that
// keeps it). The API runs the same check again on save.
//
// models: useModels() data ({ models, defaultModel }) or null if it couldn't load.
// savedModel: the signal's current model when editing, else undefined.
export default function ModelPicker({ label, value, onChange, models, savedModel, error, onReadyChange }) {
  const listed = Object.fromEntries((models?.models ?? []).map((m) => [m.id, m]));
  const [check, setCheck] = useState(null); // { model, status: 'checking' | 'ok' | 'refused', ... }
  const latest = useRef(value);
  latest.current = value;

  const model = value.trim();
  const needsCheck = Boolean(model) && !listed[model] && model !== savedModel && model !== models?.defaultModel;
  const checked = check?.model === model ? check : null;
  const ready = !needsCheck || checked?.status === "ok";
  useEffect(() => onReadyChange(ready), [ready, onReadyChange]);

  async function runCheck() {
    if (!needsCheck || checked?.status === "checking" || checked?.status === "ok") return;
    setCheck({ model, status: "checking" });
    let result;
    try {
      result = await checkModel(model);
    } catch (e) {
      result = { ok: false, retryable: true, message: `Couldn't check ${model}: ${e.message}` };
    }
    if (latest.current.trim() !== model) return; // the field changed while we waited
    setCheck({ ...result, model, status: result.ok ? "ok" : "refused" });
  }

  const price = listed[model] ?? (checked?.status === "ok" ? checked : null);
  let description = null;
  if (checked?.status === "checking") description = "Checking with OpenAI…";
  else if (price?.inputPer1m != null) {
    description = `${checked?.status === "ok" ? "Confirmed. " : ""}${perMillion(price)}`;
  } else if (needsCheck && !checked) description = "Not on the list: checked when you leave this field.";

  const refused = checked?.status === "refused" ? (
    <Group gap={6} wrap="nowrap" component="span">
      <span>{checked.message}</span>
      {checked.retryable && (
        <Anchor component="button" type="button" size="xs" onClick={runCheck}>Check again</Anchor>
      )}
    </Group>
  ) : null;

  return (
    <Autocomplete
      label={label}
      value={value}
      onChange={onChange}
      onBlur={runCheck}
      data={Object.keys(listed)}
      // A full model name shows every option, so the list stays a menu, not a search result.
      filter={({ options, search }) =>
        listed[search.trim()] ? options : options.filter((o) => o.label.includes(search.trim()))}
      renderOption={({ option }) => (
        <Group justify="space-between" w="100%" wrap="nowrap">
          <Text size="sm" ff="monospace">{option.value}</Text>
          <Text size="xs" c="dimmed">
            {perMillion(listed[option.value])}
            {option.value === models?.defaultModel ? " · default" : ""}
          </Text>
        </Group>
      )}
      placeholder={models?.defaultModel ? `Default: ${models.defaultModel}` : "An OpenAI model, e.g. gpt-4o-mini"}
      rightSection={checked?.status === "checking" ? <Loader size="xs" /> : null}
      description={refused || error ? null : description}
      error={error || refused}
      maxDropdownHeight={280}
      comboboxProps={{ withinPortal: true }}
      styles={{ input: { fontFamily: "var(--mantine-font-family-monospace)" } }}
    />
  );
}

// "$0.10 / $0.50 per 1M tokens (in / out)"
function perMillion(price) {
  if (price?.inputPer1m == null || price?.outputPer1m == null) return "";
  return `${dollars(price.inputPer1m)} / ${dollars(price.outputPer1m)} per 1M tokens (in / out)`;
}

// $40, $1.25, $0.10, $0.075 (a third decimal only when cents would hide the price)
const dollars = (n) => `$${Number.isInteger(n) ? n : Number(n.toFixed(2)) === n ? n.toFixed(2) : n.toFixed(3)}`;
