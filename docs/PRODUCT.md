# Mango and Makeable

**Product review · 13 December 2026**

Mango should answer a question a render leaves open. **Will my robot do what I asked, and what should I change if it won't?** Start with a small robot and a measurable task. Keep the request, design, simulated result and correction together so someone else can check the answer.

## Where the products stand

| User question | Makeable's public experience | Mango today |
| --- | --- | --- |
| What could I make? | [Ember leads the homepage](https://makeable.build/). A desk pet gives visitors a reason to care before they meet the builder. Other starters carry availability labels. | Doodle is an offline, interactive drawing robot. A blank Studio project now opens with a working 3D preview and **Try Doodle**. A checkout and local setup still precede the first visit. |
| Can I bring my own idea? | The [experimental builder](https://makeable.build/) invites a description and explores parts and wiring. The site explicitly excludes firmware generation today. | A local provider CLI proposes a structured design. Studio accepts revisions in the same project, including changes to a selected part. Real provider output can still miss the brief or fail to build. |
| How do I know it works? | The [community section](https://makeable.build/) presents ideas as individual projects. Public pages reviewed don't establish independent geometry checks or simulation for generated builds. | Mango records checks and can replay supported motion, show the first failure and compare a repair against the same limit. An ideal motion trace cannot establish physical performance. Unsupported evidence stays open. |
| What do I take away? | [Ember](https://makeable.build/ember) has a preorder and its own Mac setup and Bluetooth sync flow. This is a specific device and companion experience. | Local, versioned engineering files, browser and terminal approval, and verified ZIP exports. Firmware execution, native desktop packaging and physical fulfillment are outstanding. |
| How do I come back? | The [privacy notice](https://makeable.build/privacy/) describes Google sign-in tied to saved builds, Netlify Blobs for the waitlist and PostHog for usage analytics. | A local workspace, job journal and reopen command. Doodle runs offline. For custom designs the selected CLI handles sign-in and receives project context. Losing the reopen command still creates friction. |

Makeable has the clearer public introduction and a concrete reason to return to a flagship product. Mango can demonstrate more of the engineering review loop in this checkout than Makeable documents publicly. There is no basis here for ranking adoption, reliability, revenue or shipping volume. This review covered public pages, without an account, purchase or hardware trial. It cannot identify their private models, CAD tools, validation pipeline or general storage architecture.

## How Mango earns trust

Follow one request through the code before adding another surface.

1. [Studio](../src/mango/web/composer.js) submits a request tied to the current candidate or a recorded failure. [Jobs](../src/mango/jobs.py) journals transitions in SQLite. Retrying the same request ID should never start a second build.
2. [Design jobs](../src/mango/design_jobs.py) check which version, part and failure the request can address. [Workflow](../src/mango/workflow.py) coordinates proposals, local builds and bounded repairs. A model's explanation alone cannot make a check pass.
3. [Runner](../src/mango/runner.py) records results. The [review server](../src/mango/studio.py) checks artifacts when serving them. [Motion playback](../src/mango/web/motion.js) uses recorded samples. A stored failure pose takes precedence over interpolation.
4. People inspect the change before accepting it. Studio and terminal approval bind a specific candidate. Failed attempts remain available for diagnosis and cannot become releases.

The defensible asset would be the growing body of **repeatable engineering cases** behind these decisions. The prompt box, attractive rendering and provider selector are easy to reproduce. Three investments should compound together.

| Investment | Concrete next proof | How it could fail |
| --- | --- | --- |
| Constraint-preserving repairs | Keep a failing line drawing, its first deviation, corrected part and passing rerun as a regression fixture. Change the model provider and run the same acceptance checks. | A repair silently loosens tolerance, drops an obstacle or changes unrelated parts. Fail the fixture even if the new score looks better. |
| Traceable component knowledge | Extend the [reference drive study](milestones/M3.2.md). Show why the 41.6 mm motor envelope cannot fit the 36 mm reservation, then compare the revised geometry and BOM by part ID. | A family name hides a variant, a source changes or missing data is treated as compatible. Keep source revision, units, measured model and unresolved evidence visible in Review. |
| Portable review history | Open the same project from Studio and the terminal and confirm the same revision, unresolved checks and archive contents after an interruption. | A stale tab approves another build, or regeneration changes a file without invalidating its receipt. Block acceptance and offer the current run. |

Use authored, licensed or explicitly contributed fixtures. Keep private projects private. Track success on a fixed mix of passing, failing and incomplete cases. Publish the denominator and count silent constraint changes separately. Promotion requires zero false passes on known failures. A scripted walkthrough measures interface behavior, not the success rate of real generated designs.

## What to borrow and when

1. **Now · an example before setup.** Lead onboarding with one working example and an optional request a person can copy. Explain what is simulated and what needs review. Measure whether a newcomer can open Doodle and find the result without help.
2. **Implemented · a single point of entry.** A new managed session offers the prompt and a quiet **Try Doodle** action. The example runs in its own workspace without a provider and restores the prompt from tab storage on return. Offer **Continue** only for an existing project the user can identify. Never turn an example click into a paid request.
3. **W4 · name the outcome.** Borrow the clarity of project status labels. Use specific states such as **Needs a change**, **Ready for review** and **Approved**. Show one unanswered question and one way forward. Keep draft download and approval separate. Check comprehension with first-time users before adding a gallery.
4. **After W4 · a second example with a different reason to return.** Add a sourced drive substitution only when its files can be replayed from a clean install. Start from the same robot, change one component, then see the affected fit, cost coverage and motion. Mark missing prices as unknown. Defer community publishing, checkout and hardware logistics.
5. **Later · website and desktop.** A website visitor should be able to see a real saved run without installing anything. Desktop should reopen a local project without copying a server command. Both depend on the same version and evidence rules.

## Design direction

**One robot, one decision, one primary action.** Keep at most three or four meaningful choices on screen. Use headings alone. Add a short sentence when it explains a consequence or a recovery step. Put technical identifiers, provider logs and raw check names in Details.

- **Website, later.** One generously framed Doodle on a quiet background. A visible pen stroke demonstrates the task. One invitation to try it and a secondary installation link. Show the real saved result on interaction. No rotating gallery, fake activity, autoplay camera or wall of feature cards.
- **Browser.** Use a neutral canvas, restrained warm accent, legible type and one compact prompt near the bottom. Keep the robot visible during a revision. Preserve camera and selection when possible. Open one temporary panel for evidence. On a phone, use a bottom sheet that leaves the selected part visible above the keyboard. Closing a panel restores focus and view.
- **Terminal.** Lead with the task or result. Show a short stage and elapsed time while working, with Stop available. Keep logs folded. Escape backs out one level without submitting a draft. At 80 × 24, the next action must remain visible.
- **Desktop, later.** Keep the browser canvas and verbs. Add native Open Recent, file reveal, keyboard shortcuts and a clear local provider status. Reuse installed CLI sessions without importing credentials. Explain what leaves the device before the first provider call. Support offline review and project recovery before adding more panels.
- **Across surfaces.** Use color alongside words. Respect reduced motion, provide keyboard and touch alternatives to picking, and pause animation on demand. Show exact versus estimated motion only when it matters. Never describe a simulated pass as physical validation.

## Acceptance study

Recruit five first-time users for a formative round. Give them a task, not button names. Observe the first click, wrong turns, help requests and time spent waiting separately from time spent deciding. Use disposable local projects and record no private prompts.

| Task | Proposed gate |
| --- | --- |
| Open the offline example and describe what it does | Four of five unaided. No provider invocation. |
| Find the first missed target and ask for a repair | Four of five identify the affected part. At most two actions from a supported failure to submit the proposed correction. |
| Compare the correction and return after a restart | Four of five locate the prior result and reopen the intended design. No lost version or duplicate job. |
| Explain what is still unknown before accepting | All distinguish simulated performance from physical testing and a draft from an approved bundle. No stale approvals. |

Run at desktop and phone widths, then repeat the core task by keyboard. Include a long request, no provider, a paused job and a missing artifact. Turn observed failures into local regression tests before broadening the catalog.
