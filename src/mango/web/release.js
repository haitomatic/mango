// Capture the reviewed identity once. Never substitute a newer candidate on retry.
async function requestRelease(operation, candidate) {
  const session = await fetch("jobs/session");
  if (!session.ok) throw new Error();
  const { token } = await session.json();
  return fetch("jobs/" + operation, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Mango-Token": token },
    body: JSON.stringify({ candidate }),
  });
}

function list(section, label, values) {
  if (!values.length) return;
  const details = document.createElement("details");
  details.open = values.length <= 2;
  const heading = document.createElement("summary");
  heading.textContent = label + " (" + values.length + ")";
  const items = document.createElement("ul");
  for (const value of values) {
    const item = document.createElement("li");
    item.textContent = value;
    items.append(item);
  }
  details.append(heading, items);
  section.append(details);
}

function control(section, label, onClick) {
  const button = document.createElement("button");
  button.className = "primary";
  button.textContent = label;
  const status = document.createElement("p");
  status.setAttribute("role", "status");
  button.onclick = async () => {
    button.disabled = true;
    status.textContent = "Checking files…";
    try {
      await onClick(status);
    } catch {
      status.textContent = "Studio lost the connection. Reopen Review to check this version.";
    } finally {
      button.disabled = false;
    }
  };
  section.append(button, status);
}

function approved(section, summary) {
  const { candidate, decision } = summary;
  const heading = document.createElement("h3");
  heading.textContent = decision.revision;
  section.append(heading);
  control(section, "Save approved ZIP", async status => {
    const response = await requestRelease("bundle", candidate);
    if (!response.ok || response.headers.get("Content-Type") !== "application/zip") {
      status.textContent = "Couldn’t verify this version. Reopen the latest design before exporting.";
      return;
    }
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = "v" + decision.run + ".zip";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    status.textContent = "Files verified. Download started.";
  });
}

function confirmation(body, summary, refresh) {
  const { candidate, decision } = summary;
  const section = document.createElement("section");
  section.className = "release lead";
  section.innerHTML = `
    <h3></h3>
    <p>Save a fixed version of the design. Physical performance remains unverified.</p>`;
  section.querySelector("h3").textContent = summary.name || "Design";
  body.append(section);
  const open = decision.checks.filter(row => row.status === "manual");
  list(section, "Still to check", open.map(row => row.detail || row.requirement_text || row.id));
  list(section, "Assumptions", summary.assumptions ?? []);
  const identity = document.createElement("details");
  identity.innerHTML = "<summary>Version ID</summary><code></code>";
  identity.querySelector("code").textContent = candidate;
  section.append(identity);
  control(section, "Confirm approval", async status => {
    const response = await requestRelease("approve", candidate);
    if (!response.ok) {
      status.textContent = "Approval blocked. Check the latest version and its files.";
      const retry = document.createElement("button");
      retry.textContent = "Refresh review";
      retry.onclick = () => location.reload();
      status.append(retry);
      return;
    }
    status.textContent = "Approved.";
    await refresh();
  });
}

/** @param {HTMLElement} body @param {import("./studio.js").Summary} summary */
export function releaseAction(body, summary, open, refresh) {
  const mode = document.documentElement.dataset.workspace;
  if (!["design", "example", "doodle"].includes(mode) || !summary.candidate) return;
  const section = document.createElement("section");
  section.className = "release";
  if (summary.decision.state === "approved") {
    approved(section, summary);
  } else if (open && summary.decision.approval.allowed) {
    const review = document.createElement("button");
    review.textContent = "Approve design";
    review.className = "wide";
    review.onclick = () => open({
      title: "Approve version " + summary.decision.run + "?",
      render: panel => confirmation(panel, summary, refresh),
    });
    section.append(review);
  } else return;
  body.append(section);
}
