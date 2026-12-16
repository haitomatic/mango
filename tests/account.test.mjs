import assert from "node:assert/strict";
import test from "node:test";
import { interruptedRecovery, loginFollowup, providerNotice } from "../src/mango/web/account.js";

test("missing provider offers one check-again action without switching providers", () => {
  const named = providerNotice({ provider: "codex", label: "Codex", available: false, state: "missing", login: "codex login" });
  assert.equal(named.kind, "recheck");
  assert.equal(named.label, "Check again");
  assert.match(named.status, /Codex/);
  assert.match(named.status, /codex/);

  const unknown = providerNotice({ provider: null, label: "", available: false, state: "missing", login: "" });
  assert.equal(unknown.kind, "recheck");
  assert.equal(unknown.label, "Check again");
  assert.match(unknown.status, /Codex, Claude Code or Gemini CLI/);
});

test("interrupted jobs map each provider state to one relevant recovery action", () => {
  const base = { provider: "codex", label: "Codex", model: "o3-mini", available: true, login: "codex login", needs_provider: true };

  assert.deepEqual(interruptedRecovery({ ...base, available: false, state: "missing" }), {
    status: "Install Codex and put codex on PATH, then check again.",
    label: "Check again",
    kind: "recheck",
  });

  assert.deepEqual(interruptedRecovery({ ...base, state: "installed" }), {
    status: "Progress saved",
    label: "Resume",
    kind: "resume",
  });

  assert.deepEqual(interruptedRecovery({ ...base, state: "signed_out" }), {
    status: "Sign in to Codex to continue.",
    label: "Sign in",
    kind: "login",
  });

  assert.deepEqual(interruptedRecovery({ ...base, state: "expired" }), {
    status: "Codex session expired.",
    label: "Sign in again",
    kind: "login",
  });

  assert.deepEqual(interruptedRecovery({ ...base, state: "quota" }), {
    status: "Codex reached a usage limit.",
    label: "Resume",
    kind: "resume",
  });

  assert.deepEqual(interruptedRecovery({ ...base, state: "timeout" }), {
    status: "Codex timed out.",
    label: "Resume",
    kind: "resume",
  });

  assert.deepEqual(interruptedRecovery({ ...base, state: "update" }), {
    status: "Update Codex to continue.",
    label: "Check again",
    kind: "recheck",
  });

  assert.deepEqual(interruptedRecovery({ ...base, state: "unavailable" }), {
    status: "Check Codex (o3-mini) sign-in.",
    label: "Sign in",
    kind: "login",
  });
});

test("saved publish or CAD builds still resume offline when the provider CLI is missing", () => {
  const offline = interruptedRecovery({
    provider: "codex",
    label: "Codex",
    available: false,
    state: "missing",
    login: "codex login",
    needs_provider: false,
  });
  assert.deepEqual(offline, { status: "Progress saved", label: "Resume", kind: "resume" });
});

test("login follow-up tells the user how to finish signing in and return to the saved step", () => {
  assert.deepEqual(
    loginFollowup({ label: "Codex", login: "codex login", launched: true }, true),
    { status: "Finish signing in to Codex, then resume.", label: "Resume", kind: "resume" },
  );
  assert.deepEqual(
    loginFollowup({ label: "Claude Code", login: "claude auth login", launched: false }, true),
    { status: "Run claude auth login in a terminal, then resume.", label: "Resume", kind: "resume" },
  );
  assert.deepEqual(
    loginFollowup({ label: "Gemini CLI", login: "gemini", launched: true }, false),
    { status: "Finish signing in to Gemini CLI, then continue.", label: "Continue", kind: "edit" },
  );
});
