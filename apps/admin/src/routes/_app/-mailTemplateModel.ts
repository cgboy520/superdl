/** Variables of the notification mails: stored as {name}, shown and typed as {label}. */

const VARIABLE = /\{([^{}]*)\}/g;

export type LabelOf = (name: string) => string;

/** {name} → {label}. */
export function withLabels(text: string, variables: readonly string[], label: LabelOf): string {
  return text.replace(VARIABLE, (raw, name: string) => (variables.includes(name) ? `{${label(name)}}` : raw));
}

/** {label} → {name}. */
export function withNames(text: string, variables: readonly string[], label: LabelOf): string {
  const byLabel = new Map(variables.map((v) => [label(v), v]));
  return text.replace(VARIABLE, (raw, shown: string) => (byLabel.has(shown) ? `{${byLabel.get(shown)}}` : raw));
}

/** The first {…} of a stored text that is no variable of the mail. */
export function unknownVariable(text: string, variables: readonly string[]): string | null {
  for (const [, name = ""] of text.matchAll(VARIABLE)) if (!variables.includes(name)) return name;
  return null;
}

/** A stored text with its variables filled in. */
export function filled(text: string, samples: Readonly<Record<string, string>>): string {
  return text.replace(VARIABLE, (raw, name: string) => samples[name] ?? raw);
}
