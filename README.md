# Mango

Describe a robot in your terminal. Mango creates an editable 3D model, a parts list and a guide. Open Mango Studio in your browser to inspect the design.

![Doodle, a two-wheel drawing robot, in Mango Studio after a simulated drawing test](docs/studio.png)

## Try Doodle

Doodle is a small robot that draws a 50 mm square in simulation. You can try it without an account.

With [uv](https://docs.astral.sh/uv/) installed, run these commands from the repository root.

```sh
uv tool install --python 3.12 .
mango studio --doodle-jobs
```

Open the link in your terminal. Drag to turn Doodle, scroll or pinch to zoom, and select a part to highlight it. Choose **Try Doodle** to build and test the model. **Review** shows what the simulation checked. Press Ctrl+C in the terminal to stop Studio.

![Meet Doodle in Mango Studio](docs/doodle-welcome.png)

## Design your own robot

Sign in to Codex, Claude Code or Gemini CLI on your computer. Run `mango` to open the workspace, or give Mango a prompt directly.

```sh
mango "Design a desktop robot that waves a flag when I press a button."
```

![Mango terminal with a drawing robot prompt, the offline Doodle option and the provider](docs/terminal.png)

Mango saves projects in `./robots/`. Each result leads with one finding. Use the terminal to request changes, and approve a version from **Review**.

## Project status

**Available now** · Try Doodle in the browser. Create and revise your own robots in the terminal, then open them with `mango studio PROJECT`. Explore [wiring, costs and battery estimates](docs/milestones/M3.2.md).

**Next** · Create and edit your own designs in Studio.

Mango produces digital prototypes. Physical testing and manufacturing are outside the current scope.

[User guide](docs/GUIDE.md) · [Studio controls](docs/milestones/M3.3.md) · [Development plan](docs/PLAN.md)
