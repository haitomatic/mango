<h1 align="center"><img src="docs/logo.svg" alt="" width="40" height="40" align="absmiddle"> Mango</h1>

<p align="center"><strong>Describe a robot. Build it.</strong></p>

<p align="center">
Mango turns a plain-language idea into a 3D robot design, checks that the parts fit and that it moves the way you asked, and gives you the files to build it.
</p>

<p align="center">
<a href="#install">Install</a> · <a href="#try-it">Try it</a> · <a href="docs/GUIDE.md">User guide</a> · <a href="LICENSE">Apache-2.0</a>
</p>

![Mango asking “What should we build?” with a two-wheel robot above the prompt](docs/studio-start.png)

Mango runs on your own computer, on macOS or Linux.

## Install

1. Install [uv](https://docs.astral.sh/uv/), which installs Python apps:

   ```sh
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

2. Install Mango:

   ```sh
   uv tool install --python 3.12 git+https://github.com/keivalya/mango
   ```

   This downloads about 500 MB, mostly the 3D modelling engine. If your terminal then says `mango: command not found`, open a new terminal window or run `uv tool update-shell`.

## Try it

```sh
mango studio
```

Mango opens in your browser. Choose **Try Doodle**, a small robot that draws a square. You don't need an account.

1. Wait for the first build, which takes about a minute. Then drag the robot to look around.
2. Open **Review → Play motion** to watch it draw.
3. Pause anywhere to see how far the marker is from the square it was asked to draw.

![Doodle at the third corner of its square, with the marker 0.08 mm from the requested path](docs/studio-path.png)

To stop, press **Ctrl+C** in the terminal. To come back later, use the `Reopen with` command Mango printed when it started.

## Design your own robot

Mango drafts designs with an AI coding assistant you already use: Codex, Claude Code or Gemini CLI. Install one and [sign in](docs/GUIDE.md#make-your-own-robot), then run `mango studio` and describe your robot:

> Make a two-wheel drawing robot with a pen at the center.

Ask for changes in the same box:

> Make the base 80 mm wide. Keep the pen centered.

Your request and the design files go to the assistant you chose. Building, checking and saving happen on your computer.

## What you get

Every version of a design is saved with:

- a 3D model, and printable parts for 3D printing
- a parts list
- for a robot that moves, a replay of its motion measured against what you asked for
- every check, with what passed and what still needs a person to look at it

When a version looks right, open **Review → Approve design** to save it as a ZIP.

Mango checks designs on a computer only. Test real parts before you rely on them. Mango never orders parts or controls hardware.

## Learn more

The [user guide](docs/GUIDE.md) covers the terminal commands, swapping motors and driver boards, running the robot's controller in simulation and generating its firmware.

Update Mango with `uv tool upgrade mango-robotics`. Remove it with `uv tool uninstall mango-robotics`.

## Contribute

```sh
git clone https://github.com/keivalya/mango
cd mango
uv sync --python 3.12
uv run python tools/parallel_tests.py
```

## License

Mango is released under the [Apache License 2.0](LICENSE).
