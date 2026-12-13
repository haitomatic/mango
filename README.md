# Mango

Describe a robot in your terminal. Mango creates an editable 3D model, a parts list and a guide. Open Mango Studio in your browser to inspect the design.

![Doodle, a two-wheel drawing robot, in Mango Studio with its simulated result and the check to review next](docs/studio.png)

## Try Doodle

Doodle is a small robot that draws a 50 mm square in simulation. You can try it without an account.

With [uv](https://docs.astral.sh/uv/) installed, run these commands from the repository root.

```sh
uv tool install --python 3.12 .
mango --plain demo
mango studio doodle
```

Studio opens on the robot and one result: how closely the pen followed the square in simulation, and the check that most needs you. Select **Review** for the evidence behind it, or **Inspect** to select a wheel. Drag to rotate. Press **Ctrl+C** in the terminal to stop Studio.

## Design your own robot

Sign in to Codex, Claude Code or Gemini CLI on your computer. Run `mango` to open the workspace, or give Mango a prompt directly.

```sh
mango "Design a desktop robot that waves a flag when I press a button."
```

![Mango terminal with a drawing robot prompt, the offline Doodle option and the provider](docs/terminal.png)

Mango saves projects in `./robots/`. Each result leads with one finding. Use the terminal to request changes, and approve a version from **Review**.

## Project status

**Available now** · Terminal design and revision, a review that leads with the most important finding in the terminal, Studio and every report, CAD checks, motion simulation and STEP export. The [Doodle engineering examples](docs/milestones/M3.2.md) also explore wiring, cost, energy use and balance.

**Next** · Creating and editing designs in Studio. Studio is read-only today.

Mango produces digital prototypes. Physical testing and manufacturing are outside the current scope.

[User guide](docs/GUIDE.md) · [Studio controls](docs/milestones/M3.3.md) · [Development plan](docs/PLAN.md)
