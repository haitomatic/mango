# Mango

Design a robot in your browser. Describe what it should do, explore the 3D model, then ask for changes and see how it moves in simulation.

[Quick start](#try-doodle) · [User guide](docs/GUIDE.md) · [Roadmap](docs/PLAN.md)

![Mango Studio with the prompt “Design a two-wheel robot that draws a 50 mm square.”](docs/studio-start.png)

## Try Doodle

Doodle is a two-wheel drawing robot you can try without an account. Install [uv](https://docs.astral.sh/uv/), then run this from the repository folder.

```sh
uv run --python 3.12 mango studio
```

The first run downloads dependencies and opens Studio in your browser.

1. Choose **Try Doodle** and drag the robot to look around.
2. Open **Review → Play motion** to watch the pen trace a square.
3. Pause anywhere to see how far the pen is from the requested path.

![Doodle Power tracing a square in Studio, with the simulated path in orange and the pen 0.19 mm from its target](docs/studio-path.png)

## Design your own robot

[Sign in to Codex, Claude Code or Gemini CLI](docs/GUIDE.md#make-your-own-robot) on your computer. Your chosen provider receives your prompt and relevant project details.

Choose **Back to design** and describe your goal.

> Make a two-wheel drawing robot with a pen at the center.

Ask for a change in the same conversation.

> Make the base 80 mm wide. Keep the pen centered.

Select a part in 3D and choose **Change this part** for a focused edit. Use **Compare** to switch between versions from the same angle.

## Swap a component

With [manufacturer CAD files](docs/milestones/M3.2.md#change-motor-drivers-in-studio), Doodle Drive and Doodle Power let you try different motors and driver boards. Select the driver board or a motor on the model to see what each alternative would change before rebuilding. After the rebuild, **Compare** shows what moved and **Undo change** goes back.

![Studio previews a smaller Pololu 2135 driver, its placement, wiring changes and outstanding checks](docs/studio-driver.png)

Mango updates the board placement, wiring and parts list, then checks the new design against the original goal. You can compare the fit in 3D and download the wiring.

## Run its controller

```sh
mango control doodle-power
```

Mango works out how the controller drives each motor from the design's own parts and wiring, then runs it on a virtual clock: the full square, a reverse, a cancel, a fault and a silent wheel sensor. Doodle Power then drives a model of the robot built from its motors' published ratings and its CAD weight. The model draws the square heavier and with more friction, and stops when an encoder is reversed or a wheel jams. A separate check catches counts the encoders lose. Each case gets one line, and `--out FOLDER` saves the step-by-step traces. The model is an estimate, so real motors, timing and loads still need testing.

```sh
mango firmware doodle-power --out firmware
```

The same controller becomes readable C for the robot's Raspberry Pi Pico. Mango compiles it on your computer and checks that it behaves exactly like the virtual run. Add `--pico` to cross-compile for the board. Mango never flashes it.

## Save your design

Open **Review → Approve design**, read the outstanding checks, then choose **Confirm approval → Save approved ZIP**. Mango verifies the files before download. Approval records your review of a digital prototype. Physical performance still needs testing.

Keep the reopen command printed in your terminal. Press **Ctrl+C** to stop Studio.

[Terminal workflow](docs/GUIDE.md#work-on-a-project) · [Studio controls](docs/milestones/M3.3.md) · [What Mango checks](docs/GUIDE.md#what-mango-checks)
