// Pure account-recovery decisions for Studio and desktop editing.
// CLI availability on PATH stays separate from sign-in. Never store account state.

/**
 * @typedef {{
 *   provider: string | null,
 *   label: string,
 *   model?: string | null,
 *   available: boolean,
 *   state: string,
 *   login: string,
 *   needs_provider?: boolean,
 * }} Account
 */

/** @param {Account | null | undefined} account */
export function providerNotice(account) {
  if (!account?.provider) {
    return {
      status: "Install Codex, Claude Code or Gemini CLI on PATH, then check again.",
      label: "Check again",
      kind: "recheck",
    };
  }
  const name = account.label || account.provider;
  return {
    status: `Install ${name} and put ${account.provider} on PATH, then check again.`,
    label: "Check again",
    kind: "recheck",
  };
}

/**
 * Choose one clear recovery status and action for an interrupted job.
 * @param {Account | null | undefined} account
 * @param {string} [message]
 */
export function interruptedRecovery(account, message = "") {
  if (account && account.needs_provider === false) {
    return { status: "Progress saved", label: "Resume", kind: "resume" };
  }
  if (account && !account.available) {
    return providerNotice(account);
  }
  const name = account?.label || "your provider";
  const model = account?.model ? ` (${account.model})` : "";
  const state = account?.state || (message.startsWith("Provider") ? "unavailable" : "installed");
  const canLogin = Boolean(account?.available && account?.login);
  if (state === "expired") {
    return {
      status: `${name} session expired.`,
      label: canLogin ? "Sign in again" : "Resume",
      kind: canLogin ? "login" : "resume",
    };
  }
  if (state === "signed_out") {
    return {
      status: `Sign in to ${name} to continue.`,
      label: canLogin ? "Sign in" : "Resume",
      kind: canLogin ? "login" : "resume",
    };
  }
  if (state === "quota") {
    return { status: `${name} reached a usage limit.`, label: "Resume", kind: "resume" };
  }
  if (state === "timeout") {
    return { status: `${name} timed out.`, label: "Resume", kind: "resume" };
  }
  if (state === "update") {
    return { status: `Update ${name} to continue.`, label: "Check again", kind: "recheck" };
  }
  if (state === "unavailable") {
    return {
      status: `Check ${name}${model} sign-in.`,
      label: canLogin ? "Sign in" : "Resume",
      kind: canLogin ? "login" : "resume",
    };
  }
  return { status: "Progress saved", label: "Resume", kind: "resume" };
}

/**
 * Follow-up prompt after requesting the provider CLI's own login flow.
 * @param {{label?: string, login?: string, launched?: boolean} | null | undefined} result
 * @param {boolean} canResume
 */
export function loginFollowup(result, canResume) {
  const name = result?.label || "your provider";
  const command = result?.login || "mango providers";
  const verb = canResume ? "resume" : "continue";
  const status = result?.launched
    ? `Finish signing in to ${name}, then ${verb}.`
    : `Run ${command} in a terminal, then ${verb}.`;
  return {
    status,
    label: canResume ? "Resume" : "Continue",
    kind: canResume ? "resume" : "edit",
  };
}
