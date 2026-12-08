/** Type switch: which types a node is offered, which one is preselected, and when the switch can be sent. */

import { describe, expect, it } from "vitest";

import { type NodeRow } from "../../api";
import { canSubmitSwitch, defaultChoice, typeChoices } from "./-SwitchTypeModal";

type Options = NonNullable<NodeRow["type_options"]>;

function node(type_options: Options, active_instances = 0): Pick<NodeRow, "type_options" | "active_instances"> {
  return { type_options, active_instances };
}

const SHARED_NODE: Options = [
  { tier: "dedicated", pool: "kata", blocked: null },
  { tier: "shared", pool: "hami", blocked: "current" },
];
const NO_PASSTHROUGH: Options = [
  { tier: "dedicated", pool: "kata", blocked: "passthrough_unsupported" },
  { tier: "shared", pool: "hami", blocked: "current" },
];

describe("typeChoices", () => {
  it("keeps the server's order and reason codes: a wrong code would grey the wrong tile", () => {
    expect(typeChoices(node(NO_PASSTHROUGH))).toEqual([
      { tier: "dedicated", blocked: "passthrough_unsupported" },
      { tier: "shared", blocked: "current" },
    ]);
  });

  it("a CPU node is offered nothing; a tier the console does not know is dropped", () => {
    expect(typeChoices(node([]))).toEqual([]);
    expect(typeChoices({})).toEqual([]);
    expect(typeChoices(node([{ tier: "quantum", pool: "x", blocked: null }]))).toEqual([]);
  });
});

describe("defaultChoice", () => {
  it("preselects the first type the node can take, never a blocked one", () => {
    expect(defaultChoice(node(SHARED_NODE))).toBe("dedicated");
    expect(defaultChoice(node(NO_PASSTHROUGH))).toBeUndefined();
  });

  it("re-applying the node's own type is offered when the server leaves it open", () => {
    const reapply: Options = [
      { tier: "dedicated", pool: "kata", blocked: "model_unknown" },
      { tier: "shared", pool: "mig", blocked: null },
    ];
    expect(defaultChoice(node(reapply))).toBe("shared");
  });
});

describe("canSubmitSwitch", () => {
  it("an open type on an empty node can be sent", () => {
    expect(canSubmitSwitch(node(SHARED_NODE), "dedicated")).toBe(true);
  });

  it("a blocked type cannot be sent even when picked", () => {
    expect(canSubmitSwitch(node(SHARED_NODE), "shared")).toBe(false);
    expect(canSubmitSwitch(node(NO_PASSTHROUGH), "dedicated")).toBe(false);
    expect(canSubmitSwitch(node([{ tier: "shared", pool: "hami", blocked: "no_gpu" }]), "shared")).toBe(false);
  });

  it("a node that still holds instances is gated, whatever the type", () => {
    expect(canSubmitSwitch(node(SHARED_NODE, 1), "dedicated")).toBe(false);
  });

  it("nothing picked, or a type the node is not offered, cannot be sent", () => {
    expect(canSubmitSwitch(node(SHARED_NODE), undefined)).toBe(false);
    expect(canSubmitSwitch(node(SHARED_NODE), "cpu")).toBe(false);
  });
});
