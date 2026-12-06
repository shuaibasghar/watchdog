import type { AgentRunStep } from "@/types/dashboard";

/** Which part of the agent writes each kind of step. The same names as in docs: one LangGraph agent with five model roles and code checks. */
export const STEP_ROLES: Record<string, { agent: string; by: AgentRunStep["by"]; what: string }> = {
  intent: { agent: "Classifier", by: "llm", what: "sorts the message: status, diagnose, action, explain or refuse" },
  tool: { agent: "Investigator", by: "tool", what: "plans the next look and calls a tool" },
  rank: { agent: "Ranker", by: "llm", what: "ranks the possible causes from the evidence" },
  gate: { agent: "Confidence gate", by: "code", what: "decides whether the evidence is strong enough to say a cause" },
  policy: { agent: "Policy check", by: "code", what: "decides whether an action may be asked for" },
  approval: { agent: "Owner approval", by: "owner", what: "the owner approves or rejects" },
  verify: { agent: "Collector", by: "code", what: "checks on the server that the action worked" },
  critic: { agent: "Critic", by: "llm", what: "checks the draft answer against the facts" },
  reply: { agent: "Reply writer", by: "llm", what: "writes the answer in the owner's language" },
};

/** The pipeline in order, as drawn on the runs page. */
export const PIPELINE = ["intent", "tool", "rank", "gate", "policy", "critic", "reply"] as const;

/** The part that did a step. A typed owner command (approve CODE, status, pending...) is handled in code, without a model. */
export function roleOf(type: string, tool?: string | null) {
  if (tool?.startsWith("owner_command:")) {
    return type === "approval"
      ? { agent: "Owner approval", by: "owner" as const, what: "the owner approved or rejected a request by typing its code" }
      : { agent: "Command handler", by: "code" as const, what: "a typed command, answered in code without an AI model" };
  }
  return STEP_ROLES[type] ?? { agent: type, by: "code" as const, what: "" };
}

/** What a run that is still working is most likely doing now, from the last step it finished (steps are saved when they end). */
export function nextStepAfter(type: string | undefined): string {
  switch (type) {
    case undefined:
      return "intent";
    case "intent":
    case "tool":
      return "tool";
    case "rank":
      return "gate";
    case "gate":
      return "policy";
    case "policy":
      return "critic";
    case "critic":
      return "reply";
    default:
      return "reply";
  }
}
